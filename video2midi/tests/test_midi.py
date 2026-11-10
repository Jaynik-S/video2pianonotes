from itertools import permutations

import mido
import pytest
from midiutil.MidiFile import MIDIFile

from video2midi.midi import midinotes


def writer(tempo=120, time=.5):
    result = midinotes(1)
    result.setup_track(time, 'Piano', tempo)
    return result


def midi_events(path):
    midi = mido.MidiFile(path)
    events = []
    for track in midi.tracks:
        tick = 0
        for message in track:
            tick += message.time
            events.append((tick / midi.ticks_per_beat, message))
    return events


def note_events(path):
    return [(beat, msg.type, msg.channel, msg.note, msg.velocity)
            for beat, msg in midi_events(path)
            if msg.type in ('note_on', 'note_off')]


@pytest.mark.parametrize('order', list(permutations(range(3))))
@pytest.mark.parametrize('absolute', [False, True])
def test_sync_uses_onset_order_and_anchored_windows(order, absolute):
    notes = writer()
    for pitch in order:
        notes.addNote(0, 0, 60 + pitch, [.0, .2, .4][pitch], 1 + pitch, 100)
    notes.sync_start_pos(.3, absolute)
    assert [note['note'] for note in notes.notes] == [60 + pitch for pitch in order]
    assert [note['start_time'] for note in notes.notes] == [[0, 0, .4][pitch] for pitch in order]
    assert [note['duration'] for note in notes.notes] == [1 + pitch for pitch in order]


@pytest.mark.parametrize('absolute', [False, True])
def test_sync_does_not_move_earlier_note_to_later_release(absolute):
    notes = writer()
    notes.addNote(0, 0, 60, 2, 1, 100)
    notes.addNote(0, 0, 62, 0, 4, 100)
    notes.sync_start_pos(.25, absolute)
    assert [note['start_time'] for note in notes.notes] == [2, 0]


@pytest.mark.parametrize('tolerance', [0, .25])
def test_sync_keeps_exact_threshold_and_accepts_equal_onsets(tolerance):
    notes = writer()
    for pitch, onset in [(60, 0), (61, 0), (62, .25)]:
        notes.addNote(0, 0, pitch, onset, 1, 100)
    notes.sync_start_pos(tolerance)
    assert [note['start_time'] for note in notes.notes] == [0, 0, .25]


@pytest.mark.parametrize('tolerance', [-.1, float('nan'), float('inf')])
def test_sync_rejects_invalid_tolerance(tolerance):
    with pytest.raises(ValueError):
        writer().sync_start_pos(tolerance)


@pytest.mark.parametrize('tempo', [60, 120, 180])
def test_sync_tolerance_in_beats_round_trips_at_multiple_tempos(tmp_path, tempo):
    notes = writer(tempo, time=0)
    # Release ordering is intentionally different from onset ordering.
    for pitch, seconds in [(62, .15), (64, .4), (60, 0)]:
        notes.addNote(0, 2, pitch, seconds * tempo / 60, tempo / 60, 100)
    notes.sync_start_pos(.25 * tempo / 60)
    path = tmp_path / 'timing.mid'
    assert notes.save_to_disk(path)[0] == 1
    events = midi_events(path)
    assert [msg.tempo for _, msg in events if msg.type == 'set_tempo'] == [mido.bpm2tempo(tempo)]
    starts = {msg.note: beat * 60 / tempo for beat, msg in events if msg.type == 'note_on'}
    assert starts == pytest.approx({60: 0, 62: 0, 64: .4}, abs=.001)
    ends = {msg.note: beat * 60 / tempo for beat, msg in events if msg.type == 'note_off'}
    assert ends == pytest.approx({60: 1, 62: 1, 64: 1.4}, abs=.001)
    # Also decode tempo-aware seconds, rather than only inspecting tick positions.
    seconds = 0
    parsed_starts = {}
    for message in mido.MidiFile(path):
        seconds += message.time
        if message.type == 'note_on':
            parsed_starts[message.note] = seconds
    assert parsed_starts == pytest.approx({60: 0, 62: 0, 64: .4}, abs=.001)


@pytest.mark.parametrize('channel_first', [False, True])
def test_repeated_and_interleaved_saves_preserve_notes_and_programs(tmp_path, channel_first):
    notes = writer()
    notes.addProgramChange(0, 2, 40)
    notes.addNote(0, 2, 60, 1, 2, 100)
    notes.addNote(0, 4, 64, 3, 1, 90)
    aggregate = tmp_path / 'score.mid'
    channel_path = tmp_path / 'score_channel_3.mid'
    if channel_first:
        assert notes.save_to_disk_per_channel(aggregate)[0] == 1
        assert not aggregate.exists()
    for _ in range(2):
        assert notes.save_to_disk(aggregate)[0] == 1
        assert notes.save_to_disk_per_channel(aggregate)[0] == 1
        assert len(note_events(aggregate)) == 4
        assert note_events(channel_path) == [(1, 'note_on', 2, 60, 100), (3, 'note_off', 2, 60, 100)]
        programs = [(msg.channel, msg.program) for _, msg in midi_events(channel_path) if msg.type == 'program_change']
        assert programs == [(2, 40)]
        assert [(beat, msg.name) for beat, msg in midi_events(aggregate) if msg.type == 'track_name'] == [(.5, 'Piano')]


