"""Behavioral examples for exact-pitch, one-to-one recognition evaluation."""

import math

import pytest

from video2midi.evaluation import ActivitySnapshot, NoteEvent, ReferenceEvent, score_events, score_snapshots


def ref(pitch=60, start=1., end=2., channel=None):
    return ReferenceEvent(pitch, (start, start), (end, end), channel)


def test_duplicates_and_missed_references_are_not_hidden():
    result = score_events([NoteEvent(60, 1., 2.), NoteEvent(60, 1., 2.)], [ref(), ref(62)], fps=30)
    assert result['onset']['precision'] == .5
    assert result['onset']['recall'] == .5
    assert len(result['matches']) == len(result['unmatched_predictions']) == len(result['unmatched_references']) == 1


def test_octave_errors_and_global_time_shifts_fail_without_normalization():
    for note in [NoteEvent(72, 1., 2.), NoteEvent(60, 1.2, 2.2)]:
        assert score_events([note], [ref()], fps=30)['onset']['f1'] == 0


def test_uncertain_intervals_use_distance_to_bounds_and_source_frame_tolerance():
    reference = ReferenceEvent(60, (1., 1.1), (2., 2.1))
    result = score_events([NoteEvent(60, 1.14, 2.2)], [reference], fps=10)
    assert result['onset']['f1'] == 1
    assert result['matches'][0]['onset_error_seconds'] == pytest.approx(.04)
    assert result['offset']['f1'] == 1
    assert result['onset_tolerance_seconds'] == .1
    inside = score_events([NoteEvent(60, 1.05, 2.05)], [reference], fps=30)
    assert inside['onset_error_seconds']['absolute_max'] == 0


def test_matching_reassigns_to_achieve_maximum_cardinality():
    # First prediction can reach either reference; second can reach only the first.
    result = score_events([NoteEvent(60, 1.03, 2.), NoteEvent(60, .96, 2.)],
                          [ref(start=1.), ref(start=1.07)], fps=30)
    assert result['onset']['f1'] == 1
    assert [(row['prediction'], row['reference']) for row in result['matches']] == [(0, 1), (1, 0)]


def test_onset_only_scores_exact_pitch_attacks_independently_of_predicted_end_times():
    references = [ReferenceEvent(60, [1., 1.01], channel=2), ReferenceEvent(62, (1.5, 1.5), None)]
    notes = [NoteEvent(60, 1., 1.02, 2), NoteEvent(60, 1., 1.05, 2),
             NoteEvent(74, 1.5, 1.7), NoteEvent(67, 2., 2.2)]
    result = score_events(notes, references, fps=30)
    assert result == score_events([NoteEvent(note.pitch, note.start, 20., note.channel) for note in notes],
                                  references, fps=30)
    assert result['onset'] == {'tp': 1, 'fp': 3, 'fn': 1, 'precision': .25, 'recall': .5, 'f1': 1 / 3}
    assert result['one_frame_onset'] == result['onset']
    assert result['unmatched_predictions'] == [1, 2, 3]
    assert result['unmatched_references'] == [1]
    assert result['channel'] == {'correct': 1, 'evaluated': 1, 'missing_predictions': 0, 'accuracy': 1.}
    assert result['boundary_coverage'] == {'onset': 2, 'offset_known': 0, 'offset_unknown': 2}
    for key in ('offset', 'offset_matches', 'offset_error_seconds', 'duration_error_seconds', 'repetitions'):
        assert result[key] is None
    assert result['matches'] == [{'prediction': 0, 'reference': 0, 'pitch': 60, 'onset_error_seconds': 0.,
                                  'offset_error_seconds': None, 'duration_error_seconds': None,
                                  'reference_duration_bounds_seconds': None, 'offset_tolerance_seconds': None,
                                  'offset_correct': None}]
    assert references[0].onset == (1., 1.01)
    assert references[0].offset is None


