"""Find a horizontal piano keyboard in one decoded BGR frame."""

from dataclasses import dataclass
import statistics

import cv2
import numpy as np

from video2midi.prefs import DEFAULT_BASE_OCTAVE, WHITE_NOTES

MIN_AUTO_OCTAVE_NOTES = 4
PIANO_MIN_MIDI = 21  # A0
PIANO_MAX_MIDI = 108  # C8
MIDDLE_C_MIDI = 60  # C4


@dataclass(frozen=True)
class OctaveDetection:
    """Result of auto-determining the song's base octave."""

    octave: int
    source: str  # 'auto' or 'fallback'
    reason: str
    note_count: int


def determine_base_octave(
    key_indices,
    first_note: int = 0,
    *,
    fallback: int = DEFAULT_BASE_OCTAVE,
    min_notes: int = MIN_AUTO_OCTAVE_NOTES,
) -> OctaveDetection:
    """Choose the best base octave (0..7) from detected note key indices.

    Prefers octaves that keep notes within the standard 88-key piano range
    (MIDI 21..108) while centering the note distribution on Middle C (MIDI 60),
    using the median (primary) and mean (secondary) for outlier robustness.
    Ties favor the higher octave, matching ``Keyboard.base_octave``.
    Falls back to ``fallback`` when there are too few notes or no candidate
    fits inside MIDI 0..127.
    """
    keys = [int(k) for k in key_indices]
    count = len(keys)
    if count < min_notes:
        return OctaveDetection(
            octave=fallback,
            source='fallback',
            reason=f'insufficient notes ({count} < {min_notes})',
            note_count=count,
        )

    min_key = min(keys)
    max_key = max(keys)
    med_key = statistics.median(keys)
    mean_key = statistics.mean(keys)

    candidates = []
    for octave in range(0, 8):
        base_midi = octave * 12 + first_note
        lo = base_midi + min_key
        hi = base_midi + max_key
        if lo < 0 or hi > 127:
            continue
        out_of_piano = sum(1 for k in keys if not (PIANO_MIN_MIDI <= base_midi + k <= PIANO_MAX_MIDI))
        out_ratio = out_of_piano / count
        med_midi = base_midi + med_key
        mean_midi = base_midi + mean_key
        center_error = abs(med_midi - MIDDLE_C_MIDI) + 0.5 * abs(mean_midi - MIDDLE_C_MIDI)
        candidates.append(((out_ratio, center_error, -octave), octave, lo, hi, med_midi))

    if not candidates:
        return OctaveDetection(
            octave=fallback,
            source='fallback',
            reason=f'note span {max_key - min_key + 1} keys cannot fit in MIDI 0..127',
            note_count=count,
        )

    _, best_octave, lo, hi, med_midi = min(candidates, key=lambda item: item[0])
    return OctaveDetection(
        octave=best_octave,
        source='auto',
        reason=f'{count} notes, MIDI {lo}–{hi}, median {med_midi:.1f}',
        note_count=count,
    )


