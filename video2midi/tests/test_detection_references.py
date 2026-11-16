"""Keep the manually reviewed phrase's coverage and uncertainty reproducible."""

import json
from pathlib import Path

import pytest

from tools.benchmark_detection import load_reference, select_events
from video2midi.evaluation import NoteEvent, score_events


FIXTURES = Path(__file__).with_name('fixtures') / 'detection'
PHRASE = FIXTURES / 'agra_phrase_reference.json'


def test_agra_phrase_keeps_source_identity_and_all_pitch_coverage():
    data, events, snapshots = load_reference(PHRASE)
    manifest = json.loads((FIXTURES / 'manifest.json').read_text())
    assert data['source_identity']['sha256'] == manifest['cases']['agra']['source']['sha256']
    assert data['pitch_origin']['first_pin_midi'] == 24
    assert len(events) == 13
    assert {event.pitch for event in events} == {60, 65, 68, 72, 77, 84, 85}
    assert snapshots == []
    assert data['event_selection'] == {
        'kind': 'complete_windows', 'windows': [{'onset_window': [2.30, 4.35]}],
    }
    assert max(event.offset[1] for event in events) > 4.35
    for row in data['events']:
        for boundary in ('onset', 'offset'):
            endpoints = row['boundary_frames'][boundary]
            assert [frame['pts'] for frame in endpoints] == row[boundary]
            assert endpoints[0]['ordinal'] < endpoints[1]['ordinal']
            assert all(len(frame['source_bgr_sha256']) == 64 for frame in endpoints)


def test_phrase_counts_an_extra_attack_at_an_unlabelled_pitch():
    data, references, _ = load_reference(PHRASE)
    perfect = [NoteEvent(event.pitch, sum(event.onset)/2, sum(event.offset)/2)
               for event in references]
    perfect.append(NoteEvent(40, 3.2, 3.4))
    selected, indices = select_events(perfect, data)
    assert indices == list(range(14))
    score = score_events(selected, references, fps=data['fps'])
    assert (score['onset']['tp'], score['onset']['fp'], score['onset']['fn']) == (13, 1, 0)
    assert score['offset']['fp'] == 1


def test_f4_release_preserves_visual_review_disagreement():
    data, _, _ = load_reference(PHRASE)
    note = next(event for event in data['events'] if event['pitch'] == 65)
    assert [frame['ordinal'] for frame in note['boundary_frames']['offset']] == [84, 87]
    assert note['review_adjudication']['prior_offset_frames'] == [85, 87]
    assert note['review_adjudication']['phrase_offset_frames'] == [84, 86]
    # Agra's declared average FPS differs from its actual presentation cadence.
    assert note['offset'][1] - note['offset'][0] == pytest.approx(.10020709466230215)
