"""Independent settings retain legacy INI data without sharing mutable state."""

import copy
import locale
from configparser import ConfigParser

import pytest

from video2midi import prefs as preferences
from video2midi import settings as persistence


def new_settings(**values):
    assert hasattr(preferences, 'VideoSettings'), 'VideoSettings must be an independent value object'
    return preferences.VideoSettings(**values)


def test_settings_instances_do_not_share_nested_calibration_or_palette_lists():
    first, second = new_settings(), new_settings()
    first.keyp_colors[0][0] = 0
    first.keyp_colors_alternate[0][0] = 99
    first.keyp_colors_channel[0] = 15
    first.keys_pos.append([1, 2])
    assert second.keyp_colors[0] == [166, 250, 103]
    assert second.keyp_colors_alternate[0] == [0, 0, 0]
    assert second.keyp_colors_channel[0] == 0
    assert second.keys_pos == []
    assert len(second.keyp_colors_alternate) == 144
    assert len(second.keyp_colors_alternate_sensitivity) == 144
    assert second.percolor_delta[:20] == [90] * 20
    assert len(second.percolor_delta) >= len(second.keyp_colors)
    assert len(second.keyp_colors_sparks_sensitivity) == 25


def test_loading_copies_base_and_pads_short_arrays_without_truncation(tmp_path):
    base = new_settings(whitekey_width=31.25)
    path = tmp_path / 'legacy.ini'
    path.write_text('[options]\ncolor_channel_accordance=7\nchannel_prog_accordance=42\n'
                    'percolor_sensitivity=12.25\nkeyp_colors_alternate=1:2:3\n'
                    'keyp_colors_alternate_sensitivity=-8\n')
    loaded = persistence.load_settings(path, base)
    assert loaded.whitekey_width == 31.25
    assert loaded.keyp_colors_channel[:3] == [7, 0, 1]
    assert loaded.keyp_colors_channel_prog[:3] == [42, 0, 0]
    assert loaded.percolor_delta[:3] == [12.25, 0, 0]
    assert loaded.keyp_colors_alternate[:2] == [[1, 2, 3], [0, 0, 0]]
    assert loaded.keyp_colors_alternate_sensitivity[:2] == [-8, 0]
    assert len(loaded.keyp_colors_alternate) == 144
    assert base.keyp_colors_channel[0] == 0


def test_session_controls_and_full_float_precision_survive_save_as(tmp_path):
    original = new_settings(endframe=197, spark_height=12, snap_grid=32, split_key=40,
                            calibration_width=3840, calibration_height=2160,
                            keys_angle=83.12345678901234, line_height=61.125,
                            autoclose=False, sync_notes_start_pos=True,
                            sync_notes_start_pos_time_delta=.123456789012345,
                            save_to_disk_per_channel=True,
                            keys_pos=[[.123456789012345, -9.98765432109876]])
    original.keyp_colors_alternate_sensitivity[0] = -7.125
    original.percolor_delta[0] = 30.12345678901234
    path = tmp_path / 'new.ini'
    persistence.save_settings(path, original)
    assert persistence.load_settings(path) == original


def test_unknown_ini_sections_keys_and_percent_track_names_survive_save_as(tmp_path):
    source, destination = tmp_path / 'old.ini', tmp_path / 'new.ini'
    source.write_text('[options]\nmidi_track_name=100% Piano\nfuture_switch=keep me\n'
                      '[future]\nlayout=left:42\n')
    loaded = persistence.load_settings(source)
    loaded.tempo = 140
    persistence.save_settings(destination, loaded)
    config = ConfigParser(interpolation=None)
    config.read(destination)
    assert config.get('options', 'future_switch') == 'keep me'
    assert config.get('future', 'layout') == 'left:42'
    assert config.get('options', 'midi_track_name') == '100% Piano'
    assert config.getint('options', 'output_midi_tempo') == 140


def test_save_preserves_unknown_data_already_in_destination(tmp_path):
    path = tmp_path / 'settings.ini'
    path.write_text('[options]\nexternal_option=present\n[external]\nvalue=13\n')
    persistence.save_settings(path, new_settings())
    config = ConfigParser()
    config.read(path)
    assert config.get('options', 'external_option') == 'present'
    assert config.get('external', 'value') == '13'


