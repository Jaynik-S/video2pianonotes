"""Calibration keeps editing precision while reproducing historical sampling."""

import copy
import importlib

import pytest

from video2midi import prefs as preferences
from video2midi.transcription import sample_colors


def calibration(source=(1920, 1080), reference=None, **values):
    assert hasattr(preferences, 'VideoSettings'), 'Calibration needs independent VideoSettings'
    settings = preferences.VideoSettings(**values)
    module = importlib.import_module('video2midi.calibration')
    return module.Calibration(settings, *source, reference_size=reference)


def test_new_sessions_use_source_space_and_resize_legacy_sessions_keep_their_space():
    native = calibration()
    assert (native.reference_width, native.reference_height) == (1920, 1080)
    resized = calibration(resize=True, resize_width=640, resize_height=480)
    assert (resized.reference_width, resized.reference_height) == (640, 480)
    saved = calibration(resize=True, calibration_width=960, calibration_height=540)
    assert (saved.reference_width, saved.reference_height) == (960, 540)
    explicit = calibration(reference=(320, 200), calibration_width=960, calibration_height=540)
    assert (explicit.reference_width, explicit.reference_height) == (320, 200)


@pytest.mark.parametrize(('position', 'expected'), [
    ([1.9, 1.9], (2, 2)), ([3.5, 3.5], (4, 4)),
    ([7.99, 7.99], (10, 10)), ([8, 0], (-1, -1)),
    ([-.9, -.9], (0, 0)), ([-1.1, 0], (-1, -1)),
])
def test_pixel_truncates_before_rounding_and_checks_reference_bounds(position, expected):
    model = calibration(source=(12, 12), reference=(8, 8), xoffset_whitekeys=0,
                        yoffset_whitekeys=0, keys_pos=[position])
    assert model.pixel(0) == expected


def test_sampling_rounding_clamps_the_scaled_last_reference_pixel():
    model = calibration(source=(3, 3), reference=(10, 10), xoffset_whitekeys=0,
                        yoffset_whitekeys=0, keys_pos=[[9.9, 9.9]])
    assert model.pixel(0) == (2, 2)


def test_source_points_use_sampled_pixel_but_keep_invalid_points_visible_for_editing():
    model = calibration(source=(12, 12), reference=(8, 8), xoffset_whitekeys=.1,
                        yoffset_whitekeys=.2, keys_pos=[[1.8, 1.7], [9.5, -1.5]])
    assert model.point(0) == pytest.approx((1.9, 1.9))
    assert model.source_point(0) == (2, 2)
    assert model.source_point(1) == pytest.approx((14.4, -1.95))
    assert model.from_source(6, 3) == (4, 2)


def test_sparks_keep_outside_samples_in_average_and_do_not_add_key_y_offset():
    numpy = pytest.importorskip('numpy')
    model = calibration(source=(4, 4), xoffset_whitekeys=0, yoffset_whitekeys=0,
                        keyp_spark_y_pos=1, keys_pos=[[2, 3]])
    pixels = model.spark_pixels(0, 4)
    assert pixels == [(2, 1), (2, 0), (-1, -1), (-1, -1)]
    image = numpy.full((4, 4, 3), 80, dtype=numpy.uint8)
    assert sample_colors(image, model.pixel(0), pixels)[1] == [40, 40, 40]


def test_selected_transforms_preserve_other_points_offsets_and_decimal_precision():
    model = calibration(xoffset_whitekeys=100.25, yoffset_whitekeys=200.5,
                        keys_pos=[[0.125, 1.25], [2.125, 3.25], [10.5, 20.25]])
    model.move([0, 1], .125, -.25)
    assert model.settings.keys_pos == [[.25, 1], [2.25, 3], [10.5, 20.25]]
    model.scale_x([0, 1], 2)
    assert model.settings.keys_pos == [[-.75, 1], [3.25, 3], [10.5, 20.25]]
    model.rotate([0, 1], 90)
    assert model.settings.keys_pos[0] == pytest.approx([2.25, 0])
    assert model.settings.keys_pos[1] == pytest.approx([.25, 4])
    model.align([1, 0], axis='y')
    assert model.settings.keys_pos[1][1] == pytest.approx(0)
    assert model.settings.keys_pos[2] == [10.5, 20.25]
    assert model.settings.xoffset_whitekeys == 100.25
    assert model.settings.yoffset_whitekeys == 200.5


