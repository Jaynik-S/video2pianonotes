#!/usr/bin/env python3
"""Run the public headless converter or evaluate an existing MIDI against labels."""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from video2midi.evaluation import ActivitySnapshot, NoteEvent, ReferenceEvent, score_events, score_snapshots

FIXTURES = ROOT / 'video2midi/tests/fixtures/detection'


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def identity(path):
    return {'path': str(Path(path).resolve()), 'sha256': sha256(path), 'bytes': Path(path).stat().st_size}


def read_midi(path):
    """Decode tempo-aware seconds and actual MIDI channels; FIFO same-note pairing.

    Sustain/controller interpretation is intentionally excluded: these are exported
    note events. Dangling notes, unmatched releases, and asynchronous type 2 files
    fail explicitly rather than silently fabricating boundaries.
    """
    import mido
    midi = mido.MidiFile(path)
    if midi.type == 2:
        raise ValueError('Asynchronous MIDI type 2 is not supported for an absolute source clock')
    active = defaultdict(deque)
    result, clock = [], 0.
    for message in midi:
        if message.time < 0:
            raise ValueError('MIDI delta time cannot be negative')
        clock += message.time
        if message.type == 'note_on' and message.velocity:
            active[(message.channel, message.note)].append(clock)
        elif message.type == 'note_off' or message.type == 'note_on' and not message.velocity:
            key = message.channel, message.note
            if not active[key]:
                raise ValueError(f'MIDI note-off without note-on: channel/pitch {key}')
            result.append(NoteEvent(message.note, active[key].popleft(), clock, message.channel))
    if any(active.values()):
        raise ValueError('MIDI contains unreleased notes')
    return sorted(result, key=lambda note: (note.start, note.pitch, note.end, note.channel))


def events_sha256(notes):
    """Canonical channel/pitch/start/end seconds, rounded to nine decimal places."""
    values = sorted((note.pitch, round(note.start, 9), round(note.end, 9), note.channel) for note in notes)
    return hashlib.sha256(json.dumps(values, separators=(',', ':')).encode('utf-8')).hexdigest()


def protect_outputs(outputs, inputs):
    """Reject existing destinations, symlink aliases, hard links, and input aliases."""
    inputs = [Path(path).resolve() for path in inputs if path is not None]
    for output in outputs:
        resolved = output.resolve()
        for source in inputs:
            if resolved == source or output.exists() and source.exists() and output.samefile(source):
                raise ValueError(f'Output collides with input/reference: {output}')
        if output.exists() or output.is_symlink():
            raise ValueError(f'Refusing to overwrite existing output: {output}')


