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
    assert result['json'].parent == project/'data/annotations/artifacts'
    assert result['ascii'].parent == project/'data/annotations/artifacts'
    assert result['html'].parent == project/'data/annotations'
    payload = json.loads(result['json'].read_text())
    assert [(n['pitch_midi'], n['start_sec'], n['end_sec'], n['hand']) for n in payload['notes']] == [
        (48, .2, .5, 'LH'), (72, .2, .7, 'RH'),
    ]
    assert result['ascii'].read_text() == 'RH:|c|\nLH:|c| 0:00'
    assert 'background:#8e7cc3' in result['html'].read_text()


def test_json_only_and_json_render_workflows(project, midi):
    result = run_workflow('midi', midi, WorkflowOptions(formats=()), root=project)
    assert set(result) == {'json'}
    assert result['json'].parent == project/'data/annotations/artifacts'
    assert discover_inputs('json', project) == [result['json']]
    rendered = run_workflow('json', result['json'], WorkflowOptions(formats=('html',), stem='custom'), root=project)
    assert set(rendered) == {'html'}
    assert rendered['html'] == project/'data/annotations/custom.html'
    assert not (project/'data/annotations/artifacts/custom.txt').exists()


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


def test_video_workflow_loads_per_video_config_from_configs_subfolder(project, converter):
    video, calls = converter
    config = project/'data/videos/configs/input clip.mp4.ini'
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('[options]\n')
    run_workflow('video', video, root=project)
    cmd = calls[0][0]
    assert Path(cmd[cmd.index('--config')+1]) == config.resolve()


def test_declining_output_replacement_auto_increments_and_preserves_existing(project, midi):
    artifacts = project/'data/annotations/artifacts'
    artifacts.mkdir(parents=True, exist_ok=True)
    old = artifacts/'song with spaces.json'
    old.write_bytes(b'previous')
    seen = []

    def decline(paths):
        seen.append(paths)
        return False

    first = run_workflow('midi', midi, root=project, confirm=decline)
    assert seen and old in seen[0]
    assert old.read_bytes() == b'previous'
    assert first['json'] == artifacts/'song with spaces_1.json'
    assert first['ascii'] == artifacts/'song with spaces_1.txt'
    assert first['html'] == project/'data/annotations/song with spaces_1.html'
    assert all(p.is_file() for p in first.values())

    second = run_workflow('midi', midi, root=project, confirm=decline)
    assert second['json'] == artifacts/'song with spaces_2.json'
    assert second['ascii'] == artifacts/'song with spaces_2.txt'
    assert second['html'] == project/'data/annotations/song with spaces_2.html'


def test_declining_channel_midi_replacement_auto_increments(project, converter):
    video, _ = converter
    existing_channel = project/'data/midi/input clip_channel_1.mid'
    existing_channel.write_bytes(b'old channel')
    result = run_workflow('video', video, root=project, confirm=lambda paths: False)
    assert existing_channel.read_bytes() == b'old channel'
    assert result['channel_1'] == project/'data/midi/input clip_1_channel_1.mid'
    assert result['channel_1'].is_file()


def test_explicit_cancel_from_confirm_changes_nothing(project, midi):
    artifacts = project/'data/annotations/artifacts'
    artifacts.mkdir(parents=True, exist_ok=True)
    old = artifacts/'song with spaces.json'
    old.write_bytes(b'previous')
    def cancel(paths):
        assert old in paths
        raise workflows.WorkflowCancelled('Cancelled')
    with pytest.raises(workflows.WorkflowCancelled):
        run_workflow('midi', midi, root=project, confirm=cancel)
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


