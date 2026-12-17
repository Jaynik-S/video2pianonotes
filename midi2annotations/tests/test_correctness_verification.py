"""End-to-end musical-correctness verification tests for rendered ASCII and HTML annotations."""

from __future__ import annotations

from pathlib import Path
import pytest

from midi2annotations.html_renderer import render_html
from midi2annotations.main import run_pipeline
from midi2annotations.note_schema import PipelineConfig
from midi2annotations.quantizer import quantize_note_events
from midi2annotations.renderer import render_ascii
from midi2annotations.verifier import AnnotationVerificationError, verify_rendered_annotation


DATA_MIDI_DIR = Path(__file__).resolve().parents[2] / "data" / "midi"
REAL_MIDI_FILES = sorted(DATA_MIDI_DIR.glob("*.mid")) if DATA_MIDI_DIR.is_dir() else []


@pytest.mark.parametrize("midi_path", REAL_MIDI_FILES, ids=lambda p: p.name)
@pytest.mark.parametrize("hand_mode", ["auto", "split"])
@pytest.mark.parametrize("time_step_sec", [None, 0.05])
def test_real_midi_files_satisfy_all_correctness_invariants(
    midi_path: Path,
    hand_mode: str,
    time_step_sec: float | None,
) -> None:
    payload = run_pipeline(midi_path, config=PipelineConfig(hand_mode=hand_mode))
    score = quantize_note_events(payload, time_step_sec=time_step_sec)
    ascii_text = render_ascii(score, system_width=50)
    html_text = render_html(score, system_width=50)

    verify_rendered_annotation(score, ascii_text, html_text, system_width=50)


def test_mariage_damour_preserves_exact_ground_truth_rh_and_lh_sequences() -> None:
    mariage_files = [p for p in REAL_MIDI_FILES if "Mariage" in p.name]
    if not mariage_files:
        pytest.skip("Mariage d'Amour fixture not present in data/midi")

    payload = run_pipeline(mariage_files[0], config=PipelineConfig(hand_mode="auto"))
    # First 22.5s corresponds to the manually verified intro + bridge excerpt.
    excerpt_notes = [n for n in payload["notes"] if n["start_sec"] <= 22.5]
    lh_notes = [n for n in excerpt_notes if n["hand"] == "LH"]
    rh_notes = [n for n in excerpt_notes if n["hand"] == "RH"]

    assert len(lh_notes) == 50
    assert len(rh_notes) == 52
    assert all(n["track_index"] == 0 for n in lh_notes)
    assert all(n["track_index"] in (1, 2) for n in rh_notes)

    score = quantize_note_events(payload)
    ascii_text = render_ascii(score, system_width=50)
    html_text = render_html(score, system_width=50)
    verify_rendered_annotation(score, ascii_text, html_text, system_width=50)