@pytest.mark.parametrize(('operation', 'arguments'), [
    ('scale_x', ([0, 1], 0)), ('scale_x', ([0, 1], -1)),
    ('scale_x', ([0, 1], float('nan'))), ('rotate', ([0, 1], float('inf'))),
    ('move', ([0, 1], float('nan'), 0)), ('align', ([0, 1], 'z')),
])
def test_invalid_transforms_leave_every_coordinate_unchanged(operation, arguments):
    model = calibration(keys_pos=[[1, 2], [3, 4]])
    before = copy.deepcopy(model.settings.keys_pos)
    with pytest.raises(ValueError):
        getattr(model, operation)(*arguments)
    assert model.settings.keys_pos == before


def test_duplicate_selection_indices_are_transformed_once():
    model = calibration(keys_pos=[[1, 2]])
    model.move([0, 0], 1, 2)
    assert model.settings.keys_pos == [[2, 4]]


def test_tiny_positive_scaling_cannot_collapse_distinct_selected_keys():
    model = calibration(keys_pos=[[1, 2], [2, 2]])
    with pytest.raises(ValueError):
        model.scale_x([0, 1], 1e-300)
    assert model.settings.keys_pos == [[1, 2], [2, 2]]


def test_explicit_transform_anchor_is_an_absolute_reference_point():
    model = calibration(xoffset_whitekeys=100, yoffset_whitekeys=200,
                        keys_pos=[[1, 2], [3, 2]])
    model.scale_x([0, 1], 2, anchor=(101, 202))
    assert model.settings.keys_pos == [[1, 2], [5, 2]]
    model.rotate([0, 1], 180, anchor=(101, 202))
    assert model.settings.keys_pos[0] == pytest.approx([1, 2])
    assert model.settings.keys_pos[1] == pytest.approx([-3, 2])


@pytest.mark.parametrize(('anchor', 'expected'), [
    ('first', [[1, 2], [3, 4], [9, 6]]),
    ('last', [[-3, 2], [3, 4], [5, 6]]),
])
def test_scale_endpoint_anchors_follow_sorted_key_indices(anchor, expected):
    model = calibration(keys_pos=[[1, 2], [3, 4], [5, 6]])
    model.scale_x([2, 0], 2, anchor=anchor)
    assert model.settings.keys_pos == expected


def test_rotation_uses_last_selected_key_index_as_fixed_endpoint():
    model = calibration(keys_pos=[[1, 2], [3, 4], [5, 6]])
    model.rotate([2, 0], 180, anchor='last')
    assert model.settings.keys_pos[0] == pytest.approx([9, 10])
    assert model.settings.keys_pos[1] == [3, 4]
    assert model.settings.keys_pos[2] == pytest.approx([5, 6])


def test_alignment_uses_lowest_key_index_for_unordered_selection():
    model = calibration(keys_pos=[[1, 2], [3, 4], [5, 6]])
    model.align({2, 1, 0}, axis='y')
    assert model.settings.keys_pos == [[1, 2], [3, 2], [5, 2]]


def test_rebuild_matches_original_black_key_spacing_and_angle_formula():
    model = calibration(keys_pos_cnt=12, keys_pos=[[99, 99]])
    model.rebuild()
    assert [point[0] for point in model.settings.keys_pos] == pytest.approx(
        [0, 10, 25, 39, 49, 74, 84, 98, 111, 123, 138, 148])
    assert [point[1] for point in model.settings.keys_pos] == pytest.approx(
        [0, -30, 0, -30, 0, 0, -30, 0, -30, 0, -30, 0])


def test_rebuild_keeps_original_non_default_angle_rotation():
    model = calibration(keys_pos_cnt=3, keys_angle=0, whitekey_width=10,
                        yoffset_blackkeys=-4, blackkey_relative_position=.3)
    model.rebuild()
    assert model.settings.keys_pos == [[0, 0], [4, 3], [0, 10]]


def test_setting_reference_updates_persisted_metadata_without_moving_points():
    model = calibration(keys_pos=[[1.25, 2.5]])
    model.set_reference(640, 360)
    assert (model.reference_width, model.reference_height) == (640, 360)
    assert (model.settings.calibration_width, model.settings.calibration_height) == (640, 360)
    assert model.settings.keys_pos == [[1.25, 2.5]]


@pytest.mark.parametrize(('source', 'reference'), [((0, 1), None), ((1, 1), (0, 2)),
                                                      ((1, 1), (float('nan'), 2))])
def test_calibration_rejects_invalid_dimensions(source, reference):
    with pytest.raises(ValueError):
        calibration(source=source, reference=reference)
