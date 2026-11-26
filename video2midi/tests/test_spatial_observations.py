"""Spatial candidates are checked against independently rendered bar geometry."""

import importlib
import importlib.util

import cv2
import numpy as np
import pytest

from video2midi.calibration import Calibration
from video2midi.prefs import VideoSettings


def detector(sensitivity=1, size=(240, 220)):
    assert importlib.util.find_spec('video2midi.detection') is not None, 'Spatial observation API is missing'
    module = importlib.import_module('video2midi.detection')
    xs = [24, 36, 48, 60, 72, 96, 108, 120, 132, 144, 156, 168, 192]
    options = VideoSettings(xoffset_whitekeys=0, yoffset_whitekeys=0,
                            keys_pos=[[x, 210] for x in xs], calibration_width=240, calibration_height=220)
    options.strike_y, options.analysis_top, options.analysis_bottom = 190, 10, 170
    return module.SpatialBarDetector(module.DetectionRegion.from_calibration(Calibration(options, *size)),
                                     sensitivity=sensitivity)


def background(base=30, texture=False):
    image = np.full((220, 240, 3), base, dtype=np.uint8)
    if texture:
        gradient = np.linspace(0, 30, 240)[None, :, None]
        rng = np.random.default_rng(502)
        image = np.clip(image.astype(float) + gradient + rng.normal(0, 1.5, image.shape), 0, 255).astype(np.uint8)
    return image


def bar(image, bounds, rgb, alpha=1, hollow=False):
    x, y, width, height = bounds
    color = np.array(rgb[::-1])
    if hollow:
        cv2.rectangle(image, (x, y), (x + width - 1, y + height - 1), tuple(int(v) for v in color), 2)
    else:
        patch = image[y:y+height, x:x+width]
        patch[:] = np.round(patch * (1-alpha) + color * alpha).astype(np.uint8)