def test_adversarial_synthetic_score_preserves_alignment_order_and_octaves() -> None:
    # Combines: leading silence, boundary-straddling chord, rapid alternating hands,
    # wide multi-octave chord with sharps, octave 0 / 7 / 8, and a 3s mid-song rest.
    payload = {
        "metadata": {"duration_sec": 8.0},
        "notes": [
            # Leading silence until 2.5s; chord 0 straddles 2.525s boundary
            {"id": 0, "pitch_name": "A0", "pitch_midi": 21, "start_sec": 2.520, "hand": "LH", "chord_id": 0},
            {"id": 1, "pitch_name": "C#4", "pitch_midi": 61, "start_sec": 2.530, "hand": "RH", "chord_id": 0},
            {"id": 2, "pitch_name": "F#4", "pitch_midi": 66, "start_sec": 2.530, "hand": "RH", "chord_id": 0},
            # Rapid alternating hands (35ms -> 50ms -> 200ms -> 200ms)
            {"id": 3, "pitch_name": "G#2", "pitch_midi": 44, "start_sec": 2.565, "hand": "LH", "chord_id": 1},
            {"id": 4, "pitch_name": "A4", "pitch_midi": 69, "start_sec": 2.615, "hand": "RH", "chord_id": 2},
            {"id": 5, "pitch_name": "G#4", "pitch_midi": 68, "start_sec": 2.815, "hand": "RH", "chord_id": 3},
            {"id": 6, "pitch_name": "F#4", "pitch_midi": 66, "start_sec": 3.015, "hand": "RH", "chord_id": 4},
            # Wide 3-note LH chord + octave 7 & 8 RH chord simultaneously
            {"id": 7, "pitch_name": "C#2", "pitch_midi": 37, "start_sec": 3.215, "hand": "LH", "chord_id": 5},
            {"id": 8, "pitch_name": "G#2", "pitch_midi": 44, "start_sec": 3.215, "hand": "LH", "chord_id": 5},
            {"id": 9, "pitch_name": "C#3", "pitch_midi": 49, "start_sec": 3.215, "hand": "LH", "chord_id": 5},
            {"id": 10, "pitch_name": "B7", "pitch_midi": 107, "start_sec": 3.215, "hand": "RH", "chord_id": 5},
            {"id": 11, "pitch_name": "C8", "pitch_midi": 108, "start_sec": 3.215, "hand": "RH", "chord_id": 5},
            # Long 3-second mid-song rest followed by final note
            {"id": 12, "pitch_name": "D4", "pitch_midi": 62, "start_sec": 6.215, "hand": "RH", "chord_id": 6},
        ],
    }

    for step in (None, 0.05):
        score = quantize_note_events(payload, time_step_sec=step)
        ascii_text = render_ascii(score, system_width=50)
        html_text = render_html(score, system_width=50)
        verify_rendered_annotation(score, ascii_text, html_text, system_width=50)


def test_user_spacing_example_is_compact_and_verified() -> None:
    payload = {
        "notes": [
            {"id": 0, "pitch_name": "C#4", "pitch_midi": 61, "start_sec": 0.00, "hand": "RH", "chord_id": 0},
            {"id": 1, "pitch_name": "A2", "pitch_midi": 45, "start_sec": 0.00, "hand": "LH", "chord_id": 0},
            {"id": 2, "pitch_name": "F#4", "pitch_midi": 66, "start_sec": 0.25, "hand": "RH", "chord_id": 1},
            {"id": 3, "pitch_name": "G#2", "pitch_midi": 44, "start_sec": 0.60, "hand": "LH", "chord_id": 2},
            {"id": 4, "pitch_name": "A4", "pitch_midi": 69, "start_sec": 0.85, "hand": "RH", "chord_id": 3},
            {"id": 5, "pitch_name": "G#4", "pitch_midi": 68, "start_sec": 1.10, "hand": "RH", "chord_id": 4},
            {"id": 6, "pitch_name": "F#4", "pitch_midi": 66, "start_sec": 1.35, "hand": "RH", "chord_id": 5},
            {"id": 7, "pitch_name": "D4", "pitch_midi": 62, "start_sec": 1.55, "hand": "RH", "chord_id": 6},
            {"id": 8, "pitch_name": "B2", "pitch_midi": 47, "start_sec": 1.75, "hand": "LH", "chord_id": 7},
            {"id": 9, "pitch_name": "A2", "pitch_midi": 45, "start_sec": 2.05, "hand": "LH", "chord_id": 8},
        ]
    }
    score = quantize_note_events(payload)
    ascii_text = render_ascii(score, system_width=50)
    html_text = render_html(score, system_width=50)
    verify_rendered_annotation(score, ascii_text, html_text, system_width=50)

    rh_line = ascii_text.splitlines()[0]
    rh_body = rh_line[len("RH:|") : -1]
    assert len(rh_body) < 36  # significantly tighter than raw 42-char spacing


