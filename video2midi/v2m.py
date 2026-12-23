#!/usr/bin/env python3
"""Launch the native calibration GUI without application side effects on import."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parent
DATA_DIR = REPO_ROOT / 'data'
DEFAULT_CONFIG_PATH = MODULE_DIR / '.v2m.ini'
DEFAULT_MIDI_DIR = DATA_DIR / 'midi'


def _parse_octave(raw: str) -> int | str:
    value = raw.strip().lower()
    if value == 'auto':
        return 'auto'
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("octave must be an integer in 0..7 or 'auto'") from exc
    if not 0 <= parsed <= 7:
        raise argparse.ArgumentTypeError("octave must be an integer in 0..7 or 'auto'")
    return parsed


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Convert a piano video into MIDI using the Qt calibration GUI.')
    parser.add_argument('input', nargs='?', help='Video file path; omit to open the desktop workspace')
    parser.add_argument('--output-midi', dest='output_midi', help='Path to the output MIDI file')
    parser.add_argument('--config', dest='config_path', help='Path to the shared .ini config file')
    parser.add_argument('--octave', type=_parse_octave, help='Override base octave (0-7) or "auto"')
    return parser.parse_args(argv)


def default_output_path(path: str) -> str:
    return str(DEFAULT_MIDI_DIR / (Path(path).stem + '.mid'))


def resolve_config_path(cli_config: str | None, video_path: str | None = None) -> str:
    if cli_config:
        return cli_config
    if video_path:
        from video2midi.settings import find_video_config
        found = find_video_config(video_path)
        if found is not None:
            return str(found)
    if DEFAULT_CONFIG_PATH.exists():
        return str(DEFAULT_CONFIG_PATH)
    if Path('v2m.ini').exists():
        return 'v2m.ini'
    return str(Path.home() / '.v2m.ini')


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.input and not Path(args.input).is_file():
        print(f'Video file does not exist: {args.input}', file=sys.stderr)
        return 1
    try:
        from video2midi.gui.app import run
        return run(args.input, resolve_config_path(args.config_path, args.input), args.output_midi,
                   octave_override=args.octave)
    except ImportError as exc:
        print(f'Video GUI dependency could not be loaded: {exc}\n'
              f'Install requirements with this Python: "{sys.executable}" -m pip install -r "{REPO_ROOT / "requirements.txt"}"', file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