def load_reference(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('Reference must be a JSON object')
    # Validate FPS even when no events have been labeled.
    score_events([], [], fps=data['fps'])
    if not isinstance(data['pitch_origin'], dict):
        raise ValueError('pitch_origin must be an object')
    origin = data['pitch_origin']['first_pin_midi']
    NoteEvent(origin, 0., 1.)
    if not isinstance(data.get('coverage'), str) or not data['coverage'].strip():
        raise ValueError('Reference requires an explicit coverage description')
    for name in ('events', 'snapshots'):
        rows = data.get(name, [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError(f'{name} must be a list of objects')
    events = [ReferenceEvent(row['pitch'], row['onset'], row.get('offset'), row.get('channel')) for row in data.get('events', [])]
    snapshots = [ActivitySnapshot(row['time'], row['pitches'], row.get('decoded_frame', row.get('frame')))
                 for row in data.get('snapshots', [])]
    selection = data.get('event_selection')
    if selection is not None:
        if not isinstance(selection, dict) or selection.get('kind') not in ('target_only', 'complete_windows'):
            raise ValueError('Event selection must be explicit target_only or complete_windows')
        target_only = selection['kind'] == 'target_only'
        if not isinstance(selection['windows'], list) or not selection['windows']:
            raise ValueError('Event selection requires nonempty windows')
        for window in selection['windows']:
            if not isinstance(window, dict) or not isinstance(window.get('onset_window'), list) or len(window['onset_window']) != 2:
                raise ValueError('Each event window requires two onset bounds')
            if not target_only and 'pitch' in window:
                raise ValueError('complete_windows cover all pitches and cannot restrict pitch')
            NoteEvent(window['pitch'] if target_only else 0, *window['onset_window'])
        tolerance = max(.05, 1. / data['fps'])
        for event in events:
            if not any((not target_only or window['pitch'] == event.pitch)
                       and window['onset_window'][0] <= event.onset[0] - tolerance + 1e-12
                       and window['onset_window'][1] >= event.onset[1] + tolerance - 1e-12
                       for window in selection['windows']):
                raise ValueError('Event windows must cover each reference onset interval plus onset tolerance')
    return data, events, snapshots


def select_events(notes, reference):
    selection = reference.get('event_selection')
    if selection is None:
        return notes, list(range(len(notes)))
    indices = [index for index, note in enumerate(notes)
               if any((selection['kind'] == 'complete_windows' or note.pitch == window['pitch'])
                      and window['onset_window'][0] <= note.start <= window['onset_window'][1]
                      for window in selection['windows'])]
    return [notes[index] for index in indices], indices


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('lala', 'agra', 'grenade'), help='Frozen local/audit identity; never downloads')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--predicted-midi', type=Path, help='Score an existing MIDI without modifying it')
    group.add_argument('--source', type=Path, help='Explicit video, including external grenade audit-copy location')
    parser.add_argument('--settings', type=Path, help='Explicit INI profile for conversion')
    parser.add_argument('--reference', type=Path, help='Independent JSON reference; case supplies its seed by default')
    parser.add_argument('--mode', choices=('legacy', 'adaptive'), help='Explicit detector override; default follows loaded profile')
    parser.add_argument('--octave', type=int, help='Explicit conversion pitch-origin override; never transposes a MIDI')
    parser.add_argument('--output-dir', type=Path, required=True, help='New unused directory reserved exclusively for this run')
    parser.add_argument('--compatibility', action='store_true', help='Compare local case against its archived legacy MIDI oracle')
    return parser.parse_args(argv)


def benchmark(args):
    started = time.perf_counter()
    started_at = datetime.now(timezone.utc).isoformat()
    manifest_path = FIXTURES / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if args.case else None
    case = manifest['cases'][args.case] if manifest else None
    source, settings_path, reference_path = args.source, args.settings, args.reference
    protected = [args.predicted_midi, source, settings_path, reference_path]
    checks = {}
    if case:
        protected.append(manifest_path)
        for role in ('source', 'settings', 'legacy_midi'):
            asset = case.get(role)
            if not asset:
                continue
            path = ROOT / asset['path'] if asset.get('path') else None
            if role == 'source':
                path = source or path
                source = path
            elif role == 'settings':
                settings_path = settings_path or path
            # Freeze original asset identities even when a different explicit
            # experimental settings profile is used for the conversion.
            if path is not None:
                protected.append(path)
                actual = identity(path)
                if actual['sha256'] != asset['sha256']:
                    raise ValueError(f'Frozen {args.case} {role} SHA-256 mismatch: {path}')
                checks[role] = actual
        if reference_path is None and case['reference'] is not None:
            reference_path = FIXTURES / case['reference']
        if args.case == 'grenade' and source is None:
            raise ValueError('grenade requires --source pointing to the exact external audit copy; no automatic download')
    if reference_path is None:
        raise ValueError('An independent --reference is required; grenade currently has no audited labels')
    reference_path = reference_path.resolve(strict=True)
    reference, references, snapshots = load_reference(reference_path)
    if not references and not snapshots:
        raise ValueError('Reference contains no labeled events or snapshots')
    if args.compatibility and (not case or not case.get('legacy_midi')):
        raise ValueError('--compatibility requires a local case with an archived legacy MIDI')
    if args.predicted_midi is not None and args.octave is not None:
        raise ValueError('--octave only sets conversion settings; existing MIDI is scored at its exact pitches')
    output = args.output_dir.resolve()
    report_path, generated = output / 'report.json', output / 'prediction.mid'
    destinations = [report_path]
    if args.predicted_midi is None:
        destinations += [generated] + [output / f'prediction_channel_{channel}.mid' for channel in range(1, 17)]
    protected += [source, settings_path, reference_path]
    protect_outputs(destinations, protected)
    options = None
    if settings_path is not None:
        settings_path = settings_path.resolve(strict=True)
        from video2midi.settings import load_settings
        options = load_settings(settings_path)
    mode = args.mode or getattr(options, 'detection_mode', 'legacy')
    if args.predicted_midi is None:
        if source is None or options is None:
            raise ValueError('Conversion requires explicit --source and --settings (or matched local --case)')
        source = source.resolve(strict=True)
        if hasattr(options, 'detection_mode'):
            options.detection_mode = mode
        elif mode != 'legacy':
            raise ValueError('This application revision supports legacy detection only')
        if args.octave is not None:
            options.octave = args.octave
        if options.debug:
            raise ValueError('Debug profiles write frames outside --output-dir; disable debug in the explicit profile')
    actual_origin = options.octave * 12 if options is not None else None
    expected_origin = reference['pitch_origin']['first_pin_midi']
    pitch_contract = {'expected_first_pin_midi': expected_origin, 'profile_first_pin_midi': actual_origin,
                      'matches': actual_origin == expected_origin if actual_origin is not None else None,
                      'accuracy_eligible': actual_origin == expected_origin if actual_origin is not None else None,
                      'policy': 'A conflicting explicit profile fails the accuracy pitch contract. Raw exact-pitch scores remain diagnostic. Existing MIDI without a profile is scored literally; its calibration provenance is unverified.'}
    # Parse all independent references and validate all I/O before creating output.
    notes = read_midi(args.predicted_midi) if args.predicted_midi is not None else None
    # Own the entire destination before the converter can replace any MIDI.
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise FileExistsError(f'Output directory must be new and unused: {output}') from exc
    conversion, generated_paths = None, []
    if notes is None:
        from video2midi.engine import ConversionRequest, convert_video
        result = convert_video(ConversionRequest(source, generated, options))
        if result.status not in ('saved', 'empty'):
            raise ValueError(f'Conversion did not complete: {result.status}: {result.message}')
        generated_paths = list(result.outputs)
        conversion = asdict(result)
        notes = read_midi(generated) if generated.exists() else []
    prediction = args.predicted_midi or (generated if generated.exists() else None)
    selected, indices = select_events(notes, reference)
    compatibility = None
    if args.compatibility:
        legacy_path = ROOT / case['legacy_midi']['path']
        legacy = read_midi(legacy_path)
        compatibility = {'oracle_role': 'Legacy compatibility only; not independent transcription truth.',
                         'byte_identical': prediction is not None and sha256(prediction) == case['legacy_midi']['sha256'],
                         'events_identical': events_sha256(notes) == events_sha256(legacy),
                         'expected_note_count': len(legacy), 'actual_note_count': len(notes),
                         'expected_events_sha256': events_sha256(legacy), 'actual_events_sha256': events_sha256(notes)}
    try:
        revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip())
    except (OSError, subprocess.CalledProcessError):
        revision, dirty = 'unavailable', None
    versions = {}
    for package in ('mido', 'numpy', 'opencv-python', 'MIDIUtil'):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    report = {'schema_version': 1,
              'run': {'started_at_utc': started_at, 'elapsed_seconds': time.perf_counter() - started,
                      'operation': 'score-existing-midi' if args.predicted_midi else 'convert-and-score',
                      'case': args.case, 'mode': mode,
                      'mode_provenance': 'Declared only for existing MIDI; applied to settings for conversion.',
                      'revision': revision, 'worktree_dirty': dirty,
                      'source': identity(source) if source else None,
                      'settings_file': identity(settings_path) if settings_path else None,
                      'settings': {key: value for key, value in asdict(options).items() if not key.startswith('_')} if options else None,
                      'explicit_octave_override': args.octave,
                      'prediction': identity(prediction) if prediction else None,
                      'prediction_events_sha256': events_sha256(notes), 'prediction_count': len(notes),
                      'generated_outputs': [identity(path) for path in generated_paths], 'conversion': conversion,
                      'reference': identity(reference_path), 'frozen_asset_checks': checks,
                      'environment': {'python': platform.python_version(), 'platform': platform.platform(), 'packages': versions},
                      'loaded_gui_modules': sorted(name for name in sys.modules if name.startswith(('PySide6', 'pygame', 'video2midi.gui')))},
              'coverage': {'description': reference['coverage'], 'pitch_origin': reference['pitch_origin'],
                           'pitch_origin_contract': pitch_contract,
                           'provenance': reference.get('provenance'), 'clock': reference.get('clock'),
                           'event_selection': reference.get('event_selection'),
                           'included_prediction_indices': indices if references else [],
                           'excluded_prediction_count': len(notes) - len(selected) if references else len(notes),
                           'event_reference_count': len(references), 'snapshot_count': len(snapshots),
                           'limits': reference.get('limits', 'Scores apply only to supplied labels and their declared coverage.')},
              'events': score_events(selected, references, fps=reference['fps']) if references else None,
              'snapshots': score_snapshots(notes, snapshots) if snapshots else None,
              'compatibility': compatibility}
    report['run']['elapsed_seconds'] = time.perf_counter() - started
    # Exclusive creation provides a final guard if another process created a report.
    with report_path.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2, default=str, allow_nan=False)
        stream.write('\n')
    return report_path


def main(argv=None):
    try:
        report = benchmark(arguments(argv))
    except (OSError, ValueError, KeyError, TypeError, EOFError) as exc:
        print(f'Benchmark failed: {exc}', file=sys.stderr)
        return 2
    print(report)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
