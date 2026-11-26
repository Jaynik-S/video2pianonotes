"""Exercise benchmark I/O boundaries and real MIDI/video runner paths."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import threading

import mido
import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'tools' / 'benchmark_detection.py'


def midi(path, pitch=60):
    result = mido.MidiFile()
    track = mido.MidiTrack()
    result.tracks.append(track)
    track.extend([mido.Message('note_on', note=pitch, velocity=100, channel=2, time=960),
                  mido.Message('note_off', note=pitch, channel=2, time=960)])
    result.save(path)


@pytest.fixture
def inputs(tmp_path):
    prediction, reference = tmp_path / 'prediction.mid', tmp_path / 'reference.json'
    midi(prediction)
    reference.write_text(json.dumps({'fps': 30, 'pitch_origin': {'first_pin_midi': 24},
        'coverage': 'Synthetic complete event and snapshot reference.',
        'events': [{'pitch': 60, 'onset': [1., 1.], 'offset': [2., 2.], 'channel': 2}],
        'snapshots': [{'time': 1.5, 'pitches': [60], 'frame': 45}]}))
    return prediction, reference


def run(*arguments):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], cwd=ROOT,
                          capture_output=True, text=True)


def test_existing_midi_scores_and_records_provenance(inputs, tmp_path):
    assert SCRIPT.is_file(), 'The reusable benchmark CLI is missing'
    prediction, reference = inputs
    output = tmp_path / 'results'
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode == 0, result.stderr
    report = json.loads((output / 'report.json').read_text())
    assert report['events']['onset']['f1'] == report['snapshots']['activity']['f1'] == 1
    assert report['events']['channel']['accuracy'] == 1
    assert report['run']['mode'] == 'legacy'
    assert report['run']['prediction']['sha256']
    assert report['run']['revision']
    assert report['run']['environment']['python']
    assert report['run']['elapsed_seconds'] >= 0
    assert not any(name.startswith('PySide6') for name in report['run']['loaded_gui_modules'])


@pytest.mark.parametrize('second_offset', [None, [2.95, 3.05]], ids=['onset-only', 'mixed-bounds'])
def test_existing_midi_scores_partial_references(inputs, tmp_path, second_offset):
    prediction, reference = inputs
    data = mido.MidiFile()
    data.tracks.append(mido.MidiTrack([
        mido.Message('note_on', note=60, velocity=100, channel=2, time=960),
        mido.Message('note_off', note=60, channel=2, time=480),
        mido.Message('note_on', note=62, velocity=100, channel=3, time=480),
        mido.Message('note_on', note=72, velocity=100),
        mido.Message('note_off', note=72, time=960),
        mido.Message('note_off', note=62, channel=3),
    ]))
    data.save(prediction)
    selection = {'kind': 'complete_windows', 'windows': [{'onset_window': [.9, 2.6]}]}
    reference.write_text(json.dumps({
        'fps': 30, 'pitch_origin': {'first_pin_midi': 24}, 'coverage': 'Synthetic all-pitch attacks.',
        'event_selection': selection, 'provenance': {'source': 'Synthetic'},
        'events': [{'pitch': 60, 'onset': [1., 1.01], 'channel': 2},
                   {'pitch': 62, 'onset': [1.96, 1.97], 'offset': second_offset},
                   {'pitch': 64, 'onset': [2.5, 2.5], 'offset': None}],
    }))
    original_inputs = {path: path.read_bytes() for path in (prediction, reference)}
    output = tmp_path / 'results'
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode == 0, result.stderr
    assert set(output.iterdir()) == {output / 'report.json'}
    report = json.loads((output / 'report.json').read_text())
    events = report['events']
    assert events['onset'] == {'tp': 2, 'fp': 1, 'fn': 1, 'precision': 2 / 3, 'recall': 2 / 3, 'f1': 2 / 3}
    assert events['one_frame_onset'] == events['onset']
    assert [row['onset_error_seconds'] for row in events['matches']] == pytest.approx([0., .03])
    assert events['onset_error_seconds']['absolute_max'] == pytest.approx(.03)
    assert events['unmatched_predictions'] == [2]
    assert events['unmatched_references'] == [2]
    for key in ('offset', 'offset_matches', 'offset_error_seconds', 'duration_error_seconds', 'repetitions'):
        assert events[key] is None
    known_count = int(second_offset is not None)
    assert events['boundary_coverage'] == {'onset': 3, 'offset_known': known_count, 'offset_unknown': 3 - known_count}
    assert 'unknown' in events['policy']['offset'] and 'unscored' in events['policy']['offset'].lower()
    assert events['matches'][0]['offset_error_seconds'] is None
    assert events['matches'][1]['offset_error_seconds'] == (0. if known_count else None)
    assert report['coverage']['provenance'] == {'source': 'Synthetic'}
    assert report['coverage']['event_selection'] == selection
    assert report['coverage']['included_prediction_indices'] == [0, 1, 2]
    assert report['coverage']['pitch_origin_contract']['profile_first_pin_midi'] is None
    assert report['run']['operation'] == 'score-existing-midi'
    assert report['run']['prediction_events_sha256'] == hashlib.sha256(
        b'[[60,1.0,1.5,2],[62,2.0,3.0,3],[72,2.0,3.0,0]]').hexdigest()
    assert report['run']['generated_outputs'] == []
    for role, path in [('prediction', prediction), ('reference', reference)]:
        before = original_inputs[path]
        assert path.read_bytes() == before
        assert report['run'][role] == {'path': str(path.resolve()), 'sha256': hashlib.sha256(before).hexdigest(),
                                       'bytes': len(before)}


def test_existing_report_is_never_overwritten(inputs, tmp_path):
    assert SCRIPT.is_file(), 'The reusable benchmark CLI is missing'
    prediction, reference = inputs
    output = tmp_path / 'results'
    output.mkdir()
    report = output / 'report.json'
    report.write_text('protected')
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode != 0
    assert report.read_text() == 'protected'


def test_existing_empty_output_directory_is_rejected(inputs, tmp_path):
    prediction, reference = inputs
    output = tmp_path / 'results'
    output.mkdir()
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode != 0
    assert list(output.iterdir()) == []


@pytest.mark.parametrize('onset_only', [False, True])
def test_output_input_collision_fails_before_write(tmp_path, inputs, onset_only):
    assert SCRIPT.is_file(), 'The reusable benchmark CLI is missing'
    prediction, reference = inputs
    if onset_only:
        data = json.loads(reference.read_text())
        data['events'][0]['offset'] = None
        reference.write_text(json.dumps(data))
    collision = tmp_path / 'report.json'
    collision.write_bytes(prediction.read_bytes())
    before = collision.read_bytes()
    result = run('--predicted-midi', collision, '--reference', reference, '--output-dir', tmp_path)
    assert result.returncode != 0
    assert 'collides with input/reference' in result.stderr
    assert collision.read_bytes() == before


@pytest.mark.parametrize('role,name', [('source', 'prediction.mid'), ('settings', 'prediction_channel_3.mid'),
                                      ('reference', 'report.json')])
def test_conversion_outputs_cannot_collide_with_any_input(inputs, tmp_path, role, name):
    prediction, reference = inputs
    source, settings = tmp_path / 'source.avi', tmp_path / 'profile.ini'
    source.write_bytes(b'not decoded before collision checks')
    settings.write_text('[options]\noctave=5\n')
    paths = {'source': source, 'settings': settings, 'reference': reference}
    output = tmp_path / 'results'
    output.mkdir()
    collision = output / name
    collision.write_bytes(paths[role].read_bytes())
    paths[role] = collision
    before = collision.read_bytes()
    result = run('--source', paths['source'], '--settings', paths['settings'], '--reference', paths['reference'],
                 '--output-dir', output)
    assert result.returncode != 0
    assert 'collides with input/reference' in result.stderr
    assert collision.read_bytes() == before


@pytest.fixture
def tiny_conversion_inputs(tmp_path):
    assert SCRIPT.is_file(), 'The reusable benchmark CLI is missing'
    cv2 = pytest.importorskip('cv2')
    np = pytest.importorskip('numpy')
    from video2midi.prefs import VideoSettings
    from video2midi.settings import save_settings
    source, settings = tmp_path / 'tiny.avi', tmp_path / 'tiny.ini'
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*'FFV1'), 20, (64, 64))
    assert writer.isOpened()
    for frame in range(20):
        image = np.zeros((64, 64, 3), dtype=np.uint8)
        if 4 <= frame < 10:
            image[32, 12] = (50, 200, 100)
        writer.write(image)
    writer.release()
    save_settings(settings, VideoSettings(octave=5, startframe=0, keys_pos_cnt=1, keys_pos=[[12, 32]],
        xoffset_whitekeys=0, yoffset_whitekeys=0, keyp_colors=[[100, 200, 50]],
        keyp_colors_channel=[2], keyp_delta=20, minimal_duration=.01))
    reference = tmp_path / 'reference.json'
    reference.write_text(json.dumps({'fps': 20, 'pitch_origin': {'first_pin_midi': 60},
        'coverage': 'Synthetic complete single event.',
        'events': [{'pitch': 60, 'onset': [.2, .2], 'offset': [.5, .5], 'channel': 2}], 'snapshots': []}))
    return source, settings, reference


def test_real_headless_conversion_smoke(tmp_path, tiny_conversion_inputs):
    source, settings, reference = tiny_conversion_inputs
    output = tmp_path / 'results'
    result = run('--source', source, '--settings', settings, '--reference', reference, '--output-dir', output)
    assert result.returncode == 0, result.stderr
    report = json.loads((output / 'report.json').read_text())
    assert report['events']['onset']['f1'] == report['events']['offset']['f1'] == 1
    assert (output / 'prediction.mid').is_file()


def test_losing_interleaved_run_cannot_modify_winner_midi_or_report(tmp_path, tiny_conversion_inputs, monkeypatch):
    spec = importlib.util.spec_from_file_location('benchmark_detection', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source, settings, reference = tiny_conversion_inputs
    output = tmp_path / 'contended-output'
    barrier, winner_done = threading.Barrier(2), threading.Event()
    original_preflight = module.protect_outputs

    def synchronized_preflight(destinations, inputs):
        original_preflight(destinations, inputs)
        barrier.wait(timeout=10)
        if threading.current_thread().name == 'benchmark-loser':
            assert winner_done.wait(timeout=10), 'Winner did not finish before losing invocation resumed'

    monkeypatch.setattr(module, 'protect_outputs', synchronized_preflight)
    results, winner_bytes = {}, {}

    def invoke(name, octave):
        try:
            args = module.arguments(['--source', str(source), '--settings', str(settings), '--reference', str(reference),
                                     '--octave', str(octave), '--output-dir', str(output)])
            results[name] = module.benchmark(args)
            if name == 'winner':
                winner_bytes['midi'] = (output / 'prediction.mid').read_bytes()
                winner_bytes['report'] = (output / 'report.json').read_bytes()
        except Exception as exc:
            results[name] = exc
        finally:
            if name == 'winner':
                winner_done.set()

    threads = [threading.Thread(target=invoke, args=('winner', 5), name='benchmark-winner'),
               threading.Thread(target=invoke, args=('loser', 6), name='benchmark-loser')]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive(), 'Controlled benchmark interleaving timed out'
    assert results['winner'] == output / 'report.json'
    assert isinstance(results['loser'], FileExistsError)
    assert (output / 'prediction.mid').read_bytes() == winner_bytes['midi']
    assert (output / 'report.json').read_bytes() == winner_bytes['report']
    report = json.loads(winner_bytes['report'])
    assert report['run']['prediction']['sha256'] == module.sha256(output / 'prediction.mid')
    assert {note.pitch for note in module.read_midi(output / 'prediction.mid')} == {60}


def test_frozen_seed_manifest_has_only_audited_reference_coverage():
    folder = ROOT / 'video2midi/tests/fixtures/detection'
    assert (folder / 'manifest.json').is_file(), 'The frozen benchmark manifest is missing'
    manifest = json.loads((folder / 'manifest.json').read_text())
    assert set(manifest['cases']) == {'lala', 'agra', 'grenade'}
    total = 0
    for name in ('lala', 'agra'):
        case = manifest['cases'][name]
        assert all(len(case[role]['sha256']) == 64 for role in ('source', 'settings', 'legacy_midi'))
        reference = json.loads((folder / case['reference']).read_text())
        assert reference['pitch_origin']['first_pin_midi'] == 24
        total += len(reference['snapshots'])
    assert total == 12
    assert manifest['cases']['grenade']['reference'] is None


def test_audited_seek_labels_retain_correct_decoded_frame_and_pts():
    folder = ROOT / 'video2midi/tests/fixtures/detection'
    data = json.loads((folder / 'agra_reference.json').read_text())
    first = data['snapshots'][0]
    assert first['audit_requested_frame'] == 75
    assert first['decoded_frame'] == 76
    assert first['time'] == pytest.approx(2.512058253724364)
    assert first['audit_nominal_time'] == pytest.approx(2.502267895437314)
    assert len(first['decoded_frame_bgr_sha256']) == 64
    event = data['events'][0]
    assert event['onset_frame_interval'] == [79, 81]
    assert event['offset_frame_interval'] == [85, 87]
    assert event['onset'] == pytest.approx([2.612265348386666, 2.679070078161534])
    spec = importlib.util.spec_from_file_location('benchmark_detection', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _, _, snapshots = module.load_reference(folder / 'agra_reference.json')
    assert snapshots[0].frame == 76


def test_target_only_coverage_records_exclusions_and_wrong_octave_misses(inputs, tmp_path):
    prediction, reference = inputs
    midi(prediction, pitch=72)
    data = json.loads(reference.read_text())
    data['event_selection'] = {'kind': 'target_only', 'windows': [{'pitch': 60, 'onset_window': [.9, 1.1]}]}
    reference.write_text(json.dumps(data))
    output = tmp_path / 'results'
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode == 0, result.stderr
    report = json.loads((output / 'report.json').read_text())
    assert report['coverage']['excluded_prediction_count'] == 1
    assert report['events']['onset']['recall'] == 0
    assert report['snapshots']['activity']['f1'] == 0


def test_complete_window_counts_other_pitch_false_onsets_and_excludes_outside(inputs, tmp_path):
    prediction, reference = inputs
    data = mido.MidiFile(prediction)
    for pitch, start_ticks in [(72, 960), (73, 3840)]:
        data.tracks.append(mido.MidiTrack([
            mido.Message('note_on', note=pitch, velocity=100, time=start_ticks),
            mido.Message('note_off', note=pitch, time=960),
        ]))
    data.type = 1
    data.save(prediction)
    labels = json.loads(reference.read_text())
    labels['event_selection'] = {'kind': 'complete_windows', 'windows': [{'onset_window': [.9, 2.1]}]}
    reference.write_text(json.dumps(labels))
    output = tmp_path / 'results'
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode == 0, result.stderr
    report = json.loads((output / 'report.json').read_text())
    assert report['events']['onset']['tp'] == report['events']['onset']['fp'] == 1
    assert report['events']['onset']['recall'] == 1
    assert report['coverage']['excluded_prediction_count'] == 1
    assert report['coverage']['included_prediction_indices'] == [0, 1]


def test_lala_phrase_has_independent_bounded_events_and_keeps_snapshots():
    labels = json.loads((ROOT / 'video2midi/tests/fixtures/detection/lala_reference.json').read_text())
    assert len(labels['events']) == len(labels['snapshots']) == 7
    assert labels['event_selection'] == {'kind': 'complete_windows', 'windows': [{'onset_window': [3.15, 9.25]}]}
    assert labels['events'][0]['onset'] == [3.27, 3.303]
    assert labels['provenance']['phrase_reference']['review'] == 'Single-reviewer manual frame-by-frame inspection'


def test_black_key_chord_reference_preserves_independent_release_disagreement():
    labels = json.loads((ROOT / 'video2midi/tests/fixtures/detection/agra_reference.json').read_text())
    events = {row['pitch']: row for row in labels['events']}
    assert set(events) == {65, 73, 82}
    assert events[73]['onset_frame_interval'] == events[82]['onset_frame_interval'] == [180, 181]
    assert events[73]['offset_frame_interval'] == [184, 187]
    assert events[82]['offset_frame_interval'] == [186, 188]
    assert events[73]['offset'] == pytest.approx([6.119446856837464, 6.219653951499767])
    evidence = labels['provenance']['black_key_chord']
    assert evidence['reviewers'] == 2
    assert evidence['db5_release_review_frames'] == [[184, 186], [186, 187]]
    assert evidence['release_resolution'] == 'Conservative union; no exact release frame is claimed.'
    assert len(evidence['review_report']['sha256']) == 64
    assert len(labels['snapshots']) == 5
    assert {row['pitch'] for row in labels['event_selection']['windows']} == set(events)


@pytest.mark.parametrize('change', [
    {'fps': '30'}, {'fps': -1}, {'fps': float('nan')},
    {'events': [{'pitch': 60, 'onset': [1., 2.], 'offset': [.5, 1.]}]},
    {'snapshots': [{'time': 1., 'pitches': [128]}]},
    {'event_selection': {'kind': 'target_only', 'windows': [{'pitch': 60, 'onset_window': [3., 1.]}]}},
    {'event_selection': {'kind': 'target_only', 'windows': []}},
    {'event_selection': {'kind': 'target_only', 'windows': [{'pitch': 60, 'onset_window': [3., 4.]}]}},
    {'event_selection': 'invalid'},
    {'event_selection': {'kind': 'target_only', 'windows': [{'pitch': 60, 'onset_window': [1.]}]}},
    {'events': {}},
])
def test_malformed_references_do_not_create_output(inputs, tmp_path, change):
    prediction, reference = inputs
    data = json.loads(reference.read_text())
    data.update(change)
    reference.write_text(json.dumps(data))
    output = tmp_path / 'results'
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode != 0
    assert not output.exists()
    assert result.stderr.startswith('Benchmark failed:')


def test_midi_reader_retains_actual_channel_tempo_and_fifo_overlap(tmp_path):
    spec = importlib.util.spec_from_file_location('benchmark_detection', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path / 'overlap.mid'
    data = mido.MidiFile()
    data.tracks.append(mido.MidiTrack([
        mido.MetaMessage('set_tempo', tempo=1000000),
        mido.Message('note_on', note=60, channel=7, velocity=100, time=480),
        mido.Message('note_on', note=60, channel=7, velocity=100, time=480),
        mido.Message('note_off', note=60, channel=7, time=480),
        mido.Message('note_off', note=60, channel=7, time=480),
    ]))
    data.save(path)
    notes = module.read_midi(path)
    assert [(note.start, note.end, note.channel) for note in notes] == [(1., 3., 7), (2., 4., 7)]


@pytest.mark.parametrize('messages', [
    [mido.Message('note_on', note=60, velocity=100)],
    [mido.Message('note_off', note=60)],
    [mido.Message('note_on', note=60, velocity=100), mido.Message('note_off', note=60)],
])
def test_invalid_midi_boundaries_do_not_create_output(inputs, tmp_path, messages):
    prediction, reference = inputs
    data = mido.MidiFile()
    data.tracks.append(mido.MidiTrack(messages))
    data.save(prediction)
    output = tmp_path / 'results'
    result = run('--predicted-midi', prediction, '--reference', reference, '--output-dir', output)
    assert result.returncode != 0
    assert not output.exists()


def test_existing_midi_octave_override_is_rejected(inputs, tmp_path):
    prediction, reference = inputs
    result = run('--predicted-midi', prediction, '--reference', reference, '--octave', 2,
                 '--output-dir', tmp_path / 'results')
    assert result.returncode != 0
    assert '--octave only sets conversion settings' in result.stderr


def test_explicit_wrong_profile_origin_is_flagged_without_transposing(inputs, tmp_path):
    from video2midi.prefs import VideoSettings
    from video2midi.settings import save_settings
    prediction, reference = inputs
    settings = tmp_path / 'profile.ini'
    save_settings(settings, VideoSettings(octave=3))
    output = tmp_path / 'results'
    result = run('--predicted-midi', prediction, '--settings', settings, '--reference', reference, '--output-dir', output)
    assert result.returncode == 0, result.stderr
    report = json.loads((output / 'report.json').read_text())
    assert report['coverage']['pitch_origin_contract']['matches'] is False
    assert report['coverage']['pitch_origin_contract']['accuracy_eligible'] is False
    assert report['events']['onset']['f1'] == 1  # Raw exact pitches remain diagnostic, never silently shifted.
