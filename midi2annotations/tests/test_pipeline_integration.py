"""Exercise the existing CLI across a real MIDI tempo change and both outputs."""

import html
import json
import os
import re

import mido
import pytest

from midi2annotations.main import main


def write_tempo_change_midi(path):
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    events = [(0, mido.MetaMessage("set_tempo", tempo=500000)),
              (480, mido.MetaMessage("set_tempo", tempo=1000000))]
    for pitch, start, end in [(48, 0, 240), (60, 0, 240), (64, 0, 240), (49, 480, 600), (85, 480, 600), (62, 720, 840)]:
        events.extend([(start, mido.Message("note_on", note=pitch, velocity=80)),
                       (end, mido.Message("note_off", note=pitch, velocity=0))])
    previous_tick = 0
    for tick, message in sorted(events, key=lambda item: item[0]):
        track.append(message.copy(time=tick - previous_tick))
        previous_tick = tick
    midi.save(path)


def test_midi_json_ascii_html_cli_preserves_timing_hands_text_and_colors(tmp_path):
    midi = tmp_path / "tempo.mid"
    events = tmp_path / "events.json"
    text = tmp_path / "score.txt"
    page = tmp_path / "score.html"
    write_tempo_change_midi(midi)

    assert main([str(midi), "--output", str(events), "--group-tolerance", "0.01", "--hand-split-midi", "61", "--no-pretty"]) == 0
    payload = json.loads(events.read_text(encoding="utf-8"))
    assert [note["start_sec"] for note in payload["notes"]] == [0, 0, 0, 0.5, 0.5, 1]
    assert [note["hand"] for note in payload["notes"]] == ["LH", "LH", "RH", "LH", "RH", "RH"]
    assert payload["metadata"]["duration_sec"] == pytest.approx(1.25)
    assert payload["metadata"]["initial_tempo_bpm"] == 120
    assert payload["metadata"]["hand_split_midi"] == 61
    assert b"\n" not in events.read_bytes()

    assert main([str(events), "--ascii", str(text), "--html", str(page), "--time-step", "0.25", "--system-width", "6"]) == 0
    expected = "RH:|e--c#-|\nLH:|cc-c#-| 0:00\n\nRH:|d|\nLH:|-| 0:01"
    assert text.read_bytes() == expected.replace("\n", os.linesep).encode("utf-8")
    markup = page.read_text(encoding="utf-8")
    lines = [html.unescape(re.sub(r"<[^>]+>", "", line)) for line in re.findall(r'<div style="[^"]+">(.*?)</div>', markup)]
    assert "\n".join("" if line == "\u200b" else line for line in lines) == expected
    assert re.findall(r'<span class="note" style="([^"]+)">([^<]+)</span>', markup) == [
        ("background:#6d9eeb;color:#111111;font-weight:400;", "e"),
        ("background:#c27ba0;color:#111111;font-weight:400;", "c#"),
        ("background:#ffffff;color:#111111;font-weight:700;", "c"),
        ("background:#6d9eeb;color:#111111;font-weight:700;", "c"),
        ("background:#ffffff;color:#111111;font-weight:400;", "c#"),
        ("background:#6d9eeb;color:#111111;font-weight:400;", "d"),
    ]

    assert main([str(midi), "--output", str(events), "--no-include-metadata"]) == 0
    assert set(json.loads(events.read_text(encoding="utf-8"))) == {"notes", "groups"}
