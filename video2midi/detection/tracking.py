"""Bounded falling-object tracks and raw source-time note boundaries.

The spatial band ends above the strike line. An object leaving that band is not a
note-off: its fitted edges remain pending until they reach the strike. All times
are source seconds; output quantization and minimum duration live elsewhere.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
from statistics import median
from typing import Callable

from video2midi.transcription import TimedNote
from .observations import BarObservation, ObservationResult
from .regions import DetectionRegion


@dataclass(frozen=True)
class TrackedBar:
    """Immutable snapshot; inferred crossings remain provisional until emission."""

    track_id: int
    key_index: int
    channel: int | None
    status: str
    onset: float | None
    release: float | None
    speed: float | None
    confidence: float
    uncertainty_sec: float | None


@dataclass(frozen=True)
class TrackingResult:
    timestamp: float
    notes: tuple[TimedNote, ...]
    tracks: tuple[TrackedBar, ...]
    scene_cut: bool = False


@dataclass(frozen=True)
class _Trajectory:
    time: float
    position: float
    speed: float
    error: float
    span: float

    def at(self, time):
        return self.position + self.speed * (time - self.time)

    def crossing(self, line):
        return self.time + (line - self.position) / self.speed

    def shifted(self, pixels):
        return _Trajectory(self.time, self.position + pixels, self.speed, self.error, self.span)


@dataclass
class _Edge:
    points: deque = field(default_factory=lambda: deque(maxlen=18))
    fit: _Trajectory | None = None
    rejected_at: float = -math.inf
    rejected_since: float = -math.inf

    def observe(self, time, position, spacing):
        while self.points and self.points[0][0] < time - .45:
            self.points.popleft()
        if position is None:
            return
        self.points.append((time, position))
        if len(self.points) >= 2:
            previous_time, previous_position = self.points[-2]
            tolerance = max(2., spacing*.08, 2*self.fit.error if self.fit else 0.)
            if position < previous_position-tolerance:
                self.fit = None
                self.rejected_at, self.rejected_since = time, previous_time
                return
        if len(self.points) < 3:
            return
        span = time - self.points[0][0]
        if span < .045:
            return
        fit = _fit(self.points)
        # A coherent recent segment can establish a changed scroll rate before
        # the edge leaves the band. Keep the longer fit for stair-stepped cadence.
        recent = list(self.points)[-6:]
        if len(recent) == 6 and recent[-1][0]-recent[0][0] >= .12:
            local = _fit(recent)
            # Held animation pictures can make a six-presentation window look
            # like a precise slower scroll. Require independent advances to
            # establish a new downward rate. A stop/reversal can still reject
            # motion immediately through the ordinary fit checks below.
            advances = sum(b[1]-a[1] > 1 for a, b in zip(recent, recent[1:]))
            if (abs(local.speed-fit.speed) > max(15., abs(fit.speed)*.25)
                    and local.error < fit.error*.6 and fit.error > .5
                    and (advances >= 3 or local.speed*local.span < max(2., spacing*.08))):
                self.points = deque(recent, maxlen=18)
                fit = local
        speed, error, span = fit.speed, fit.error, fit.span
        # Fit several timestamps instead of counting nonzero one-frame velocities:
        # duplicated video pictures are valid observations at distinct PTS values.
        # Residual pixels grow with scrolling speed when encoded pictures repeat.
        # Bound their equivalent time error as well as the static raster noise.
        if speed * span >= max(2., spacing*.08) and error <= max(2., spacing*.14, speed*.05):
            self.fit = fit
        elif span >= .15 or speed < -1 or error > max(4., spacing*.3):
            self.fit = None
            self.rejected_at = time
            # Fit rejection is delayed evidence; anchor it to the last observed
            # advance so a future crossing cannot become established meanwhile.
            advances = [later[0] for earlier, later in zip(self.points, list(self.points)[1:])
                        if later[1] > earlier[1]]
            self.rejected_since = advances[-1] if advances else self.points[0][0]


def _fit(points):
    mean_t = sum(p[0] for p in points) / len(points)
    mean_y = sum(p[1] for p in points) / len(points)
    variance = sum((p[0]-mean_t)**2 for p in points)
    speed = sum((t-mean_t)*(y-mean_y) for t, y in points) / variance
    error = math.sqrt(sum((y-mean_y-speed*(t-mean_t))**2 for t, y in points) / len(points))
    time = points[-1][0]
    return _Trajectory(time, mean_y+speed*(time-mean_t), speed, error, time-points[0][0])


def _horizon(fit):
    """A measured segment supports only bounded extrapolation beyond itself."""
    return min(2., max(.3, fit.span*4))


@dataclass
class _Track:
    identity: int
    first_time: float
    last_time: float
    last: BarObservation
    leading: _Edge = field(default_factory=_Edge)
    trailing: _Edge = field(default_factory=_Edge)
    appearances: deque = field(default_factory=lambda: deque(maxlen=18))
    lengths: deque = field(default_factory=lambda: deque(maxlen=18))
    measured_length: float | None = None
    inferred_length: float | None = None
    hits: int = 0
    channel: int | None = None
    onset: float | None = None
    release: float | None = None
    missing_since: float | None = None
    exited: bool = False
    first_bottom_clipped: bool = False
    covered: bool = False

    def edge(self, leading):
        own = self.leading.fit if leading else self.trailing.fit
        other = self.trailing.fit if leading else self.leading.fit
        # Fresh contradictory motion on either exposed edge invalidates older
        # hidden fits too. Censoring alone supplies no such contradiction.
        rejected = max(self.leading.rejected_at, self.trailing.rejected_at)
        own = own if own is not None and own.time > rejected else None
        other = other if other is not None and other.time > rejected else None
        # A wholly visible bar measures physical length. The still-visible edge
        # can then update the hidden edge when the local scroll speed changes.
        length = self.length()
        if length is not None and other is not None and (own is None or other.time > own.time):
            return other.shifted(length * (1 if leading else -1))
        return own

    def length(self):
        if self.lengths:
            return median(value for _, value in self.lengths)
        return self.measured_length if self.measured_length is not None else self.inferred_length

    def position(self, leading):
        """Current measured edge, or opposite edge plus a measured bar length."""
        measured = self.last.bottom_measured if leading else self.last.top_measured
        if measured:
            return self.last.y+self.last.height if leading else self.last.y
        opposite_measured = self.last.top_measured if leading else self.last.bottom_measured
        length = self.length()
        if length is not None and opposite_measured:
            return self.last.y+length if leading else self.last.y+self.last.height-length
        return None


class BarTracker:
    """Associate multiple objects per original lane and emit immutable raw events.

    ``process(ObservationResult) -> TrackingResult`` requires strictly increasing,
    finite nonnegative source timestamps. ``finish(boundary) -> tuple[TimedNote]``
    closes sounding notes at an exclusive boundary and discards future attacks.
    No frames, masks, finalized notes or unbounded point histories are retained.
    """

    def __init__(self, region: DetectionRegion, *, start_sec: float = 0.,
                 channel_for: Callable[[int, tuple[int, int, int]], int] | None = None):
        _time(start_sec, 'start_sec')
        self.region, self.start_sec = region, start_sec
        self.channel_for = channel_for or (lambda key, rgb: 0)
        self._spacing = dict(zip(region.key_indices, region.local_spacings))
        self._tracks: list[_Track] = []
        self._timestamp: float | None = None
        self._next_id = 0
        self._finished = False

    def _check_timestamp(self, time):
        _time(time, 'timestamp')
        if self._finished or self._timestamp is not None and time <= self._timestamp:
            raise ValueError('timestamp must strictly increase on an unfinished tracker')
    def process(self, observations: ObservationResult) -> TrackingResult:
        time = observations.timestamp
        self._check_timestamp(time)
        candidates = observations.candidates
        for candidate in candidates:
            if candidate.key_index not in self._spacing:
                raise ValueError('Observation key is outside the calibrated lanes')
        self._timestamp = time
        pairs = []
        for index, track in enumerate(self._tracks):
            if self._unexplained_gap_expired(track,time):
                continue
            for position, candidate in enumerate(candidates):
                full_band = candidate.top_clipped and candidate.bottom_clipped
                if full_band and self._occluded_by(track, candidate, time):
                    pairs.append((3, 0., index, position))
                    continue
                cost = self._cost(track, candidate, time)
                if cost is not None:
                    # An identity seeded by a full-band box has no measured
                    # edge to claim a returning body ahead of its owner.
                    unmeasured = track.last.top_clipped and track.last.bottom_clipped
                    partial = candidate.top_occluded or candidate.bottom_occluded
                    priority = 4 if full_band else 2 if partial else int(unmeasured)
                    pairs.append((priority, cost, index, position))
        matched_tracks, matched_candidates = set(), set()
        for priority, _, index, position in sorted(pairs):
            # Exposed measurements, including contradictory ones, reach the
            # fitter first. A fully cropped envelope can then cover many paths.
            if priority == 3:
                matched_candidates.add(position)
                if index not in matched_tracks:
                    # Support visibility without replacing measured geometry
                    # or advancing its timestamp, even across several frames.
                    track = self._tracks[index]
                    track.covered = True
                    track.missing_since = None
                    matched_tracks.add(index)
            elif index not in matched_tracks and position not in matched_candidates:
                if priority == 2 and any(
                        not (candidates[owner].top_occluded or candidates[owner].bottom_occluded)
                        and self._shares_cap(candidates[position], candidates[owner])
                        for owner in matched_candidates):
                    # A recovered view of a current cap is not a second
                    # independent measurement of another object's motion.
                    continue
                self._observe(self._tracks[index], candidates[position], time)
                matched_tracks.add(index)
                matched_candidates.add(position)
        for position, candidate in enumerate(candidates):
            if position not in matched_candidates and not (candidate.top_occluded or candidate.bottom_occluded):
                track = _Track(self._next_id, time, time, candidate,
                               first_bottom_clipped=candidate.bottom_clipped)
                self._next_id += 1
                self._observe(track, candidate, time)
                self._tracks.append(track)
                matched_tracks.add(len(self._tracks)-1)
        notes, remaining = [], []
        for index, track in enumerate(self._tracks):
            if index not in matched_tracks:
                if track.missing_since is None:
                    track.missing_since = time
                trailing = track.edge(False)
                if trailing is not None:
                    # Require an edge observed near the exit, not a fit projected
                    # across an unexplained disappearance in the middle of the ROI.
                    margin = max(5., trailing.speed * min(.1, time-track.last_time))
                    track.exited |= trailing.at(track.last_time) >= self.region.bottom-margin
                    if self._clipped_gap(track, time):
                        track.exited |= trailing.at(time) >= self.region.bottom-margin
                if self._unexplained_gap_expired(track,time):
                    note = self._close(track, track.missing_since)
                    if note is not None:
                        notes.append(note)
                    continue
                if track.exited and trailing is not None and time > trailing.time+_horizon(trailing):
                    note = self._close(track, min(time, track.release or time))
                    if note is not None:
                        notes.append(note)
                    continue
            self._crossings(track, time)
            if track.release is not None and track.release <= time and (track.exited or track.missing_since is None):
                note = self._close(track, track.release)
                if note is not None:
                    notes.append(note)
                continue
            remaining.append(track)
        self._tracks = remaining
        return TrackingResult(time, tuple(notes), tuple(self._view(track, time) for track in remaining))

    def finish(self, boundary: float) -> tuple[TimedNote, ...]:
        _time(boundary, 'boundary')
        if self._timestamp is not None and boundary < self._timestamp:
            raise ValueError('boundary cannot precede the last source timestamp')
        if self._finished:
            return ()
        notes = []
        for track in self._tracks:
            self._crossings(track, boundary)
            end = min(boundary, track.release) if track.release is not None else boundary
            if track.missing_since is not None and not track.exited and not self._clipped_gap(track, boundary):
                end = min(end, track.missing_since)
            note = self._close(track, end)
            if note is not None:
                notes.append(note)
        self._tracks.clear()
        self._finished = True
        return tuple(notes)

    def reset(self, boundary: float) -> tuple[TimedNote, ...]:
        """Segment a scene: close established sound, discard future predictions.

        The next ``process`` may use this same boundary timestamp. No crossing is
        extrapolated into a shot in which its supporting pixels no longer exist.
        """
        _time(boundary, 'boundary')
        if self._finished or self._timestamp is not None and boundary <= self._timestamp:
            raise ValueError('Scene boundary must follow the last source timestamp')
        notes = tuple(note for track in self._tracks
                      if (note := self._close(track, min(boundary, track.release or boundary))) is not None)
        self._tracks.clear()
        return notes

    def _clipped_gap(self, track, time):
        trailing = track.edge(False)
        # Cropping an outline opens its contour: the sides can disappear from the
        # spatial proposals until its trailing cap returns. Retain that identity
        # only with a measured downward trajectory and an already censored bottom.
        if not (track.last.bottom_clipped or track.covered):
            return False
        if trailing is not None:
            return time <= min(trailing.time+_horizon(trailing),
                               trailing.crossing(self.region.bottom)+.15)
        leading = track.edge(True)
        return leading is not None and time <= leading.time+_horizon(leading)

    def _unexplained_gap_expired(self, track, time):
        # Arrival must not bypass the same deadline used by missing cleanup.
        return (track.missing_since is not None and not track.exited
                and not self._clipped_gap(track,time) and time-track.missing_since>=.2)

    @staticmethod
    def _shares_cap(first, second):
        if first.key_index != second.key_index:
            return False
        overlap = min(first.x+first.width, second.x+second.width)-max(first.x, second.x)
        if overlap < min(first.width, second.width)*.5:
            return False
        # A curved cap has different raster bounds in a rim and whole view.
        # Compare the same edge; touching repeats have opposite contact edges.
        return ((first.top_measured and second.top_measured and abs(first.y-second.y)<=2)
                or (first.bottom_measured and second.bottom_measured
                    and abs(first.y+first.height-second.y-second.height)<=2))

    def _occluded_by(self, track, candidate, time):
        previous = track.last
        if track.exited or previous.key_index != candidate.key_index:
            return False
        spacing = self._spacing[candidate.key_index]
        if (min(previous.width, candidate.width)/max(previous.width, candidate.width) < .5
                or abs(previous.x+previous.width/2-candidate.x-candidate.width/2) > spacing*.3):
            return False
        leading, trailing = track.edge(True), track.edge(False)
        fit = leading or trailing
        if fit is None or time > fit.time+_horizon(fit):
            return False
        return ((leading is None or leading.at(time) >= self.region.top)
                and (trailing is None or trailing.at(time) <= self.region.bottom))

    def _observe(self, track, candidate, time):
        track.covered = False
        spacing = self._spacing[candidate.key_index]
        track.leading.observe(time, candidate.y+candidate.height if candidate.bottom_measured else None, spacing)
        track.trailing.observe(time, candidate.y if candidate.top_measured else None, spacing)
        for values in (track.appearances, track.lengths):
            while values and values[0][0] < time-.6:
                values.popleft()
        track.appearances.append((time, candidate.rgb))
        if candidate.top_measured and candidate.bottom_measured:
            track.lengths.append((time, candidate.height))
            # Keep the last measured physical dimension when a long pause ages
            # its bounded sample history out; fresh motion can then resume.
            track.measured_length = median(value for _, value in track.lengths)
        track.last, track.last_time = candidate, time
        track.missing_since = None
        if track.length() is None:
            leading, trailing = track.edge(True), track.edge(False)
            if (leading is not None and trailing is not None
                    and abs(leading.speed-trailing.speed) <= max(10., leading.speed*.1)):
                # A bar taller than the ROI is never fully measured at once.
                # Compatible edge trajectories still establish their separation.
                length = leading.at(time)-trailing.at(time)
                if length > 0:
                    track.inferred_length = length
        contradictions = [edge.rejected_since for edge in (track.leading, track.trailing)
                          if edge.rejected_at == time]
        if contradictions and track.onset is not None and track.onset >= min(contradictions):
            position = track.position(True)
            if position is None or position < self.region.strike_y:
                # A crossing inferred before the contradiction was confirmed can
                # be retracted until emission; established earlier sound remains.
                track.onset = None
        track.hits += 1
        if track.channel is None and track.hits >= 3 and (track.leading.fit or track.trailing.fit):
            rgb = tuple(int(median(value[1][i] for value in track.appearances)) for i in range(3))
            track.channel = self.channel_for(candidate.key_index, rgb)

    def _cost(self, track, candidate, time):
        previous = track.last
        if previous.key_index != candidate.key_index or track.exited:
            return None
        if previous.top_measured and candidate.top_clipped:
            return None
        if min(previous.width, candidate.width)/max(previous.width, candidate.width) < .5:
            return None
        spacing = self._spacing[candidate.key_index]
        differences, deltas, steps, velocity, residual = [], [], [], 0., 0.
        unfitted_edge = exposed_agreement = False
        for leading in (True, False):
            clipped = candidate.bottom_clipped if leading else candidate.top_clipped
            old_clipped = previous.bottom_clipped if leading else previous.top_clipped
            if candidate.bottom_occluded if leading else candidate.top_occluded:
                continue
            old_unknown = previous.bottom_occluded if leading else previous.top_occluded
            fit = track.edge(leading)
            if fit is not None:
                velocity = max(velocity, fit.speed)
                residual = max(residual, fit.error)
            if fit is not None or not (old_clipped or old_unknown):
                unfitted_edge |= fit is None
                value = candidate.y+candidate.height if leading else candidate.y
                old = previous.y+previous.height if leading else previous.y
                expected = fit.at(time) if fit else old
                delta = value-expected
                step = delta if old_unknown else value-old
                # A cropped edge is a one-sided measurement, not missing data:
                # its true bottom is below the band, or its top above the band.
                if clipped:
                    violation = max if leading else min
                    delta, step = violation(0., delta), violation(0., step)
                differences.append(abs(delta))
                deltas.append(delta)
                steps.append(abs(step))
                if not clipped and not old_clipped and fit is not None:
                    exposed_agreement |= abs(delta) <= max(3., spacing*.15, 2*fit.error)
        tolerance = max(5., spacing*.4, velocity*(time-track.last_time+.06)*.75,
                        velocity*(time-track.last_time)+2*residual+spacing*.2)
        if candidate.top_occluded or candidate.bottom_occluded:
            # A partial only belongs to an existing object with a compatible
            # measured cap; its estimated envelope cannot seed or rescue a match.
            if not differences or max(differences) > max(3., spacing*.2, 2*residual):
                return None
        if previous.bottom_clipped and candidate.bottom_measured:
            # A joined particle can censor a single proposal prematurely. Only
            # recover when a measured physical edge still predicts this in-band
            # bar; a genuine next object cannot reuse an already exited edge.
            leading = track.edge(True)
            if (leading is None or leading.at(time) > self.region.bottom+tolerance
                    or abs(candidate.y+candidate.height-leading.at(time)) > tolerance):
                return None
        if unfitted_edge and deltas and min(deltas) >= -spacing*.1:
            # Before a fit exists, a real bar may advance more than a fraction of
            # a lane in one presentation step. Permit bounded downward bootstrap;
            # confirmation still requires several timestamps of coherent motion.
            tolerance = max(tolerance, spacing*1.5)
        # Nearby exposed measurements must reach the fitter even when they
        # contradict its forward prediction (a stop or reversal, not a dropout).
        # A nearby neighboring body or glow can reach the border first. A
        # consistent exposed edge still measures this track's motion.
        early_censor = exposed_agreement and (candidate.top_clipped or candidate.bottom_clipped)
        if differences and max(differences) > tolerance and max(steps) > tolerance and not early_censor:
            return None
        center_delta = abs(previous.x+previous.width/2-candidate.x-candidate.width/2)
        if center_delta > spacing*.3:
            return None
        return (sum(differences)/max(1, len(differences)) + center_delta + abs(previous.width-candidate.width)*.3)

    def _crossings(self, track, time):
        if track.channel is None:
            return
        leading, trailing = track.edge(True), track.edge(False)
        if track.onset is None:
            # An entirely censored envelope can preserve an identity without
            # supplying any new measured advance. Require the last real edge
            # near the ROI exit before cover alone can support its crossing.
            if track.covered and not track.last.bottom_clipped:
                last = track.position(True)
                steps = track.leading.points
                cadence = steps[-1][0]-steps[-2][0] if len(steps)>=2 else 0.
                margin = max(3.,1.+leading.speed*min(.1,cadence)) if leading else 3.
                if last is None or last < self.region.bottom-margin:
                    return
            if leading is not None and leading.crossing(self.region.strike_y)-leading.time <= _horizon(leading):
                onset = leading.crossing(self.region.strike_y)
            elif track.first_bottom_clipped and trailing is not None:
                # The initial lower edge is censored. This establishes only a
                # conservative visible-part start, never a fabricated earlier one.
                onset = track.first_time + (self.region.strike_y-self.region.bottom)/trailing.speed
            else:
                onset = None
            position = track.position(True) if track.missing_since is None else None
            if position is not None and leading is not None:
                position += leading.speed*(time-track.last_time)
            if onset is not None and onset <= time and (position is None or position >= self.region.strike_y):
                track.onset = max(self.start_sec, onset)
        track.release = trailing.crossing(self.region.strike_y) if trailing is not None else None

    def _close(self, track, boundary):
        if track.onset is None or track.channel is None or track.onset >= boundary:
            return None
        return TimedNote(track.last.key_index, track.channel, track.onset, boundary-track.onset)

    def _view(self, track, time):
        leading, trailing = track.edge(True), track.edge(False)
        fit = trailing or leading
        onset = track.onset if track.onset is not None else leading.crossing(self.region.strike_y) if leading else None
        status = 'tentative' if track.channel is None else 'sounding' if track.onset is not None and track.onset <= time else 'pending' if track.exited else 'upcoming'
        uncertainty = None if fit is None else (fit.error+1.)/fit.speed
        return TrackedBar(track.identity, track.last.key_index, track.channel, status,
                          onset, track.release, fit.speed if fit else None,
                          track.last.confidence * (1. if fit else .3), uncertainty)


def _time(value, name):
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f'{name} must be finite nonnegative source seconds')
