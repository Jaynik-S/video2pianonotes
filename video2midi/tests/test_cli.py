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