def test_failed_atomic_replace_keeps_original_file_and_removes_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / 'settings.ini'
    path.write_text('[options]\noutput_midi_tempo=121\n')
    before = path.read_bytes()

    def fail_replace(source, destination):
        raise OSError('replace interrupted')

    monkeypatch.setattr(persistence.os, 'replace', fail_replace)
    with pytest.raises(OSError, match='replace interrupted'):
        persistence.save_settings(path, new_settings(tempo=150))
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize('entry', [
    'frame_end=-2', 'frame_start=5\nframe_end=4', 'spark_height=0', 'snap_grid=16',
    'split_key=144', 'calibration_width=1920\ncalibration_height=0',
    'keys_angle=nan', 'line_height=-1', 'blackkey_relative_position=1.1',
    'keyp_colors=256:0:0', 'keyp_colors_alternate=1:2',
    'keyp_colors_alternate_sensitivity=nan', 'resize_width=2.5',
])
def test_invalid_new_settings_never_mutate_base(tmp_path, entry):
    base = new_settings(whitekey_width=42.25, keys_pos=[[1.25, 2.5]])
    before = copy.deepcopy(base)
    path = tmp_path / 'invalid.ini'
    path.write_text('[options]\nwhitekey_width=12.5\n' + entry + '\n')
    with pytest.raises(ValueError, match='Invalid settings'):
        persistence.load_settings(path, base)
    assert base == before


def test_missing_file_returns_independent_copy_of_base(tmp_path):
    base = new_settings(keys_pos=[[1, 2]])
    loaded = persistence.load_settings(tmp_path / 'missing.ini', base)
    loaded.keys_pos[0][0] = 99
    assert base.keys_pos == [[1, 2]]


def test_program_padding_covers_every_preserved_channel_entry():
    settings = new_settings(keyp_colors_channel=[0] * 30, keyp_colors_channel_prog=[42])
    assert len(settings.keyp_colors_channel_prog) == 30
    assert settings.keyp_colors_channel_prog == [42] + [0] * 29


def test_longer_legacy_arrays_are_never_truncated_during_load(tmp_path):
    base = new_settings(keyp_colors_alternate=[[1, 2, 3] for _ in range(150)],
                        keyp_colors_sparks_sensitivity=[12] * 40,
                        percolor_delta=[30] * 40)
    loaded = persistence.load_settings(tmp_path / 'missing.ini', base)
    assert len(loaded.keyp_colors_alternate) == 150
    assert len(loaded.keyp_colors_alternate_sensitivity) == 150
    assert loaded.keyp_colors_sparks_sensitivity == [12] * 40
    assert loaded.percolor_delta == [30] * 40


@pytest.mark.parametrize('key', [
    'color_channel_accordance', 'channel_prog_accordance', 'keyp_colors',
    'keyp_colors_sparks_sensitivity', 'percolor_sensitivity', 'keys_pos',
    'keyp_colors_alternate', 'keyp_colors_alternate_sensitivity',
])
def test_blank_legacy_array_values_keep_base_calibration_and_palette(tmp_path, key):
    base = new_settings(keys_pos=[[1.25, 2.5]],
                        keyp_colors=[[1, 2, 3], [4, 5, 6]],
                        keyp_colors_channel=[7, 8], keyp_colors_channel_prog=[12, 13],
                        keyp_colors_sparks_sensitivity=[3, 4], percolor_delta=[6, 7],
                        keyp_colors_alternate=[[5, 6, 7] for _ in range(144)],
                        keyp_colors_alternate_sensitivity=[9] * 144)
    path = tmp_path / 'blank.ini'
    path.write_text('[options]\n' + key + '= \n')
    assert persistence.load_settings(path, base) == base


