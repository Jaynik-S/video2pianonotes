"""ASCII renderer built on top of the group-anchored spaced score."""

from __future__ import annotations

from dataclasses import dataclass
import math

from .quantizer import QuantizedScore, RenderNote, ScoreEvent
from .validation import positive_integer


MAX_FLEX_WIDTH = 4


@dataclass(frozen=True)
class ColumnCell:
    """A single visual cell (event or gap run) for one hand."""

    token: str
    notes: tuple[RenderNote, ...]


@dataclass(frozen=True)
class RenderSystem:
    """A wrapped system containing RH and LH cells plus shared visual widths."""

    start_column: int
    rh_cells: tuple[ColumnCell, ...]
    lh_cells: tuple[ColumnCell, ...]
    cell_widths: tuple[int, ...]
    end_time_sec: float


def build_hand_sequence(
    columns: dict[int, list[RenderNote]],
    total_columns: int,
) -> list[ColumnCell]:
    """Build the full logical column sequence for one hand."""

    sequence: list[ColumnCell] = []
    for column_index in range(total_columns):
        notes_in_column = tuple(columns.get(column_index, []))
        token = "".join(note.pitch_label for note in notes_in_column) if notes_in_column else "-"
        sequence.append(ColumnCell(token=token, notes=notes_in_column))
    return sequence


