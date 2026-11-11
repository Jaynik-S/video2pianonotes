import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize('script,route,arguments', [
    ('run.sh', 'full', ['song with spaces']),
    ('video2midi/run.sh', 'video', ['input video.mp4', '--output-midi', 'custom output.mid', '--config', 'custom.ini']),
    ('midi2annotations/run.sh', 'annotations', ['input.MID', '--output', 'notes.json', '--no-pretty', '--group-tolerance', '0.01']),
    ('midi2annotations/run.sh', 'annotations', ['notes.json', '--ascii', 'notes.txt', '--html', 'notes.html', '--time-step', '0.1']),
])
def test_legacy_launchers_forward_original_arguments(tmp_path, script, route, arguments):
    repo = Path(__file__).resolve().parents[1]
    git_bash = Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'Git/bin/bash.exe'
    bash = str(git_bash) if git_bash.exists() else shutil.which('bash')
    if not bash:
        pytest.skip('Bash is unavailable')
    root = tmp_path/'project with spaces'
    for directory in ['.venv/bin', 'video2midi', 'midi2annotations']:
        (root/directory).mkdir(parents=True, exist_ok=True)
    for path in ['run.sh', 'video2midi/run.sh', 'midi2annotations/run.sh']:
        shutil.copyfile(repo/path, root/path)
    python = root/'.venv/bin/python'
    with python.open('w', newline='\n') as handle:
        handle.write('#!/usr/bin/env bash\nprintf "%s\\n" "$@" > argv.txt\n')
    python.chmod(0o755)
    result = subprocess.run([bash, str(root/script), *arguments], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    forwarded = (root/'argv.txt').read_text().splitlines()
    assert forwarded[0].endswith('/main.py')
    assert forwarded[1:] == [route, *arguments]
