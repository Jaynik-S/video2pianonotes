# Piano Annotations (MIDI → RH/LH note timeline)

This tool turns a piano MIDI file into a beginner-friendly “what to play when” annotation: a time-aligned stream of note/chord labels for the right hand and left hand, rendered as monospaced ASCII or HTML.

Under the hood it runs in two stages:

1) **MIDI → JSON (note events + chord groups + hand labels)**
- Parses MIDI into per-note timing/velocity (via `pretty_midi`).
- Normalizes notes and clusters near-simultaneous onsets into chord groups (`--group-tolerance`).
- Assigns each group/note to `RH`/`LH` using a simple register split + smoothing (`--hand-split-midi`).
- Exports a stable JSON payload (`notes`, `groups`, optional `metadata`).

2) **JSON → aligned annotation (ASCII / HTML)**
- Quantizes note starts onto a fixed time grid (`--time-step`) so both hands share the same columns.
- Pads each column to the widest token across RH/LH so the two lines stay visually aligned.
- Wraps into fixed-width “systems” (`--system-width`) and emits ASCII and/or HTML.

## Quick start (Requires Python 3.9+.)

```bash
python -m pip install -r requirements.txt

# Stage 1: MIDI -> JSON
python -m midi2annotations.main /path/to/Mariage.MID --output /path/to/mariage.json

# Stage 2: JSON -> ASCII/HTML
python -m midi2annotations.main /path/to/mariage.json --ascii /path/to/mariage.txt --html /path/to/mariage.html
```

Example ASCII system:

```text
RH:|f-------f--d#----|
LH:|g#d#f#---c#---g#c| 0:00
```

## Project layout

- `midi2annotations/main.py` exposes both CLIs: MIDI→JSON and JSON→ASCII/HTML.
- `midi2annotations/midi_parser.py` loads MIDI data with `pretty_midi` and extracts note-level timing.
- `midi2annotations/chord_grouping.py` groups near-simultaneous onsets into deterministic chord groups.
- `midi2annotations/hand_inference.py` applies a replaceable RH/LH heuristic.
- `midi2annotations/exporter.py` builds and writes the final JSON payload.
- `midi2annotations/note_schema.py` defines the dataclasses used across the pipeline.
- `midi2annotations/quantizer.py` maps stage-one JSON onto a fixed time grid for aligned rendering.
- `midi2annotations/renderer.py` renders aligned ASCII output from the fixed grid.
- `midi2annotations/html_renderer.py` renders the same layout as monospaced HTML with octave colors.

## CLI knobs (the ones you’ll actually tweak)

- `--group-tolerance` (seconds): how close onsets must be to be treated as a chord.
- `--hand-split-midi` (MIDI note number): split point for the RH/LH heuristic (default `60` = middle C).
- `--hand-mode` (`auto` | `split`): `auto` (default) uses MIDI track/channel separation when clearly separated, falling back to playable-span & continuity inference; `split` uses register/span inference only.
- `--time-step` (seconds, optional): omit for rhythm-adaptive compact spacing (default); pass a value (e.g., `0.05`) for fixed linear time-step spacing.
- `--system-width` (characters): target visible width per wrapped system in ASCII/HTML (default `50`, with a small flex window).

## Output JSON (high level)

The stage-one JSON is meant to be easy to consume for downstream renderers.

- Top-level keys: `notes`, `groups`, and optional `metadata`.
- `notes[]`: `pitch_midi`, `pitch_name`, `start_sec`, `end_sec`, `velocity`, `hand`, `chord_id`, plus source fields.
- `groups[]`: onset clusters with `start_sec`/`end_sec`, the `note_ids`, and the rendered pitch labels.

Schemas live in `midi2annotations/note_schema.py`.

## Hand labeling notes

Hand inference is intentionally simple and replaceable (`midi2annotations/hand_inference.py`):
- below the split → `LH`, at/above the split → `RH`
- mixed-register chords are split low-to-high
- a neighbor-smoothing pass reduces isolated flips near the split

Limitations: no voice separation; cross-hand passages and sustained overlaps can be mislabeled.

## Technical details

### Stage 1: MIDI → JSON (how parsing/export works)

- MIDI is loaded with `pretty_midi.PrettyMIDI(...)`, then each instrument’s `notes` are walked.
- Drum tracks are skipped when there are any non-drum notes (so percussion doesn’t pollute pitch output).
- Each extracted note becomes an `ExtractedNote` with `pitch_midi`, `start_sec`, `end_sec`, `velocity`, and instrument metadata.
- Notes are normalized into `NoteEvent` records:
  - stable sort order: `(start_sec, pitch_midi, end_sec, extraction_order)`
  - `pitch_name` is computed (e.g. `60` → `C4`), `duration_sec` is `max(0, end-start)`
- Chord grouping uses an onset “anchor” time:
  - while `note.start_sec - anchor_start <= group_tolerance`, notes stay in the same onset group
  - each onset group gets a `chord_id` (equal to its `onset_rank`), and a `ChordGroup` is exported
- Hand inference works at the onset-group level first, then fills per-note labels:
  - fast-path: if *all* groups sit above the split → everything `RH`; if *all* groups sit below → everything `LH`
  - single-register groups become `RH`/`LH` directly; mixed-register groups are split low-to-high by pitch
  - for odd-sized mixed groups, the middle note is assigned based on which side of `hand_split_midi` it’s on
  - a neighbor-smoothing pass can re-label an isolated flip when the previous and next groups agree and the current group’s average pitch is near the split (±6 semitones)
- Export builds `notes[]` / `groups[]`, and optionally adds derived `metadata` (`note_count`, `group_count`, config values, rounded timing fields).

### Stage 2: JSON → ASCII/HTML (how rendering works)

- The stage-one JSON is validated (must contain a top-level `notes` array).
- Notes are anchored by `chord_id` onset group so simultaneous RH/LH notes and chords never split across columns or collide with sequential notes.
- By default (`--time-step` omitted), the song's regular rhythmic pulse is estimated from inter-event intervals and mapped monotonically to compact dash counts (`2` dashes for regular pulse, `1` for faster subdivisions, sublinearly compressed up to `8` for long holds/rests). Passing `--time-step <sec>` switches to fixed linear interval spacing while preserving group anchoring and the ≥1 dash non-collision guarantee.
- Leading silence before the first note is trimmed (while elapsed `m:ss` timestamps remain anchored to true song time), and systems wrap by visible character width around `--system-width` with a small flex window.
- ASCII rendering writes `RH:|...|` and `LH:|...| m:ss` (timestamp is the system end time).
- HTML rendering uses the same cells, rendering each note label as a `<span>` with octave-based background color, bolded chords, and inline bold `RH:|`/`LH:|` labels for Google Docs copy/paste compatibility.
