"""Right-hand and left-hand inference heuristics."""

from __future__ import annotations

import re
from statistics import mean, median

from .note_schema import ChordGroup, NoteEvent, VALID_HAND_MODES
from .validation import midi_integer


MAX_PLAYABLE_SPAN_SEMITONES = 14
MIN_TRACK_MEDIAN_SEPARATION = 8
MAX_SMOOTH_RUN_LENGTH = 4
SMOOTH_BOUNDARY_SEMITONES = 6

_RH_NAME_PATTERN = re.compile(r"\b(rh|right|treble|melody)\b", re.IGNORECASE)
_LH_NAME_PATTERN = re.compile(r"\b(lh|left|bass)\b", re.IGNORECASE)


def infer_hands(
    notes: list[NoteEvent],
    groups: list[ChordGroup],
    split_midi: int,
    *,
    hand_mode: str = "auto",
) -> None:
    """Infer RH/LH assignments in-place for note and group records."""

    split_midi = midi_integer(split_midi, "hand split MIDI")
    if hand_mode not in VALID_HAND_MODES:
        raise ValueError(
            f"hand_mode must be one of {sorted(VALID_HAND_MODES)}, got '{hand_mode}'"
        )
    if not notes or not groups:
        return

    notes_by_group: dict[int, list[NoteEvent]] = {group.chord_id: [] for group in groups}
    notes_by_track: dict[int, list[NoteEvent]] = {}
    for note in notes:
        if note.chord_id in notes_by_group:
            notes_by_group[note.chord_id].append(note)
        notes_by_track.setdefault(note.track_index, []).append(note)

    for group_notes in notes_by_group.values():
        group_notes.sort(key=lambda note: (note.pitch_midi, note.id))

    if hand_mode == "auto" and _try_infer_by_tracks(groups, notes_by_group, notes_by_track):
        return

    _infer_by_register_and_continuity(groups, notes_by_group, split_midi)


def _try_infer_by_tracks(
    groups: list[ChordGroup],
    notes_by_group: dict[int, list[NoteEvent]],
    notes_by_track: dict[int, list[NoteEvent]],
) -> bool:
    """Use MIDI track/channel separation when tracks clearly correspond to RH and LH."""

    if len(notes_by_track) < 2:
        return False

    track_medians = {
        track: float(median(note.pitch_midi for note in track_notes))
        for track, track_notes in notes_by_track.items()
        if track_notes
    }
    if len(track_medians) < 2:
        return False

    # Priority 1: explicit hand labels in MIDI track names (e.g., "Piano Right", "Left Hand").
    explicit_hands: dict[int, str] = {}
    for track, track_notes in notes_by_track.items():
        label = _track_hand_from_name(track_notes)
        if label is not None:
            explicit_hands[track] = label

    if "RH" in explicit_hands.values() and "LH" in explicit_hands.values():
        rh_med = float(
            median(
                note.pitch_midi
                for track, hand in explicit_hands.items()
                if hand == "RH"
                for note in notes_by_track[track]
            )
        )
        lh_med = float(
            median(
                note.pitch_midi
                for track, hand in explicit_hands.items()
                if hand == "LH"
                for note in notes_by_track[track]
            )
        )
        _apply_track_hand_mapping(groups, notes_by_group, explicit_hands, lh_med, rh_med)
        return True

    # Priority 2: two dominant pitch-separated piano tracks (e.g., Synthesia color channels or
    # standard two-staff MIDI files), tolerating sparse stray outlier tracks.
    total_notes = sum(len(track_notes) for track_notes in notes_by_track.values())
    ranked_tracks = sorted(
        notes_by_track.items(), key=lambda item: (-len(item[1]), item[0])
    )
    if len(ranked_tracks) == 2:
        major_tracks = [ranked_tracks[0][0], ranked_tracks[1][0]]
    else:
        top_two_count = len(ranked_tracks[0][1]) + len(ranked_tracks[1][1])
        second_count = len(ranked_tracks[1][1])
        third_count = len(ranked_tracks[2][1])
        if top_two_count / total_notes < 0.85 or second_count < 2 * third_count:
            return False
        major_tracks = [ranked_tracks[0][0], ranked_tracks[1][0]]

    low_track, high_track = sorted(major_tracks, key=lambda track: (track_medians[track], track))
    low_median = track_medians[low_track]
    high_median = track_medians[high_track]
    if high_median - low_median < MIN_TRACK_MEDIAN_SEPARATION:
        return False

    mapping = {low_track: "LH", high_track: "RH"}
    _apply_track_hand_mapping(groups, notes_by_group, mapping, low_median, high_median)
    return True


def _track_hand_from_name(track_notes: list[NoteEvent]) -> str | None:
    for note in track_notes:
        name = str(note.metadata.get("track_name", "") or "").strip()
        if not name:
            continue
        has_rh = bool(_RH_NAME_PATTERN.search(name))
        has_lh = bool(_LH_NAME_PATTERN.search(name))
        if has_rh and not has_lh:
            return "RH"
        if has_lh and not has_rh:
            return "LH"
    return None


