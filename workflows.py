"""Orchestrate existing conversion stages without starting the video GUI on import."""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from midi2annotations.file_output import open_directory
from midi2annotations.note_schema import PipelineConfig
from midi2annotations.quantizer import RenderConfig
from video2midi.settings import find_video_config


ROOT = Path(__file__).resolve().parent
ANNOTATIONS_ARTIFACTS_SUBDIR = 'artifacts'
INPUTS = {
    'video': ('videos', ('.mp4', '.mkv', '.avi', '.webm', '.mpg', '.mpeg', '.mov', '.m4v')),
    'midi': ('midi', ('.mid', '.midi')),
    'json': (f'annotations/{ANNOTATIONS_ARTIFACTS_SUBDIR}', ('.json',)),
}


class WorkflowError(Exception):
    """An actionable input, dependency, or stage failure."""


class WorkflowCancelled(Exception):
    """The user declined to run or replace an output."""


@dataclass(frozen=True)
class WorkflowOptions:
    output_dir: Path | None = None
    midi_dir: Path | None = None
    stem: str | None = None
    video_config: Path | None = None
    base_octave: int | str | None = None
    formats: tuple[str, ...] = ('ascii', 'html')
    parse_config: PipelineConfig = field(default_factory=PipelineConfig)
    render_config: RenderConfig = field(default_factory=RenderConfig)

    def __post_init__(self):
        if not set(self.formats) <= {'ascii', 'html'}:
            raise ValueError('Output formats must be ascii and/or html')
        if self.stem is not None and (not self.stem.strip() or self.stem in {'.', '..'}
                                      or any(c in self.stem for c in '/\\\0')):
            raise ValueError('Output name must be a filename without directories')
        if self.base_octave is not None:
            if isinstance(self.base_octave, str):
                if self.base_octave.strip().lower() != 'auto':
                    raise ValueError("Base octave must be an integer in 0..7 or 'auto'")
            elif isinstance(self.base_octave, bool) or not isinstance(self.base_octave, int) or not 0 <= self.base_octave <= 7:
                raise ValueError("Base octave must be an integer in 0..7 or 'auto'")


def discover_inputs(kind: str, root: Path = ROOT) -> list[Path]:
    directory, extensions = INPUTS[kind]
    folder = root/'data'/directory
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.is_file() and not p.name.startswith('.')
                   and p.suffix.lower() in extensions), key=lambda p: p.name.casefold())


def is_youtube_url(value: str) -> bool:
    try:
        url = urlsplit(str(value))
        host = (url.hostname or '').lower()
        return url.scheme in {'http', 'https'} and (
            host in {'youtube.com', 'youtu.be'} or host.endswith('.youtube.com')
        )
    except ValueError:
        return False


def resolve_input(value: str | Path, kind: str, root: Path = ROOT) -> Path:
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1]
    path = Path(text).expanduser()
    directory, extensions = INPUTS[kind]
    if path.is_absolute():
        candidates = [path]
    elif len(path.parts) == 1 and not text.startswith(('./', '.\\')):
        candidates = [root/'data'/directory/path, path, root/path]
    else:
        candidates = [path, root/path, root/'data'/directory/path]
    if path.suffix.lower() not in extensions:
        candidates += [Path(str(p)+ext) for p in candidates[:] for ext in extensions]
    for candidate in candidates:
        if candidate.is_file():
            if candidate.suffix.lower() not in extensions:
                raise ValueError(f'Unsupported {kind} extension: {candidate.suffix}')
            return candidate.resolve()
    raise FileNotFoundError(f'No compatible {kind} file found: {text}')


def require_dependencies(*modules: str) -> None:
    missing = [name for name in modules if importlib.util.find_spec(name) is None]
    if missing:
        raise WorkflowError(
            f'Missing dependencies: {", ".join(missing)}. Install them in this Python environment:\n'
            f'  "{sys.executable}" -m pip install -r "{ROOT / "requirements.txt"}"'
        )


