import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

import workflows


@pytest.fixture(autouse=True)
def suppress_explorer(monkeypatch):
    opened = []
    monkeypatch.setattr(workflows, 'open_directory', lambda path: opened.append(Path(path)) or True)
    return opened


@pytest.fixture
def project(tmp_path):
    for directory in ['data/videos', 'data/midi', 'data/annotations', 'video2midi']:
        (tmp_path/directory).mkdir(parents=True)
    (tmp_path/'video2midi/.v2m.ini').write_text('[options]\n')
    return tmp_path


@pytest.fixture
def midi(project):
    pretty_midi = pytest.importorskip('pretty_midi')
    score = pretty_midi.PrettyMIDI()
    piano = pretty_midi.Instrument(0)
    piano.notes = [pretty_midi.Note(80, 48, .2, .5), pretty_midi.Note(90, 72, .2, .7)]
    score.instruments.append(piano)
    path = project/'data/midi/song with spaces.MID'
    score.write(str(path))
    return path


@pytest.fixture
def converter(project, midi, monkeypatch):
    video = project/'data/videos/input clip.mp4'
    video.touch()
    calls = []

    def convert(command, **kwargs):
        calls.append((command, kwargs))
        assert command[1:3] == ['-m', 'video2midi.v2m']
        output = Path(command[command.index('--output-midi')+1])
        shutil.copyfile(midi, output)
        shutil.copyfile(midi, output.with_name(output.stem+'_channel_1.mid'))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(workflows.subprocess, 'run', convert)
    return video, calls

