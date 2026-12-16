"""Adaptive geometry is source scaled without changing legacy pin semantics."""

import importlib
import importlib.util

import pytest

from video2midi.calibration import Calibration
from video2midi.prefs import VideoSettings
from video2midi.settings import load_settings, save_settings, validate_settings


def region(settings, size=(240, 220)):
    assert importlib.util.find_spec('video2midi.detection') is not None, 'Spatial detection API is missing'
    module = importlib.import_module('video2midi.detection')
    return module.DetectionRegion.from_calibration(Calibration(settings, *size))


def keyboard(**overrides):
    xs = [24, 36, 48, 60, 72, 96, 108, 120, 132, 144, 156, 168, 192]
    values = dict(xoffset_whitekeys=0, yoffset_whitekeys=0,
                  keys_pos=[[x, 200 if i % 12 in (1, 3, 6, 8, 10) else 210] for i, x in enumerate(xs)],
                  calibration_width=240, calibration_height=220)
    values.update(overrides)
    return VideoSettings(**values)


def test_old_profile_keeps_spatial_defaults_and_uses_adaptive_by_default(tmp_path):
    path = tmp_path/'old.ini'
    path.write_text('[options]\noctave=3\n[future]\nvalue=preserved\n')
    options = load_settings(path)
    assert getattr(options, 'strike_y', None) == -1
    assert options.analysis_top == options.analysis_bottom == -1
    assert options.adaptive_sensitivity == 1
    assert options.detection_mode == 'adaptive'
    assert options.detection_version == 1
    validate_settings(options)


def test_spatial_settings_roundtrip_preserves_unknown_data(tmp_path):
    path = tmp_path/'profile.ini'
    path.write_text('[options]\nfuture_spatial_data=keep\n[future]\nvalue=100%\n')
    options = load_settings(path)
    options.strike_y, options.analysis_top, options.analysis_bottom = 190.25, 10.5, 170.75
    options.adaptive_sensitivity = 1.75
    save_settings(path, options)
    loaded = load_settings(path)
    assert (getattr(loaded, 'strike_y', None), getattr(loaded, 'analysis_top', None),
            getattr(loaded, 'analysis_bottom', None), getattr(loaded, 'adaptive_sensitivity', None)) == (190.25, 10.5, 170.75, 1.75)
    assert 'future_spatial_data = keep' in path.read_text()
    assert 'value = 100%' in path.read_text()


@pytest.mark.parametrize(('name', 'value'), [
    ('strike_y', -2), ('analysis_top', float('nan')), ('analysis_bottom', float('inf')),
    ('adaptive_sensitivity', 0), ('adaptive_sensitivity', -1), ('adaptive_sensitivity', float('nan')),
])
def test_spatial_scalar_validation_is_independent_of_image_geometry(name, value):
    options = VideoSettings()
    setattr(options, name, value)
    with pytest.raises(ValueError, match=name):
        validate_settings(options)


def test_region_derives_editable_upper_band_from_manual_pin_rows():
    value = region(keyboard())
    assert value.strike_y == 190
    assert 0 <= value.top < value.bottom < value.strike_y
    assert value.key_indices == tuple(range(13))
    assert value.local_spacings == pytest.approx([24] * 13)


def test_a0_layout_round_trips_and_rebuilds_with_correct_rows(tmp_path):
    settings = VideoSettings(first_note=9, octave=1, keys_pos_cnt=88, xoffset_whitekeys=10,
                             yoffset_whitekeys=200, whitekey_width=20)
    Calibration(settings, 1040, 220).rebuild()
    path = tmp_path/'piano.ini'
    save_settings(path, settings)
    loaded = load_settings(path)
    assert loaded.first_midi == 21
    assert loaded.first_midi + len(loaded.keys_pos) - 1 == 108
    geometry = region(loaded, size=(1040, 220))
    assert len(geometry.black_indices) == 36
    assert sorted(geometry.black_indices)[:6] == [1, 4, 6, 9, 11, 13]
    assert geometry.local_spacings == pytest.approx([20] * 88)
    path.write_text('[options]\noctave=2\n')
    assert load_settings(path, loaded).first_midi == 24
    path.write_text('[options]\nfirst_note=3\n')
    with pytest.raises(ValueError, match='first_note'):
        load_settings(path)


def test_explicit_region_scales_from_reference_independently_of_resize_window():
    options = keyboard(strike_y=190, analysis_top=10, analysis_bottom=170,
                       resize=True, resize_width=80, resize_height=40)
    value = region(options, size=(480, 660))
    assert (value.top, value.bottom, value.strike_y) == (30, 510, 570)
    assert value.pin_x[5] == 192
    assert value.local_spacings[5] == 48
    assert value.from_source(192, 570) == (96, 190)
    assert value.to_source(96, 190) == (192, 570)


def test_invalid_pins_are_ignored_without_renumbering_remaining_keys():
    options = keyboard(strike_y=190, analysis_top=10, analysis_bottom=170)
    options.keys_pos[0][0] = -0.1  # Legacy truncation accepts this; adaptive geometry must not.
    options.keys_pos += [[260, 200], [250, 210]]  # Excess right-hand pins may reverse outside image.
    value = region(options)
    assert value.key_indices == tuple(range(1, 13))
    assert value.pin_x[0] == 36
    assert value.local_spacings[0] == 24


@pytest.mark.parametrize('positions', [[[40, 200], [40, 190], [80, 200]], [[80, 200], [40, 190], [90, 200]]])
def test_adaptive_geometry_rejects_collapsed_or_reversed_valid_pins_only(positions):
    options = keyboard(strike_y=180, analysis_top=10, analysis_bottom=170, keys_pos=positions)
    validate_settings(options)  # Legacy still accepts these geometries.
    with pytest.raises(ValueError, match='ordered|increasing|collapsed'):
        region(options)


def test_missing_row_separation_requires_explicit_strike():
    options = keyboard()
    for position in options.keys_pos:
        position[1] = 210
    with pytest.raises(ValueError, match='strike_y'):
        region(options)
    options.strike_y = 190
    assert region(options).strike_y == 190


@pytest.mark.parametrize(('top', 'bottom', 'strike'), [(80, 40, 190), (10, 191, 190),
                                                       (10, 170, 221), (-2, 170, 190), (10, 221, 190)])
def test_explicit_invalid_roi_fails_with_actionable_fields(top, bottom, strike):
    options = keyboard()
    options.analysis_top, options.analysis_bottom, options.strike_y = top, bottom, strike
    with pytest.raises(ValueError, match='analysis_|strike_y'):
        region(options)


def test_region_snapshots_geometry_so_later_settings_edits_cannot_change_a_session():
    options = keyboard()
    value = region(options)
    options.keys_pos[5][0] = 1000
    options.strike_y = 20
    assert value.pin_x[5] == 96
    assert value.strike_y == 190