def download_video(url: str, root: Path = ROOT) -> Path:
    if not is_youtube_url(url):
        raise ValueError('Enter an HTTP(S) YouTube URL')
    require_dependencies('yt_dlp')
    if not shutil.which('ffmpeg'):
        raise WorkflowError('FFmpeg is required on PATH to save YouTube videos as MKV')
    folder = root/'data/videos'
    folder.mkdir(parents=True, exist_ok=True)
    print('\nDownloading YouTube video...')
    # Download in isolation: a title collision must not replace a local source video.
    with tempfile.TemporaryDirectory(prefix='.download-', dir=folder) as temporary:
        try:
            completed = subprocess.run(
                [sys.executable, '-m', 'yt_dlp', '--quiet', '--no-warnings', '--no-progress',
                 '--no-playlist', '--force-overwrites', '--paths', f'home:{temporary}',
                 '--output', '%(title)s.%(ext)s', '--recode-video', 'mkv',
                 '--print', 'after_move:filepath', url],
                cwd=root, stdout=subprocess.PIPE, encoding='utf-8', check=True,
                env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
            )
        except subprocess.CalledProcessError as exc:
            raise WorkflowError(f'YouTube download failed (exit {exc.returncode})') from exc
        paths = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        if len(paths) != 1:
            raise WorkflowError('The download did not report exactly one video file')
        downloaded = Path(paths[0]).resolve()
        if (downloaded.parent != Path(temporary).resolve() or not downloaded.is_file()
                or downloaded.stat().st_size == 0):
            raise WorkflowError('The download did not produce a usable video file')
        target = folder/downloaded.name
        index = 1
        while target.exists():
            target = folder/f'{downloaded.stem}_{index}{downloaded.suffix}'
            index += 1
        os.replace(downloaded, target)
    print(f'Downloaded: {target}')
    return target


def next_available_outputs(planned: dict[str, Path], stem: str,
                           protected: set[Path] = frozenset()) -> dict[str, Path]:
    """Append _1, _2, ... to stem until none of the planned outputs exist or collide with protected inputs."""
    index = 1
    while True:
        candidate_stem = f'{stem}_{index}'
        candidates = {
            key: path.with_name(f'{candidate_stem}{path.suffix}')
            for key, path in planned.items()
        }
        if not any(candidate.exists() or candidate in protected for candidate in candidates.values()):
            return candidates
        index += 1


def _convert_video(source, output, config, root, confirm, base_octave=None):
    if not config.is_file():
        raise FileNotFoundError(f'Video configuration file not found: {config}')
    output.parent.mkdir(parents=True, exist_ok=True)
    print('\nVideo -> MIDI: calibrate in the Qt workspace, then choose Export MIDI (Q).')
    with tempfile.TemporaryDirectory(prefix='.v2m-', dir=output.parent) as temporary:
        staged = Path(temporary)/output.name
        command = [sys.executable, '-m', 'video2midi.v2m', str(source),
                   '--output-midi', str(staged), '--config', str(config)]
        if base_octave is not None:
            command.extend(['--octave', str(base_octave).strip().lower()])
        try:
            subprocess.run(command, cwd=root, check=True)
        except subprocess.CalledProcessError as exc:
            raise WorkflowError(f'Video conversion was cancelled or failed (exit {exc.returncode})') from exc
        if not staged.is_file() or staged.stat().st_size == 0:
            raise WorkflowError('Video conversion produced no MIDI; previous outputs were preserved')
        channels = sorted(p for p in Path(temporary).iterdir()
                          if p.is_file() and p.stem.startswith(output.stem+'_channel_')
                          and p.suffix == output.suffix)
        channel_targets = [output.parent/p.name for p in channels]
        if confirm and any(target.exists() for target in channel_targets):
            if confirm(channel_targets) is False:
                index = 1
                while True:
                    candidate_targets = [
                        output.parent/f'{output.stem}_{index}{channel.name[len(output.stem):]}'
                        for channel in channels
                    ]
                    if not any(target.exists() for target in candidate_targets):
                        channel_targets = candidate_targets
                        break
                    index += 1
        results = {}
        for channel, target in zip(channels, channel_targets):
            os.replace(channel, target)
            results[channel.stem[len(output.stem)+1:]] = target
        os.replace(staged, output)
    return {'midi': output, **results}


