import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import workflows
from workflows import WorkflowError, WorkflowOptions, discover_inputs, is_youtube_url, resolve_input, run_workflow


def test_discovery_is_sorted_case_insensitive_and_excludes_unrelated_files(project):
    folder = project/'data/videos'
    for name in ['z.MP4', 'Alpha.mkv', 'video.ini', '.hidden.mp4']:
        (folder/name).touch()
    assert [p.name for p in discover_inputs('video', project)] == ['Alpha.mkv', 'z.MP4']
    assert discover_inputs('json', project) == []


def test_resolve_stems_and_paths_from_another_working_directory(project, tmp_path, monkeypatch):
    video = project/'data/videos/my song.mp4'
    video.touch()
    elsewhere = tmp_path/'elsewhere'
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert resolve_input('my song', 'video', project) == video
    assert resolve_input('data/videos/my song.mp4', 'video', project) == video
    assert resolve_input(f'"{video}"', 'video', project) == video
    dotted = project/'data/videos/song.v2.mkv'
    dotted.touch()
    assert resolve_input('song.v2', 'video', project) == dotted
    with pytest.raises(ValueError, match='extension'):
        resolve_input(video, 'midi', project)


def test_explicit_relative_path_wins_over_same_named_discovered_file(project, monkeypatch):
    default = project/'data/midi/song.mid'
    default.write_bytes(b'repository file')
    elsewhere = project/'elsewhere'
    elsewhere.mkdir()
    selected = elsewhere/'song.mid'
    selected.write_bytes(b'explicitly selected file')
    monkeypatch.chdir(elsewhere)
    assert resolve_input('song.mid', 'midi', project) == default
    assert resolve_input('./song.mid', 'midi', project) == selected


@pytest.mark.parametrize('url,valid', [
    ('https://www.youtube.com/watch?v=abc', True), ('https://youtu.be/abc', True),
    ('http://m.youtube.com/watch?v=abc', True), ('https://youtube.com.evil.test/watch', False),
    ('file:///tmp/video', False), ('https://example.com/video', False),
])
def test_only_youtube_http_urls_are_recognized(url, valid):
    assert is_youtube_url(url) is valid


def test_midi_workflow_uses_existing_pipeline_and_default_outputs(project, midi):
    result = run_workflow('midi', midi, root=project)
    assert set(result) == {'json', 'ascii', 'html'}
    payload = json.loads(result['json'].read_text())
    assert [(n['pitch_midi'], n['start_sec'], n['end_sec'], n['hand']) for n in payload['notes']] == [
        (48, .2, .5, 'LH'), (72, .2, .7, 'RH'),
    ]
    assert result['ascii'].read_text() == 'RH:|---c|\nLH:|---c| 0:00'
    assert 'background:#8e7cc3' in result['html'].read_text()


def test_json_only_and_json_render_workflows(project, midi):
    result = run_workflow('midi', midi, WorkflowOptions(formats=()), root=project)
    assert set(result) == {'json'}
    rendered = run_workflow('json', result['json'], WorkflowOptions(formats=('html',), stem='custom'), root=project)
    assert set(rendered) == {'html'}
    assert rendered['html'].name == 'custom.html'
    assert not (project/'data/annotations/custom.txt').exists()


@pytest.mark.parametrize('kind,expected', [('video', {'midi', 'channel_1'}),
                                          ('full', {'midi', 'channel_1', 'json', 'ascii', 'html'})])
def test_video_workflows_stage_current_output_and_preserve_channel_exports(project, converter, kind, expected):
    video, calls = converter
    result = run_workflow(kind, video, root=project)
    assert set(result) == expected
    assert all(p.is_file() for p in result.values())
    assert Path(calls[0][1]['cwd']) == project
    assert '--config' in calls[0][0]
    assert not list((project/'data/midi').glob('.v2m-*'))
    if kind == 'full':
        assert Path(json.loads(result['json'].read_text())['metadata']['source_path']) == result['midi']


@pytest.mark.parametrize('failure', ['no-output', 'nonzero', 'interrupt'])
def test_video_failure_preserves_old_outputs_and_cleans_staging(project, converter, monkeypatch, failure):
    video, _ = converter
    old = project/'data/midi/input clip.mid'
    old.write_bytes(b'prior output')

    def fail(*args, **kwargs):
        if failure == 'nonzero':
            raise subprocess.CalledProcessError(1, args[0])
        if failure == 'interrupt':
            raise KeyboardInterrupt
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(workflows.subprocess, 'run', fail)
    with pytest.raises((WorkflowError, KeyboardInterrupt)):
        run_workflow('full', video, root=project)
    assert old.read_bytes() == b'prior output'
    assert not list((project/'data/midi').glob('.v2m-*'))
    assert not list((project/'data/annotations').iterdir())


