"""Behavioral recognition tests for the streaming scroll-space AdaptiveSession."""

from dataclasses import replace
import math

import cv2
import numpy as np
import pytest

from video2midi.detection.scroll import ScrollRollRecognizer
from video2midi.detection.session import AdaptiveSession
from video2midi.tests.test_adaptive_conversion import options


def _scene(t, events, *, spray=False, travel=None):
    image = np.full((220, 250, 3), 17, np.uint8)
    distance = t * 96 if travel is None else travel
    for key, onset, length, style in events:
        x = 54 + key * 18
        bottom = round(177 + distance - onset * 96)
        top = round(177 + distance - (onset + length) * 96)
        if style == 'outline':
            cv2.rectangle(image, (x - 6, top), (x + 6, bottom - 1), (76, 76, 135), 3)
            cv2.rectangle(image, (x - 6, top), (x + 6, bottom - 1), (120, 120, 225), 1)
        elif style == 'gradient':
            for y in range(max(0, top), min(220, bottom)):
                cv2.line(image, (x - 6, y), (x + 6, y), (145 + y // 5, 120, 70))
        else:
            cv2.rectangle(image, (x - 6, top), (x + 6, bottom - 1), (180, 180, 180), -1)
    if spray and 0.7 <= t <= 2.35:
        for i in range(40):
            y = 181 - ((t * (48 + i % 5 * 9) + i * 31) % 67)
            x = 90 + round(15 * np.sin(t * 4.2 + i * 0.73) + (y - 151) * 0.16)
            cv2.ellipse(image, (x, round(y)), (2 + i % 4, 2 + i % 3), 30, 0, 360, (90, 95, 115 + i % 4 * 18), -1)
    return image


_EVENTS = [
    (2, 1.72, 0.25, 'outline'),
    (2, 2.11, 0.21, 'outline'),
    (0, 1.38, 0.24, 'fill'),
    (0, 2.33, 0.18, 'fill'),
    (5, 1.49, 0.42, 'gradient'),
    (7, 1.94, 0.33, 'fill'),
    (5, 2.50, 0.24, 'gradient'),
]


def _session(**overrides):
    settings = replace(
        options(),
        keys_pos=[[54 + k * 18, 200] for k in range(8)],
        keys_pos_cnt=8,
        strike_y=177,
        analysis_top=12,
        analysis_bottom=162,
        **overrides,
    )
    return AdaptiveSession(settings, 250, 220)


@pytest.mark.parametrize('spray', [False, True])
def test_hollow_repeats_and_independent_neighbors_cross_at_physical_caps(spray):
    session = _session()
    session.select_start(0.0)
    for n in range(92):
        t = n / 30 + (0.0015 if n % 2 else 0.0)
        session.process(_scene(t, _EVENTS, spray=spray), t)
    notes = sorted(session.finish(92 / 30), key=lambda note: (note.key, note.start_sec))
    expected = [
        (key, start - 2 / 96, duration + 4 / 96) if style == 'outline' else (key, start, duration)
        for key, start, duration, style in sorted(_EVENTS)
    ]
    assert [n.key for n in notes] == [key for key, _, _ in expected]
    assert [n.start_sec for n in notes] == pytest.approx([start for _, start, _ in expected], abs=0.035)
    assert [n.duration_sec for n in notes] == pytest.approx([duration for _, _, duration in expected], abs=0.035)


def test_old_bar_disappearing_over_flickering_vertical_texture_does_not_sound():
    session = _session()
    session.select_start(0.0)
    controls = [event for event in _EVENTS if event[0] != 2]
    old = (2, 1.55, 0.26, 'outline')
    for n in range(92):
        t = n / 30
        image = _scene(t, controls + ([old] if t < 1.0 else []), spray=False)
        if t >= 1.0:
            for x in range(83, 98, 3):
                image[:, x] = 70 + 25 * (n % 3)
        session.process(image, t)
    notes = session.finish(92 / 30)
    assert sorted(n.key for n in notes) == sorted(event[0] for event in controls)


def test_reversed_and_stopped_scroll_resumes_only_at_new_physical_crossings():
    session = _session()
    session.select_start(0.0)
    events = [(2, 1.65, 0.24, 'outline'), (0, 1.48, 0.22, 'fill'), (6, 1.76, 0.19, 'gradient')]
    for n in range(115):
        t = n / 30
        if t < 0.8:
            distance = 96 * t
        elif t < 1.0:
            distance = 96 * 0.8
        elif t < 1.25:
            distance = 96 * (0.8 - (t - 1.0))
        else:
            distance = 96 * 0.55 + 128 * (t - 1.25)
        session.process(_scene(t, events, spray=False, travel=distance), t)
    notes = sorted(session.finish(115 / 30), key=lambda n: n.key)
    assert [n.key for n in notes] == [0, 2, 6]
    expected = [
        1.25 + (96 * (start - 0.55) - (2 if style == 'outline' else 0)) / 128
        for _, start, _, style in sorted(events)
    ]
    assert [n.start_sec for n in notes] == pytest.approx(expected, abs=0.04)


@pytest.mark.parametrize('reverse', [False, True])
def test_local_pause_or_reversal_in_scrolling_field_does_not_sound(reverse):
    session = _session()
    session.select_start(0.0)
    target = [(2, 1.55, 0.36, 'outline')]
    controls = [event for event in _EVENTS if event[0] != 2]
    for n in range(100):
        t = n / 30
        image = _scene(t, controls, spray=True)
        travel = 96 * (min(t, 1.27) - (max(0.0, t - 1.27) if reverse else 0.0))
        held = _scene(t, target, spray=False, travel=travel)
        np.maximum(image, held, out=image)
        session.process(image, t)
    notes = session.finish(100 / 30)
    assert sorted(n.key for n in notes) == sorted(event[0] for event in controls)


@pytest.mark.parametrize('short_repeat', [False, True])
@pytest.mark.parametrize('spray', [False, True])
def test_occluded_leading_cap_and_independent_short_repeat(short_repeat, spray):
    session = _session()
    events = [event for event in _EVENTS if event[0] != 2]
    events.append((2, 1.72, 0.25, 'outline'))
    if short_repeat:
        events.append((2, 2.11, 0.10, 'fill'))
    session.select_start(0.0)
    for n in range(92):
        t = n / 30
        frame = _scene(t, events, spray=spray)
        if 1.4 <= t <= 1.95:
            bottom = round(177 + 96 * (t - 1.72))
            top = round(177 + 96 * (t - 1.97))
            cv2.rectangle(frame, (80, top - 3), (100, bottom + 3), (17, 17, 17), -1)
            for x in (84, 96):
                cv2.line(frame, (x, top), (x, bottom - 1), (25, 25, 27), 3)
            cv2.rectangle(frame, (85, top - 1), (95, top + 6), (200, 200, 220), -1)
            if not spray:
                for i in range(6):
                    cv2.circle(frame, (106 + 3 * i, top + 10 + (n * 3 + i * 5) % 16), 1, (150, 150, 180), -1)
        session.process(frame, t)
    notes = sorted((note for note in session.finish(92 / 30) if note.key == 2), key=lambda note: note.start_sec)
    expected = [(1.72 - 2 / 96, 0.25 + 4 / 96)]
    if short_repeat:
        expected.append((2.11, 0.10))
    assert len(notes) == len(expected)
    assert [note.start_sec for note in notes] == pytest.approx([x for x, _ in expected], abs=0.04)
    assert [note.duration_sec for note in notes] == pytest.approx([x for _, x in expected], abs=0.04)


def test_scroll_speed_change_preserves_bar_identity_and_timing():
    session = _session()
    session.select_start(0.0)
    events = [(0, 1.0, 0.5, 'fill'), (4, 1.3, 0.4, 'gradient')]

    def travel(t):
        return 96.0 * t if t <= 0.7 else 96.0 * 0.7 + 160.0 * (t - 0.7)

    # Solve exact strike times for each event under the piecewise-linear travel curve.
    def t_at(dist):
        if dist <= 96.0 * 0.7:
            return dist / 96.0
        return 0.7 + (dist - 96.0 * 0.7) / 160.0

    for n in range(75):
        t = n / 30
        session.process(_scene(t, events, spray=False, travel=travel(t)), t)
    notes = sorted(session.finish(75 / 30), key=lambda n: n.key)
    assert [n.key for n in notes] == [0, 4]
    exp_starts = [t_at(onset * 96.0) for _, onset, _, _ in events]
    exp_ends = [t_at((onset + length) * 96.0) for _, onset, length, _ in events]
    assert [n.start_sec for n in notes] == pytest.approx(exp_starts, abs=0.04)
    assert [n.start_sec + n.duration_sec for n in notes] == pytest.approx(exp_ends, abs=0.04)


def test_stationary_and_upward_distractors_do_not_produce_notes():
    session = _session()
    session.select_start(0.0)
    falling = [(0, 1.3, 0.3, 'fill'), (2, 1.8, 0.35, 'fill')]
    for n in range(75):
        t = n / 30
        image = _scene(t, falling, spray=False)
        # Stationary bright bar on key 4
        cv2.rectangle(image, (54 + 4 * 18 - 6, 60), (54 + 4 * 18 + 6, 110), (40, 200, 220), -1)
        # Upward-moving bar on key 6 during the active falling phrase
        up_bot = round(177 - 96 * (t - 0.1))
        up_top = up_bot - 30
        if up_top < 220 and up_bot > 0:
            cv2.rectangle(image, (54 + 6 * 18 - 6, up_top), (54 + 6 * 18 + 6, up_bot), (180, 90, 210), -1)
        session.process(image, t)
    notes = sorted(session.finish(75 / 30), key=lambda n: n.start_sec)
    # Neither the stationary bar (key 4) nor the upward distractor (key 6) produces a note.
    assert [n.key for n in notes] == [0, 2]
    assert [n.start_sec for n in notes] == pytest.approx([1.3, 1.8], abs=0.04)
    assert notes[0].duration_sec == pytest.approx(0.3, abs=0.04)


def test_streaming_chunk_boundaries_and_bounded_memory():
    session = _session()
    session.select_start(0.0)
    # 15 seconds at 96 px/s = 1440 scroll rows -> crosses _CHUNK_TRIGGER (960) cleanly,
    # including a long held note spanning right across the chunk boundary!
    events = [
        (0, 1.5, 0.3, 'fill'),
        (2, 4.0, 0.35, 'outline'),
        (4, 7.5, 4.0, 'fill'),  # Spans right across chunk flush boundary (~10s)
        (6, 12.2, 0.3, 'gradient'),
    ]
    rec = session.recognizer
    max_fin = 0
    max_pending = 0
    for n in range(450):
        t = n / 30
        session.process(_scene(t, events, spray=False), t)
        max_fin = max(max_fin, len(rec._fin_raw))
        max_pending = max(max_pending, len(rec._pending))
    notes = sorted(session.finish(15.0), key=lambda n: n.start_sec)
    assert max_fin <= rec._CHUNK_TRIGGER + 50
    assert max_pending <= 250
    assert [n.key for n in notes] == [0, 2, 4, 6]
    expected_starts = [1.5, 4.0 - 2 / 96, 7.5, 12.2]
    expected_durs = [0.3, 0.35 + 4 / 96, 4.0, 0.3]
    assert [n.start_sec for n in notes] == pytest.approx(expected_starts, abs=0.04)
    assert [n.duration_sec for n in notes] == pytest.approx(expected_durs, abs=0.04)


@pytest.mark.parametrize('bad', [None, math.nan, math.inf, -0.1])
def test_invalid_timestamp_rejected_before_state_mutation(bad):
    session = _session()
    frame = np.full((220, 250, 3), 17, np.uint8)
    with pytest.raises(ValueError, match='timestamp'):
        session.process(frame, bad)
    assert session.process(frame, 0.0).timestamp == 0.0


@pytest.mark.parametrize('bad', [0.0, -0.01])
def test_repeated_or_decreasing_timestamp_rejected(bad):
    session = _session()
    frame = np.full((220, 250, 3), 17, np.uint8)
    session.process(frame, 0.0)
    with pytest.raises(ValueError, match='timestamp'):
        session.process(frame, bad)


def test_backward_finish_and_invalid_sensitivity_rejected():
    session = _session()
    frame = np.full((220, 250, 3), 17, np.uint8)
    session.process(frame, 1.0)
    with pytest.raises(ValueError, match='boundary'):
        session.finish(0.9)
    with pytest.raises(ValueError, match='adaptive_sensitivity'):
        ScrollRollRecognizer(session.region, sensitivity=0.0)


def test_empty_fading_glow_coasts_cleanly_without_stretching_final_note():
    session = _session()
    session.select_start(0.0)
    events = [(0, 1.05, 0.25, 'fill'), (4, 1.50, 0.25, 'fill')]
    # Run well past the last bar while a smooth fading strike-line glow decays in the ROI.
    ys = np.arange(220, dtype=np.float32)[:, None]
    xs = np.arange(250, dtype=np.float32)[None, :]
    x_center = 54.0 + 4 * 18.0
    for n in range(105):
        t = n / 30
        image = _scene(t, events, spray=False)
        if t >= 1.45:
            decay = max(0.0, 1.0 - (t - 1.45) / 1.4)
            # Broad, smooth vertical glow aura (|gy| <= 3) fading down toward the keyboard
            glow = 36.0 * decay * np.exp(-((177.0 - ys) / 48.0) ** 2 - ((xs - x_center) / 65.0) ** 2)
            image = np.clip(image.astype(np.float32) + glow[:, :, None], 0, 255).astype(np.uint8)
        session.process(image, t)
    notes = sorted(session.finish(105 / 30), key=lambda n: n.start_sec)
    assert [n.key for n in notes] == [0, 4]
    assert [n.start_sec for n in notes] == pytest.approx([1.05, 1.50], abs=0.04)
    assert [n.duration_sec for n in notes] == pytest.approx([0.25, 0.25], abs=0.04)


def test_adjacent_same_color_white_keys_with_printed_text_do_not_spawn_black_key_slivers():
    # Chromatic octave layout: C(0), C#(1), D(2), D#(3), E(4), F(5), F#(6), G(7)
    pin_xs = [60, 70, 80, 90, 100, 120, 130, 140]
    pin_ys = [200, 190, 200, 190, 200, 200, 190, 200]
    settings = replace(
        options(),
        keys_pos=[[x, y] for x, y in zip(pin_xs, pin_ys)],
        keys_pos_cnt=len(pin_xs),
        strike_y=177,
        analysis_top=12,
        analysis_bottom=162,
    )
    session = AdaptiveSession(settings, 250, 220)
    session.select_start(0.0)
    # Two adjacent full-width green white-key bars (C and D) touching across C#,
    # plus bright white note letters printed near the bottom of each bar.
    for n in range(95):
        t = n / 30
        image = np.full((220, 250, 3), 17, np.uint8)
        bottom = round(177 + 96 * (t - 1.60))
        top = round(177 + 96 * (t - 2.40))
        if bottom > 0 and top < 220:
            # Touching C (51..69) and D (71..89) bridged by soft green glow at x=70
            cv2.rectangle(image, (51, top), (69, bottom - 1), (150, 235, 140), -1)
            cv2.rectangle(image, (71, top), (89, bottom - 1), (150, 235, 140), -1)
            cv2.line(image, (70, max(0, top)), (70, min(219, bottom - 1)), (95, 150, 90), 1)
            # Bold white letters printed near the bottom of both bars
            if bottom - top >= 20:
                cv2.putText(image, 'C', (55, bottom - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 2)
                cv2.putText(image, 'D', (75, bottom - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 2)
        session.process(image, t)
    notes = sorted(session.finish(95 / 30), key=lambda n: n.key)
    assert [n.key for n in notes] == [0, 2]
    assert [n.start_sec for n in notes] == pytest.approx([1.60, 1.60], abs=0.04)
    assert [n.duration_sec for n in notes] == pytest.approx([0.80, 0.80], abs=0.04)


def test_shorter_distinct_color_black_key_beside_taller_white_key_separates_cleanly():
    # Chromatic octave layout: C(0), C#(1), D(2), D#(3), E(4), F(5), F#(6), G(7), G#(8), A(9)
    pin_xs = [40, 50, 60, 70, 80, 100, 110, 120, 130, 140]
    pin_ys = [200, 190, 200, 190, 200, 200, 190, 200, 190, 200]
    settings = replace(
        options(),
        keys_pos=[[x, y] for x, y in zip(pin_xs, pin_ys)],
        keys_pos_cnt=len(pin_xs),
        strike_y=177,
        analysis_top=12,
        analysis_bottom=162,
    )
    session = AdaptiveSession(settings, 250, 220)
    session.select_start(0.0)
    # Taller light-blue A (key 9, x=133..149) touching a shorter orange G# (key 8, x=126..132)
    for n in range(105):
        t = n / 30
        image = np.full((220, 250, 3), 17, np.uint8)
        a_bot = round(177 + 96 * (t - 1.50))
        a_top = round(177 + 96 * (t - 2.60))
        if a_bot > 0 and a_top < 220:
            cv2.rectangle(image, (133, a_top), (149, a_bot - 1), (213, 171, 138), -1)
        gs_bot = round(177 + 96 * (t - 1.80))
        gs_top = round(177 + 96 * (t - 2.25))
        if gs_bot > 0 and gs_top < 220:
            cv2.rectangle(image, (126, gs_top), (132, gs_bot - 1), (38, 118, 255), -1)
        session.process(image, t)
    notes = sorted(session.finish(105 / 30), key=lambda n: n.key)
    assert [n.key for n in notes] == [8, 9]
    assert [n.start_sec for n in notes] == pytest.approx([1.80, 1.50], abs=0.04)
    assert [n.duration_sec for n in notes] == pytest.approx([0.45, 1.10], abs=0.04)
