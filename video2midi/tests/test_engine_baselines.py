"""Compare the GUI-free converter against archived pre-migration outputs."""

import importlib.util
import json
from pathlib import Path

import pytest

from engine_cases import CASES, case_settings, create_source, normalized_midi


BASELINES = Path(__file__).with_name('fixtures') / 'legacy_conversion_baselines.json'


@pytest.mark.parametrize('name', CASES)
def test_conversion_preserves_legacy_midi_events(tmp_path, name):
    assert importlib.util.find_spec('video2midi.engine') is not None, 'The headless conversion engine is missing'
    from video2midi.engine import ConversionRequest, convert_video
    from video2midi.prefs import VideoSettings

    expected = json.loads(BASELINES.read_text())[name]
    settings, runtime = case_settings(name)
    options = VideoSettings(**settings, **runtime)
    source, output = tmp_path / f'{name}.avi', tmp_path / f'{name}.mid'
    create_source(source, name)
    result = convert_video(ConversionRequest(source, output, options))

    assert result.status == 'saved'
    assert normalized_midi(output) == expected['aggregate']
    actual = {path.name.replace(name, 'output'): normalized_midi(path) for path in result.outputs}
    assert actual == expected['outputs']