def run_workflow(kind: str, source: str | Path, options: WorkflowOptions | None = None,
                 *, root: Path = ROOT, confirm=None) -> dict[str, Path]:
    if kind not in {'video', 'full', 'midi', 'json'}:
        raise ValueError(f'Unknown workflow: {kind}')
    root = Path(root).resolve()
    options = options or WorkflowOptions()
    if kind == 'json' and not options.formats:
        raise ValueError('JSON rendering requires ASCII and/or HTML output')
    if kind in {'video', 'full'}:
        require_dependencies('cv2', 'PySide6', 'midiutil')
    if kind in {'midi', 'full'}:
        require_dependencies('pretty_midi')
    input_kind = 'video' if kind == 'full' else kind
    if is_youtube_url(str(source)):
        if input_kind != 'video':
            raise ValueError('YouTube URLs are only supported for video workflows')
        path = download_video(str(source), root)
    else:
        path = resolve_input(source, input_kind, root)
    stem = options.stem or path.stem
    output_dir = Path(options.output_dir or root/'data'/('midi' if kind == 'video' else 'annotations')).expanduser().resolve()
    artifacts_dir = output_dir/ANNOTATIONS_ARTIFACTS_SUBDIR
    planned = {}
    if kind in {'full', 'video'}:
        midi_dir = output_dir if kind == 'video' else Path(options.midi_dir or root/'data/midi').expanduser().resolve()
        planned['midi'] = midi_dir/f'{stem}.mid'
    if kind in {'full', 'midi'}:
        planned['json'] = artifacts_dir/f'{stem}.json'
    if kind != 'video':
        for fmt in options.formats:
            if fmt == 'ascii':
                planned['ascii'] = artifacts_dir/f'{stem}.txt'
            else:
                planned['html'] = output_dir/f'{stem}.html'
    if path in planned.values():
        raise ValueError('An output path would replace the selected input file')
    if confirm and any(target.exists() for target in planned.values()):
        if confirm(list(planned.values())) is False:
            planned = next_available_outputs(planned, stem, protected={path})
    results = {}
    if kind in {'full', 'video'}:
        config = Path(options.video_config or find_video_config(path) or root/'video2midi/.v2m.ini').expanduser().resolve()
        results.update(_convert_video(path, planned['midi'], config, root, confirm, options.base_octave))
        path = results['midi']
    if kind in {'midi', 'full'}:
        from midi2annotations.main import run_pipeline
        from midi2annotations.midi_parser import MidiParserError
        print('\nMIDI -> note-event JSON...')
        try:
            payload = run_pipeline(path, planned['json'], options.parse_config)
        except MidiParserError as exc:
            raise WorkflowError(str(exc)) from exc
        print(f'Parsed {len(payload["notes"])} notes in {len(payload["groups"])} groups.')
        results['json'] = planned['json']
        path = planned['json']
    if kind != 'video' and options.formats:
        from midi2annotations.main import run_render_pipeline
        print('\nJSON -> ' + ' / '.join(fmt.upper() for fmt in options.formats) + '...')
        run_render_pipeline(path, planned.get('ascii'), planned.get('html'), options.render_config)
        results.update({fmt: planned[fmt] for fmt in options.formats})
    opened_dirs: set[Path] = set()
    if kind == 'full' or 'html' in results:
        target_dir = (results['html'].parent if 'html' in results else output_dir).resolve()
        if target_dir not in opened_dirs and target_dir.is_dir():
            opened_dirs.add(target_dir)
            open_directory(target_dir)
    return results