def test_mixed_bounds_keep_onset_reassignment_and_known_pair_diagnostics():
    references = [ReferenceEvent(60, [1., 1.], [2., 2.]), ReferenceEvent(60, (1.07, 1.07), channel=1)]
    notes = [NoteEvent(60, 1.03, 8.), NoteEvent(60, .96, 2., 9)]
    result = score_events(notes, references, fps=30)
    assert result['onset']['tp'] == 2
    assert result['one_frame_onset']['tp'] == 1
    assert result['boundary_coverage'] == {'onset': 2, 'offset_known': 1, 'offset_unknown': 1}
    assert result['channel'] == {'correct': 0, 'evaluated': 1, 'missing_predictions': 1, 'accuracy': 0.}
    unknown, known = result['matches']
    assert (unknown['prediction'], unknown['reference']) == (0, 1)
    assert (known['prediction'], known['reference']) == (1, 0)
    assert unknown['offset_correct'] is None
    assert known['offset_correct'] is True
    assert known['offset_error_seconds'] == 0.
    assert known['duration_error_seconds'] == pytest.approx(.04)
    assert known['reference_duration_bounds_seconds'] == [1., 1.]
    assert known['offset_tolerance_seconds'] == .2
    assert references[0].offset == (2., 2.)
    for key in ('offset', 'offset_matches', 'offset_error_seconds', 'duration_error_seconds', 'repetitions'):
        assert result[key] is None


def test_unmatched_unknown_offset_still_disables_aggregate_release_scoring():
    result = score_events([NoteEvent(60, 1., 2.)], [ref(), ReferenceEvent(62, (1., 1.))], fps=30)
    assert result['onset']['fn'] == 1
    assert result['matches'][0]['offset_correct'] is True
    assert result['offset'] is None


def test_joint_offset_matching_accepts_identical_events_despite_onset_ties():
    notes = [NoteEvent(60, 1., 2.), NoteEvent(60, 1., 4.)]
    references = [ref(end=2.), ref(end=4.)]
    result = score_events(notes, references, fps=30)
    assert result['onset']['f1'] == result['offset']['f1'] == 1
    assert result['offset_matches'] == [{'prediction': 0, 'reference': 0}, {'prediction': 1, 'reference': 1}]


def test_joint_offset_matching_reassigns_without_onset_error_ties():
    notes = [NoteEvent(60, 1., 4.), NoteEvent(60, 1.04, 2.)]
    references = [ref(start=1., end=2.), ref(start=1.04, end=4.)]
    result = score_events(notes, references, fps=30)
    assert [(row['prediction'], row['reference']) for row in result['matches']] == [(0, 0), (1, 1)]
    assert result['offset']['f1'] == 1
    assert result['offset_matches'] == [{'prediction': 0, 'reference': 1}, {'prediction': 1, 'reference': 0}]


def test_joint_offset_matching_still_requires_onset_tolerance():
    result = score_events([NoteEvent(60, 1.2, 2.)], [ref()], fps=30)
    assert result['offset']['f1'] == 0
    assert result['offset_matches'] == []


def test_offsets_and_channels_are_separate_from_presence():
    result = score_events([NoteEvent(60, 1., 2.3, 2)], [ref(channel=1)], fps=30)
    assert result['onset']['f1'] == 1
    assert result['offset']['f1'] == 0
    assert result['channel'] == {'correct': 0, 'evaluated': 1, 'missing_predictions': 0, 'accuracy': 0.}
    assert score_events([NoteEvent(60, 1., 2.)], [ref()], fps=30)['channel']['accuracy'] is None


def test_repeated_notes_merge_and_split_diagnostics_distinguish_duplicates():
    refs = [ref(start=1., end=1.4), ref(start=1.5, end=2.)]
    correct = [NoteEvent(60, 1., 1.4), NoteEvent(60, 1.5, 2.)]
    assert score_events(correct, refs, fps=30)['repetitions']['suspected_merges'] == []
    merged = score_events([NoteEvent(60, 1., 2.)], refs, fps=30)
    assert len(merged['repetitions']['suspected_merges']) == 1
    split = score_events([NoteEvent(60, 1., 1.5), NoteEvent(60, 1.5, 2.)], [ref()], fps=30)
    assert len(split['repetitions']['suspected_splits']) == 1
    duplicates = score_events([NoteEvent(60, 1., 2.)] * 2, [ref()], fps=30)
    assert duplicates['repetitions']['suspected_splits'] == []


def test_activity_is_a_separate_set_score_with_exclusive_offsets():
    result = score_snapshots([NoteEvent(60, 1., 2.), NoteEvent(60, 1., 2.)],
                             [ActivitySnapshot(1.5, (60, 62)), ActivitySnapshot(2., ())])
    assert result['activity']['precision'] == 1
    assert result['activity']['recall'] == .5
    assert result['rows'][1]['predicted_pitches'] == []
    assert 'onset' not in result