def _apply_track_hand_mapping(
    groups: list[ChordGroup],
    notes_by_group: dict[int, list[NoteEvent]],
    track_to_hand: dict[int, str],
    lh_median: float,
    rh_median: float,
) -> None:
    for group in groups:
        group_notes = notes_by_group[group.chord_id]
        hands_seen: set[str] = set()
        for note in group_notes:
            mapped = track_to_hand.get(note.track_index)
            if mapped is None:
                mapped = (
                    "RH"
                    if abs(note.pitch_midi - rh_median) <= abs(note.pitch_midi - lh_median)
                    else "LH"
                )
            note.hand = mapped
            hands_seen.add(mapped)
        group.hand = next(iter(hands_seen)) if len(hands_seen) == 1 else None


def _infer_by_register_and_continuity(
    groups: list[ChordGroup],
    notes_by_group: dict[int, list[NoteEvent]],
    split_midi: int,
) -> None:
    """Assign RH/LH using register threshold, playable hand span, and voice continuity."""

    non_empty_groups = [group for group in groups if notes_by_group[group.chord_id]]
    if not non_empty_groups:
        return

    max_group_span = max(
        max(note.pitch_midi for note in notes_by_group[group.chord_id])
        - min(note.pitch_midi for note in notes_by_group[group.chord_id])
        for group in non_empty_groups
    )
    lowest_pitch = min(
        min(note.pitch_midi for note in notes_by_group[group.chord_id]) for group in non_empty_groups
    )
    highest_pitch = max(
        max(note.pitch_midi for note in notes_by_group[group.chord_id]) for group in non_empty_groups
    )

    # Single-hand fast path only when every onset cluster is also playable by one hand.
    if max_group_span <= MAX_PLAYABLE_SPAN_SEMITONES:
        if lowest_pitch >= split_midi:
            _assign_all_one_hand(groups, notes_by_group, "RH")
            return
        if highest_pitch < split_midi:
            _assign_all_one_hand(groups, notes_by_group, "LH")
            return

    lh_center = float(split_midi - 12)
    rh_center = float(split_midi + 12)
    single_hand_candidates: dict[int, str] = {}

    for group in groups:
        group_notes = notes_by_group[group.chord_id]
        if not group_notes:
            continue
        pitches = [note.pitch_midi for note in group_notes]
        span = pitches[-1] - pitches[0]

        if span <= MAX_PLAYABLE_SPAN_SEMITONES and all(pitch < split_midi for pitch in pitches):
            _assign_group_hand(group, group_notes, "LH")
            single_hand_candidates[group.chord_id] = "LH"
            lh_center = 0.7 * lh_center + 0.3 * mean(pitches)
            continue

        if span <= MAX_PLAYABLE_SPAN_SEMITONES and all(pitch >= split_midi for pitch in pitches):
            _assign_group_hand(group, group_notes, "RH")
            single_hand_candidates[group.chord_id] = "RH"
            rh_center = 0.7 * rh_center + 0.3 * mean(pitches)
            continue

        _split_group_playably(group, group_notes, split_midi, lh_center, rh_center)
        lh_pitches = [note.pitch_midi for note in group_notes if note.hand == "LH"]
        rh_pitches = [note.pitch_midi for note in group_notes if note.hand == "RH"]
        if lh_pitches:
            lh_center = 0.7 * lh_center + 0.3 * mean(lh_pitches)
        if rh_pitches:
            rh_center = 0.7 * rh_center + 0.3 * mean(rh_pitches)

    _smooth_single_hand_runs(groups, notes_by_group, split_midi, single_hand_candidates)
    _smooth_by_hand_proximity(groups, notes_by_group, split_midi, single_hand_candidates)


def _assign_all_one_hand(
    groups: list[ChordGroup], notes_by_group: dict[int, list[NoteEvent]], hand: str
) -> None:
    for group in groups:
        _assign_group_hand(group, notes_by_group[group.chord_id], hand)


def _assign_group_hand(group: ChordGroup, group_notes: list[NoteEvent], hand: str) -> None:
    group.hand = hand
    for note in group_notes:
        note.hand = hand