def rounded_bar(image, bounds, rgb, hollow=False):
    x, y, width, height = bounds
    mask = np.zeros((height, width), np.uint8)
    cv2.rectangle(mask, (2, 0), (width-3, height-1), 255, -1)
    cv2.rectangle(mask, (0, 2), (width-1, height-3), 255, -1)
    for center in [(2, 2), (width-3, 2), (2, height-3), (width-3, height-3)]:
        cv2.circle(mask, center, 2, 255, -1)
    if hollow:
        mask -= cv2.erode(mask, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
    image[y:y+height, x:x+width][mask > 0] = rgb[::-1]


def at(result, key, point):
    x, y = point
    return [item for item in result.candidates if item.key_index == key
            and item.x <= x < item.x + item.width and item.y <= y < item.y + item.height]


@pytest.mark.parametrize('rgb', [(220, 50, 80), (60, 200, 120), (80, 100, 230), (180, 180, 180), (10, 10, 10)])
def test_filled_arbitrary_hues_and_neutral_bright_or_dark_bars(rgb):
    image = background(base=100)
    bar(image, (87, 35, 18, 75), rgb)
    result = detector().observe(image, timestamp=1.25)
    found = at(result, 5, (96, 70))
    assert len(found) == 1
    value = found[0]
    assert (value.x, value.y, value.width, value.height) == pytest.approx((87, 35, 18, 75), abs=2)
    assert value.rgb == pytest.approx(rgb, abs=3)
    assert 0 < value.confidence <= 1
    assert result.timestamp == 1.25
    assert isinstance(result.candidates, tuple)
    assert not value.top_clipped and not value.bottom_clipped


def test_transparent_bar_over_textured_gradient_and_vertical_brightness_gradient():
    image = background(texture=True)
    bar(image, (87, 30, 18, 100), (100, 175, 220), alpha=.28)
    image[30:130, 87:105] = np.clip(image[30:130, 87:105].astype(float)
                                   + np.linspace(0, 25, 100)[:, None, None], 0, 255).astype(np.uint8)
    found = at(detector().observe(image), 5, (96, 75))
    assert len(found) == 1
    assert found[0].height >= 94


def test_hollow_bar_center_and_text_holes_preserve_complete_bounds():
    image = background()
    bar(image, (87, 25, 18, 65), (200, 70, 90), hollow=True)
    bar(image, (135, 100, 18, 60), (70, 180, 150))
    cv2.putText(image, 'A', (137, 138), cv2.FONT_HERSHEY_SIMPLEX, .4, (30, 30, 30), 1)
    result = detector().observe(image)
    assert len(at(result, 5, (96, 55))) == 1  # Center is background, not a foreground pixel.
    assert len(at(result, 9, (144, 130))) == 1


@pytest.mark.parametrize('hollow', [False, True])
def test_short_wide_bars_are_candidates_without_an_arbitrary_duration_filter(hollow):
    image = background()
    bar(image, (87, 55, 18, 8), (200, 70, 90), hollow=hollow)
    found = at(detector().observe(image), 5, (96, 59))
    assert len(found) == 1
    assert (found[0].x, found[0].y, found[0].width, found[0].height) == pytest.approx((87, 55, 18, 8), abs=2)


def test_soft_bloom_keeps_coherent_bar_sides_and_separate_upcoming_notes():
    image = background()
    bar(image, (87, 25, 18, 45), (90, 185, 220))
    bar(image, (87, 105, 18, 45), (90, 185, 220))
    image = cv2.GaussianBlur(image, (0, 0), 2.2)
    result = detector().observe(image)
    assert len(at(result, 5, (96, 45))) == len(at(result, 5, (96, 125))) == 1
    assert len(result.candidates) == 2


def test_soft_hollow_rim_uses_coherent_inner_edges_instead_of_its_halo_perimeter():
    image = background(base=0)
    rim = np.zeros_like(image, dtype=np.float32)
    cv2.rectangle(rim, (87, 35), (102, 60), (0, 0, 255), 2)
    rim = cv2.GaussianBlur(rim, (0, 0), 5)
    image[:] = np.uint8(rim * (60 / rim.max()))
    image[38:58, 90:100] = 0  # A coherent dark interior, surrounded by a diffuse rim.
    found = at(detector().observe(image), 5, (95, 50))
    assert len(found) == 1
    assert found[0].width >= 16 and found[0].height >= 26


def test_high_contrast_hollow_rim_is_resolved_inside_a_wider_bloom():
    image = background(base=0)
    rim = np.zeros_like(image, dtype=np.float32)
    cv2.rectangle(rim, (87, 35), (102, 60), (0, 0, 255), 2)
    rim = cv2.GaussianBlur(rim, (0, 0), 6)
    image[:] = np.uint8(rim * (180 / rim.max()))
    image[38:58, 90:100] = 0
    found = at(detector().observe(image), 5, (95, 50))
    assert len(found) == 1
    assert 16 <= found[0].width <= 28
    assert found[0].height >= 26


def test_dark_center_of_a_resolved_hollow_bar_is_not_a_second_or_preferred_bar():
    image = background(base=0)
    rim = np.zeros_like(image, dtype=np.float32)
    cv2.rectangle(rim, (87, 35), (102, 60), (0, 0, 255), 2)
    glow = cv2.GaussianBlur(rim, (0, 0), 12)
    image[:] = np.uint8(np.clip(rim * (50 / 255) + glow * (180 / glow.max()), 0, 255))
    image[38:58, 90:100] = 0
    result = detector().observe(image)
    found = at(result, 5, (95, 50))
    assert len(found) == 1
    assert found[0].width >= 16 and found[0].height >= 26
    assert found[0].rgb[0] >= 80


@pytest.mark.parametrize(('text', 'origin', 'scale'), [('Db', (82, 116), .5), ('Ab', (87, 116), .6)])
def test_text_protruding_beyond_bar_sides_does_not_hide_or_duplicate_the_bar(text, origin, scale):
    image = background()
    bar(image, (87, 25, 18, 100), (70, 180, 150))
    cv2.putText(image, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, (240, 240, 240), 2)
    result = detector().observe(image)
    found = at(result, 5, (96, 60))
    assert len(found) == 1
    assert found[0].x == pytest.approx(87, abs=2)
    assert found[0].width == pytest.approx(18, abs=2)
    assert len(result.candidates) == 1


@pytest.mark.parametrize(('text', 'origin', 'scale'), [('Db', (99, 80), .5), ('D', (100, 80), .6), ('O', (100, 80), .6)])
def test_label_with_a_regular_outer_contour_does_not_become_a_neighboring_bar(text, origin, scale):
    image = background()
    bar(image, (82, 25, 29, 110), (50, 170, 220))
    cv2.putText(image, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, (240, 240, 240), 2)
    result = detector().observe(image)
    found = at(result, 5, (96, 35))
    assert len(found) == 1
    assert found[0].rgb == (50, 170, 220)
    assert len(result.candidates) == 1


def test_dark_background_between_close_bright_bars_does_not_bridge_their_masks():
    image = background(base=15)
    bar(image, (87, 25, 18, 100), (90, 200, 220))
    bar(image, (115, 55, 12, 100), (90, 200, 220))
    result = detector().observe(image)
    assert len(at(result, 5, (96, 60))) == len(at(result, 7, (120, 80))) == 1
    assert len(result.candidates) == 2


def test_opposite_edges_of_different_shaded_bodies_do_not_enclose_a_lane():
    image = background(base=48)
    rounded_bar(image, (88, 78, 14, 115), (235, 112, 28))
    rounded_bar(image, (118, 78, 24, 115), (242, 180, 90))
    result = detector().observe(cv2.GaussianBlur(image, (0, 0), 1))
    assert [item.key_index for item in result.candidates] == [5, 8]


@pytest.mark.parametrize('text', ['Db', 'Ab'])
def test_partly_hidden_lettered_body_keeps_its_two_exposed_caps(text):
    image = background(base=22)
    rounded_bar(image, (101, 38, 15, 108), (90, 150, 218))
    cv2.putText(image, text, (97, 138), cv2.FONT_HERSHEY_SIMPLEX, .52, (65, 50, 45), 4)
    cv2.putText(image, text, (97, 138), cv2.FONT_HERSHEY_SIMPLEX, .52, (244, 250, 248), 2)
    # The nearer, outlined body covers the rear body's left side and part of
    # its upper cap. The rear right edge and a section of each cap remain visible.
    rounded_bar(image, (83, 18, 27, 82), (20, 25, 37))
    rounded_bar(image, (84, 19, 25, 80), (94, 153, 222))
    result = detector().observe(image)
    assert [item.key_index for item in result.candidates] == [5, 6]
    rear = result.candidates[1]
    assert (rear.x, rear.y, rear.width, rear.height) == pytest.approx((101, 38, 15, 108), abs=2)
    assert rear.rgb == (90, 150, 218)


@pytest.mark.parametrize('style', ['solid', 'hollow', 'vertical-gradient', 'horizontal-gradient'])
def test_occluded_surface_keeps_an_independent_neutral_neighbor(style):
    image = background(base=22)
    rounded_bar(image, (101, 38, 15, 108), (90, 150, 218))
    rounded_bar(image, (83, 18, 27, 82), (20, 25, 37))
    rounded_bar(image, (84, 19, 25, 80), (94, 153, 222))
    if style == 'vertical-gradient':
        image[115:130, 112:125] = np.linspace(100, 240, 15, dtype=np.uint8)[:, None, None]
    elif style == 'horizontal-gradient':
        image[115:130, 112:125] = np.linspace(100, 240, 13, dtype=np.uint8)[None, :, None]
    else:
        bar(image, (112, 115, 13, 15), (235, 235, 235), hollow=style == 'hollow')
    result = detector().observe(image)
    assert [item.key_index for item in result.candidates] == [5, 6, 7]
    neutral = result.candidates[-1]
    assert len(set(neutral.rgb)) == 1
    assert neutral.x <= 120 < neutral.x+neutral.width and neutral.y <= 123 < neutral.y+neutral.height


@pytest.mark.parametrize(('surround', 'gap'), [
    ('guide', 3), ('shaded-lane', 3),
    ('guide', 10), ('shaded-lane', 10), ('flanking-bars', 10),
])
def test_occluded_body_stops_at_a_real_gap(surround, gap):
    image = background(base=22)
    if surround == 'guide':
        image[:, 108:110] = 75
    elif surround == 'shaded-lane':
        image[:, 101:116] = 63
    else:
        bar(image, (90, 107, 10, 26), (180, 150, 90))
        bar(image, (117, 107, 10, 26), (180, 150, 90))
    rounded_bar(image, (101, 38, 15, 77), (90, 150, 218))
    rounded_bar(image, (101, 115+gap, 15, 31-gap), (90, 150, 218))
    rounded_bar(image, (83, 18, 27, 82), (20, 25, 37))
    rounded_bar(image, (84, 19, 25, 80), (94, 153, 222))
    rear = [c for c in detector().observe(image).candidates if c.key_index == 6]
    assert [(c.y, c.y+c.height) for c in rear] == [(38, 115), (115+gap, 146)]


@pytest.mark.parametrize('shader', ['bump', 'linear'])
@pytest.mark.parametrize('style', ['rounded', 'square', 'rounded-outline', 'square-outline'])
def test_varying_stationary_lane_does_not_join_capped_repeats(shader, style):
    image = background(base=22)
    y = np.arange(image.shape[0])
    shade = (np.interp(y, [0, 85, 115, 125, 155, 219], [22, 22, 80, 80, 22, 22])
             if shader == 'bump' else 22 + .75*y)
    image[:, 101:116] = np.round(shade).astype(np.uint8)[:, None, None]
    draw = rounded_bar if style.startswith('rounded') else bar
    # OpenCV's two-pixel square outline extends one pixel outside its rectangle.
    inset = int(style == 'square-outline')
    draw(image, (101+inset, 38+inset, 15-2*inset, 77-2*inset),
         (90, 150, 218), hollow=style.endswith('outline'))
    draw(image, (101+inset, 125+inset, 15-2*inset, 21-2*inset),
         (90, 150, 218), hollow=style.endswith('outline'))
    rounded_bar(image, (83, 18, 27, 82), (20, 25, 37))
    rounded_bar(image, (84, 19, 25, 80), (94, 153, 222))
    rear = [c for c in detector().observe(image).candidates if c.key_index == 6 and c.y < 146]
    assert [(c.y, c.y+c.height) for c in rear] == [(38, 115), (125, 146)]


@pytest.mark.parametrize('overhang', [0, 3])
def test_flat_overprint_retains_both_visible_parts_of_occluded_body(overhang):
    image = background(base=22)
    rounded_bar(image, (101, 38, 15, 108), (90, 150, 218))
    bar(image, (101-overhang, 123, 15+2*overhang, 3), (245, 245, 245))
    rounded_bar(image, (83, 18, 27, 82), (20, 25, 37))
    rounded_bar(image, (84, 19, 25, 80), (94, 153, 222))
    result = detector().observe(image)
    assert [c.key_index for c in result.candidates] == [5, 6]
    rear = result.candidates[1]
    assert (rear.x, rear.y, rear.width, rear.height) == (101, 38, 15, 108)


@pytest.mark.parametrize('rgb', [(230, 80, 40), (8, 8, 8)])
def test_adjacent_same_colored_bodies_preserve_their_separating_gap(rgb):
    image = background(base=100)
    for bounds in [(88, 28, 15, 75), (105, 28, 9, 75)]:
        bar(image, bounds, rgb)
    candidates = detector().observe(image).candidates
    assert [(item.key_index, item.x, item.width) for item in candidates] == [(5, 88, 15), (6, 105, 9)]


@pytest.mark.parametrize('dark_bar', [None, False, True])
def test_grid_line_beside_gap_does_not_make_a_dark_note(dark_bar):
    image = background(base=48)
    image[:, 107:109] = 86
    rounded_bar(image, (84, 0, 23, 114), (255, 177, 69))
    rounded_bar(image, (60, 116, 23, 90), (255, 177, 69))
    rounded_bar(image, (126, 116, 14, 90), (255, 118, 36))
    if dark_bar is not None:
        bar(image, (84, 116, 22, 90), (8, 8, 8), hollow=dark_bar)
    result = detector().observe(image)
    lower = at(result, 5, (96, 140))
    if dark_bar is None:
        assert lower == []
    else:
        assert len(lower) == 1
        assert lower[0].rgb == (8, 8, 8)
        assert lower[0].bottom_clipped
    assert len(result.candidates) == (3 if dark_bar is None else 4)


def test_multiple_upcoming_bars_in_one_lane_and_touching_adjacent_colors_stay_distinct():
    image = background()
    bar(image, (87, 20, 18, 40), (50, 170, 220))
    bar(image, (87, 100, 18, 55), (50, 170, 220))
    bar(image, (103, 62, 11, 32), (230, 80, 40))
    bar(image, (114, 62, 14, 32), (40, 180, 210))
    result = detector().observe(image)
    assert len(at(result, 5, (96, 40))) == len(at(result, 5, (96, 125))) == 1
    assert len(at(result, 6, (108, 78))) == len(at(result, 7, (120, 78))) == 1
    assert len(result.candidates) == 4


@pytest.mark.parametrize('height', [8, 65])
@pytest.mark.parametrize('rgb', [(230, 80, 40), (230, 230, 230)])
def test_distinct_overlapping_neighbor_keeps_the_visible_enclosing_bar(height, rgb):
    image = background()
    bar(image, (82, 25, 29, 110), (50, 170, 220))
    bar(image, (103, 48, 11, height), rgb)
    result = detector().observe(image)
    first, second = at(result, 5, (96, 35)), at(result, 6, (108, 51))
    assert len(first) == len(second) == 1
    assert (first[0].x, first[0].y, first[0].width, first[0].height) == pytest.approx((82, 25, 29, 110), abs=3)
    assert first[0].rgb == (50, 170, 220)
    assert (second[0].x, second[0].y, second[0].width, second[0].height) == (103, 48, 11, height)
    assert second[0].rgb == rgb
    assert len(result.candidates) == 2


@pytest.mark.parametrize('channels', [(0, 1, 2), (1, 2, 0), (2, 0, 1)])
def test_overlapping_colored_bars_with_shared_bright_channel_keep_separate_lanes(channels):
    image = background(base=48)
    backing, foreground = (
        tuple(rgb[channel] for channel in channels) for rgb in ((255, 177, 69), (255, 118, 36))
    )
    rounded_bar(image, (97, 0, 22, 143), backing)
    rounded_bar(image, (90, 48, 12, 95), foreground)
    image = cv2.GaussianBlur(image, (0, 0), 1.1)
    result = detector().observe(image)
    nearest = at(result, 5, (96, 85))
    next_lane = at(result, 6, (108, 30))
    assert len(result.candidates) == 2
    assert len(nearest) == len(next_lane) == 1
    assert (nearest[0].y, nearest[0].height) == pytest.approx((48, 95), abs=2)
    assert nearest[0].rgb == foreground
    assert not nearest[0].top_clipped and next_lane[0].top_clipped


@pytest.mark.parametrize('hollow', [False, True])
def test_short_rounded_filled_or_outline_bar_keeps_its_bounds(hollow):
    image = background()
    rounded_bar(image, (103, 48, 11, 8), (230, 230, 230), hollow=hollow)
    found = at(detector().observe(image), 6, (108, 51))
    assert len(found) == 1
    assert (found[0].x, found[0].y, found[0].width, found[0].height) == (103, 48, 11, 8)


@pytest.mark.parametrize('hollow', [False, True])
@pytest.mark.parametrize('height', [8, 65])
def test_rounded_neighbor_with_coherent_parallel_sides_is_independent(hollow, height):
    image = background()
    bar(image, (82, 25, 29, 110), (50, 170, 220))
    rounded_bar(image, (103, 48, 11, height), (230, 230, 230), hollow=hollow)
    result = detector().observe(image)
    assert len(at(result, 5, (96, 35))) == 1
    found = at(result, 6, (108, 51))
    assert len(found) == 1
    assert (found[0].x, found[0].y, found[0].width, found[0].height) == (103, 48, 11, height)
    assert len(result.candidates) == 2


def test_grid_lines_broad_glow_diffuse_light_and_small_particles_are_rejected():
    image = background(texture=True)
    image[:, 48:49] = 180
    image[48:50, :] = 200
    glow = 100 * np.exp(-((np.arange(240) - 110) / 65)**2)
    image[100:140] = np.clip(image[100:140].astype(float) + glow[None, :, None], 0, 255).astype(np.uint8)
    for x, y in [(36, 35), (80, 80), (140, 60), (160, 150)]:
        cv2.circle(image, (x, y), 2, (20, 20, 240), -1)
    assert detector().observe(image).candidates == ()


def test_clipped_edges_are_marked_and_image_outside_analysis_band_is_ignored():
    image = background()
    bar(image, (87, 0, 18, 60), (120, 220, 80))
    bar(image, (135, 130, 18, 80), (180, 80, 220))
    bar(image, (180, 191, 25, 29), (255, 255, 255))
    result = detector().observe(image, diagnostics=True)
    first, second = at(result, 5, (96, 30))[0], at(result, 9, (144, 150))[0]
    assert (first.top_clipped, first.bottom_clipped) == (True, False)
    assert (second.top_clipped, second.bottom_clipped) == (False, True)
    assert (first.y, second.y + second.height) == (10, 170)
    assert len(result.candidates) == 2
    assert result.mask is not None and not result.mask.flags.writeable


def test_sensitivity_admits_weak_contrast_without_using_legacy_delta():
    image = background(base=100)
    bar(image, (87, 35, 18, 75), (110, 110, 110))
    assert detector(sensitivity=.5).observe(image).candidates == ()
    assert len(at(detector(sensitivity=2).observe(image), 5, (96, 70))) == 1


def test_sessions_are_independent_and_observation_does_not_mutate_input():
    first, second = detector(), detector()
    image = background()
    bar(image, (87, 35, 18, 75), (200, 60, 90))
    original = image.copy()
    assert len(first.observe(image).candidates) == 1
    assert second.observe(background()).candidates == ()
    assert first.observe(background()).candidates == ()
    np.testing.assert_array_equal(image, original)


@pytest.mark.parametrize('image', [np.zeros((220, 240), np.uint8), np.zeros((220, 240, 3), float),
                                  np.zeros((221, 240, 3), np.uint8)])
def test_observation_rejects_incompatible_frame_contract(image):
    with pytest.raises(ValueError, match='frame|BGR'):
        detector().observe(image)


@pytest.mark.parametrize('timestamp', [float('nan'), float('inf')])
def test_observation_rejects_nonfinite_optional_timestamp(timestamp):
    with pytest.raises(ValueError, match='timestamp'):
        detector().observe(background(), timestamp=timestamp)


@pytest.mark.parametrize('hollow', [False, True])
@pytest.mark.parametrize('bounds,clipped,point', [
    ((87, 0, 18, 90), (True, False), (96, 50)),
    ((87, 75, 18, 145), (False, True), (96, 110)),
    ((87, 0, 18, 220), (True, True), (96, 90)),
])
def test_roi_censoring_preserves_filled_and_paired_outline_sides(bounds, clipped, point, hollow):
    image = background()
    bar(image, bounds, (200, 70, 90), hollow=hollow)
    result = detector().observe(image)
    found = at(result, 5, point)
    assert len(found) == 1
    assert (found[0].top_clipped, found[0].bottom_clipped) == clipped
    assert found[0].width == pytest.approx(18, abs=2)
    assert found[0].rgb == (200, 70, 90)


def test_boundary_rim_support_does_not_join_neighboring_outline_chord():
    image = background()
    bar(image, (87, 0, 18, 220), (200, 70, 90), hollow=True)
    bar(image, (115, 0, 12, 220), (70, 190, 210), hollow=True)
    result = detector().observe(image)
    assert len(at(result, 5, (96, 90))) == 1
    assert len(at(result, 7, (120, 90))) == 1
    assert len(result.candidates) == 2

@pytest.mark.parametrize('colors', [((230,170,70),(230,90,30)), ((190,190,190),(70,120,200))])
def test_staggered_neighbor_does_not_join_two_same_lane_attacks(colors):
    image=background()
    rounded_bar(image,(87,25,18,38),colors[0])
    rounded_bar(image,(87,106,18,38),colors[0])
    rounded_bar(image,(101,64,11,41),colors[1])
    image=cv2.GaussianBlur(image,(0,0),1.1)
    result=detector().observe(image)
    first=at(result,5,(96,40));last=at(result,5,(96,125));middle=at(result,6,(108,80))
    assert len(first)==len(last)==len(middle)==1
    assert first[0] is not last[0]
    assert (first[0].y,first[0].height,last[0].y,last[0].height)==pytest.approx((25,38,106,38),abs=2)
    assert len(result.candidates)==3


def test_narrow_entry_does_not_take_its_wider_neighbors_leading_edge():
    image = background(base=48)
    rounded_bar(image, (89, 0, 14, 106), (255, 118, 36))
    rounded_bar(image, (96, 107, 24, 31), (255, 177, 69))
    image = cv2.GaussianBlur(image, (0, 0), .8)
    result = detector().observe(image)
    upper = at(result, 5, (96, 50))
    lower = at(result, 6, (108, 120))
    assert len(upper) == len(lower) == 1
    assert upper[0].top_clipped
    assert upper[0].y + upper[0].height == pytest.approx(106, abs=2)
    assert not lower[0].top_clipped
    assert lower[0].y == pytest.approx(107, abs=2)
    assert len(result.candidates) == 2


@pytest.mark.parametrize('hollow',[False,True])
def test_staggered_chromatic_bodies_keep_independent_caps_and_roi_censoring(hollow):
    image=background()
    bar(image,(87,63,18,66),(220,170,60),hollow=hollow)
    bar(image,(101,0,11,59),(220,90,30),hollow=hollow)
    image=cv2.GaussianBlur(image,(0,0),1.1)
    result=detector().observe(image)
    low=at(result,5,(96,85));high=at(result,6,(108,30))
    assert len(low)==len(high)==1
    assert (low[0].y,low[0].height)==pytest.approx((63,66),abs=2)
    assert not low[0].top_clipped
    assert high[0].top_clipped
    assert len(result.candidates)==2


@pytest.mark.parametrize('hollow',[False,True])
def test_enclosing_bar_with_two_background_holes_and_a_label_stays_one_object(hollow):
    image=background()
    bar(image,(82,25,29,130),(50,170,220),hollow=hollow)
    if not hollow:
        cv2.rectangle(image,(88,48),(104,63),(30,30,30),-1)
        cv2.rectangle(image,(88,108),(104,123),(30,30,30),-1)
    cv2.putText(image,'D',(97,91),cv2.FONT_HERSHEY_SIMPLEX,.5,(240,240,240),2)
    result=detector().observe(image)
    assert len(result.candidates)==1
    found=at(result,5,(96,35))[0]
    assert (found.y,found.height)==pytest.approx((25,130),abs=2)
