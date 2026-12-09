"""Round-trip musical-correctness verification for rendered ASCII and HTML annotations."""

from __future__ import annotations

from dataclasses import dataclass
import html
from html.parser import HTMLParser
import re

from .html_renderer import OCTAVE_COLORS
from .quantizer import QuantizedScore


_LINE_PATTERN = re.compile(r"^(RH|LH):\|([^|]*)\|(?: (\d+:\d{2}))?$")
_NOTE_TOKEN_PATTERN = re.compile(r"[a-g]#?")


class AnnotationVerificationError(AssertionError):
    """Raised when rendered annotations violate a musical-correctness invariant."""


@dataclass(frozen=True)
class ParsedAsciiSystem:
    """Single RH/LH block parsed back from rendered ASCII text."""

    rh_body: str
    lh_body: str
    timestamp: str


@dataclass(frozen=True)
class ParsedHtmlNote:
    """Single rendered note span parsed back from HTML."""

    hand: str
    col_start: int
    pitch_label: str
    background: str
    foreground: str
    font_weight: str


def parse_ascii_systems(ascii_text: str) -> list[ParsedAsciiSystem]:
    """Parse rendered ASCII annotation text into RH/LH system blocks."""

    blocks = [block for block in ascii_text.strip("\r\n").split("\n\n") if block.strip()]
    systems: list[ParsedAsciiSystem] = []
    for block_idx, block in enumerate(blocks):
        lines = block.splitlines()
        if len(lines) != 2:
            raise AnnotationVerificationError(
                f"Block {block_idx} expected 2 lines (RH/LH), got {len(lines)}"
            )
        rh_match = _LINE_PATTERN.match(lines[0])
        lh_match = _LINE_PATTERN.match(lines[1])
        if not rh_match or rh_match.group(1) != "RH":
            raise AnnotationVerificationError(f"Malformed RH line in block {block_idx}: {lines[0]!r}")
        if not lh_match or lh_match.group(1) != "LH" or not lh_match.group(3):
            raise AnnotationVerificationError(f"Malformed LH line in block {block_idx}: {lines[1]!r}")
        systems.append(
            ParsedAsciiSystem(
                rh_body=rh_match.group(2),
                lh_body=lh_match.group(2),
                timestamp=lh_match.group(3),
            )
        )
    return systems


