"""Adaptive export owns tick collisions; legacy serialization stays unchanged."""
import copy
from dataclasses import replace

import mido
import pytest

from midi2annotations.main import run_pipeline, run_render_pipeline
from tools.benchmark_detection import read_midi
from video2midi.engine import convert_video
from video2midi.midi import midinotes
from video2midi.tests.test_adaptive_conversion import options, request
from video2midi.transcription import TimedNote


def absolute_notes(path):
    ticks, active, result = 0, {}, []
    for message in mido.merge_tracks(mido.MidiFile(path).tracks):
        ticks += message.time
        if message.type == 'note_on' and message.velocity:
            identity = message.channel, message.note
            assert identity not in active, 'No ambiguous overlapping MIDI voice'
            active[identity] = (ticks, message.velocity)
        elif message.type == 'note_off' or message.type == 'note_on' and not message.velocity:
            start, velocity = active.pop((message.channel, message.note))
            assert ticks > start
            result.append((message.channel, message.note, start, ticks, velocity))
    assert not active
    return sorted(result)


@pytest.mark.parametrize('events,expected,counts', [
    ([(0, 65, 20.02, .26262468584977228, 100), (0, 65, 20.02, .34797895584918236, 100)],
     [(0, 65, 19219, 19553, 100)], (1, 0, 0)),
    ([(0, 76, 24.541899449358308, .4831005506416943, 100),
      (0, 76, 24.914292100192686, .11070789980731632, 100),
      (0, 76, 24.925645971122492, .0993540288775101, 100)],
     [(0, 76, 23560, 23917, 100), (0, 76, 23917, 23928, 100), (0, 76, 23928, 24023, 100)], (0, 2, 0)),
    ([(2, 60, 1, 3, 90), (2, 60, 2, 3, 100)],
     [(2, 60, 960, 1920, 90), (2, 60, 1920, 4800, 100)], (0, 1, 0)),
    ([(2, 60, 1.0001, 1, 90), (2, 60, 1.0002, 2, 100)],
     [(2, 60, 960, 2880, 90)], (1, 0, 0)),
    ([(2, 60, .1282, .1282, 100)], [(2, 60, 123, 246, 100)], (0, 0, 0)),
    ([(2, 60, 1, 1, 100), (2, 60, 1.0012, 1, 100)],
     [(2, 60, 960, 961, 100), (2, 60, 961, 1921, 100)], (0, 1, 0)),
    ([(2, 60, 1, 1, 100), (5, 60, 1, 2, 100), (2, 64, 1, 2, 90), (2, 60, 1.5, .0001, 100)],
     [(2, 60, 960, 1920, 100), (2, 64, 960, 2880, 90), (5, 60, 960, 2880, 100)], (0, 0, 1)),
])
def test_adaptive_serialization_preserves_representable_attacks(tmp_path, events, expected, counts):
    writer = midinotes(0, normalize_note_overlaps=True)
    writer.setup_track(.1282, 'Tick metadata', 135)
    for channel, pitch, start, duration, velocity in events:
        writer.addNote(0, channel, pitch, start, duration, velocity)
    before = copy.deepcopy(writer.notes)
    path = tmp_path/'notes.mid'
    for _ in range(2):
        assert writer.save_to_disk(path)[0] == 1
        assert absolute_notes(path) == expected
        assert writer.notes == before
    stats = writer.serialization_stats
    assert (stats['coalesced_count'], stats['truncated_count'], stats['dropped_subtick_count']) == counts
    assert stats['input_count'] == len(events)
    assert stats['output_count'] == writer.serialized_note_count == len(expected)
    metadata = [(m.type, m.time) for m in mido.MidiFile(path).tracks[0] if m.type in ('track_name', 'set_tempo')]
    assert metadata == [('track_name', 123), ('set_tempo', 0)]
    assert len(read_midi(path)) == len(expected)
    payload = run_pipeline(path, tmp_path/'notes.json')
    assert len(payload['notes']) == len(expected)
    rendered = run_render_pipeline(tmp_path/'notes.json', tmp_path/'notes.txt', tmp_path/'notes.html')
    assert 'LH:' in rendered['ascii'] and '<html' in rendered['html']


def test_subtick_only_export_is_empty_and_per_channel_uses_normalized_partition(tmp_path):
    writer = midinotes(1, normalize_note_overlaps=True)
    writer.setup_track(0, 'Piano', 120)
    writer.addNote(0, 2, 60, 1, .0001, 100)
    writer.addNote(0, 5, 64, 1, 0, 100)
    path = tmp_path/'score.mid'
    assert writer.save_to_disk(path)[0] == writer.save_to_disk_per_channel(path)[0] == 0
    assert list(tmp_path.iterdir()) == []
    writer.addProgramChange(0, 7, 42)
    writer.addNote(0, 7, 67, 1, 2, 100)
    writer.addNote(0, 7, 67, 1, 1, 90)
    assert writer.save_to_disk_per_channel(path)[0] == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ['score_channel_8.mid']
    assert absolute_notes(tmp_path/'score_channel_8.mid') == [(7, 67, 960, 2880, 100)]
    assert writer.serialized_channels == (7,)
    assert [(m.channel, m.program) for t in mido.MidiFile(tmp_path/'score_channel_8.mid').tracks for m in t if m.type == 'program_change'] == [(7, 42)]


@pytest.mark.parametrize('changes,count,starts,ends', [
    ({'minimal_duration': .5}, 2, [.9, 1.2], [1.2, 1.7]),
    ({'minimal_duration': .5, 'sync_notes_start_pos': True, 'sync_notes_start_pos_time_delta': .4}, 1, [.9], [1.4]),
    ({'minimal_duration': .5, 'snap_grid': 32}, 2, [1., 1.28125], [1.28125, 1.78125]),
])
def test_public_conversion_normalizes_after_minimum_snap_and_sync(tmp_path, changes, count, starts, ends):
    job = request(tmp_path, [(0, .9, .2), (0, 1.2, .18)], settings=replace(options(), **changes))
    result = convert_video(job)
    assert result.note_count == count
    notes = read_midi(job.output)
    assert [n.start for n in notes] == pytest.approx(starts, abs=.02)
    assert [n.end for n in notes] == pytest.approx(ends, abs=.02)
    payload = run_pipeline(job.output, tmp_path/'notes.json')
    assert len(payload['notes']) == count
    assert [n['end_sec'] for n in payload['notes']] == pytest.approx(ends, abs=.02)
    assert f'{count} notes' in result.message


def test_public_conversion_drops_unrepresentable_notes_without_empty_midi(tmp_path, monkeypatch):
    raw = (TimedNote(0, 2, .01, .0001),)
    monkeypatch.setattr('video2midi.engine._adaptive_frames', lambda *args: (raw, False, False))
    job = request(tmp_path, (), duration=1/30)
    result = convert_video(job)
    assert (result.status, result.note_count, result.outputs) == ('empty', 0, ())
    assert not job.output.exists()
