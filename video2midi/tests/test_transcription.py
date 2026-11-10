from types import SimpleNamespace

import numpy as np
import pytest

from video2midi.transcription import NoteTracker, classify_key, sample_colors


def options(**changes):
    values = dict(
        keyp_delta=20, keyp_colors=[[100, 200, 50], [50, 100, 200]],
        keyp_colors_channel=[0, 1], use_percolor_delta=False, percolor_delta=[],
        use_sparks=False, keyp_colors_sparks_sensitivity=[50, 50],
        use_alternate_keys=False, keyp_colors_alternate=[[0, 0, 0]],
        keyp_colors_alternate_sensitivity=[0],
    )
    values.update(changes)
    return SimpleNamespace(**values)


def events(notes):
    return [(n.key, n.channel, n.start_sec, n.duration_sec) for n in notes]


def test_held_notes_finish_once_at_exclusive_end_boundary():
    tracker = NoteTracker(2, fps=20, minimal_duration=.01)
    assert tracker.update(4, [0, 1]) == []
    assert events(tracker.update(10, [None, 1])) == [(0, 0, .2, .3)]
    assert events(tracker.finish(24)) == [(1, 1, .2, 1.0)]
    assert tracker.finish(24) == []


def test_stationary_multichannel_chord_does_not_retrigger_in_overlap_mode():
    tracker = NoteTracker(2, fps=20, overlap=True)
    tracker.update(4, [0, 1])
    for frame in range(5, 10):
        assert tracker.update(frame, [0, 1]) == []
    assert events(tracker.update(10, [None, None])) == [(0, 0, .2, .3), (1, 1, .2, .3)]


def test_overlap_restarts_only_the_key_whose_channel_changes():
    tracker = NoteTracker(2, fps=20, overlap=True)
    tracker.update(4, [0, 1])
    assert events(tracker.update(10, [2, 1])) == [(0, 0, .2, .3)]
    assert events(tracker.finish(14)) == [(0, 2, .5, .2), (1, 1, .2, .5)]


def test_channel_change_keeps_original_channel_without_overlap():
    tracker = NoteTracker(1, fps=20)
    tracker.update(4, [0])
    assert tracker.update(10, [1]) == []
    assert events(tracker.finish(14)) == [(0, 0, .2, .5)]


@pytest.mark.parametrize('ignore,expected', [(False, [(0, 0, .2, .1)]), (True, [])])
def test_minimum_duration_policy_also_applies_at_stop(ignore, expected):
    tracker = NoteTracker(1, fps=20, minimal_duration=.1, ignore_minimal_duration=ignore)
    tracker.update(4, [0])
    assert events(tracker.finish(5)) == expected


def test_new_conversion_does_not_inherit_held_notes():
    first = NoteTracker(1, fps=20)
    first.update(4, [0])
    first.finish(24)
    second = NoteTracker(1, fps=20)
    assert second.update(1, [None]) == []
    second.update(4, [0])
    assert events(second.finish(24)) == [(0, 0, .2, 1.0)]


def test_snap_retains_existing_floor_grid_and_one_second_offset():
    tracker = NoteTracker(1, fps=100, minimal_duration=0, snap_grid=32)
    tracker.update(0, [0])
    assert events(tracker.update(10, [None])) == [(0, 0, 1.0, .09375)]
    tracker.update(17, [0])
    assert events(tracker.finish(27)) == [(0, 0, 1.15625, .09375)]


@pytest.mark.parametrize('fps', [0, -1, float('nan'), float('inf')])
def test_invalid_fps_is_rejected(fps):
    with pytest.raises(ValueError, match='fps'):
        NoteTracker(1, fps=fps)


def test_palette_precedence_and_preview_spark_states_are_preserved():
    prefs = options(keyp_colors=[[100, 100, 100], [110, 110, 110]])
    detection = classify_key([101, 101, 101], [0, 0, 0], 0, prefs)
    assert (detection.state, detection.channel, detection.color) == (1, 1, (110, 110, 110))
    prefs.use_sparks = True
    assert classify_key([101]*3, [110]*3, 0, prefs).state == 0
    assert classify_key([101]*3, [110]*3, 0, prefs, preview=True).state == 2
    assert classify_key([101]*3, [255]*3, 0, prefs).state == 1


def test_alternate_colors_and_per_color_thresholds():
    prefs = options(use_alternate_keys=True)
    assert classify_key([100]*3, [0]*3, 0, prefs).state == 1
    assert classify_key([0]*3, [0]*3, 0, prefs).state == 0
    prefs = options(use_percolor_delta=True, percolor_delta=[1, 20])
    assert classify_key([102, 200, 50], [0]*3, 0, prefs).state == 0


def test_spark_average_does_not_overflow_uint8_and_keeps_outside_samples_zero():
    image = np.full((3, 3, 3), 255, dtype=np.uint8)
    key, sparks = sample_colors(image, (0, 0), [(0, 1), (0, 2)])
    assert key == [255, 255, 255]
    assert sparks == [255, 255, 255]
    _, sparks = sample_colors(image, (0, 0), [(0, 1), (-1, -1)])
    assert sparks == [127.5, 127.5, 127.5]