def test_declining_output_replacement_changes_nothing(project, midi):
    old = project/'data/annotations/song with spaces.json'
    old.write_bytes(b'previous')
    def decline(paths):
        assert old in paths
        raise workflows.WorkflowCancelled('Cancelled')
    with pytest.raises(workflows.WorkflowCancelled):
        run_workflow('midi', midi, root=project, confirm=decline)
    assert old.read_bytes() == b'previous'
    assert list(old.parent.iterdir()) == [old]


def test_missing_video_dependencies_explain_install_command(project, monkeypatch):
    source = project/'data/videos/input.mp4'
    source.touch()
    monkeypatch.setattr(workflows.importlib.util, 'find_spec', lambda name: None)
    with pytest.raises(WorkflowError, match='pip install'):
        run_workflow('video', source, root=project)


def test_download_uses_reported_final_path_and_preserves_existing_video(project, monkeypatch):
    existing = project/'data/videos/a title.mkv'
    existing.write_bytes(b'old video')
    monkeypatch.setattr(workflows.importlib.util, 'find_spec', lambda name: object())
    monkeypatch.setattr(workflows.shutil, 'which', lambda name: '/tools/ffmpeg')
    def download(command, **kwargs):
        assert command[1:3] == ['-m', 'yt_dlp']
        assert '--no-playlist' in command
        folder = Path(command[command.index('--paths')+1].removeprefix('home:'))
        output = folder/'a title.mkv'
        output.write_bytes(b'new video')
        return SimpleNamespace(stdout=str(output)+'\r\n', returncode=0)
    monkeypatch.setattr(workflows.subprocess, 'run', download)
    result = workflows.download_video('https://youtu.be/abc', project)
    assert result.parent == existing.parent
    assert result != existing
    assert result.read_bytes() == b'new video'
    assert existing.read_bytes() == b'old video'
    assert not list(existing.parent.glob('.download-*'))


def test_missing_ffmpeg_is_reported_before_download(project, monkeypatch):
    monkeypatch.setattr(workflows.importlib.util, 'find_spec', lambda name: object())
    monkeypatch.setattr(workflows.shutil, 'which', lambda name: None)
    with pytest.raises(WorkflowError, match='FFmpeg'):
        workflows.download_video('https://youtu.be/abc', project)


def test_download_unicode_path_survives_non_utf8_parent_environment(project, monkeypatch):
    monkeypatch.setattr(workflows.importlib.util, 'find_spec', lambda name: object())
    monkeypatch.setattr(workflows.shutil, 'which', lambda name: '/tools/ffmpeg')
    monkeypatch.setenv('PYTHONIOENCODING', 'ascii')
    (project/'yt_dlp.py').write_text(
        'from pathlib import Path\nimport sys\n'
        'folder=Path(sys.argv[sys.argv.index("--paths")+1][len("home:"):])\n'
        'path=folder/"\\u4e50\\u66f2.mkv"\npath.write_bytes(b"video")\nprint(path)\n',
        encoding='utf-8',
    )
    result = workflows.download_video('https://youtu.be/abc', project)
    assert result.name == '\u4e50\u66f2.mkv'
    assert result.read_bytes() == b'video'


@pytest.mark.parametrize('mode', ['fail', 'no-path', 'missing', 'outside', 'empty'])
def test_download_failure_preserves_local_video_and_cleans_staging(project, monkeypatch, mode):
    original = project/'data/videos/existing.mkv'
    original.write_bytes(b'previous video')
    monkeypatch.setattr(workflows.importlib.util, 'find_spec', lambda name: object())
    monkeypatch.setattr(workflows.shutil, 'which', lambda name: '/tools/ffmpeg')
    def download(command, **kwargs):
        folder = Path(command[command.index('--paths')+1][len('home:'):])
        if mode == 'fail':
            (folder/'partial.mp4').write_bytes(b'partial')
            raise subprocess.CalledProcessError(1, command)
        output = original if mode == 'outside' else folder/'new.mkv'
        if mode == 'empty':
            output.touch()
        return SimpleNamespace(stdout='' if mode == 'no-path' else str(output)+'\n')
    monkeypatch.setattr(workflows.subprocess, 'run', download)
    with pytest.raises(WorkflowError):
        workflows.download_video('https://youtu.be/abc', project)
    assert original.read_bytes() == b'previous video'
    assert list(original.parent.iterdir()) == [original]