def test_verifier_catches_misaligned_simultaneous_notes() -> None:
    payload = {
        "notes": [
            {"id": 0, "pitch_name": "C4", "pitch_midi": 60, "start_sec": 0.0, "hand": "RH", "chord_id": 0},
            {"id": 1, "pitch_name": "C3", "pitch_midi": 48, "start_sec": 0.0, "hand": "LH", "chord_id": 0},
        ]
    }
    score = quantize_note_events(payload)
    tampered_ascii = "RH:|c-|\nLH:|-c| 0:00"
    with pytest.raises(AnnotationVerificationError):
        verify_rendered_annotation(score, tampered_ascii)


def test_verifier_catches_swapped_rh_lh_chronological_order() -> None:
    payload = {
        "notes": [
            {"id": 0, "pitch_name": "C4", "pitch_midi": 60, "start_sec": 0.0, "hand": "RH", "chord_id": 0},
            {"id": 1, "pitch_name": "G2", "pitch_midi": 43, "start_sec": 0.2, "hand": "LH", "chord_id": 1},
        ]
    }
    score = quantize_note_events(payload)
    # Tampered so LH 'g' precedes RH 'c'
    tampered_ascii = "RH:|---c|\nLH:|g---| 0:00"
    with pytest.raises(AnnotationVerificationError):
        verify_rendered_annotation(score, tampered_ascii)


def test_verifier_catches_zero_dash_collision_between_sequential_notes() -> None:
    payload = {
        "notes": [
            {"id": 0, "pitch_name": "C4", "pitch_midi": 60, "start_sec": 0.0, "hand": "RH", "chord_id": 0},
            {"id": 1, "pitch_name": "D4", "pitch_midi": 62, "start_sec": 0.2, "hand": "RH", "chord_id": 1},
        ]
    }
    score = quantize_note_events(payload)
    tampered_ascii = "RH:|cd|\nLH:|--| 0:00"
    with pytest.raises(AnnotationVerificationError):
        verify_rendered_annotation(score, tampered_ascii)


def test_verifier_catches_dropped_note_and_wrong_html_color() -> None:
    payload = {
        "notes": [
            {"id": 0, "pitch_name": "C4", "pitch_midi": 60, "start_sec": 0.0, "hand": "RH", "chord_id": 0},
            {"id": 1, "pitch_name": "D4", "pitch_midi": 62, "start_sec": 0.2, "hand": "RH", "chord_id": 1},
        ]
    }
    score = quantize_note_events(payload)
    ascii_text = render_ascii(score, system_width=50)
    html_text = render_html(score, system_width=50)

    # Dropped note in ASCII
    with pytest.raises(AnnotationVerificationError):
        verify_rendered_annotation(score, "RH:|c|\nLH:|-| 0:00")

    # Wrong octave background color in HTML
    bad_html = html_text.replace("#6d9eeb", "#ea9999", 1)
    with pytest.raises(AnnotationVerificationError):
        verify_rendered_annotation(score, ascii_text, bad_html)


def test_verifier_catches_non_monotonic_gap_inversion() -> None:
    payload = {
        "notes": [
            {"id": 0, "pitch_name": "C4", "pitch_midi": 60, "start_sec": 0.0, "hand": "RH", "chord_id": 0},
            {"id": 1, "pitch_name": "D4", "pitch_midi": 62, "start_sec": 0.2, "hand": "RH", "chord_id": 1},
            {"id": 2, "pitch_name": "E4", "pitch_midi": 64, "start_sec": 0.8, "hand": "RH", "chord_id": 2},
        ]
    }
    score = quantize_note_events(payload)
    # Tampered so the shorter 0.2s gap has 4 dashes and longer 0.6s gap has 1 dash
    tampered_ascii = "RH:|c----d-e|\nLH:|--------| 0:00"
    with pytest.raises(AnnotationVerificationError):
        verify_rendered_annotation(score, tampered_ascii)
