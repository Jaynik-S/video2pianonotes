import builtins
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

import main as cli
import workflows


def answers(monkeypatch, values):
    values = iter(values)
    monkeypatch.setattr(builtins, 'input', lambda prompt: next(values))


def test_midi_menu_runs_with_three_answers_and_defaults(project, midi, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'ROOT', project)
    answers(monkeypatch, ['3', '1', ''])
    assert cli.main([]) == 0
    output = project/'data/annotations/song with spaces.json'
    assert len(json.loads(output.read_text())['notes']) == 2
    assert output.with_suffix('.txt').exists()
    assert output.with_suffix('.html').exists()
    assert 'Generated:' in capsys.readouterr().out


@pytest.mark.parametrize('choice,has_annotations', [('1', True), ('2', False)])
def test_video_menus_use_existing_converter(project, converter, monkeypatch, choice, has_annotations):
    monkeypatch.setattr(cli, 'ROOT', project)
    answers(monkeypatch, [choice, '1', ''])
    assert cli.main([]) == 0
    assert (project/'data/midi/input clip.mid').exists()
    assert (project/'data/annotations/input clip.json').exists() is has_annotations


def test_json_menu_discovers_exports_and_accepts_custom_render_options(project, midi, monkeypatch):
    event_file = workflows.run_workflow('midi', midi, workflows.WorkflowOptions(formats=()), root=project)['json']
    monkeypatch.setattr(cli, 'ROOT', project)
    answers(monkeypatch, ['4', '1', 'n', '', 'custom', 'html', '0.1', '10'])
    assert cli.main([]) == 0
    assert event_file.exists()
    assert (project/'data/annotations/custom.html').exists()
    assert not (project/'data/annotations/custom.txt').exists()


def test_invalid_menu_missing_input_and_back_are_reprompted(project, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'ROOT', project)
    answers(monkeypatch, ['bad', '9', '3', 'missing.mid', '0', '0'])
    assert cli.main([]) == 0
    assert 'No compatible' in capsys.readouterr().out


def test_declined_overwrite_preserves_existing_files(project, midi, monkeypatch):
    old = project/'data/annotations/song with spaces.json'
    old.write_bytes(b'previous output')
    monkeypatch.setattr(cli, 'ROOT', project)
    answers(monkeypatch, ['3', '1', '', ''])
    assert cli.main([]) == 0
    assert old.read_bytes() == b'previous output'
    assert not old.with_suffix('.txt').exists()


@pytest.mark.parametrize('exception,code', [(EOFError, 0), (KeyboardInterrupt, 130)])
def test_terminal_cancellation_is_clean(monkeypatch, exception, code):
    def cancelled(prompt):
        raise exception
    monkeypatch.setattr(builtins, 'input', cancelled)
    assert cli.main([]) == code


def test_missing_dependency_has_actionable_error(project, monkeypatch, capsys):
    source = project/'data/videos/input.mp4'
    source.touch()
    monkeypatch.setattr(cli, 'ROOT', project)
    monkeypatch.setattr(workflows.importlib.util, 'find_spec', lambda name: None)
    answers(monkeypatch, ['2', '1', ''])
    assert cli.main([]) == 1
    assert 'pip install' in capsys.readouterr().err


def test_help_starts_without_gui_or_input():
    result = subprocess.run([sys.executable, '-B', str(Path(cli.__file__)), '--help'],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0
    assert 'interactive' in result.stdout.lower()


def test_url_menu_downloads_then_runs_full_pipeline(project, midi, monkeypatch):
    import shutil
    original_find = workflows.importlib.util.find_spec
    monkeypatch.setattr(workflows.importlib.util, 'find_spec',
                        lambda name: object() if name == 'yt_dlp' else original_find(name))
    monkeypatch.setattr(workflows.shutil, 'which', lambda name: '/tools/ffmpeg')
    modules = []
    def external_stage(command, **kwargs):
        modules.append(command[2])
        if command[2] == 'yt_dlp':
            folder = Path(command[command.index('--paths')+1][len('home:'):])
            video = folder/'downloaded title.mkv'
            video.write_bytes(b'downloaded video')
            return SimpleNamespace(stdout=str(video)+'\n')
        assert command[2] == 'video2midi.v2m'
        target = Path(command[command.index('--output-midi')+1])
        shutil.copyfile(midi, target)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(workflows.subprocess, 'run', external_stage)
    monkeypatch.setattr(cli, 'ROOT', project)
    answers(monkeypatch, ['1', 'https://youtu.be/abc', ''])
    assert cli.main([]) == 0
    assert modules == ['yt_dlp', 'video2midi.v2m']
    assert (project/'data/videos/downloaded title.mkv').exists()
    assert (project/'data/midi/downloaded title.mid').exists()
    assert (project/'data/annotations/downloaded title.html').exists()


def test_custom_midi_options_and_invalid_numeric_answers(project, midi, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'ROOT', project)
    answers(monkeypatch, ['3', '1', 'n', '', 'custom', 'ascii',
                         'nan', '-1', '0.02', '128', '59', 'n', 'n', '0', '0.1', '0', '8'])
    assert cli.main([]) == 0
    event_file = project/'data/annotations/custom.json'
    payload = json.loads(event_file.read_text())
    assert 'metadata' not in payload
    assert b'\n' not in event_file.read_bytes()
    assert event_file.with_suffix('.txt').read_text() == 'RH:|-c|\nLH:|-c| 0:00'
    assert not event_file.with_suffix('.html').exists()
    assert capsys.readouterr().out.count('Invalid value:') >= 4