@pytest.mark.parametrize('channel_export', [False, True])
@pytest.mark.parametrize('failure', ['serialize', 'add_note', 'replace'])
def test_save_failure_preserves_existing_file_and_cleans_temporary_files(tmp_path, monkeypatch, channel_export, failure):
    notes = writer()
    notes.addNote(0, 2, 60, 0, 1, 100)
    requested = tmp_path / 'score.mid'
    target = tmp_path / 'score_channel_3.mid' if channel_export else requested
    save = notes.save_to_disk_per_channel if channel_export else notes.save_to_disk
    assert save(requested)[0] == 1
    original = target.read_bytes()
    assert len(note_events(target)) == 2

    def fail(*args, **kwargs):
        if failure == 'serialize':
            args[1].write(b'partial MIDI')
        raise RuntimeError('injected output failure')

    if failure == 'replace':
        monkeypatch.setattr('video2midi.midi.os.replace', fail)
    else:
        monkeypatch.setattr(MIDIFile, 'writeFile' if failure == 'serialize' else 'addNote', fail)
    assert save(requested)[0] == -1
    assert target.read_bytes() == original
    assert list(tmp_path.iterdir()) == [target]


def test_per_channel_reports_failure_if_any_channel_fails(tmp_path):
    notes = writer()
    notes.addNote(0, 0, 60, 0, 1, 100)
    notes.addNote(0, 2, 64, 0, 1, 100)
    (tmp_path / 'score_channel_1.mid').mkdir()
    assert notes.save_to_disk_per_channel(tmp_path / 'score.mid')[0] == -1


@pytest.mark.parametrize('changes', [
    {'note': -1}, {'note': 128}, {'note': 60.5}, {'channel': -1}, {'channel': 16},
    {'start_time': -.1}, {'start_time': float('nan')}, {'start_time': float('inf')},
    {'duration': -.1}, {'duration': float('inf')}, {'volume': -1}, {'volume': 128},
])
def test_add_note_rejects_invalid_midi_values(changes):
    values = dict(track=0, channel=0, note=60, start_time=0, duration=1, volume=100)
    values.update(changes)
    notes = writer()
    with pytest.raises(ValueError):
        notes.addNote(**values)
    assert notes.notes == []


def test_empty_saves_keep_zero_status_and_do_not_create_files(tmp_path):
    notes = writer()
    assert notes.save_to_disk(tmp_path / 'empty.mid')[0] == 0
    assert notes.save_to_disk_per_channel(tmp_path / 'empty.mid')[0] == 0
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('channel_export', [False, True])
def test_invalid_output_path_returns_failure(channel_export):
    notes = writer()
    notes.addNote(0, 2, 60, 0, 1, 100)
    save = notes.save_to_disk_per_channel if channel_export else notes.save_to_disk
    assert save(None)[0] == -1


@pytest.mark.parametrize('channel_export', [False, True])
def test_save_preserves_overlaps_and_removes_exact_duplicates(tmp_path, channel_export):
    notes = writer()
    notes.addNote(0, 2, 60, 1, 2, 100)
    notes.addNote(0, 2, 60, 1, 2, 100)
    notes.addNote(0, 2, 60, 2, 2, 100)
    save = notes.save_to_disk_per_channel if channel_export else notes.save_to_disk
    assert save(tmp_path / 'score.mid')[0] == 1
    path = tmp_path / ('score_channel_3.mid' if channel_export else 'score.mid')
    assert [(beat, kind) for beat, kind, *_ in note_events(path)] == [
        (1, 'note_on'), (2, 'note_on'), (3, 'note_off'), (4, 'note_off')]


@pytest.mark.parametrize('channel_export', [False, True])
def test_save_includes_notes_added_after_previous_save(tmp_path, channel_export):
    notes = writer()
    notes.addNote(0, 2, 60, 1, 1, 100)
    save = notes.save_to_disk_per_channel if channel_export else notes.save_to_disk
    assert save(tmp_path / 'score.mid')[0] == 1
    notes.addNote(0, 2, 64, 3, 1, 100)
    assert save(tmp_path / 'score.mid')[0] == 1
    path = tmp_path / ('score_channel_3.mid' if channel_export else 'score.mid')
    assert [(beat, kind, pitch) for beat, kind, _, pitch, _ in note_events(path)] == [
        (1, 'note_on', 60), (2, 'note_off', 60), (3, 'note_on', 64), (4, 'note_off', 64)]