def _split_group_playably(
    group: ChordGroup,
    group_notes: list[NoteEvent],
    split_midi: int,
    lh_center: float,
    rh_center: float,
) -> None:
    """Split a mixed-register or wide-span onset cluster into playable LH and RH subsets."""

    pitches = [note.pitch_midi for note in group_notes]

    # When the cluster straddles split_midi and the direct register split is physically playable
    # for both hands, honor split_midi directly.
    if pitches[0] < split_midi <= pitches[-1]:
        lh_direct = [pitch for pitch in pitches if pitch < split_midi]
        rh_direct = [pitch for pitch in pitches if pitch >= split_midi]
        if (
            lh_direct
            and rh_direct
            and (lh_direct[-1] - lh_direct[0]) <= MAX_PLAYABLE_SPAN_SEMITONES
            and (rh_direct[-1] - rh_direct[0]) <= MAX_PLAYABLE_SPAN_SEMITONES
        ):
            group.hand = None
            for note in group_notes:
                note.hand = "LH" if note.pitch_midi < split_midi else "RH"
            return

    # Otherwise choose the partition minimizing unplayable hand spans while favoring large
    # internal pitch gaps and proximity to running hand centers.
    best_split = 1
    best_cost = float("inf")
    for split_index in range(1, len(group_notes)):
        lh_slice = pitches[:split_index]
        rh_slice = pitches[split_index:]
        lh_span = lh_slice[-1] - lh_slice[0]
        rh_span = rh_slice[-1] - rh_slice[0]
        gap = rh_slice[0] - lh_slice[-1]

        span_penalty = (
            100.0 * max(0, lh_span - MAX_PLAYABLE_SPAN_SEMITONES)
            + 100.0 * max(0, rh_span - MAX_PLAYABLE_SPAN_SEMITONES)
        )
        register_penalty = 0.5 * (
            sum(1 for pitch in lh_slice if pitch >= split_midi)
            + sum(1 for pitch in rh_slice if pitch < split_midi)
        )
        continuity_cost = 0.35 * (abs(mean(lh_slice) - lh_center) + abs(mean(rh_slice) - rh_center))
        cost = span_penalty + register_penalty + continuity_cost - 2.0 * gap
        if cost < best_cost:
            best_cost = cost
            best_split = split_index

    group.hand = None
    for index, note in enumerate(group_notes):
        note.hand = "LH" if index < best_split else "RH"


def _smooth_single_hand_runs(
    groups: list[ChordGroup],
    notes_by_group: dict[int, list[NoteEvent]],
    split_midi: int,
    single_hand_candidates: dict[int, str],
) -> None:
    """Smooth short runs of single-hand groups near split_midi flanked by matching context."""

    total = len(groups)
    if total < 3:
        return

    avg_pitch_by_group = {
        group.chord_id: mean(note.pitch_midi for note in notes_by_group[group.chord_id])
        for group in groups
        if notes_by_group[group.chord_id]
    }

    index = 1
    while index < total - 1:
        current_hand = single_hand_candidates.get(groups[index].chord_id)
        if not current_hand:
            index += 1
            continue

        run_end = index
        while (
            run_end < total - 1
            and single_hand_candidates.get(groups[run_end].chord_id) == current_hand
        ):
            run_end += 1

        run_len = run_end - index
        if run_len <= MAX_SMOOTH_RUN_LENGTH:
            prev_hand = single_hand_candidates.get(groups[index - 1].chord_id)
            next_hand = single_hand_candidates.get(groups[run_end].chord_id)
            if (
                prev_hand
                and next_hand
                and prev_hand == next_hand
                and prev_hand != current_hand
                and all(
                    abs(avg_pitch_by_group[groups[k].chord_id] - split_midi)
                    <= SMOOTH_BOUNDARY_SEMITONES
                    for k in range(index, run_end)
                )
            ):
                for k in range(index, run_end):
                    _assign_group_hand(groups[k], notes_by_group[groups[k].chord_id], prev_hand)

        index = run_end


def _smooth_by_hand_proximity(
    groups: list[ChordGroup],
    notes_by_group: dict[int, list[NoteEvent]],
    split_midi: int,
    single_hand_candidates: dict[int, str],
) -> None:
    """Reassign boundary single-hand notes that sit much closer to the opposite active hand."""

    total = len(groups)
    if total < 2:
        return

    reassignments: list[tuple[int, str]] = []
    for index, group in enumerate(groups):
        current_hand = single_hand_candidates.get(group.chord_id)
        if not current_hand:
            continue
        group_notes = notes_by_group[group.chord_id]
        if not group_notes:
            continue
        avg_pitch = mean(note.pitch_midi for note in group_notes)
        if abs(avg_pitch - split_midi) > SMOOTH_BOUNDARY_SEMITONES:
            continue

        lh_neighbors: list[float] = []
        rh_neighbors: list[float] = []
        for offset in (-2, -1, 1, 2):
            neighbor_idx = index + offset
            if not (0 <= neighbor_idx < total):
                continue
            neighbor_notes = notes_by_group[groups[neighbor_idx].chord_id]
            lh_p = [n.pitch_midi for n in neighbor_notes if n.hand == "LH"]
            rh_p = [n.pitch_midi for n in neighbor_notes if n.hand == "RH"]
            if lh_p:
                lh_neighbors.append(mean(lh_p))
            if rh_p:
                rh_neighbors.append(mean(rh_p))

        if not lh_neighbors or not rh_neighbors:
            continue

        dist_lh = abs(avg_pitch - mean(lh_neighbors))
        dist_rh = abs(avg_pitch - mean(rh_neighbors))
        if current_hand == "LH" and dist_rh + 6.0 <= dist_lh:
            reassignments.append((index, "RH"))
        elif current_hand == "RH" and dist_lh + 6.0 <= dist_rh:
            reassignments.append((index, "LH"))

    for index, target_hand in reassignments:
        _assign_group_hand(groups[index], notes_by_group[groups[index].chord_id], target_hand)