def build_render_systems(score: QuantizedScore, system_width: int) -> list[RenderSystem]:
    """Wrap score events into visible-width systems with shared RH/LH alignment."""

    positive_integer(system_width, "system_width")

    events = score.events if score.events else _fallback_events_from_columns(score)
    if not events:
        return [
            RenderSystem(
                start_column=0,
                rh_cells=tuple(),
                lh_cells=tuple(),
                cell_widths=tuple(),
                end_time_sec=0.0,
            )
        ]

    duration_sec = _extract_duration_sec(score)
    flex = min(MAX_FLEX_WIDTH, system_width // 10)
    max_width = system_width + flex

    systems: list[RenderSystem] = []
    total_events = len(events)
    event_index = 0
    carry_dashes = 0
    carry_time_sec = events[0].start_sec

    while event_index < total_events or carry_dashes > 0:
        rh_cells: list[ColumnCell] = []
        lh_cells: list[ColumnCell] = []
        widths: list[int] = []
        cur_width = 0
        start_col = events[event_index].column_index if event_index < total_events else 0
        end_time_sec = carry_time_sec

        # Emit any carried dashes from an oversized single gap (only possible in fixed-step
        # mode with multi-second pauses or very narrow system widths).
        if carry_dashes > 0:
            take = min(carry_dashes, system_width)
            _append_gap_cell(rh_cells, lh_cells, widths, take)
            cur_width += take
            carry_dashes -= take
            if carry_dashes > 0:
                systems.append(
                    _make_system(start_col, rh_cells, lh_cells, widths, end_time_sec, duration_sec)
                )
                continue

        while event_index < total_events:
            event = events[event_index]
            unit_width = event.width + event.gap_after
            candidate_width = cur_width + unit_width

            if cur_width > 0:
                if candidate_width > max_width:
                    break
                if candidate_width > system_width:
                    is_last_event = event_index == total_events - 1
                    line_is_short = cur_width < system_width - flex
                    pause_follows = (
                        event_index > 0
                        and event.gap_after > events[event_index - 1].gap_after
                    )
                    if not (is_last_event or line_is_short or pause_follows):
                        break
            elif unit_width > max_width:
                # Single event + its trailing gap exceeds max_width on a fresh line
                # (e.g., multi-second rest in fixed --time-step mode): keep the event
                # intact and carry only the overflow trailing dashes to the next system.
                _append_event_cell(rh_cells, lh_cells, widths, event)
                cur_width += event.width
                end_time_sec = event.start_sec
                event_index += 1

                if event.gap_after > 0:
                    room = max(0, system_width - cur_width)
                    emit_now = min(event.gap_after, room)
                    if emit_now > 0:
                        _append_gap_cell(rh_cells, lh_cells, widths, emit_now)
                        cur_width += emit_now
                    carry_dashes = event.gap_after - emit_now
                    if carry_dashes > 0 and event_index < total_events:
                        next_t = events[event_index].start_sec
                        fraction = emit_now / event.gap_after
                        end_time_sec = event.start_sec + fraction * max(0.0, next_t - event.start_sec)
                        carry_time_sec = end_time_sec
                break

            _append_event_cell(rh_cells, lh_cells, widths, event)
            cur_width += event.width
            if event.gap_after > 0:
                _append_gap_cell(rh_cells, lh_cells, widths, event.gap_after)
                cur_width += event.gap_after
            end_time_sec = event.start_sec
            event_index += 1

        systems.append(
            _make_system(start_col, rh_cells, lh_cells, widths, end_time_sec, duration_sec)
        )

    return systems


def render_ascii(score: QuantizedScore, system_width: int = 50) -> str:
    """Render the spaced score into wrapped ASCII notation."""

    systems = build_render_systems(score, system_width=system_width)
    blocks: list[str] = []
    for system in systems:
        rh_line = _render_ascii_line("RH", system.rh_cells, system.cell_widths)
        lh_line = _render_ascii_line(
            "LH",
            system.lh_cells,
            system.cell_widths,
            suffix=format_elapsed_time(system.end_time_sec),
        )
        blocks.append(f"{rh_line}\n{lh_line}")
    return "\n\n".join(blocks)


def format_elapsed_time(seconds: float) -> str:
    """Format elapsed time as m:ss using floor-to-second semantics."""

    total_seconds = max(0, math.floor(seconds))
    minutes, remainder = divmod(total_seconds, 60)
    return f"{minutes}:{remainder:02d}"


def _append_event_cell(
    rh_cells: list[ColumnCell],
    lh_cells: list[ColumnCell],
    widths: list[int],
    event: ScoreEvent,
) -> None:
    rh_cells.append(ColumnCell(token=event.rh_token or "-", notes=event.rh_notes))
    lh_cells.append(ColumnCell(token=event.lh_token or "-", notes=event.lh_notes))
    widths.append(event.width)


def _append_gap_cell(
    rh_cells: list[ColumnCell],
    lh_cells: list[ColumnCell],
    widths: list[int],
    gap_width: int,
) -> None:
    gap_cell = ColumnCell(token="-", notes=tuple())
    rh_cells.append(gap_cell)
    lh_cells.append(gap_cell)
    widths.append(gap_width)


def _make_system(
    start_column: int,
    rh_cells: list[ColumnCell],
    lh_cells: list[ColumnCell],
    widths: list[int],
    end_time_sec: float,
    duration_sec: float | None,
) -> RenderSystem:
    if duration_sec is not None:
        end_time_sec = min(end_time_sec, duration_sec)
    return RenderSystem(
        start_column=start_column,
        rh_cells=tuple(rh_cells),
        lh_cells=tuple(lh_cells),
        cell_widths=tuple(widths),
        end_time_sec=end_time_sec,
    )


def _fallback_events_from_columns(score: QuantizedScore) -> tuple[ScoreEvent, ...]:
    """Reconstruct ScoreEvents when a caller constructs QuantizedScore manually without events."""

    occupied_cols = sorted(set(score.rh_columns) | set(score.lh_columns))
    if not occupied_cols:
        return ()

    events: list[ScoreEvent] = []
    for idx, col in enumerate(occupied_cols):
        rh = tuple(sorted(score.rh_columns.get(col, ()), key=lambda n: (n.pitch_midi, n.id)))
        lh = tuple(sorted(score.lh_columns.get(col, ()), key=lambda n: (n.pitch_midi, n.id)))
        all_notes = rh + lh
        rh_token = "".join(note.pitch_label for note in rh)
        lh_token = "".join(note.pitch_label for note in lh)
        gap_after = max(1, occupied_cols[idx + 1] - col - 1) if idx + 1 < len(occupied_cols) else 0
        events.append(
            ScoreEvent(
                chord_id=min(note.chord_id for note in all_notes),
                start_sec=min(note.start_sec for note in all_notes),
                column_index=col,
                rh_notes=rh,
                lh_notes=lh,
                rh_token=rh_token,
                lh_token=lh_token,
                width=max(len(rh_token), len(lh_token), 1),
                gap_after=gap_after,
            )
        )
    return tuple(events)


def _render_ascii_line(
    label: str,
    cells: tuple[ColumnCell, ...],
    widths: tuple[int, ...],
    suffix: str | None = None,
) -> str:
    body = "".join(_render_ascii_cell(cell, width) for cell, width in zip(cells, widths))
    rendered = f"{label}:|{body}|"
    if suffix:
        rendered = f"{rendered} {suffix}"
    return rendered


def _render_ascii_cell(cell: ColumnCell, width: int) -> str:
    if not cell.notes:
        return "-" * width
    return f"{cell.token}{'-' * (width - len(cell.token))}"


def _extract_duration_sec(score: QuantizedScore) -> float | None:
    duration_value = score.metadata.get("duration_sec")
    if duration_value is None:
        return None
    try:
        return float(duration_value)
    except (TypeError, ValueError):
        return None