@pytest.mark.parametrize(('attribute', 'flags'), [
    ('keyp_colors_channel', {}),
    ('keyp_colors_channel_prog', {}),
    ('keyp_colors_sparks_sensitivity', {'use_sparks': True}),
    ('keyp_colors_alternate', {'use_alternate_keys': True}),
    ('keyp_colors_alternate_sensitivity', {'use_alternate_keys': True}),
])
def test_validation_rejects_shortened_arrays_that_enabled_recognition_indexes(attribute, flags):
    settings = new_settings(keys_pos=[[1, 2], [3, 4]], **flags)
    setattr(settings, attribute, [])
    with pytest.raises(ValueError, match=attribute):
        persistence.validate_settings(settings)
    assert getattr(settings, attribute) == []


def test_program_validation_covers_preserved_channels_beyond_palette():
    settings = new_settings(keyp_colors_channel=[0] * 30)
    settings.keyp_colors_channel_prog = [0] * 24
    with pytest.raises(ValueError, match='keyp_colors_channel_prog'):
        persistence.validate_settings(settings)


def test_short_optional_arrays_and_percolor_fallback_remain_valid_when_unused():
    settings = new_settings(keys_pos=[[1, 2], [3, 4]], use_percolor_delta=True)
    settings.keyp_colors_sparks_sensitivity = []
    settings.keyp_colors_alternate = []
    settings.keyp_colors_alternate_sensitivity = []
    settings.percolor_delta = [7]
    persistence.validate_settings(settings)
    assert settings.percolor_delta == [7]


def test_legacy_windows_encoding_loads_and_saves_accented_unknown_data_as_utf8(tmp_path, monkeypatch):
    source, destination = tmp_path / 'legacy.ini', tmp_path / 'saved.ini'
    source.write_bytes(b'[options]\nmidi_track_name=Caf\xe9\n[future]\nlabel=Cr\xe8me\n')
    monkeypatch.setattr(locale, 'getpreferredencoding', lambda do_setlocale: 'cp1252')
    settings = persistence.load_settings(source)
    assert settings.miditrackname == 'Caf\u00e9'
    persistence.save_settings(destination, settings)
    saved = destination.read_text(encoding='utf-8')
    assert 'Caf\u00e9' in saved
    assert 'Cr\u00e8me' in saved


def test_saving_into_legacy_windows_ini_preserves_existing_accented_unknown_data(tmp_path, monkeypatch):
    path = tmp_path / 'legacy.ini'
    path.write_bytes(b'[options]\nexternal_label=Pi\xf1ata\n[future]\nlabel=Cr\xe8me\n')
    monkeypatch.setattr(locale, 'getpreferredencoding', lambda do_setlocale: 'cp1252')
    persistence.save_settings(path, new_settings())
    saved = path.read_text(encoding='utf-8')
    assert 'Pi\u00f1ata' in saved
    assert 'Cr\u00e8me' in saved


def test_auto_octave_config_defaults_overrides_and_roundtrip(tmp_path):
    # Missing octave option enables auto_octave by default.
    blank = tmp_path / 'blank.ini'
    blank.write_text('[options]\noutput_midi_tempo=120\n')
    loaded = persistence.load_settings(blank)
    assert loaded.auto_octave is True
    assert loaded.octave == 3

    # Missing file with no base also defaults to auto_octave.
    assert persistence.load_settings(tmp_path / 'nonexistent.ini').auto_octave is True

    # Explicit octave integer in INI preserves manual override.
    explicit = tmp_path / 'explicit.ini'
    explicit.write_text('[options]\noctave=2\n')
    manual = persistence.load_settings(explicit)
    assert manual.auto_octave is False
    assert manual.octave == 2

    # Explicit octave=auto keyword enables auto_octave.
    auto_kw = tmp_path / 'auto_kw.ini'
    auto_kw.write_text('[options]\noctave=auto\n')
    auto_loaded = persistence.load_settings(auto_kw)
    assert auto_loaded.auto_octave is True
    assert auto_loaded.octave == 3

    # Saving an auto-detected octave keeps auto_octave=1 and records the octave value.
    saved = tmp_path / 'saved_auto.ini'
    auto_loaded.octave = 1
    persistence.save_settings(saved, auto_loaded)
    reloaded = persistence.load_settings(saved)
    assert reloaded.auto_octave is True
    assert reloaded.octave == 1

    # Explicit octave overrides an auto base.
    assert persistence.load_settings(explicit, reloaded).auto_octave is False
    assert persistence.load_settings(explicit, reloaded).octave == 2