def parse_html_annotation(html_text: str) -> tuple[str, list[ParsedHtmlNote], list[str]]:
    """Parse rendered HTML back into plain ASCII text, positioned note spans, and label styles."""

    class _ScoreHtmlParser(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.in_div = False
            self.div_lines: list[str] = []
            self.cur_buf: list[str] = []
            self.label_styles: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = dict(attrs)
            if tag == "div" and attr_map.get("style"):
                self.in_div = True
                self.cur_buf = []
            elif tag == "span" and self.in_div:
                cls = attr_map.get("class", "") or ""
                style = attr_map.get("style", "") or ""
                if "line-label" in cls:
                    self.label_styles.append(style)

        def handle_endtag(self, tag: str) -> None:
            if tag == "div" and self.in_div:
                self.div_lines.append("".join(self.cur_buf))
                self.in_div = False

        def handle_data(self, data: str) -> None:
            if self.in_div:
                self.cur_buf.append(data)

    parser = _ScoreHtmlParser()
    parser.feed(html_text)

    ascii_lines = ["" if line == "\u200b" else line for line in parser.div_lines]

    # Re-parse per-div note spans with their global offsets.
    parsed_notes: list[ParsedHtmlNote] = []
    div_pattern = re.compile(r'<div style="[^"]+">(.*?)</div>')
    note_pattern = re.compile(r'<span class="note" style="([^"]+)">([^<]+)</span>')
    cur_global = 0
    for raw_div in div_pattern.findall(html_text):
        plain = html.unescape(re.sub(r"<[^>]+>", "", raw_div))
        if plain == "\u200b":
            continue
        match = _LINE_PATTERN.match(plain)
        if not match:
            continue
        hand, body = match.group(1), match.group(2)
        # Strip opening label span and closing pipe+timestamp to isolate body HTML.
        body_start = raw_div.find(":|</span>")
        if body_start < 0:
            continue
        after_open = raw_div[body_start + len(":|</span>") :]
        close_pipe = after_open.rfind("|")
        body_html = after_open[:close_pipe]

        local_col = 0
        pos = 0
        for span_match in note_pattern.finditer(body_html):
            prefix_text = html.unescape(re.sub(r"<[^>]+>", "", body_html[pos : span_match.start()]))
            local_col += len(prefix_text)
            style_str, label_raw = span_match.group(1), html.unescape(span_match.group(2))
            bg = _extract_css_prop(style_str, "background")
            fg = _extract_css_prop(style_str, "color")
            fw = _extract_css_prop(style_str, "font-weight")
            parsed_notes.append(
                ParsedHtmlNote(
                    hand=hand,
                    col_start=cur_global + local_col,
                    pitch_label=label_raw,
                    background=bg,
                    foreground=fg,
                    font_weight=fw,
                )
            )
            local_col += len(label_raw)
            pos = span_match.end()

        if hand == "LH":
            cur_global += len(body)

    return "\n".join(ascii_lines), parsed_notes, parser.label_styles


def verify_rendered_annotation(
    score: QuantizedScore,
    ascii_text: str,
    html_text: str | None = None,
    *,
    system_width: int | None = None,
) -> None:
    """Verify all 7 musical-correctness invariants on rendered ASCII and optional HTML outputs."""

    systems = parse_ascii_systems(ascii_text)
    if not score.events:
        if len(systems) != 1 or systems[0].rh_body != "" or systems[0].lh_body != "":
            raise AnnotationVerificationError("Empty score must render a single empty RH/LH block")
        if html_text is not None:
            html_ascii, html_notes, _ = parse_html_annotation(html_text)
            if html_ascii != ascii_text:
                raise AnnotationVerificationError("HTML visible text differs from ASCII for empty score")
            if html_notes:
                raise AnnotationVerificationError("Empty score must not render HTML note spans")
        return

    # 7. Layout, equal line lengths, no empty blocks, monotonic timestamps, flex width bounds.
    prev_ts_sec = -1
    max_allowed_width = (
        system_width + min(4, system_width // 10) if system_width is not None else None
    )
    single_event_max_width = max(event.width for event in score.events)
    for idx, sys_block in enumerate(systems):
        if len(sys_block.rh_body) != len(sys_block.lh_body):
            raise AnnotationVerificationError(
                f"System {idx} RH/LH body length mismatch: "
                f"{len(sys_block.rh_body)} != {len(sys_block.lh_body)}"
            )
        if len(sys_block.rh_body) == 0:
            raise AnnotationVerificationError(f"System {idx} is empty for a non-empty score")
        ts_sec = _timestamp_to_seconds(sys_block.timestamp)
        if ts_sec < prev_ts_sec:
            raise AnnotationVerificationError(
                f"Timestamps went backwards at system {idx}: {sys_block.timestamp}"
            )
        prev_ts_sec = ts_sec
        if (
            max_allowed_width is not None
            and score.time_step_sec is None
            and len(sys_block.rh_body) > max(max_allowed_width, single_event_max_width + 8)
        ):
            raise AnnotationVerificationError(
                f"System {idx} width {len(sys_block.rh_body)} exceeds flex ceiling {max_allowed_width}"
            )

    full_rh = "".join(s.rh_body for s in systems)
    full_lh = "".join(s.lh_body for s in systems)

    rh_runs = _extract_occupied_runs(full_rh)
    lh_runs = _extract_occupied_runs(full_lh)
    rh_by_col = {col: token for col, token in rh_runs}
    lh_by_col = {col: token for col, token in lh_runs}

    # 3 & 4. Bijection between rendered onset columns and source ScoreEvents.
    rendered_cols = sorted(set(rh_by_col) | set(lh_by_col))
    if len(rendered_cols) != len(score.events):
        raise AnnotationVerificationError(
            f"Rendered onset count ({len(rendered_cols)}) != source event count ({len(score.events)})"
        )

    rendered_gaps: list[int] = []
    for idx, (col, event) in enumerate(zip(rendered_cols, score.events)):
        rh_tok = rh_by_col.get(col, "")
        lh_tok = lh_by_col.get(col, "")
        if rh_tok != event.rh_token or lh_tok != event.lh_token:
            raise AnnotationVerificationError(
                f"Event {idx} mismatch at col {col}: rendered (RH={rh_tok!r}, LH={lh_tok!r}) "
                f"!= expected (RH={event.rh_token!r}, LH={event.lh_token!r})"
            )
        if idx + 1 < len(rendered_cols):
            next_col = rendered_cols[idx + 1]
            ev_width = max(len(rh_tok), len(lh_tok), 1)
            gap = next_col - (col + ev_width)
            if gap < 1:
                raise AnnotationVerificationError(
                    f"Non-simultaneous events {idx} and {idx + 1} collided with gap={gap} (< 1 dash)"
                )
            if gap != event.gap_after:
                raise AnnotationVerificationError(
                    f"Rendered gap after event {idx} ({gap}) != planned gap ({event.gap_after})"
                )
            rendered_gaps.append(gap)

    # 1 & 2. Per-hand note sequence preservation.
    expected_rh_seq = [n.pitch_label for ev in score.events for n in ev.rh_notes]
    expected_lh_seq = [n.pitch_label for ev in score.events for n in ev.lh_notes]
    actual_rh_seq = [tok for _, run in rh_runs for tok in _NOTE_TOKEN_PATTERN.findall(run)]
    actual_lh_seq = [tok for _, run in lh_runs for tok in _NOTE_TOKEN_PATTERN.findall(run)]
    if actual_rh_seq != expected_rh_seq:
        raise AnnotationVerificationError("Rendered RH note sequence differs from source events")
    if actual_lh_seq != expected_lh_seq:
        raise AnnotationVerificationError("Rendered LH note sequence differs from source events")

    # 5. Monotonic relative timing across all inter-event intervals.
    intervals = [
        max(0.0, score.events[i + 1].start_sec - score.events[i].start_sec)
        for i in range(len(score.events) - 1)
    ]
    sorted_pairs = sorted(zip(intervals, rendered_gaps), key=lambda item: item[0])
    max_gap_so_far = 0
    for idx, (dt, gap) in enumerate(sorted_pairs):
        if idx > 0 and dt > sorted_pairs[idx - 1][0] + 1e-9 and gap < max_gap_so_far:
            raise AnnotationVerificationError(
                f"Non-monotonic spacing: interval {dt:.6f}s got {gap} dashes "
                f"after a shorter interval got {max_gap_so_far} dashes"
            )
        max_gap_so_far = max(max_gap_so_far, gap)

    # 6. HTML parity, exact octave colors, chord bolding, and inline label bolding.
    if html_text is not None:
        html_ascii, html_notes, label_styles = parse_html_annotation(html_text)
        if html_ascii != ascii_text:
            raise AnnotationVerificationError("Rendered HTML visible text does not match ASCII")
        if any("font-weight:700" not in style for style in label_styles):
            raise AnnotationVerificationError("All RH:/LH: line labels must have inline font-weight:700")

        expected_html_notes: list[tuple[str, int, str, str, str, str]] = []
        for col, event in zip(rendered_cols, score.events):
            for hand, notes_in_hand in (("RH", event.rh_notes), ("LH", event.lh_notes)):
                is_chord = len(notes_in_hand) > 1
                offset = 0
                for note in notes_in_hand:
                    bg = OCTAVE_COLORS.get(note.octave, "#d9d9d9")
                    fg = "#ffffff" if bg.lower() == "#000000" else "#111111"
                    fw = "700" if is_chord else "400"
                    expected_html_notes.append((hand, col + offset, note.pitch_label, bg, fg, fw))
                    offset += len(note.pitch_label)

        actual_html_notes = [
            (n.hand, n.col_start, n.pitch_label, n.background.lower(), n.foreground.lower(), n.font_weight)
            for n in html_notes
        ]
        # Order HTML notes by (col_start, hand_order) to match system-by-system RH-then-LH emission.
        hand_rank = {"RH": 0, "LH": 1}
        actual_sorted = sorted(actual_html_notes, key=lambda item: (item[1], hand_rank[item[0]]))
        expected_sorted = sorted(expected_html_notes, key=lambda item: (item[1], hand_rank[item[0]]))
        if actual_sorted != expected_sorted:
            raise AnnotationVerificationError(
                "Rendered HTML notes/octaves/bolding do not match source score events"
            )


def _extract_occupied_runs(line_body: str) -> list[tuple[int, str]]:
    runs: list[tuple[int, str]] = []
    idx = 0
    length = len(line_body)
    while idx < length:
        if line_body[idx] == "-":
            idx += 1
            continue
        start = idx
        while idx < length and line_body[idx] != "-":
            idx += 1
        runs.append((start, line_body[start:idx]))
    return runs


def _timestamp_to_seconds(timestamp: str) -> int:
    minutes, seconds = timestamp.split(":")
    return int(minutes) * 60 + int(seconds)


def _extract_css_prop(style_str: str, prop_name: str) -> str:
    for part in style_str.split(";"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        if key.strip().lower() == prop_name.lower():
            return value.strip()
    return ""
