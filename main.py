#!/usr/bin/env python3
"""Interactive launcher for Video-to-Piano-Notes and legacy command forwarding."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

from video2midi.settings import find_video_config, load_settings
from workflows import (
    ROOT, INPUTS, PipelineConfig, RenderConfig, WorkflowCancelled, WorkflowError,
    WorkflowOptions, discover_inputs, is_youtube_url, resolve_input, run_workflow,
)


MAIN_MENU = {
    '1': ('full', 'Full pipeline: video/URL -> piano annotations'),
    '2': ('video', 'Video/URL -> MIDI'),
    '3': ('midi', 'MIDI -> piano annotations'),
}
CONFIG_MENU = {
    **MAIN_MENU,
    '4': ('json', 'Note-event JSON -> ASCII/HTML'),
}


def ask(label, default=None):
    suffix = f' [{default}]' if default is not None else ''
    value = input(f'{label}{suffix}: ').strip()
    if value.lower() in {'q', 'quit'}:
        raise WorkflowCancelled('Cancelled.')
    return value if value else (str(default) if default is not None else '')


def yes_no(label, default=True):
    while True:
        value = ask(label+' (y/n)', 'y' if default else 'n').lower()
        if value in {'y', 'yes', 'n', 'no'}:
            return value in {'y', 'yes'}
        print('Enter y or n, or q to quit.')


def number(label, default, convert, validate):
    while True:
        try:
            value = convert(ask(label, default))
            validate(value)
            return value
        except ValueError as exc:
            print(f'Invalid value: {exc}')


def choose_input(kind, root):
    files = discover_inputs(kind, root)
    print(f'\nInputs in {root / "data" / INPUTS[kind][0]}:')
    for index, path in enumerate(files, 1):
        print(f'  {index}. {path.name}')
    if not files:
        print('  No compatible files found. You can enter a file path.')
    label = 'Select number or enter path'
    if kind == 'video':
        label += ' or YouTube URL'
    print('  0. Back to workflows (q quits)')
    while True:
        value = ask(label, '1' if len(files) == 1 else None)
        if value == '0':
            return None
        if value.isdecimal():
            index = int(value)
            if 1 <= index <= len(files):
                return files[index-1]
            print('Choose one of the listed numbers or enter a file path.')
            continue
        if kind == 'video' and is_youtube_url(value):
            return value
        try:
            if not value:
                raise ValueError('Enter a selection, path, or 0 to go back')
            return resolve_input(value, kind, root)
        except (ValueError, OSError) as exc:
            print(exc)


def configure(kind, source, root):
    options = WorkflowOptions()
    values = {}
    folder = root/'data'/('midi' if kind == 'video' else 'annotations')
    values['output_dir'] = Path(ask('Output directory', folder)).expanduser().resolve()
    local_stem = source.stem if isinstance(source, Path) else None
    values['stem'] = ask('Output name without extension (blank uses input/video title)', local_stem) or None
    if kind in {'full', 'video'}:
        default_config = (find_video_config(source) if isinstance(source, Path) else None) or root/'video2midi/.v2m.ini'
        video_config = Path(ask('Video configuration file', default_config)).expanduser().resolve()
        values['video_config'] = video_config
        octave_default = 'auto'
        try:
            loaded = load_settings(video_config)
            if not loaded.auto_octave:
                octave_default = str(loaded.octave)
        except (ValueError, OSError):
            pass

        def parse_octave(raw):
            text = raw.strip().lower()
            if text == 'auto':
                return 'auto'
            value = int(text)
            if not 0 <= value <= 7:
                raise ValueError('must be an integer in 0..7 or auto')
            return value

        octave_choice = number('Base octave (0-7, or auto)', octave_default, parse_octave, lambda _: None)
        if octave_choice != octave_default or octave_choice != 'auto':
            values['base_octave'] = octave_choice
        if kind == 'full':
            values['midi_dir'] = Path(ask('Intermediate MIDI directory', root/'data/midi')).expanduser().resolve()
    if kind != 'video':
        choices = {'both': ('ascii', 'html'), 'ascii': ('ascii',), 'html': ('html',)}
        if kind in {'midi', 'full'}:
            choices['json'] = ()
        while True:
            selected = ask('Outputs ('+'/'.join(choices)+')', 'both').lower()
            if selected in choices:
                values['formats'] = choices[selected]
                break
            print('Choose '+', '.join(choices)+'.')
    if kind in {'midi', 'full'}:
        defaults = options.parse_config
        tolerance = number('Chord grouping tolerance (seconds)', defaults.group_tolerance_sec, float,
                           lambda value: PipelineConfig(group_tolerance_sec=value))
        split = number('RH/LH split MIDI note', defaults.hand_split_midi, int,
                       lambda value: PipelineConfig(hand_split_midi=value))
        pretty = yes_no('Pretty-print JSON?', defaults.pretty_json)
        metadata = yes_no('Include JSON metadata?', defaults.include_metadata)
        values['parse_config'] = PipelineConfig(tolerance, split, pretty, metadata)
    if kind != 'video' and values.get('formats', options.formats):
        defaults = options.render_config
        step_default = 'auto' if defaults.time_step_sec is None else defaults.time_step_sec
        step = number(
            'Time step (seconds, or auto)',
            step_default,
            lambda raw: None if raw.lower() == 'auto' else float(raw),
            lambda value: RenderConfig(time_step_sec=value),
        )
        width = number('Columns per system', defaults.system_width, int,
                       lambda value: RenderConfig(system_width=value))
        values['render_config'] = RenderConfig(step, width)
    return WorkflowOptions(**values)


def confirm_outputs(paths):
    existing = list(dict.fromkeys(path for path in paths if path.exists()))
    if not existing:
        return True
    for path in existing:
        if not path.is_file():
            raise ValueError(f'Output path is not a file: {path}')
    print('\nExisting outputs:')
    for path in existing:
        print(f'  {path}')
    if yes_no('Replace these files? (n saves with a numbered suffix)', default=False):
        return True
    print('Keeping existing files; saving with a numbered suffix.')
    return False


def print_outputs(outputs):
    print('\nGenerated:')
    for path in outputs.values():
        print(f'  {path}')


def interactive(root, *, config_mode=False):
    menu = CONFIG_MENU if config_mode else MAIN_MENU
    header = '\nVideo-to-Piano-Notes (config mode)' if config_mode else '\nVideo-to-Piano-Notes'
    while True:
        print(header)
        for key, (_, label) in menu.items():
            print(f'  {key}. {label}')
        print('  0. Exit')
        choice = ask('Workflow', '1')
        if choice == '0':
            return 0
        if choice not in menu:
            print('Choose a listed workflow number.')
            continue
        kind = menu[choice][0]
        source = choose_input('video' if kind == 'full' else kind, root)
        if source is None:
            continue
        options = configure(kind, source, root) if config_mode else WorkflowOptions()
        outputs = run_workflow(kind, source, options, root=root, confirm=confirm_outputs)
        print_outputs(outputs)
        return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        # These forwarding routes retain every existing module CLI argument.
        if args and args[0] == 'video':
            return subprocess.run([sys.executable, '-m', 'video2midi.v2m', *args[1:]], cwd=ROOT).returncode
        if args and args[0] == 'annotations':
            from midi2annotations.main import main as annotations_main
            return annotations_main(args[1:])
        parser = argparse.ArgumentParser(
            description='Run without arguments for the streamlined interactive menu, or pass --config for advanced options.',
        )
        parser.add_argument(
            '--config',
            action='store_true',
            help='Show advanced workflow options and detailed configuration prompts',
        )
        commands = parser.add_subparsers(dest='workflow')
        full = commands.add_parser('full', help='Full pipeline from a local video or YouTube URL')
        full.add_argument('input', help='Video path, filename/stem in data/videos, or YouTube URL')
        full.add_argument(
            '--config',
            action='store_true',
            default=argparse.SUPPRESS,
            help='Prompt for detailed pipeline configuration before running',
        )
        commands.add_parser('video', help='Forward the existing video-to-MIDI CLI arguments')
        commands.add_parser('annotations', help='Forward the existing MIDI/JSON annotation CLI arguments')
        parsed = parser.parse_args(args)
        if parsed.workflow is None:
            return interactive(ROOT, config_mode=parsed.config)
        if parsed.config:
            source = parsed.input if is_youtube_url(parsed.input) else resolve_input(parsed.input, 'video', ROOT)
            options = configure('full', source, ROOT)
            outputs = run_workflow('full', source, options, root=ROOT, confirm=confirm_outputs)
        else:
            outputs = run_workflow('full', parsed.input, root=ROOT)
        print_outputs(outputs)
        return 0
    except WorkflowCancelled as exc:
        print(f'\n{exc}')
        return 0
    except EOFError:
        print('\nCancelled.')
        return 0
    except KeyboardInterrupt:
        print('\nInterrupted.')
        return 130
    except (WorkflowError, ValueError, OSError, ImportError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
