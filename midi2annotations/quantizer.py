"""Group-anchored quantization and rhythm-adaptive spacing for stage-two rendering."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from statistics import median
from typing import Any

from .validation import finite_seconds, midi_integer, positive_integer


PITCH_NAME_PATTERN = re.compile(r"^([A-Ga-g](?:#)?)(-?\d+)$")
VALID_HANDS = {"RH", "LH"}

ADAPTIVE_MIN_IOI_SEC = 0.06
ADAPTIVE_MAX_IOI_SEC = 1.5
ADAPTIVE_DEFAULT_PULSE_SEC = 0.2
ADAPTIVE_BASE_DASHES = 2.0
ADAPTIVE_GAP_EXPONENT = 0.68
ADAPTIVE_MAX_GAP_DASHES = 8
ADAPTIVE_KDE_STEPS = 80
ADAPTIVE_KDE_BANDWIDTH = 0.14
ADAPTIVE_PEAK_THRESHOLD = 0.35


@dataclass(frozen=True)
class RenderConfig:
    """Configuration shared by ASCII and HTML renderers."""

    time_step_sec: float | None = None
    system_width: int = 50

    def __post_init__(self) -> None:
        if self.time_step_sec is not None:
            finite_seconds(self.time_step_sec, "time_step_sec", positive=True)
        positive_integer(self.system_width, "system_width")


@dataclass(frozen=True)
class RenderNote:
    """Note event normalized for aligned rendering."""

    id: int
    pitch_midi: int
    pitch_label: str
    octave: int
    hand: str
    chord_id: int
    start_sec: float
    column_index: int


@dataclass(frozen=True)
class ScoreEvent:
    """Atomic onset group rendered simultaneously across RH and LH."""

    chord_id: int
    start_sec: float
    column_index: int
    rh_notes: tuple[RenderNote, ...]
    lh_notes: tuple[RenderNote, ...]
    rh_token: str
    lh_token: str
    width: int
    gap_after: int


@dataclass
class QuantizedScore:
    """Normalized and spaced score representation built from stage-one JSON."""

    source_path: str
    metadata: dict[str, Any]
    time_step_sec: float | None
    notes: list[RenderNote]
    rh_columns: dict[int, list[RenderNote]]
    lh_columns: dict[int, list[RenderNote]]
    max_column_index: int
    events: tuple[ScoreEvent, ...] = ()
    pulse_sec: float | None = None

    @property
    def total_columns(self) -> int:
        """Return the total number of logical time columns in the score."""

        return self.max_column_index + 1 if self.max_column_index >= 0 else 0


def load_note_event_json(path: str | Path) -> dict[str, Any]:
    """Load the stage-one JSON file from disk."""

    json_path = Path(path)
    if json_path.suffix.lower() != ".json":
        raise ValueError(f"Expected a .json file, got '{json_path.suffix or '<no extension>'}'")
    if not json_path.exists():
        raise FileNotFoundError(f"JSON file not found: {json_path}")

    with json_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    _validate_payload(payload)
    return payload


def estimate_pulse_sec(intervals: list[float]) -> float:
    """Estimate a song's regular rhythmic pulse from positive inter-event intervals."""

    valid = sorted(
        dt for dt in intervals if ADAPTIVE_MIN_IOI_SEC <= dt <= ADAPTIVE_MAX_IOI_SEC
    )
    if not valid:
        return ADAPTIVE_DEFAULT_PULSE_SEC

    logs = [math.log(dt) for dt in valid]
    lo, hi = logs[0], logs[-1]
    if hi - lo < 1e-6:
        return float(valid[0])

    grid = [lo + (hi - lo) * idx / ADAPTIVE_KDE_STEPS for idx in range(ADAPTIVE_KDE_STEPS + 1)]
    inv_bw = 1.0 / ADAPTIVE_KDE_BANDWIDTH
    densities = [
        sum(math.exp(-0.5 * ((log_dt - point) * inv_bw) ** 2) for log_dt in logs)
        for point in grid
    ]

    peaks: list[tuple[float, float]] = []
    for idx, point in enumerate(grid):
        left = densities[idx - 1] if idx > 0 else -1.0
        right = densities[idx + 1] if idx + 1 < len(grid) else -1.0
        if densities[idx] >= left and densities[idx] >= right:
            near = [
                dt
                for dt, log_dt in zip(valid, logs)
                if abs(log_dt - point) <= ADAPTIVE_KDE_BANDWIDTH
            ]
            if near:
                peaks.append((densities[idx], float(median(near))))

    if not peaks:
        return float(median(valid))

    max_density = max(density for density, _ in peaks)
    strong_peaks = sorted(
        pulse for density, pulse in peaks if density >= ADAPTIVE_PEAK_THRESHOLD * max_density
    )
    return strong_peaks[0]


