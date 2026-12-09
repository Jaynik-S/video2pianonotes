from __future__ import annotations

import json

from midi2annotations.quantizer import (
    compute_adaptive_gap_dashes,
    estimate_pulse_sec,
    load_and_quantize_json,
    normalize_pitch_name,
    quantize_note_events,
    quantize_start_time,
)


def sample_payload() -> dict:
    return {
        "metadata": {"source_file": "example.json"},
        "notes": [
            {"id": 0, "pitch_name": "F4", "pitch_midi": 65, "start_sec": 0.0, "hand": "RH", "chord_id": 0},
            {"id": 1, "pitch_name": "G#2", "pitch_midi": 44, "start_sec": 0.0, "hand": "LH", "chord_id": 0},
            {"id": 2, "pitch_name": "D#3", "pitch_midi": 51, "start_sec": 0.0, "hand": "LH", "chord_id": 0},
            {"id": 3, "pitch_name": "F#3", "pitch_midi": 54, "start_sec": 0.0, "hand": "LH", "chord_id": 0},
            {"id": 4, "pitch_name": "D#4", "pitch_midi": 63, "start_sec": 0.3, "hand": "RH", "chord_id": 1},
        ],
    }


def test_normalize_pitch_name_returns_lowercase_name_and_octave() -> None:
    assert normalize_pitch_name("C#4") == ("c#", 4)


def test_quantize_start_time_uses_stable_half_up_rounding() -> None:
    assert quantize_start_time(0.024, 0.05) == 0
    assert quantize_start_time(0.025, 0.05) == 1


def test_quantize_note_events_builds_separate_hand_columns() -> None:
    score = quantize_note_events(sample_payload(), time_step_sec=0.05)

    assert score.total_columns == 7
    assert [note.pitch_label for note in score.rh_columns[0]] == ["f"]
    assert [note.pitch_label for note in score.lh_columns[0]] == ["g#", "d#", "f#"]
    assert [note.pitch_label for note in score.rh_columns[6]] == ["d#"]


def test_load_and_quantize_json_reads_payload_from_disk(tmp_path) -> None:
    json_path = tmp_path / "sample.json"
    json_path.write_text(json.dumps(sample_payload()), encoding="utf-8")

    score = load_and_quantize_json(json_path, time_step_sec=0.05)

    assert score.source_path.endswith("sample.json")
    assert score.metadata["source_file"] == "example.json"


def test_group_anchored_quantization_keeps_same_chord_id_together_across_boundary() -> None:
    # Notes 10ms apart straddling the 0.025s half-step boundary share chord_id=0 and must stay aligned.
    payload = {
        "notes": [
            {"id": 0, "pitch_name": "C3", "pitch_midi": 48, "start_sec": 0.020, "hand": "LH", "chord_id": 0},
            {"id": 1, "pitch_name": "E4", "pitch_midi": 64, "start_sec": 0.030, "hand": "RH", "chord_id": 0},
        ]
    }
    score = quantize_note_events(payload, time_step_sec=0.05)

    assert len(score.events) == 1
    assert score.events[0].rh_token == "e"
    assert score.events[0].lh_token == "c"
    assert score.notes[0].column_index == score.notes[1].column_index


def test_adaptive_pulse_and_gap_dashes_are_jitter_resistant_and_monotonic() -> None:
    # Simulate 16th-note pulse (~0.183s) with +-10% jitter plus 8th notes (~0.367s).
    intervals = [0.167, 0.183, 0.184, 0.200] * 10 + [0.367, 0.383] * 5
    pulse = estimate_pulse_sec(intervals)

    assert 0.17 <= pulse <= 0.195
    # All jittered 16ths map to 2 dashes; 8ths map to 3 dashes; faster maps to 1; holds cap at 8.
    assert {compute_adaptive_gap_dashes(dt, pulse) for dt in (0.167, 0.183, 0.200)} == {2}
    assert compute_adaptive_gap_dashes(0.09, pulse) == 1
    assert compute_adaptive_gap_dashes(0.37, pulse) == 3
    assert compute_adaptive_gap_dashes(3.0, pulse) == 8

    # Strict monotonicity across dense grid of intervals.
    samples = [i * 0.01 for i in range(1, 300)]
    dashes = [compute_adaptive_gap_dashes(dt, pulse) for dt in samples]
    assert dashes == sorted(dashes)
