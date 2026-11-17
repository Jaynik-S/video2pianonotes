"""Preserve accepted source-only intervals without requiring external media."""

import hashlib
import json
import re
from pathlib import Path

import pytest

from tools.benchmark_detection import load_reference, select_events
from video2midi.evaluation import NoteEvent, score_events


FIXTURES = Path(__file__).with_name('fixtures') / 'detection'
CASES = [
    ('agra', 50, 20, [8.05, 15.90], 101,
     '403766a054faf9607c8ab890c2ee808466a7c008c9eb2c373aeb6a178f9e680e'),
    ('lala', 56, 22, [39.98, 48.0], 87,
     'c3c3360c377062c84773c394d5c45d2bf0c3b2070cef2e754d7b69d6b110d841'),
]


@pytest.fixture(params=CASES, ids=lambda case: case[0])
def accepted_reference(request):
    case, count, pitch_count, window, endpoints, digest = request.param
    path = FIXTURES / f'{case}_heldout_reference.json'
    data, references, snapshots = load_reference(path)
    return case, count, pitch_count, window, endpoints, digest, path, data, references, snapshots


def test_accepted_bytes_source_binding_and_complete_coverage(accepted_reference):
    case, count, pitch_count, window, _, digest, path, data, references, snapshots = accepted_reference
    # Freeze all accepted metadata/artifact bindings as well as the event labels.
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    manifest = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))
    source = manifest['cases'][case]
    assert data['schema_version'] == 1
    assert data['source'] == case
    assert data['source_identity'] == source['source']
    assert data['fps'] == source['video']['fps']
    assert data['pitch_origin'] == {
        'first_pin_midi': 24, 'first_pin_name': 'C1', 'settings_octave': 2,
    }
    assert data['event_selection'] == {
        'kind': 'complete_windows', 'windows': [{'onset_window': window}],
    }
    assert len(references) == count
    assert len({event.pitch for event in references}) == pitch_count
    assert len({row['id'] for row in data['events']}) == count
    assert snapshots == []
    assert all(event.channel is None for event in references)
    tolerance = max(.05, 1 / data['fps'])
    for event in references:
        assert event.onset[0] - window[0] >= tolerance - 1e-12
        assert window[1] - event.onset[1] >= tolerance - 1e-12
    # Onset selection must not censor the releases of included attacks.
    assert max(event.offset[1] for event in references) > window[1]


def test_every_boundary_retains_source_pts_and_consistent_pixel_identity(accepted_reference):
    case, _, _, _, endpoint_count, _, _, data, _, _ = accepted_reference
    by_ordinal = {}
    for row in data['events']:
        provenance = row['provenance']
        assert provenance['id'] == row['id']
        assert provenance['pitch' if case == 'agra' else 'midi_pitch'] == row['pitch']
        for boundary in ('onset', 'offset'):
            if case == 'agra':
                frames = provenance[f'{boundary}_interval']
                seconds = provenance[f'{boundary}_seconds']
                pts_key, hash_key = 'pts_seconds', 'raw_bgr_sha256'
            else:
                frames = provenance[boundary]['endpoint_frames']
                seconds = provenance[boundary]['seconds']
                pts_key, hash_key = 'pts', 'bgr_sha256'
            assert seconds == row[boundary]
            assert len(frames) == 2
            assert frames[0]['ordinal'] < frames[1]['ordinal']
            assert [frame[pts_key] for frame in frames] == pytest.approx(row[boundary], rel=0, abs=1e-12)
            for frame in frames:
                assert isinstance(frame['ordinal'], int) and frame['ordinal'] >= 0
                assert re.fullmatch(r'[0-9a-f]{64}', frame[hash_key])
                identity = frame[pts_key], frame[hash_key]
                assert by_ordinal.setdefault(frame['ordinal'], identity) == identity
        if case == 'agra':
            assert re.fullmatch(r'[0-9a-f]{64}', provenance['boundary_artifact_sha256'])
            assert provenance['boundary_artifact']
            assert provenance['fullwidth_sheets']
        else:
            assert .1 - 1e-12 <= row['offset'][1] - row['offset'][0] <= .134 + 1e-12
    assert len(by_ordinal) == endpoint_count
    ordered = sorted(by_ordinal)
    assert all(by_ordinal[a][0] < by_ordinal[b][0] for a, b in zip(ordered, ordered[1:]))


def test_complete_windows_score_extra_pitches_and_exclude_outside_attacks(accepted_reference):
    _, count, _, window, _, _, _, data, references, _ = accepted_reference
    predictions = [NoteEvent(event.pitch, sum(event.onset) / 2, sum(event.offset) / 2)
                   for event in references]
    # This pitch is absent from both inventories, but still belongs in the denominator.
    predictions.append(NoteEvent(0, sum(window) / 2, sum(window) / 2 + .1))
    predictions.extend([NoteEvent(0, window[0] - .1, window[0] + .1),
                        NoteEvent(127, window[1] + .1, window[1] + .2)])
    selected, indices = select_events(predictions, data)
    assert indices == list(range(count + 1))
    assert max(event.end for event in selected[:-1]) > window[1]
    score = score_events(selected, references, fps=data['fps'])
    for metric in ('onset', 'offset'):
        assert (score[metric]['tp'], score[metric]['fp'], score[metric]['fn']) == (count, 1, 0)


@pytest.mark.parametrize('case,earlier_reference', [
    ('agra', 'agra_reference.json'),
    ('agra', 'agra_phrase_reference.json'),
    ('lala', 'lala_reference.json'),
])
def test_separated_windows_do_not_overlap_earlier_same_case_coverage(case, earlier_reference):
    data, _, _ = load_reference(FIXTURES / f'{case}_heldout_reference.json')
    earlier, _, _ = load_reference(FIXTURES / earlier_reference)
    for current in data['event_selection']['windows']:
        start, end = current['onset_window']
        for previous in earlier['event_selection']['windows']:
            previous_start, previous_end = previous['onset_window']
            assert previous_end < start or end < previous_start, earlier_reference
