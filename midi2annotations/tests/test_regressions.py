"""Boundary validation and data-loss regressions for both annotation stages."""

import json
import math
import os

import pytest

from midi2annotations.chord_grouping import build_chord_groups
from midi2annotations.exporter import export_to_json
from midi2annotations.hand_inference import infer_hands
from midi2annotations.main import _write_text_output, main
from midi2annotations.midi_parser import normalize_notes
from midi2annotations.note_schema import PipelineConfig
from midi2annotations.quantizer import RenderConfig, load_and_quantize_json, quantize_note_events, quantize_start_time
from midi2annotations.tests.test_hand_inference import make_note
from midi2annotations.tests.test_parser import make_extracted_note


@pytest.mark.parametrize("start,column", [(0.075, 2), (0.175, 4), (0.0749999, 1), (0.0750001, 2), (3600.075, 72002), (3600.0749999, 72001), (3600.0750001, 72002)])
def test_decimal_half_grid_boundaries(start, column):
    assert quantize_start_time(start, 0.05) == column


def test_large_integral_grid_position_is_not_shifted():
    assert quantize_start_time(1e15, 0.05) == 20000000000000000


def test_zero_tolerance_only_groups_identical_onsets():
    notes = [make_note(0, 60, 1, 2), make_note(1, 64, math.nextafter(1, math.inf), 2)]
    assert [group.note_ids for group in build_chord_groups(notes, 0)] == [[0], [1]]


@pytest.mark.parametrize("anchor", [0, 0.5, 3600])
def test_inclusive_chord_boundary_is_anchored(anchor):
    notes = [make_note(i, 60 + i, anchor + offset, anchor + 1) for i, offset in enumerate([0, 0.03, 0.0300001, 0.06])]
    assert [group.note_ids for group in build_chord_groups(notes, 0.03)] == [[0, 1], [2, 3]]


@pytest.mark.parametrize("step", [0, -1, math.nan, math.inf, -math.inf])
def test_bad_step_rejected_even_for_empty_score(step):
    with pytest.raises(ValueError, match="time_step_sec"):
        quantize_note_events({"notes": []}, step)
    with pytest.raises(ValueError, match="time_step_sec"):
        quantize_start_time(0, step)


@pytest.mark.parametrize("start", [-1, math.nan, math.inf, -math.inf])
def test_invalid_onset_rejected(start):
    with pytest.raises(ValueError, match="start_sec"):
        quantize_start_time(start, 0.05)


@pytest.mark.parametrize("payload", [None, [], 3, {}, {"notes": None}, {"notes": [None]}, {"notes": [3]}, {"notes": [], "metadata": None}])
def test_invalid_json_shape_is_actionable_from_disk_and_memory(tmp_path, payload):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        load_and_quantize_json(path, 0.05)
    with pytest.raises(ValueError):
        quantize_note_events(payload, 0.05)


@pytest.mark.parametrize("field,value", [("pitch_midi", -1), ("pitch_midi", 128), ("pitch_midi", 60.5), ("pitch_midi", math.inf), ("start_sec", math.nan), ("end_sec", math.inf), ("duration_sec", -1), ("metadata", None)])
def test_render_note_rejects_invalid_present_values(field, value):
    note = {"id": 0, "pitch_name": "C4", "pitch_midi": 60, "start_sec": 0, "hand": "RH", "chord_id": 0}
    note[field] = value
    with pytest.raises(ValueError):
        quantize_note_events({"notes": [note]}, 0.05)


@pytest.mark.parametrize("tolerance", [-1, math.inf, math.nan])
def test_tolerance_rejected_on_empty_input(tolerance):
    with pytest.raises(ValueError, match="tolerance"):
        build_chord_groups([], tolerance)
    with pytest.raises(ValueError, match="tolerance"):
        PipelineConfig(group_tolerance_sec=tolerance)


@pytest.mark.parametrize("split", [-1, 128, 60.5, math.nan])
def test_split_rejected_on_empty_input(split):
    with pytest.raises(ValueError, match="split"):
        infer_hands([], [], split)
    with pytest.raises(ValueError, match="split"):
        PipelineConfig(hand_split_midi=split)


@pytest.mark.parametrize("width", [0, -1, 1.5, math.inf, math.nan])
def test_render_config_rejects_bad_width(width):
    with pytest.raises(ValueError, match="system_width"):
        RenderConfig(system_width=width)


def test_hand_mode_and_auto_time_step_validation():
    assert RenderConfig(time_step_sec=None).time_step_sec is None
    with pytest.raises(ValueError, match="hand_mode"):
        PipelineConfig(hand_mode="invalid")
    with pytest.raises(ValueError, match="hand_mode"):
        infer_hands([], [], 60, hand_mode="invalid")


@pytest.mark.parametrize("field,value", [("start_sec", -1), ("start_sec", math.nan), ("end_sec", math.inf), ("end_sec", -1), ("pitch_midi", 128), ("velocity", 128), ("metadata", None)])
def test_normalization_rejects_invalid_raw_notes(field, value):
    from dataclasses import replace
    raw = make_extracted_note(pitch_midi=60, start_sec=0, end_sec=1)
    with pytest.raises(ValueError):
        normalize_notes([replace(raw, **{field: value})])


def test_json_serialization_failure_preserves_existing_file(tmp_path):
    path = tmp_path / "score.json"
    path.write_bytes(b'{"valid":true}')
    with pytest.raises(TypeError):
        export_to_json({"bad": object()}, path)
    assert path.read_bytes() == b'{"valid":true}'
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("kind", ["json", "text"])
def test_replace_failure_preserves_file_and_cleans_temporary(tmp_path, monkeypatch, kind):
    path = tmp_path / "score.txt"
    path.write_bytes(b"existing")
    def fail(*args, **kwargs):
        raise OSError("injected replacement failure")
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="injected"):
        if kind == "json":
            export_to_json({"new": True}, path)
        else:
            _write_text_output(path, "new\ntext")
    assert path.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [path]


def test_cli_invalid_json_and_infinite_step_exit_cleanly(tmp_path, capsys):
    path = tmp_path / "score.json"
    for content, options in [("null", []), ('{"notes":[],"metadata":null}', []), ('{"notes":[]}', ["--time-step", "inf"])]:
        path.write_text(content, encoding="utf-8")
        with pytest.raises(SystemExit) as error:
            main([str(path), "--ascii", str(tmp_path / "score.txt"), *options])
        assert error.value.code == 1
        assert "Error:" in capsys.readouterr().err


@pytest.mark.parametrize("duration", [-1, math.inf, math.nan])
def test_invalid_metadata_duration_rejected(duration):
    with pytest.raises(ValueError, match="duration_sec"):
        quantize_note_events({"notes": [], "metadata": {"duration_sec": duration}}, 0.05)


def test_text_encoding_failure_preserves_existing_file(tmp_path):
    path = tmp_path / "score.txt"
    path.write_bytes(b"existing")
    with pytest.raises(UnicodeEncodeError):
        _write_text_output(path, "prefix\ud800")
    assert path.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("pretty,expected", [(True, '{\n  "title": "caf\\u00e9",\n  "notes": []\n}\n'), (False, '{"title":"caf\\u00e9","notes":[]}')])
def test_json_export_preserves_formatting_bytes(tmp_path, pretty, expected):
    path = tmp_path / "nested" / "score.json"
    export_to_json({"title": "caf\u00e9", "notes": []}, path, pretty=pretty)
    assert path.read_bytes() == expected.replace("\n", os.linesep).encode("utf-8")
