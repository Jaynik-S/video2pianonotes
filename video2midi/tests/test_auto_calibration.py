"""Pixel-level checks against independently drawn keyboards."""

import cv2
import numpy as np
import pytest

from video2midi.auto_calibration import detect_keyboard


def keyboard(first, count, width, margin):
    pitches = range(first, first + count)
    black = {1, 3, 6, 8, 10}
    whites = sum(note % 12 not in black for note in pitches)
    image = np.full((18 * width, whites * width + 2 * margin, 3), 25, np.uint8)
    top = 10 * width
    image[top:-width, margin:margin + whites * width] = 230
    for x in range(margin, margin + whites * width, width):
        image[top:-width, x] = 50
    centers = []
    x = margin
    for note in pitches:
        if note % 12 in black:
            offset = {1: -.1, 3: .1, 6: -.15, 8: 0, 10: .15}[note % 12]
            center = x + round(width * offset)
            image[top:top + 4*width, center - width//3:center + width//3] = 10
            centers.append((center, True))
        else:
            centers.append((x + width/2, False))
            x += width
    return image, centers


@pytest.mark.parametrize('first,count,width,margin', [
    (21, 88, 10, 0), (21, 88, 50, 67), (24, 85, 20, 110),
    (36, 61, 22, 0), (48, 49, 25, 55), (48, 25, 24, 22),
])
def test_each_pin_samples_its_own_key(first, count, width, margin):
    frame, truth = keyboard(first, count, width, margin)
    found = detect_keyboard(frame)
    assert found is not None
    assert found.first_note == first % 12
    if count in (88, 85, 61):
        assert found.base_octave * 12 + found.first_note == first
    assert len(found.points) == count
    for (x, y), (center, black) in zip(found.points, truth):
        assert abs(x - center) < .15 * width
        assert frame[int(y), int(x), 0] == (10 if black else 230)
    assert 2 * found.points[1][1] - found.points[0][1] == pytest.approx(10 * width, abs=3)


def test_dim_keyboard_with_glowing_keys_and_falling_bars():
    frame, truth = keyboard(21, 88, 20, 40)
    frame[200:280, 410:432] = (250, 240, 200)
    frame[:165, 530:550] = (255, 240, 120)
    frame[:130, 575:588] = (130, 255, 150)
    frame = cv2.GaussianBlur(frame // 3, (3, 3), .7)
    before = frame.copy()
    found = detect_keyboard(frame)
    assert found is not None and len(found.points) == 88
    assert [x for x, _ in found.points] == pytest.approx([x for x, _ in truth], abs=4)
    assert np.array_equal(before, frame)


def test_glow_above_black_keys_sets_the_inferred_strike_row():
    frame, _ = keyboard(21, 88, 20, 0)
    frame[194:196] = 255
    found = detect_keyboard(frame)
    assert found is not None
    assert 2 * found.points[1][1] - found.points[0][1] == pytest.approx(194, abs=1)


def test_no_placement_on_title_noise_or_stripes():
    frame = np.zeros((360, 720, 3), np.uint8)
    assert detect_keyboard(frame) is None
    cv2.putText(frame, 'Piano Tutorial', (50, 180), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 4)
    assert detect_keyboard(frame) is None
    frame[200:340] = 240
    for x in range(0, 720, 20):
        frame[200:280, x:x+10] = 0
    assert detect_keyboard(frame) is None
    assert detect_keyboard(np.random.default_rng(0).integers(0, 256, frame.shape, dtype=np.uint8)) is None


def test_determine_base_octave_centers_and_constrains_to_piano_range():
    from video2midi.auto_calibration import determine_base_octave

    # Notes spanning key indices 13..61 (like a high-offset 89-key layout) center on Middle C at oct 1.
    high = determine_base_octave([13, 25, 36, 48, 48, 52, 55, 61], first_note=0)
    assert high.source == 'auto'
    assert high.octave == 1
    assert 'MIDI 25–73' in high.reason

    # Notes with low key 2 and high key 60: octave 1 pushes key 2 below A0 (MIDI 14 < 21), so picks octave 2.
    wide_low = determine_base_octave([2, 14, 31, 43, 45, 50, 55, 60], first_note=0)
    assert wide_low.source == 'auto'
    assert wide_low.octave == 2

    # High note at key 73: octave 3 is closer to Middle C (med 65) but pushes key 73 to MIDI 109 (> C8=108),
    # so the piano-range constraint selects octave 2 (MIDI 36–97).
    wide_high = determine_base_octave([12, 20, 24, 28, 30, 32, 36, 73], first_note=0)
    assert wide_high.source == 'auto'
    assert wide_high.octave == 2

    # Insufficient notes fall back gracefully to 3.
    few = determine_base_octave([40, 42, 44], first_note=0)
    assert (few.octave, few.source) == (3, 'fallback')
    assert 'insufficient' in few.reason

    empty = determine_base_octave([], first_note=0)
    assert (empty.octave, empty.source) == (3, 'fallback')

    # Span exceeding 128 MIDI notes cannot fit anywhere -> fallback to 3.
    impossible = determine_base_octave([0, 40, 80, 140], first_note=0)
    assert (impossible.octave, impossible.source) == (3, 'fallback')
    assert 'cannot fit' in impossible.reason
