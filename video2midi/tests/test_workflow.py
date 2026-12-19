"""Exercise shell handoff and file preservation with the interactive process stubbed."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

pretty_midi = pytest.importorskip('pretty_midi')


@pytest.fixture
def workflow(tmp_path):
    repo = Path(__file__).resolve().parents[2]
    git_bash = Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'Git/bin/bash.exe'
    bash = str(git_bash) if git_bash.exists() else shutil.which('bash')
    if not bash:
        pytest.skip('Bash is unavailable')
    shutil.copyfile(repo/'run.sh', tmp_path/'run.sh')
    for name in ['main.py', 'workflows.py']:
        shutil.copyfile(repo/name, tmp_path/name)
    for directory in ['.venv/bin', 'data/videos', 'data/midi', 'data/annotations']:
        (tmp_path/directory).mkdir(parents=True, exist_ok=True)
    (tmp_path/'data/videos/song.avi').write_bytes(b'converter stub input')
    reference = pretty_midi.PrettyMIDI()
    instrument = pretty_midi.Instrument(0)
    instrument.notes.append(pretty_midi.Note(80, 60, .2, .5))
    reference.instruments.append(instrument)
    reference.write(str(tmp_path/'reference.mid'))
    # Stub only the external GUI process. The central CLI and annotations are real.
    (tmp_path/'video2midi').mkdir()
    (tmp_path/'video2midi/__init__.py').touch()
    (tmp_path/'video2midi/.v2m.ini').write_text('[options]\n')
    (tmp_path/'video2midi/v2m.py').write_text(
        'from pathlib import Path\nimport os, shutil, sys\n'
        'root=Path(__file__).resolve().parents[1]\n'
        'mode=os.environ["STUB_MODE"]\n'
        'if mode == "fail": sys.exit(1)\n'
        'if mode != "no-output":\n'
        '    target=Path(sys.argv[sys.argv.index("--output-midi")+1])\n'
        '    shutil.copyfile(root/"reference.mid",target)\n'
        '    if mode == "channels":\n'
        '        shutil.copyfile(root/"reference.mid",target.with_name(target.stem+"_channel_1.mid"))\n',
    )
    stub = tmp_path/'.venv/bin/python'
    with stub.open('w', encoding='utf-8', newline='\n') as handle:
        handle.write(
            '#!/usr/bin/env bash\nset -euo pipefail\n'
            'root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"\n'
            f'exec "{Path(sys.executable).as_posix()}" "$@"\n',
        )
    stub.chmod(0o755)

    def run(mode):
        env = dict(os.environ, STUB_MODE=mode, PYTHONPATH=str(repo), PYTHONDONTWRITEBYTECODE='1')
        return subprocess.run([bash, str(tmp_path/'run.sh'), 'song'], capture_output=True,
                              text=True, env=env, timeout=30)
    return tmp_path, run


@pytest.mark.parametrize('mode', ['no-output', 'fail'])
def test_unsuccessful_conversion_preserves_old_midi_without_annotating(workflow, mode):
    directory, run = workflow
    old = directory/'data/midi/song.mid'
    previous = (directory/'reference.mid').read_bytes()
    old.write_bytes(previous)
    result = run(mode)
    assert result.returncode != 0
    assert old.read_bytes() == previous
    assert not (directory/'data/annotations/artifacts/song.json').exists()
    assert not (directory/'data/annotations/song.html').exists()
    assert list((directory/'data/midi').iterdir()) == [old]


@pytest.mark.parametrize('mode', ['normal', 'channels'])
def test_successful_conversion_publishes_outputs_and_cleans_staging(workflow, mode):
    directory, run = workflow
    result = run(mode)
    assert result.returncode == 0, result.stderr
    assert (directory/'data/midi/song.mid').read_bytes() == (directory/'reference.mid').read_bytes()
    assert (directory/'data/annotations/artifacts/song.json').is_file()
    assert (directory/'data/annotations/artifacts/song.txt').is_file()
    assert (directory/'data/annotations/song.html').is_file()
    if mode == 'channels':
        assert (directory/'data/midi/song_channel_1.mid').exists()
    assert not list((directory/'data/midi').glob('.v2m-*'))
