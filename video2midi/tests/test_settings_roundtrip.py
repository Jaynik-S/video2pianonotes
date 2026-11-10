import copy

import pytest

from video2midi.prefs import prefs
from video2midi.settings import loadsettings, savesettings


@pytest.fixture(autouse=True)
def restore_preferences():
    saved = {k: copy.deepcopy(v) for k, v in vars(prefs).items() if not k.startswith('__')}
    yield
    for name, value in saved.items():
        setattr(prefs, name, value)


def test_calibration_precision_survives_save_and_load(tmp_path):
    values = dict(whitekey_width=25.75, xoffset_whitekeys=12.5, yoffset_whitekeys=34.75,
                  yoffset_blackkeys=-20.5, keys_pos=[[1.25, -2.75], [16.5, 3.125]])
    for name, value in values.items():
        setattr(prefs, name, copy.deepcopy(value))
    path = tmp_path/'settings.ini'
    savesettings(str(path))
    for name in values:
        setattr(prefs, name, [] if name == 'keys_pos' else 0)
    loadsettings(str(path))
    assert {name: getattr(prefs, name) for name in values} == values


def test_midi_format_is_loaded_and_saved(tmp_path):
    path = tmp_path/'settings.ini'
    path.write_text('[options]\nmidi_file_format=1\n')
    prefs.midi_file_format = 0
    loadsettings(str(path))
    assert prefs.midi_file_format == 1
    savesettings(str(path))
    prefs.midi_file_format = 0
    loadsettings(str(path))
    assert prefs.midi_file_format == 1


@pytest.mark.parametrize('entry', ['whitekey_width=nan', 'resize_width=0', 'output_midi_tempo=0',
                                  'color_channel_accordance=16', 'channel_prog_accordance=128',
                                  'frame_start=-1', 'midi_file_format=3'])
def test_invalid_config_values_are_rejected(tmp_path, entry):
    path = tmp_path/'invalid.ini'
    path.write_text('[options]\n'+entry+'\n')
    with pytest.raises(ValueError):
        loadsettings(str(path))


def test_invalid_load_preserves_current_calibration(tmp_path):
    previous = prefs.whitekey_width
    path = tmp_path/'invalid.ini'
    path.write_text('[options]\nwhitekey_width=42.5\ncolor_channel_accordance=16\n')
    with pytest.raises(ValueError):
        loadsettings(str(path))
    assert prefs.whitekey_width == previous
