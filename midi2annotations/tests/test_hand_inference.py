from __future__ import annotations

from midi2annotations.chord_grouping import build_chord_groups
from midi2annotations.hand_inference import infer_hands
from midi2annotations.note_schema import NoteEvent


def make_note(
    note_id: int,
    pitch_midi: int,
    start_sec: float,
    end_sec: float = 0.5,
) -> NoteEvent:
    return NoteEvent(
        id=note_id,
        pitch_midi=pitch_midi,
        pitch_name="X",
        start_sec=start_sec,
        end_sec=end_sec,
        duration_sec=end_sec - start_sec,
        velocity=80,
        hand=None,
        chord_id=-1,
        track_index=0,
        instrument_index=0,
        instrument_name="Acoustic Grand Piano",
        onset_rank=-1,
    )


def test_low_register_notes_become_left_hand() -> None:
    notes = [make_note(0, 43, 0.0), make_note(1, 47, 0.5)]
    groups = build_chord_groups(notes, tolerance_sec=0.03)

    infer_hands(notes, groups, split_midi=60)

    assert [note.hand for note in notes] == ["LH", "LH"]
    assert [group.hand for group in groups] == ["LH", "LH"]


def test_high_register_notes_become_right_hand() -> None:
    notes = [make_note(0, 72, 0.0), make_note(1, 79, 0.5)]
    groups = build_chord_groups(notes, tolerance_sec=0.03)

    infer_hands(notes, groups, split_midi=60)

    assert [note.hand for note in notes] == ["RH", "RH"]


def test_mixed_dyad_is_split_between_hands() -> None:
    notes = [make_note(0, 55, 0.0), make_note(1, 64, 0.0)]
    groups = build_chord_groups(notes, tolerance_sec=0.03)

    infer_hands(notes, groups, split_midi=60)

    assert notes[0].hand == "LH"
    assert notes[1].hand == "RH"
    assert groups[0].hand is None


def test_single_register_passage_can_resolve_to_one_hand() -> None:
    notes = [make_note(0, 85, 0.0), make_note(1, 88, 0.2), make_note(2, 91, 0.4)]
    groups = build_chord_groups(notes, tolerance_sec=0.03)

    infer_hands(notes, groups, split_midi=60)

    assert all(note.hand == "RH" for note in notes)


def test_lookup_scans_notes_once_for_many_groups() -> None:
    class CountedNotes(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    notes = CountedNotes(make_note(i, 48 + i % 36, i * 0.1, i * 0.1 + 0.05) for i in range(100))
    groups = build_chord_groups(notes, 0.03)
    notes.scans = 0
    infer_hands(notes, groups, 60)
    assert notes.scans == 1


def test_shuffled_mixed_groups_keep_midpoint_and_smoothing_assignments() -> None:
    # The five-note chord deliberately keeps the legacy midpoint split:
    # its 55 (below the register threshold) is nevertheless RH.
    pitches_by_group = [[62], [57], [64], [48, 50, 52, 55, 72], [64], [40], [65]]
    notes = [make_note(group_id * 10 + i, pitch, group_id, group_id + 0.5)
             for group_id, pitches in enumerate(pitches_by_group)
             for i, pitch in enumerate(pitches)]
    groups = build_chord_groups(notes, 0.03)
    notes.reverse()
    infer_hands(notes, groups, 60)
    assert [(note.id, note.hand) for note in sorted(notes, key=lambda note: note.id)] == [
        (0, "RH"), (10, "RH"), (20, "RH"),
        (30, "LH"), (31, "LH"), (32, "LH"), (33, "RH"), (34, "RH"),
        (40, "RH"), (50, "LH"), (60, "RH"),
    ]
    assert [group.hand for group in groups] == ["RH", "RH", "RH", None, "RH", "LH", "RH"]
