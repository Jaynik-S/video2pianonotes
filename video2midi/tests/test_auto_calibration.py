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