def test_annotations_directory_opens_once_for_full_and_html_runs(project, converter, midi, suppress_explorer):
    video, _ = converter
    # Full pipeline opens annotations once.
    suppress_explorer.clear()
    run_workflow('full', video, root=project)
    assert suppress_explorer == [project/'data/annotations']

    # Full pipeline without HTML still opens annotations once on completion.
    suppress_explorer.clear()
    run_workflow('full', video, WorkflowOptions(formats=('ascii',), stem='full_ascii'), root=project)
    assert suppress_explorer == [project/'data/annotations']

    # Video-only does not open annotations.
    suppress_explorer.clear()
    run_workflow('video', video, WorkflowOptions(stem='vid_only'), root=project)
    assert suppress_explorer == []

    # MIDI -> HTML (both) opens annotations once.
    suppress_explorer.clear()
    result = run_workflow('midi', midi, WorkflowOptions(stem='both_out'), root=project)
    assert suppress_explorer == [project/'data/annotations']

    # MIDI -> ASCII only does not open annotations.
    suppress_explorer.clear()
    run_workflow('midi', midi, WorkflowOptions(formats=('ascii',), stem='ascii_only'), root=project)
    assert suppress_explorer == []

    # JSON -> HTML opens annotations once.
    suppress_explorer.clear()
    run_workflow('json', result['json'], WorkflowOptions(formats=('html',), stem='html_only'), root=project)
    assert suppress_explorer == [project/'data/annotations']


def test_video_workflow_passes_base_octave_override(project, converter):
    video, calls = converter
    run_workflow('video', video, WorkflowOptions(base_octave=2), root=project)
    cmd = calls[0][0]
    assert cmd[cmd.index('--octave')+1] == '2'
    run_workflow('video', video, WorkflowOptions(base_octave='auto', stem='auto_vid'), root=project)
    cmd = calls[1][0]
    assert cmd[cmd.index('--octave')+1] == 'auto'
    with pytest.raises(ValueError, match='Base octave'):
        WorkflowOptions(base_octave=8)


def test_open_directory_cross_platform_and_graceful_failure(tmp_path, monkeypatch, capsys):
    from midi2annotations import file_output

    folder = tmp_path/'annotations'
    folder.mkdir()

    # Windows Explorer path
    started = []
    monkeypatch.setattr(file_output.sys, 'platform', 'win32')
    monkeypatch.setattr(file_output.os, 'startfile', started.append, raising=False)
    assert file_output.open_directory(folder) is True
    assert started == [str(folder.resolve())]

    # macOS Finder path
    popens = []
    monkeypatch.setattr(file_output.sys, 'platform', 'darwin')
    monkeypatch.setattr(file_output.subprocess, 'Popen', lambda cmd, **kw: popens.append(cmd))
    assert file_output.open_directory(folder) is True
    assert popens == [['open', str(folder.resolve())]]

    # Linux xdg-open path
    popens.clear()
    monkeypatch.setattr(file_output.sys, 'platform', 'linux')
    monkeypatch.setenv('DISPLAY', ':0')
    monkeypatch.setattr(file_output.shutil, 'which', lambda name: '/usr/bin/xdg-open')
    assert file_output.open_directory(folder) is True
    assert popens == [['/usr/bin/xdg-open', str(folder.resolve())]]

    # Linux headless environment warns gracefully without raising
    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.delenv('WAYLAND_DISPLAY', raising=False)
    assert file_output.open_directory(folder) is False
    assert 'Warning:' in capsys.readouterr().err

    # OS error warns gracefully without raising
    monkeypatch.setattr(file_output.sys, 'platform', 'win32')
    def boom(path):
        raise OSError('explorer unavailable')
    monkeypatch.setattr(file_output.os, 'startfile', boom, raising=False)
    assert file_output.open_directory(folder) is False
    assert 'explorer unavailable' in capsys.readouterr().err


def test_annotations_cli_opens_folder_only_when_html_written(project, midi, monkeypatch):
    from midi2annotations import main as ann_main

    opened = []
    monkeypatch.setattr(ann_main, 'open_directory', lambda path: opened.append(Path(path)) or True)
    json_path = project/'data/annotations/artifacts/cli_test.json'
    assert ann_main.main([str(midi), '--output', str(json_path)]) == 0
    assert opened == []

    ascii_path = project/'data/annotations/artifacts/cli_test.txt'
    assert ann_main.main([str(json_path), '--ascii', str(ascii_path)]) == 0
    assert opened == []

    html_path = project/'data/annotations/cli_test.html'
    assert ann_main.main([str(json_path), '--html', str(html_path)]) == 0
    assert opened == [html_path.parent.resolve()]