def compute_adaptive_gap_dashes(delta_sec: float, pulse_sec: float) -> int:
    """Map an inter-event interval to monotonic, sublinearly compressed dash counts."""

    delta_sec = finite_seconds(delta_sec, "delta_sec")
    pulse_sec = finite_seconds(pulse_sec, "pulse_sec", positive=True)
    if delta_sec <= 0.0:
        return 1
    ratio = delta_sec / pulse_sec
    scaled = ADAPTIVE_BASE_DASHES * (ratio ** ADAPTIVE_GAP_EXPONENT)
    rounded = int(math.floor(scaled + 0.5))
    return max(1, min(ADAPTIVE_MAX_GAP_DASHES, rounded))


def compute_fixed_gap_dashes(delta_sec: float, time_step_sec: float) -> int:
    """Map an inter-event interval to monotonic dash counts for a fixed time step."""

    delta_sec = finite_seconds(delta_sec, "delta_sec")
    time_step_sec = finite_seconds(time_step_sec, "time_step_sec", positive=True)
    if delta_sec <= 0.0:
        return 1
    steps = quantize_start_time(delta_sec, time_step_sec)
    return max(1, steps - 1)


def quantize_note_events(
    payload: dict[str, Any],
    time_step_sec: float | None = None,
    source_path: str = "<memory>",
) -> QuantizedScore:
    """Convert note-event JSON into a group-anchored, spaced score."""

    if time_step_sec is not None:
        time_step_sec = finite_seconds(time_step_sec, "time_step_sec", positive=True)
    _validate_payload(payload)

    parsed_notes = [_parse_raw_note(raw_note) for raw_note in payload.get("notes", [])]
    if not parsed_notes:
        return QuantizedScore(
            source_path=source_path,
            metadata=dict(payload.get("metadata", {})),
            time_step_sec=time_step_sec,
            notes=[],
            rh_columns={},
            lh_columns={},
            max_column_index=-1,
            events=(),
            pulse_sec=None,
        )

    notes_by_chord: dict[int, list[_ParsedNote]] = {}
    for parsed in parsed_notes:
        notes_by_chord.setdefault(parsed.chord_id, []).append(parsed)

    ordered_groups = sorted(
        (
            (min(note.start_sec for note in group_notes), chord_id, group_notes)
            for chord_id, group_notes in notes_by_chord.items()
        ),
        key=lambda item: (item[0], item[1]),
    )

    intervals = [
        max(0.0, ordered_groups[idx + 1][0] - ordered_groups[idx][0])
        for idx in range(len(ordered_groups) - 1)
    ]

    pulse_sec: float | None = None
    if time_step_sec is None:
        pulse_sec = estimate_pulse_sec(intervals)
        gap_counts = [compute_adaptive_gap_dashes(dt, pulse_sec) for dt in intervals]
    else:
        gap_counts = [compute_fixed_gap_dashes(dt, time_step_sec) for dt in intervals]

    quantized_notes: list[RenderNote] = []
    rh_columns: dict[int, list[RenderNote]] = {}
    lh_columns: dict[int, list[RenderNote]] = {}
    events: list[ScoreEvent] = []
    max_column_index = -1

    running_col = 0
    for idx, (group_start_sec, chord_id, group_notes) in enumerate(ordered_groups):
        if time_step_sec is not None:
            col_index = quantize_start_time(group_start_sec, time_step_sec)
        else:
            col_index = running_col

        rh_render: list[RenderNote] = []
        lh_render: list[RenderNote] = []
        for parsed in sorted(group_notes, key=lambda note: (note.pitch_midi, note.id)):
            render_note = RenderNote(
                id=parsed.id,
                pitch_midi=parsed.pitch_midi,
                pitch_label=parsed.pitch_label,
                octave=parsed.octave,
                hand=parsed.hand,
                chord_id=parsed.chord_id,
                start_sec=parsed.start_sec,
                column_index=col_index,
            )
            quantized_notes.append(render_note)
            if render_note.hand == "RH":
                rh_render.append(render_note)
                rh_columns.setdefault(col_index, []).append(render_note)
            else:
                lh_render.append(render_note)
                lh_columns.setdefault(col_index, []).append(render_note)
            max_column_index = max(max_column_index, col_index)

        rh_token = "".join(note.pitch_label for note in rh_render)
        lh_token = "".join(note.pitch_label for note in lh_render)
        gap_after = gap_counts[idx] if idx < len(gap_counts) else 0
        events.append(
            ScoreEvent(
                chord_id=chord_id,
                start_sec=group_start_sec,
                column_index=col_index,
                rh_notes=tuple(rh_render),
                lh_notes=tuple(lh_render),
                rh_token=rh_token,
                lh_token=lh_token,
                width=max(len(rh_token), len(lh_token), 1),
                gap_after=gap_after,
            )
        )
        running_col += 1 + gap_after

    for columns in (rh_columns, lh_columns):
        for notes_in_column in columns.values():
            notes_in_column.sort(key=lambda note: (note.pitch_midi, note.id))

    return QuantizedScore(
        source_path=source_path,
        metadata=dict(payload.get("metadata", {})),
        time_step_sec=time_step_sec,
        notes=sorted(quantized_notes, key=lambda note: (note.column_index, note.pitch_midi, note.id)),
        rh_columns=rh_columns,
        lh_columns=lh_columns,
        max_column_index=max_column_index,
        events=tuple(events),
        pulse_sec=pulse_sec,
    )


