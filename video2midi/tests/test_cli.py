from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize('module', ['video2midi.v2m', 'midi2annotations.main'])
def test_cli_help_does_not_require_video_or_display(module):
    result = subprocess.run(
        [sys.executable, '-m', module, '--help'],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert 'usage:' in result.stdout


def test_resolve_config_path_prefers_video_configs_subfolder(tmp_path):
    from video2midi.v2m import resolve_config_path

    video = tmp_path / 'song.mp4'
    video.touch()
    configs = tmp_path / 'configs'
    configs.mkdir()
    stem_ini = configs / 'song.ini'
    stem_ini.write_text('[options]\n')
    assert Path(resolve_config_path(None, str(video))) == stem_ini.resolve()

    full_ini = configs / 'song.mp4.ini'
    full_ini.write_text('[options]\n')
    assert Path(resolve_config_path(None, str(video))) == full_ini.resolve()
    assert resolve_config_path('/explicit.ini', str(video)) == '/explicit.ini'
