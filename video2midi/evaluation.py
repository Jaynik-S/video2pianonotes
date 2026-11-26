"""Pure exact-pitch metrics; no GUI, file access, transposition, or time alignment.

Times are absolute source seconds. Uncertain boundaries have zero error inside
their closed interval and signed distance to the nearest bound outside it.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from numbers import Real
import statistics


def _seconds(value, name):
    try:
        valid = not isinstance(value, bool) and isinstance(value, Real) and math.isfinite(value) and value >= 0
    except (OverflowError, TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError(f'{name} must be finite nonnegative seconds')


def _integer(value, name, maximum):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise ValueError(f'{name} must be an integer in 0..{maximum}')


def _channel(channel):
    if channel is not None:
        _integer(channel, 'channel', 15)


def _interval(value, name):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError(f'{name} must contain two seconds bounds')
    for bound in value:
        _seconds(bound, name)
    if value[0] > value[1]:
        raise ValueError(f'{name} bounds must be ordered')


@dataclass(frozen=True)
class NoteEvent:
    """One predicted MIDI event with an optional actual MIDI channel."""

    pitch: int
    start: float
    end: float
    channel: int | None = None

    def __post_init__(self):
        _integer(self.pitch, 'pitch', 127)
        _seconds(self.start, 'start')
        _seconds(self.end, 'end')
        _channel(self.channel)
        if self.end <= self.start:
            raise ValueError('end must be after start')


@dataclass(frozen=True)
class ReferenceEvent:
    """Independent pitch label with closed onset and optional offset bounds."""

    pitch: int
    onset: tuple[float, float]
    offset: tuple[float, float] | None = None
    channel: int | None = None

    def __post_init__(self):
        _integer(self.pitch, 'pitch', 127)
        _interval(self.onset, 'onset')
        if self.offset is not None:
            _interval(self.offset, 'offset')
        _channel(self.channel)
        if self.offset is not None and self.offset[1] <= self.onset[0]:
            raise ValueError('onset/offset intervals must permit a positive-duration event')
        object.__setattr__(self, 'onset', tuple(self.onset))
        if self.offset is not None:
            object.__setattr__(self, 'offset', tuple(self.offset))


@dataclass(frozen=True)
class ActivitySnapshot:
    """Complete set of active MIDI pitches at one reviewed source time."""

    time: float
    pitches: tuple[int, ...]
    frame: int | None = None

    def __post_init__(self):
        _seconds(self.time, 'snapshot time')
        if not isinstance(self.pitches, (tuple, list)):
            raise ValueError('snapshot pitches must be a sequence')
        for pitch in self.pitches:
            _integer(pitch, 'snapshot pitch', 127)
        if len(set(self.pitches)) != len(self.pitches):
            raise ValueError('snapshot pitches must be unique')
        if self.frame is not None:
            if isinstance(self.frame, bool) or not isinstance(self.frame, int) or self.frame < 0:
                raise ValueError('snapshot frame must be a nonnegative integer')
        object.__setattr__(self, 'pitches', tuple(self.pitches))


def _inputs(values, expected, name):
    try:
        values = tuple(values)
    except TypeError as exc:
        raise ValueError(f'{name} must be an iterable of {expected.__name__} records') from exc
    if not all(isinstance(value, expected) for value in values):
        raise ValueError(f'{name} must contain {expected.__name__} records')
    return values


def _error(time, bounds):
    return time - bounds[0] if time < bounds[0] else max(0., time - bounds[1])


def _duration_bounds(reference):
    # Overlapping boundary intervals can describe short notes. The lower bound
    # is an infimum of zero; actual predictions must still have positive length.
    return max(0., reference.offset[0] - reference.onset[1]), reference.offset[1] - reference.onset[0]


def _offset_tolerance(reference):
    return max(.05, .2 * statistics.mean(_duration_bounds(reference)))


def _metric(tp, predicted, reference):
    empty = predicted == reference == 0
    precision = tp / predicted if predicted else float(empty)
    recall = tp / reference if reference else float(empty)
    return {'tp': tp, 'fp': predicted - tp, 'fn': reference - tp,
            'precision': precision, 'recall': recall,
            'f1': 2 * tp / (predicted + reference) if predicted + reference else 1.}


def _distribution(values):
    values = list(values)
    if not values:
        return dict(count=0, mean=None, median=None, absolute_mean=None, absolute_p95=None, absolute_max=None)
    absolute = sorted(abs(value) for value in values)
    return dict(count=len(values), mean=statistics.mean(values), median=statistics.median(values),
                absolute_mean=statistics.mean(absolute), absolute_p95=absolute[math.ceil(.95 * len(values)) - 1],
                absolute_max=absolute[-1])


def _matching(predictions, references, tolerance, *, require_offset=False):
    # Input prediction order; nearest interval error then reference index for ties.
    # Augmenting paths guarantee maximum cardinality, not minimum total error.
    candidates = [sorted((r for r, ref in enumerate(references)
                          if note.pitch == ref.pitch and abs(_error(note.start, ref.onset)) <= tolerance + 1e-12
                          and (not require_offset or abs(_error(note.end, ref.offset)) <= _offset_tolerance(ref) + 1e-12)),
                         key=lambda r: (abs(_error(note.start, references[r].onset)), r))
                  for note in predictions]
    owners = {}

    def assign(prediction, visited):
        for reference in candidates[prediction]:
            if reference in visited:
                continue
            visited.add(reference)
            if reference not in owners or assign(owners[reference], visited):
                owners[reference] = prediction
                return True
        return False

    for index in range(len(predictions)):
        assign(index, set())
    return sorted((prediction, reference) for reference, prediction in owners.items())


def _repetitions(predictions, references):
    """Flag temporal fragmentation/merging candidates, independently of matching.

    Flag spans overlapping multiple disjoint same-pitch spans. Reference spans
    use outer uncertainty bounds; coincident duplicate predictions remain false
    positives, rather than suspected splits. These are candidate diagnoses.
    """
    ref_spans = [(ref.onset[0], ref.offset[1]) for ref in references]

    def ordered_pairs(indices, spans):
        return any(spans[a][1] <= spans[b][0] for a in indices for b in indices if a != b)

    def overlap(a, b):
        return min(a[1], b[1]) > max(a[0], b[0]) + 1e-12

    pred_spans = [(note.start, note.end) for note in predictions]
    merges, splits = [], []
    for p, note in enumerate(predictions):
        indices = [r for r, ref in enumerate(references) if note.pitch == ref.pitch and overlap(pred_spans[p], ref_spans[r])]
        if ordered_pairs(indices, ref_spans):
            merges.append({'prediction': p, 'references': indices})
    for r, ref in enumerate(references):
        indices = [p for p, note in enumerate(predictions) if note.pitch == ref.pitch and overlap(pred_spans[p], ref_spans[r])]
        if ordered_pairs(indices, pred_spans):
            splits.append({'reference': r, 'predictions': indices})
    return {'suspected_merges': merges, 'suspected_splits': splits,
            'merge_fraction_of_predictions': len(merges) / len(predictions) if predictions else 0.,
            'split_fraction_of_references': len(splits) / len(references) if references else 0.,
            'policy': 'Same-pitch interval overlap with at least two nonoverlapping spans; diagnostic, not causal proof.'}


def score_events(predictions, references, *, fps):
    """Score exact-pitch events with maximum-cardinality one-to-one onset matches."""
    _seconds(fps, 'fps')
    if fps == 0:
        raise ValueError('fps must be positive')
    predictions = _inputs(predictions, NoteEvent, 'predictions')
    references = _inputs(references, ReferenceEvent, 'references')
    tolerance = max(.05, 1. / fps)
    pairs = _matching(predictions, references, tolerance)
    matches, channel_correct, channel_count, missing_channels = [], 0, 0, 0
    for p, r in pairs:
        note, ref = predictions[p], references[r]
        match = {'prediction': p, 'reference': r, 'pitch': ref.pitch,
                 'onset_error_seconds': _error(note.start, ref.onset),
                 'offset_error_seconds': None, 'duration_error_seconds': None,
                 'reference_duration_bounds_seconds': None, 'offset_tolerance_seconds': None,
                 'offset_correct': None}
        if ref.offset is not None:
            duration_bounds = _duration_bounds(ref)
            offset_tolerance = _offset_tolerance(ref)
            offset_error = _error(note.end, ref.offset)
            match.update(offset_error_seconds=offset_error,
                         duration_error_seconds=_error(note.end - note.start, duration_bounds),
                         reference_duration_bounds_seconds=list(duration_bounds),
                         offset_tolerance_seconds=offset_tolerance,
                         offset_correct=abs(offset_error) <= offset_tolerance + 1e-12)
        matches.append(match)
        if ref.channel is not None:
            channel_count += 1
            channel_correct += note.channel == ref.channel
            missing_channels += note.channel is None
    used_predictions = {p for p, _ in pairs}
    used_references = {r for _, r in pairs}
    result = {'onset': _metric(len(pairs), len(predictions), len(references)),
              'offset': None, 'offset_matches': None,
              'channel': {'correct': channel_correct, 'evaluated': channel_count, 'missing_predictions': missing_channels,
                          'accuracy': channel_correct / channel_count if channel_count else None},
              'matches': matches,
              'unmatched_predictions': [i for i in range(len(predictions)) if i not in used_predictions],
              'unmatched_references': [i for i in range(len(references)) if i not in used_references],
              'onset_error_seconds': _distribution(row['onset_error_seconds'] for row in matches),
              'offset_error_seconds': None, 'duration_error_seconds': None,
              'onset_tolerance_seconds': tolerance,
              'one_frame_onset': _metric(len(_matching(predictions, references, 1. / fps)), len(predictions), len(references)),
              'repetitions': None,
              'policy': {'pitch': 'Exact MIDI pitch; no transpose or time shift.',
                         'matching': 'Maximum cardinality; input prediction order, nearest interval error then reference index; augmenting reassignment; not minimum total error.',
                         'offset': 'Independent maximum-cardinality matching requiring both onset tolerance and offset within max(50ms, 20% midpoint feasible reference duration). Joint indices are offset_matches.',
                         'timing_diagnostics': 'Timing errors and per-pair offset_correct flags describe the chosen onset matches; they do not determine independent joint offset F1.',
                         'uncertainty': 'Zero boundary error inside labeled interval; signed nearest-bound error otherwise. Duration error uses feasible duration bounds [max(0, offset.lower-onset.upper), offset.upper-onset.lower]; their midpoint sets offset tolerance.',
                         'empty': 'Both empty: precision/recall/F1=1; otherwise undefined denominators yield 0.'}}
    unknown_offsets = sum(ref.offset is None for ref in references)
    if unknown_offsets:
        result['boundary_coverage'] = {'onset': len(references), 'offset_known': len(references) - unknown_offsets,
                                       'offset_unknown': unknown_offsets}
        result['policy']['offset'] = ('Aggregate joint offset scores and matches, offset and duration distributions, '
                                      'and repetition diagnostics are unscored because at least one reference offset is unknown.')
        result['policy']['timing_diagnostics'] = ('Timing errors describe the chosen onset matches. Per-match offset '
                                                  'and duration diagnostics require a labeled offset.')
    else:
        offset_pairs = _matching(predictions, references, tolerance, require_offset=True)
        result.update(offset=_metric(len(offset_pairs), len(predictions), len(references)),
                      offset_matches=[{'prediction': p, 'reference': r} for p, r in offset_pairs],
                      offset_error_seconds=_distribution(row['offset_error_seconds'] for row in matches),
                      duration_error_seconds=_distribution(row['duration_error_seconds'] for row in matches),
                      repetitions=_repetitions(predictions, references))
    return result


def score_snapshots(predictions, snapshots):
    """Score sustained pitch sets independently of event matching and channels."""
    predictions = _inputs(predictions, NoteEvent, 'predictions')
    snapshots = _inputs(snapshots, ActivitySnapshot, 'snapshots')
    tp = predicted = reference = exact = 0
    rows = []
    for snapshot in snapshots:
        active = {note.pitch for note in predictions if note.start <= snapshot.time < note.end}
        truth = set(snapshot.pitches)
        tp += len(active & truth)
        predicted += len(active)
        reference += len(truth)
        exact += active == truth
        rows.append({'frame': snapshot.frame, 'time': snapshot.time, 'predicted_pitches': sorted(active),
                     'reference_pitches': sorted(truth), 'false_pitches': sorted(active - truth),
                     'missed_pitches': sorted(truth - active)})
    return {'activity': _metric(tp, predicted, reference), 'rows': rows,
            'exact_snapshot_fraction': exact / len(snapshots) if snapshots else None,
            'policy': 'Pitch sets at start <= time < end; duplicates collapsed, channels ignored; not note-event F1.'}
