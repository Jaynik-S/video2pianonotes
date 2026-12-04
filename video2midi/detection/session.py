"""One adaptive conversion/preview session; recognition precedes output policy."""

from __future__ import annotations

import copy
from dataclasses import replace

import cv2
import numpy as np

from video2midi.calibration import Calibration
from video2midi.prefs import VideoSettings
from video2midi.transcription import TimedNote
from .observations import SpatialBarDetector
from .regions import DetectionRegion
from .scroll import ScrollRollRecognizer, TrackingResult, _check_time


class AdaptiveSession:
    """Own frozen geometry, preview observer and streaming scroll-space recognizer.

    ``process(frame, timestamp, diagnostics=False)`` returns raw tracking results.
    ``select_start(timestamp)`` sets an inclusive source boundary after warm-up.
    ``finish(boundary)`` returns all raw notes clipped to the selected interval.
    Final events may accumulate (like the MIDI writer); frame/roll history stays O(1).
    """

    def __init__(self, settings: VideoSettings, width: int, height: int):
        self.settings = copy.deepcopy(settings)
        self.region = DetectionRegion.from_calibration(Calibration(self.settings, width, height))
        # Retained for single-frame GUI preview diagnostics; conversion uses ScrollRollRecognizer.
        self.detector = SpatialBarDetector(self.region, sensitivity=settings.adaptive_sensitivity)
        self.recognizer = ScrollRollRecognizer(
            self.region,
            sensitivity=settings.adaptive_sensitivity,
            channel_for=self._channel,
        )
        self._notes: list[TimedNote] = []
        self._selected_start: float | None = None
        self._scene = None

    def select_start(self, timestamp: float) -> None:
        _check_time(timestamp, 'selected start')
        if self._selected_start is not None:
            raise ValueError('Selected start is already fixed for this session')
        self._selected_start = timestamp
        self._notes.clear()  # All finalized warm-up notes precede this boundary.

    def process(self, frame, timestamp: float, *, diagnostics: bool = False) -> TrackingResult:
        self.recognizer._check_timestamp(timestamp)
        region = self.region
        if (
            not isinstance(frame, np.ndarray)
            or frame.dtype != np.uint8
            or frame.shape != (region.source_height, region.source_width, 3)
        ):
            raise ValueError('Expected BGR uint8 frame matching calibrated source dimensions')
        scene = cv2.resize(frame[region.top:region.bottom, region.left:region.right], (32, 18),
                           interpolation=cv2.INTER_AREA).astype(np.int16)
        # Large simultaneous backdrop changes invalidate projected crossings.
        # Sparse notes, moving rims and ordinary key/glow changes do not suffice.
        cut = self._scene is not None and np.mean(np.max(np.abs(scene-self._scene), axis=2) > 45) > .65
        reset_notes = self.recognizer.reset(timestamp) if cut else ()
        result = self.recognizer.process(frame, timestamp)
        self._scene = scene
        if cut:
            result = replace(result, notes=reset_notes+result.notes, scene_cut=True)
        if self._selected_start is not None:
            self._notes.extend(result.notes)
        return result

    def finish(self, boundary: float) -> tuple[TimedNote, ...]:
        self._notes.extend(self.recognizer.finish(boundary))
        if self._selected_start is None:
            return ()
        selected = []
        for note in self._notes:
            start = max(self._selected_start, note.start_sec)
            end = min(boundary, note.start_sec+note.duration_sec)
            if end > start:
                selected.append(replace(note, start_sec=start, duration_sec=end-start))
        return tuple(sorted(selected, key=lambda note: (note.start_sec, note.key, note.channel)))

    def _channel(self, key, rgb):
        options = self.settings
        if options.split_key != -1:
            return 0 if options.split_key < key else 1
        distances = [(max(abs(a-b) for a, b in zip(rgb, color)), index)
                     for index, color in enumerate(options.keyp_colors) if any(color)]
        if distances:
            distance, index = min(distances)
            delta = options.percolor_delta[index] if options.use_percolor_delta and index < len(options.percolor_delta) else options.keyp_delta
            if distance < delta:
                return options.keyp_colors_channel[index]
        # Arbitrary colors still represent notes. Palette agreement only assigns
        # an optional channel, never establishes presence or retriggers a bar.
        return 0


def output_notes(raw_notes: tuple[TimedNote, ...], options: VideoSettings) -> tuple[TimedNote, ...]:
    """Apply opt-in legacy-style timing policy to an immutable raw event sequence.

    Events can finalize out of onset order. Compute the earliest raw start only
    after recognition so a short later note cannot become the snap origin.
    """
    if not raw_notes:
        return ()
    first = min(note.start_sec for note in raw_notes)
    result = []
    for note in raw_notes:
        start, duration = note.start_sec, note.duration_sec
        if options.snap_grid:
            grid = options.snap_grid
            start = int((start-first)*grid+1e-9)/grid+1
            duration = int(duration*grid+1e-9)/grid
        if duration < options.minimal_duration:
            if options.ignore_minimal_duration:
                continue
            duration = options.minimal_duration
        if duration > 0:
            result.append(replace(note, start_sec=start, duration_sec=duration))
    return tuple(result)