def test_empty_sets_have_explicit_perfect_empty_policy():
    result = score_events([], [], fps=30)
    assert result['onset']['f1'] == 1
    assert result['onset_error_seconds']['count'] == 0
    assert score_events([], [ref()], fps=30)['onset']['f1'] == 0


def test_offset_tolerance_scales_with_reference_duration():
    result = score_events([NoteEvent(60, 1., 6.5)], [ref(end=6.)], fps=30)
    assert result['offset']['f1'] == 1
    assert result['matches'][0]['offset_tolerance_seconds'] == 1.


def test_inside_interval_is_zero_but_early_prediction_has_negative_error():
    result = score_events([NoteEvent(60, .96, 1.96)], [ref()], fps=30)
    assert result['onset_error_seconds']['mean'] == pytest.approx(-.04)
    assert result['offset_error_seconds']['mean'] == pytest.approx(-.04)


def test_short_notes_allow_overlapping_boundary_uncertainty():
    reference = ReferenceEvent(60, (1., 1.1), (1.05, 1.15))
    result = score_events([NoteEvent(60, 1.04, 1.08)], [reference], fps=30)
    assert result['onset']['f1'] == result['offset']['f1'] == 1
    assert result['duration_error_seconds']['absolute_max'] == 0


def test_wide_uncertainty_with_positive_realizations_has_finite_duration_policy():
    reference = ReferenceEvent(60, (1., 10.), (2., 3.))
    result = score_events([NoteEvent(60, 1.5, 2.5)], [reference], fps=30)
    assert result['offset']['f1'] == 1
    assert result['matches'][0]['reference_duration_bounds_seconds'] == [0., 2.]


def test_matching_ties_are_deterministic_and_channels_cannot_change_pitch_matching():
    notes = [NoteEvent(60, 1., 2., 2), NoteEvent(60, 1., 2., 1)]
    references = [ref(channel=1), ref(channel=2)]
    first = score_events(notes, references, fps=30)
    assert first == score_events(notes, references, fps=30)
    assert first['onset']['f1'] == 1


def test_missing_prediction_channel_does_not_reduce_onset_score():
    result = score_events([NoteEvent(60, 1., 2.)], [ref(channel=1)], fps=30)
    assert result['onset']['f1'] == 1
    assert result['channel']['accuracy'] == 0
    assert result['channel']['missing_predictions'] == 1


@pytest.mark.parametrize('factory', [
    lambda: NoteEvent(128, 0., 1.), lambda: NoteEvent(60, -1., 1.),
    lambda: NoteEvent(60, 1., 1.), lambda: NoteEvent(True, 0., 1.),
    lambda: NoteEvent(60, math.nan, 1.), lambda: NoteEvent(60, 0., math.inf),
    lambda: NoteEvent(60, 0., 1., 16), lambda: ReferenceEvent(60, (2., 1.), (3., 4.)),
    lambda: ReferenceEvent(60, (1., 3.), (0., .5)),
    lambda: ReferenceEvent(60, None, None), lambda: ReferenceEvent(60, (math.nan, 1.), None),
    lambda: ReferenceEvent(60, (1., math.inf), None), lambda: ReferenceEvent(60, (2., 1.), None),
    lambda: ReferenceEvent(60, (1., 1.), []), lambda: ReferenceEvent(60, (1., 1.), False),
    lambda: ReferenceEvent(60, (1., 1.), (2., math.inf)), lambda: ReferenceEvent(60, (1., 1.), (3., 2.)),
    lambda: ReferenceEvent(128, (1., 1.), None), lambda: ReferenceEvent(60, (1., 1.), None, 16),
    lambda: ActivitySnapshot(-1., (60,)), lambda: ActivitySnapshot(1., (60, 60)),
    lambda: ActivitySnapshot(1., (60,), frame=-1),
    lambda: score_events([], [], fps=0), lambda: score_events([], [], fps=math.nan),
    lambda: NoteEvent(60, 10**400, 1.), lambda: score_events(None, [], fps=30),
])
def test_malformed_inputs_fail_at_boundaries(factory):
    with pytest.raises(ValueError):
        factory()