def load_and_quantize_json(
    path: str | Path, time_step_sec: float | None = None
) -> QuantizedScore:
    """Load a stage-one JSON file and build a spaced score."""

    payload = load_note_event_json(path)
    return quantize_note_events(
        payload, time_step_sec=time_step_sec, source_path=str(Path(path).resolve())
    )


def quantize_start_time(start_sec: float, time_step_sec: float) -> int:
    """Convert a note onset time into a stable column index using half-up rounding."""

    start_sec = finite_seconds(start_sec, "start_sec")
    time_step_sec = finite_seconds(time_step_sec, "time_step_sec", positive=True)
    position = start_sec / time_step_sec
    if not math.isfinite(position):
        raise ValueError("start_sec / time_step_sec is too large to quantize")
    column = math.floor(position)
    fraction = position - column
    # Correct one-ULP division drift only at a fractional half-grid boundary.
    if fraction >= 0.5 or (fraction > 0 and 0.5 - fraction <= math.ulp(position)):
        column += 1
    return column


@dataclass(frozen=True)
class _ParsedNote:
    id: int
    pitch_midi: int
    pitch_label: str
    octave: int
    hand: str
    chord_id: int
    start_sec: float


def _validate_payload(payload: Any) -> None:
    if not isinstance(payload, dict):
        raise ValueError("Input JSON root must be an object")
    if not isinstance(payload.get("notes"), list):
        raise ValueError("Input JSON must contain a top-level 'notes' array")
    if not isinstance(payload.get("metadata", {}), dict):
        raise ValueError("Input JSON metadata must be an object")
    duration = payload.get("metadata", {}).get("duration_sec")
    if duration is not None:
        finite_seconds(duration, "metadata.duration_sec")
    for index, note in enumerate(payload["notes"]):
        if not isinstance(note, dict):
            raise ValueError(f"notes[{index}] must be an object")


def normalize_pitch_name(pitch_name: str) -> tuple[str, int]:
    """Convert stage-one pitch names like 'C#4' into ('c#', 4)."""

    match = PITCH_NAME_PATTERN.match(pitch_name)
    if not match:
        raise ValueError(f"Unsupported pitch name format: {pitch_name}")
    note_label, octave = match.groups()
    return note_label.lower(), int(octave)


def _parse_raw_note(raw_note: dict[str, Any]) -> _ParsedNote:
    try:
        pitch_label, octave = normalize_pitch_name(str(raw_note["pitch_name"]))
        hand = str(raw_note["hand"])
        start_sec = finite_seconds(raw_note["start_sec"], "start_sec")
        pitch_midi = midi_integer(raw_note["pitch_midi"], "pitch_midi")
        note_id = int(raw_note["id"])
        chord_id = int(raw_note["chord_id"])
    except KeyError as exc:
        raise ValueError(f"Missing required note field: {exc.args[0]}") from exc
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid note value: {exc}") from exc

    if hand not in VALID_HANDS:
        raise ValueError(
            f"Unsupported hand value '{hand}'. Expected one of {sorted(VALID_HANDS)}"
        )
    for field in ("end_sec", "duration_sec"):
        if field in raw_note:
            finite_seconds(raw_note[field], field)
    if "velocity" in raw_note:
        midi_integer(raw_note["velocity"], "velocity")
    if not isinstance(raw_note.get("metadata", {}), dict):
        raise ValueError("Note metadata must be an object")

    return _ParsedNote(
        id=note_id,
        pitch_midi=pitch_midi,
        pitch_label=pitch_label,
        octave=octave,
        hand=hand,
        chord_id=chord_id,
        start_sec=start_sec,
    )