@dataclass(frozen=True)
class Keyboard:
    first_note: int
    points: tuple[tuple[float, float], ...]

    @property
    def base_octave(self) -> int:
        """Choose the octave that puts middle C closest to the visible center."""
        # On a tie use the higher range (a 61-key instrument starts at C2).
        middle = self.first_note + (len(self.points) - 1) / 2
        return int((60 - middle + 6) // 12)


def _fit_row(pixels, local, contrast):
    """Fit the repeating two/three black-key groups to dark runs in a scanline."""
    row = pixels.astype(float) < local - .35 * contrast
    edges = np.flatnonzero(np.diff(np.r_[False, row, False]))
    starts, ends = edges[::2], edges[1::2]
    widths = ends - starts
    keep = (widths >= max(3, len(row) / 180)) & (widths < len(row) / 12)
    # A black key has a lighter neighbor on both sides, unlike a border.
    flanks = np.minimum(pixels[np.maximum(0, starts - 2)], pixels[np.minimum(len(row) - 1, ends + 1)])
    keep &= flanks > pixels[(starts + ends) // 2] + .1 * contrast
    centers = (starts[keep] + ends[keep] - 1) / 2
    if not 9 <= len(centers) <= 60:
        return None

    # Five black keys span one octave of seven white keys. Using the octave
    # avoids assuming black keys sit exactly halfway between white centers.
    spacing = np.median(centers[5:] - centers[:-5]) / 7
    if not 6 <= spacing <= len(row) / 12:
        return None
    units = centers / spacing
    # Average the fractional position on a circle so an offset near half a
    # key doesn't split the row across two different grid alignments.
    offset = np.angle(np.mean(np.exp(2j * np.pi * units))) / (2 * np.pi)
    boundaries = np.rint(units - offset).astype(int)
    # Try all seven possible locations of C. Missing black keys at E/F and
    # B/C distinguish a piano from a regular row of stripes.
    phases = (boundaries[None, :] - np.arange(7)[:, None]) % 7
    matches = (phases != 0) & (phases != 3)
    phase = int(matches.sum(axis=1).argmax())
    match = matches[phase]
    steps = boundaries[match] - phase
    if len(steps) < .85 * len(centers) or np.any(np.diff(steps) <= 0):
        return None
    # A small amount of camera perspective changes spacing across the row.
    grid = np.poly1d(np.polyfit(steps, centers[match], 2))
    error = np.abs(centers[match] - grid(steps)) / spacing
    accurate = error < .26
    expected = (steps[-1] - steps[0] + 1) * 5 / 7
    if accurate.sum() < max(9, .80 * expected, .8 * len(centers)):
        return None
    return grid, spacing, steps[accurate], centers[match][accurate]


def _locate_keys(gray, y, fit):
    grid, spacing, steps, centers = fit
    height, width = gray.shape
    # Track contrast between black faces and the bright gaps between them.
    # The white sampling row must extend below the black tips.
    gaps = np.rint((centers[1:] + centers[:-1]) / 2).astype(int)
    dark = np.median(gray[:, np.rint(centers).astype(int)], axis=1)
    light = np.median(gray[:, gaps], axis=1)
    contrast = light - dark
    band = contrast > max(10, .45 * contrast[y])
    if not band[y]:
        return None
    top = int(np.flatnonzero(~np.r_[False, band[:y]])[-1])
    end = y + int(np.flatnonzero(~np.r_[band[y:], False])[0])
    if end - top < spacing or end + .25 * spacing >= height:
        return None
    white_y = min(height - 1, end + round(.24 * (end - top)))
    threshold = (light[y] + dark[y]) / 2
    if dark[white_y] < threshold:
        return None
    # A glowing strike line can obscure the top of the black keys. Adaptive
    # extrapolates one row separation above the black pins to find the strike.
    start = max(0, top - round(.6 * spacing))
    brightness = dark[start:top + 1]
    if brightness.max() > max(brightness[0], brightness[-1]) + 30:
        top = start + int(brightness.argmax())
    black_y = (top + white_y) / 2

    # White keys occupy half-integer grid positions. Include the end keys
    # even when there is no adjacent black key (e.g. the final B and C).
    whites = np.arange(steps[0] - 3, steps[-1] + 3)
    xs = grid(whites + .5)
    if np.any(np.abs(np.diff(xs) / spacing - 1) > .15):
        return None
    inside = (xs >= 0) & (xs < width)
    # Edge keys may be much dimmer than the center under a spotlight.
    visible = inside & (gray[white_y, np.clip(xs.astype(int), 0, width - 1)] > dark[y] + .20 * contrast[y])
    if visible.sum() < .65 * inside.sum():
        return None
    first, last = whites[visible][[0, -1]]
    if first >= steps[0] or last < steps[-1]:
        return None

    measured = dict(zip(steps, centers))
    # A lit or covered key can lose its dark run. Borrow the offset from
    # the same black key in visible octaves (e.g. C# often sits left of center).
    offsets = centers - grid(steps)
    points = []
    for i in range(first, last + 1):
        if i > first and i % 7 not in (0, 3):
            if i not in measured:
                neighbors = offsets[steps % 7 == i % 7]
                measured[i] = grid(i) + (np.median(neighbors) if neighbors.size else 0)
            points.append((measured[i], black_y))
        points.append((grid(i + .5), white_y))
    return Keyboard(WHITE_NOTES[first % 7], tuple(points))


def detect_keyboard(frame: np.ndarray) -> Keyboard | None:
    """Return chromatic key centers in source pixels, or None on weak evidence."""
    height, width = frame.shape[:2]
    scale = min(1., 1280 / max(width, 1), 800 / max(height, 1))
    if width * scale < 100 or height * scale < 30:
        return None
    if scale < 1:
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # Local brightness compensates for shadows and glowing pressed notes.
    local = cv2.blur(gray, (gray.shape[1] // 16, 3))
    contrast = cv2.absdiff(gray, local).mean(axis=1)
    stride = max(1, len(gray) // 100)
    for y in np.argsort(contrast[::stride])[::-1][:20] * stride:
        if contrast[y] < 8:
            break
        fit = _fit_row(gray[y], local[y], contrast[y])
        if fit is not None:
            keyboard = _locate_keys(gray, y, fit)
            if keyboard is not None and keyboard.base_octave >= 0:
                return Keyboard(keyboard.first_note, tuple(
                    (float(x / scale), float(y / scale)) for x, y in keyboard.points))
    return None
