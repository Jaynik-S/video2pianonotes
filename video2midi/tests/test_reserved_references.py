"""Exercise the adopted source-only attacks through the benchmark interfaces."""

import json
import math
import re
from fractions import Fraction
from pathlib import Path

import pytest

from tools.benchmark_detection import load_reference, select_events
from video2midi.evaluation import NoteEvent, score_events


FIXTURES = Path(__file__).with_name('fixtures') / 'detection'
CASES = [
    ('agra_early', 'agra', 38, [[0, 7.85]]),
    ('agra_late', 'agra', 56, [[15.885, 23.15428552341506]]),
    ('lala_80_88', 'lala', 44, [[80.0, 88.0]]),
    ('grenade', 'grenade', 31, [[10.043366666666667, 10.844166666666666], [11.1111, 14.948266666666667]]),
]


@pytest.mark.parametrize('name,source,count,windows', CASES, ids=[row[0] for row in CASES])
def test_reserved_references_preserve_source_coverage_and_endpoints(name, source, count, windows):
    data, references, snapshots = load_reference(FIXTURES / f'{name}_reference.json')
    case = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))['cases'][source]
    assert data['schema_version'] == 1
    assert data['fps'] == case['video']['fps']
    assert data['pitch_origin'] == {'first_pin_midi': 24, 'first_pin_name': 'C1'}
    if source == 'grenade':
        assert data['source']['sha256'] == case['source']['sha256']
        assert data['source']['name'] == case['source']['audit_filename']
        assert data['source']['dimensions'] == [case['video']['width'], case['video']['height']]
        assert data['source_half_open_windows'] == windows
    else:
        assert data['source'] == case['source']
        assert data['settings_identity'] == case['settings']
        assert data['source_half_open_window'] == windows[0]
    assert data['event_selection'] == {
        'kind': 'complete_windows',
        'windows': [{'onset_window': [start, math.nextafter(end, -math.inf)]} for start, end in windows],
    }
    assert len(references) == len({row['id'] for row in data['events']}) == count
    assert snapshots == []

    ordinal_key, seconds_key, hash_keys = {
        'agra': ('ordinal', 'pts_s', ('bgr_sha256',)),
        'lala': ('ordinal_zero_based', 'pts_seconds', ('bgr_sha256',)),
        'grenade': ('ordinal', 'time', ('full_frame_bgr24_sha256', 'strip_bgr24_sha256')),
    }[source]
    by_ordinal = {}
    for row, event in zip(data['events'], references):
        assert row['offset'] is event.offset is None
        assert row['channel'] is event.channel is None
        assert row['offset_censored'] is True and row['offset_censor_reason']
        frames = row['onset_boundary_frames']
        assert tuple(frame[seconds_key] for frame in frames) == event.onset
        assert event.onset[0] < event.onset[1]
        assert 0 <= frames[0][ordinal_key] < frames[1][ordinal_key]
        if name == 'agra_early':
            assert frames == row['source_review']['reviewed_onset_source_endpoints']
        elif name == 'agra_late':
            annotation = row['source_annotation']
            assert frames == [annotation['onset_before'], annotation['onset_after']]
        elif source == 'lala':
            annotation = row['source_annotation']['onset']
            assert [frame[ordinal_key] for frame in frames] == annotation['endpoint_ordinals_zero_based']
            assert tuple(annotation['interval_seconds']) == event.onset
        else:
            for frame, endpoint in zip(frames, row['source_annotation']['onset_endpoints'], strict=True):
                assert {key: frame[key] for key in (ordinal_key, 'pts', *hash_keys)} == {
                    key: endpoint[key] for key in (ordinal_key, 'pts', *hash_keys)
                }
        for frame in frames:
            ordinal = frame[ordinal_key]
            assert isinstance(ordinal, int)
            hashes = tuple(frame[key] for key in hash_keys)
            assert all(re.fullmatch(r'[0-9a-f]{64}', digest) for digest in hashes)
            identity = (frame[seconds_key], *hashes)
            assert by_ordinal.setdefault(ordinal, identity) == identity
            if source == 'grenade':
                assert frame['pts'] == ordinal * 1001
                assert frame['time'] == float(frame['pts'] * Fraction(data['decoder_provenance']['source_time_base']))
    seconds_by_ordinal = [by_ordinal[index][0] for index in sorted(by_ordinal)]
    assert all(first < second for first, second in zip(seconds_by_ordinal, seconds_by_ordinal[1:]))

    for artifact in ('candidate', 'review', 'source_manifest'):
        binding = data['provenance'][artifact]
        assert binding['path'] and binding['bytes'] > 0
        assert re.fullmatch(r'[0-9a-f]{64}', binding['sha256'])


@pytest.mark.parametrize('name', [row[0] for row in CASES])
def test_reserved_windows_score_onsets_only_and_include_extra_pitches(name):
    data, references, _ = load_reference(FIXTURES / f'{name}_reference.json')
    predictions = []
    for event in references:
        attack = sum(event.onset) / 2
        predictions.append(NoteEvent(event.pitch, attack, attack + .1, channel=0))
    start, end = data['event_selection']['windows'][0]['onset_window']
    # D3 is an unlabeled pitch within the calibrated keyboard range.
    assert all(event.pitch != 50 for event in references)
    predictions.extend([NoteEvent(50, start, start + .1), NoteEvent(50, end + .001, end + .1)])
    selected, indices = select_events(predictions, data)
    count = len(references)
    assert indices == list(range(count + 1))
    score = score_events(selected, references, fps=data['fps'])
    for metric in ('onset', 'one_frame_onset'):
        assert (score[metric]['tp'], score[metric]['fp'], score[metric]['fn']) == (count, 1, 0)
    assert score['unmatched_predictions'] == [count]
    assert score['boundary_coverage'] == {'onset': count, 'offset_known': 0, 'offset_unknown': count}
    for metric in ('offset', 'offset_matches', 'offset_error_seconds', 'duration_error_seconds', 'repetitions'):
        assert score[metric] is None
    assert score['channel']['evaluated'] == 0
    assert score['channel']['accuracy'] is None


def test_grenade_excludes_the_whole_pitch_gap_at_the_source_boundaries():
    data, references, _ = load_reference(FIXTURES / 'grenade_reference.json')
    excluded = data['excluded_unscoreable']
    assert excluded['source_ordinal_half_open'] == [650, 666]
    assert excluded['pitch_scope'] == 'All pitches'
    time_base = Fraction(data['decoder_provenance']['source_time_base'])
    assert time_base == Fraction(1, 60000)
    assert data['source_half_open_windows'] == [
        [float(ordinal * 1001 * time_base) for ordinal in pair] for pair in ((602, 650), (666, 896))
    ]

    # Probe the excluded D4 candidate and an unrelated pitch on both sides of the gap.
    predictions = []
    for ordinal, pitch in ((649, 50), (650, 50), (659, 62), (665, 50), (666, 50), (896, 50)):
        onset = float(ordinal * 1001 * time_base)
        predictions.append(NoteEvent(pitch, onset, onset + .1))
    selected, indices = select_events(predictions, data)
    assert indices == [0, 4]
    score = score_events(selected, references, fps=data['fps'])
    assert score['onset']['fp'] == 2
