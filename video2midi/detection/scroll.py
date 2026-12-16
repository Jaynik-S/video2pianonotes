"""Streaming scroll-space piano-roll reconstruction for adaptive falling-note detection.

Instead of running multi-threshold 2D contour detection and per-box tracking on
every frame through strike-zone glow and particles, this module models the true
generative geometry of falling-note videos:

1. A single global vertical scroll clock S(t) measured via zero-bias multi-band
   vertical-gradient template matching across the upper/mid ROI.
2. Multi-height scroll-aligned temporal median accumulation across well-spaced
   screen probe heights, erasing non-scrolling particles, flames, watermarks,
   and strike-line bloom while preserving solid, gradient, transparent, glowing,
   text-overprinted, and hollow/outlined bars—with zero ROI-clipping censorship
   on arbitrarily long holds.
3. Quiet-row static column-background subtraction, full-width beat-line removal,
   top-k per-component halo trimming, hollow-interior filling, chromatic vertical
   seam splitting, and row-span nearest-pin decoding with bounded O(1) memory.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import deque
from dataclasses import dataclass
import math
from typing import Callable

import cv2
import numpy as np

from video2midi.transcription import TimedNote
from .regions import DetectionRegion


@dataclass(frozen=True)
class TrackedBar:
    """Immutable snapshot of an active or upcoming bar in adaptive tracking."""

    track_id: int
    key_index: int
    channel: int | None
    status: str
    onset: float | None
    release: float | None
    speed: float | None
    confidence: float
    uncertainty_sec: float | None


@dataclass(frozen=True)
class TrackingResult:
    timestamp: float
    notes: tuple[TimedNote, ...]
    tracks: tuple[TrackedBar, ...]
    scene_cut: bool = False


def _check_time(value: float, name: str) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f'{name} must be finite nonnegative source seconds')


def _nearest_pin(pin_xs: np.ndarray, center: float) -> int:
    pos = bisect_left(pin_xs, center)
    if pos == len(pin_xs) or (pos > 0 and center - pin_xs[pos - 1] <= pin_xs[pos] - center):
        pos -= 1
    return pos


def _make_scroll_strip(crop: np.ndarray, corr_h: int, strip_w: int) -> np.ndarray:
    """Compact vertical-gradient feature strip preserving full vertical resolution."""
    sub = crop[:corr_h]
    if sub.shape[1] != strip_w:
        sub = cv2.resize(sub, (strip_w, corr_h), interpolation=cv2.INTER_AREA)
    sub_f = sub.astype(np.float32)
    gy = sub_f[2:] - sub_f[:-2]
    if strip_w >= 24:
        gy -= np.median(gy, axis=1, keepdims=True)
    return gy


def _match_1d(p_mat: np.ndarray, c_mat: np.ndarray, neg_s: int) -> tuple[float, float] | None:
    res = cv2.matchTemplate(c_mat, p_mat, cv2.TM_CCOEFF_NORMED).ravel()
    best_i = int(np.argmax(res))
    peak = float(res[best_i])
    if peak < 0.35 or not math.isfinite(peak):
        return None
    if 0 < best_i < len(res) - 1:
        y0, y1, y2 = float(res[best_i - 1]), float(res[best_i]), float(res[best_i + 1])
        denom = y0 - 2.0 * y1 + y2
        dk = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-9 else 0.0
        dk = max(-0.5, min(0.5, dk))
    else:
        dk = 0.0
    return (best_i - neg_s) + dk, peak


def _estimate_scroll_shift(
    prev_gy: np.ndarray,
    curr_gy: np.ndarray,
    max_shift: int,
    neg_shift: int,
) -> tuple[float | None, float, bool]:
    """Zero-bias sub-pixel vertical shift via multi-band TM_CCOEFF_NORMED.

    Template comes strictly from the interior [neg_s : h - max_s] of prev_gy
    so every candidate shift in [-neg_s, +max_s] has 100% identical overlap.
    Returns (shift_px, confidence, had_texture).
    """
    h, w, _ = curr_gy.shape
    max_s = min(max_shift, max(2, h // 3))
    neg_s = min(neg_shift, max(2, h // 6))
    tmpl_h = h - max_s - neg_s
    if tmpl_h < 8 or max_s < 2:
        return None, 0.0, False

    p_roi = prev_gy[neg_s:neg_s + tmpl_h]
    p_sharp_sq = np.where(np.abs(p_roi) >= 7.0, p_roi * p_roi, 0.0)
    c_sharp_sq = np.where(np.abs(curr_gy) >= 7.0, curr_gy * curr_gy, 0.0)
    p_full = p_roi.reshape(tmpl_h, -1)
    c_full = curr_gy.reshape(h, -1)
    e_full_p = float(np.sum(p_sharp_sq))
    e_full_c = float(np.sum(c_sharp_sq))
    min_full_e = max(9000.0, 0.40 * tmpl_h * w)
    if e_full_p < min_full_e or e_full_c < min_full_e:
        return None, 0.0, False

    n_bands = max(1, min(6, w // 24))
    band_w = max(4, w // n_bands)
    min_band_e = max(3500.0, 0.35 * tmpl_h * band_w)
    votes: list[float] = []
    peaks: list[float] = []
    weights: list[float] = []
    for bi in range(n_bands):
        x0 = bi * band_w
        x1 = w if bi == n_bands - 1 else (bi + 1) * band_w
        p_band = p_roi[:, x0:x1, :].reshape(tmpl_h, -1)
        c_band = curr_gy[:, x0:x1, :].reshape(h, -1)
        e1 = float(np.sum(p_sharp_sq[:, x0:x1, :]))
        e2 = float(np.sum(c_sharp_sq[:, x0:x1, :]))
        if e1 < min_band_e or e2 < min_band_e:
            continue
        m = _match_1d(p_band, c_band, neg_s)
        if m is not None:
            shift, peak = m
            votes.append(shift)
            peaks.append(peak)
            weights.append((peak ** 4) * math.sqrt(e1))

    if not votes:
        m = _match_1d(p_full, c_full, neg_s)
        if m is None:
            return None, 0.0, False
        return m[0], m[1], True

    if len(votes) == 1:
        return votes[0], 0.6, True

    def _weighted_med(vs: list[float], ws: list[float]) -> tuple[float, float]:
        order = np.argsort(vs)
        v_arr = np.array(vs)[order]
        w_arr = np.array(ws)[order]
        w_sum = float(np.sum(w_arr))
        med_val = float(v_arr[np.searchsorted(np.cumsum(w_arr) / w_sum, 0.5)])
        inliers = [(v, w) for v, w in zip(vs, ws) if abs(v - med_val) <= 1.0]
        if not inliers:
            return med_val, 0.35
        inlier_vs = [v for v, _ in inliers]
        inlier_w = sum(w for _, w in inliers)
        return float(np.median(inlier_vs)), inlier_w / w_sum

    med, conf = _weighted_med(votes, weights)
    # A stationary watermark/HUD/glow pulse (shift ~0), incoherent rising spray, or an
    # isolated locally reversing object must never override high-confidence rigid downward
    # translation of real falling bars in other bands. Full-scene freeze/reversal has zero
    # high-confidence downward bands and is completely preserved.
    if med <= 0.25:
        pos_idx = [i for i, (v, pk) in enumerate(zip(votes, peaks)) if v > 0.5 and pk >= 0.70]
        if pos_idx:
            if abs(med) <= 0.25:
                return (*_weighted_med([votes[i] for i in pos_idx], [weights[i] for i in pos_idx]), True)
            max_pos_pk = max(peaks[i] for i in pos_idx)
            if max_pos_pk >= 0.72:
                return (*_weighted_med([votes[i] for i in pos_idx], [weights[i] for i in pos_idx]), True)
    return med, conf, True


def _clean_background(
    roll_raw: np.ndarray,
    valid_rows: np.ndarray,
    s_spacing_x: float,
    prior_bg: np.ndarray | None = None,
) -> np.ndarray:
    """Estimate static per-column background from quiet rows only.

    Protects against columns occupied by a continuous long-held bar (>70% duty cycle)
    absorbing the bar's own color into the background, while still removing thin static
    octave guide lines and smooth horizontal background gradients.
    """
    valid = roll_raw[valid_rows]
    # Spatial horizontal baseline per row (robust across keyboard columns)
    row_base = np.median(valid, axis=1, keepdims=True)
    if valid.shape[0] < 4:
        return prior_bg if prior_bg is not None else np.median(row_base, axis=0, keepdims=True).astype(np.float32)

    dev = np.max(np.abs(valid - row_base), axis=2)
    n_q = max(1, int(round(valid.shape[0] * 0.25)))
    order = np.argpartition(dev, n_q - 1, axis=0)[:n_q]
    cols = np.arange(valid.shape[1])[None, :]
    quiet_vals = valid[order, cols, :]
    est = np.median(quiet_vals, axis=0, keepdims=True).astype(np.float32)

    # Compute smooth spatial reference across columns of `est`:
    # if a column's quietest 25% STILL deviates strongly (>22) from its horizontal
    # neighbors, that column was covered by a sustained held bar -> replace with spatial baseline!
    sw = est.shape[1]
    k = max(5, min(sw | 1, int(round(s_spacing_x * 3.5)) | 1))
    # Median across columns within window k via simple 1D median filter (per channel)
    spatial_ref = np.median(est, axis=1, keepdims=True)
    if sw >= k and k >= 5:
        pad = k // 2
        padded = np.pad(est[0], ((pad, pad), (0, 0)), mode='edge')
        windows = np.lib.stride_tricks.sliding_window_view(padded, k, axis=0)  # (sw, 3, k)
        spatial_ref = np.median(windows, axis=2)[None, :, :].astype(np.float32)

    held_col = np.max(np.abs(est - spatial_ref), axis=2) > 22.0
    est = np.where(held_col[:, :, None], spatial_ref, est)

    if prior_bg is None:
        return est
    prior_dev = np.max(np.abs(prior_bg - spatial_ref), axis=2)
    est_dev = np.max(np.abs(est - spatial_ref), axis=2)
    keep_prior = est_dev > prior_dev + 18.0
    return np.where(keep_prior[:, :, None], prior_bg, 0.5 * prior_bg + 0.5 * est).astype(np.float32)


def _fill_hollow_bars(
    crisp_u8: np.ndarray,
    pin_xs: np.ndarray,
    spacings: np.ndarray,
    s_spacing_x: float,
    min_bar_py: int,
) -> np.ndarray:
    """Fill interiors of hollow bars (O-shapes, broken-cap U-shapes, paired rails)."""
    filled = crisp_u8.copy()

    contours, hierarchy = cv2.findContours(crisp_u8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is not None:
        hier = hierarchy[0]
        for ci, cnt in enumerate(contours):
            if hier[ci][3] >= 0:
                _, _, hw, _ = cv2.boundingRect(cnt)
                if hw <= s_spacing_x * 1.25:
                    cv2.drawContours(filled, [cnt], -1, 255, cv2.FILLED)

    n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(filled)
    thin_rails: list[tuple[int, int, int, int]] = []
    for ci in range(1, n_cc):
        x, y, w, h, area = stats[ci]
        if h < min_bar_py:
            continue
        if w <= s_spacing_x * 1.30:
            sub = (labels[y:y + h, x:x + w] == ci)
            if area < w * h * 0.90 and w >= max(4, int(round(s_spacing_x * 0.35))):
                row_any = sub.any(axis=1)
                first = np.argmax(sub, axis=1)
                last = w - 1 - np.argmax(sub[:, ::-1], axis=1)
                col_idx = np.arange(w)[None, :]
                row_fill = row_any[:, None] & (col_idx >= first[:, None]) & (col_idx <= last[:, None])
                filled[y:y + h, x:x + w][row_fill] = 255
            elif w <= max(4, int(round(s_spacing_x * 0.26))):
                thin_rails.append((x, y, w, h))

    used: set[int] = set()
    for i, (x1, y1, w1, h1) in enumerate(thin_rails):
        if i in used:
            continue
        best_j = None
        best_score = 1e9
        for j, (x2, y2, w2, h2) in enumerate(thin_rails):
            if j <= i or j in used:
                continue
            lx, rx = (x1, x2 + w2) if x1 < x2 else (x2, x1 + w1)
            span_w = rx - lx
            if not (s_spacing_x * 0.35 <= span_w <= s_spacing_x * 1.25):
                continue
            ov_y0, ov_y1 = max(y1, y2), min(y1 + h1, y2 + h2)
            if ov_y1 - ov_y0 < min(h1, h2) * 0.65:
                continue
            cx = 0.5 * (lx + rx)
            p = _nearest_pin(pin_xs, cx)
            dist = abs(cx - pin_xs[p])
            if dist <= spacings[p] * 0.28 and dist < best_score:
                best_score = dist
                best_j = j
        if best_j is not None:
            x2, y2, w2, h2 = thin_rails[best_j]
            lx, rx = min(x1, x2), max(x1 + w1, x2 + w2)
            ty, by = min(y1, y2), max(y1 + h1, y2 + h2)
            filled[ty:by, lx:rx] = 255
            used.add(i)
            used.add(best_j)

    return filled


@dataclass
class _OpenBar:
    key_index: int
    pin_pos: int
    start_s: float
    end_s: float
    rgb_samples: list[np.ndarray]
    persisted_late: bool = True
    censored_start: bool = False


class ScrollRollRecognizer:
    """Streaming scroll-space falling-note recognizer with bounded O(1) memory."""

    _CHUNK_TRIGGER = 1080
    _CHUNK_PREFIX = 140
    _CHUNK_OVERLAP = 220

    def __init__(
        self,
        region: DetectionRegion,
        *,
        sensitivity: float = 1.0,
        channel_for: Callable[[int, tuple[int, int, int]], int] | None = None,
    ):
        if not isinstance(sensitivity, (float, int)) or not math.isfinite(sensitivity) or sensitivity <= 0:
            raise ValueError('adaptive_sensitivity must be finite and greater than zero')
        self.region = region
        self.sensitivity = float(sensitivity)
        self.channel_for = channel_for or (lambda key, rgb: 0)

        roi_w = region.right - region.left
        roi_h = region.bottom - region.top
        med_sp = float(np.median(region.local_spacings))

        scale_x_req = min(1.0, 16.0 / med_sp) if med_sp > 18.0 else 1.0
        scale_y_req = min(1.0, max(scale_x_req, 320.0 / roi_h)) if roi_h > 320 else 1.0
        self._sw = max(24, int(round(roi_w * scale_x_req)))
        self._sh = max(16, int(round(roi_h * scale_y_req)))
        self._scale_x = self._sw / roi_w
        self._scale_y = self._sh / roi_h
        self._spacing_x = med_sp * self._scale_x
        self._spacing_y = med_sp * self._scale_y
        self._strike_rel = (region.strike_y - region.top) * self._scale_y

        self._pin_xs = np.array([(kx - region.left) * self._scale_x for kx in region.pin_x], dtype=np.float64)
        self._spacings = np.array([sp * self._scale_x for sp in region.local_spacings], dtype=np.float64)
        self._key_indices = region.key_indices

        n_recon = 9 if self._sh >= 36 else max(3, (self._sh // 4) | 1)
        if n_recon % 2 == 0:
            n_recon -= 1
        self._n_recon = n_recon
        self._probe_ys = np.linspace(0.06, 0.78, n_recon) * (self._sh - 1)
        # Bottom exit-only persistence probes (never blended into roll_raw median)
        # confirm that bars reach analysis_bottom instead of vanishing/pausing mid-air.
        self._late_probe_ys = np.array([0.95, 0.98], dtype=np.float64) * (self._sh - 1)
        self._all_probe_ys = np.concatenate([self._probe_ys, self._late_probe_ys])
        self._n_all_probes = len(self._all_probe_ys)

        self._corr_h = max(14, int(round(self._sh * 0.80)))
        self._full_corr_h = self._sh
        self._strip_w = min(144, self._sw)
        self._max_shift = max(8, int(round(self._corr_h * 0.28)))
        self._neg_shift = max(3, min(14, int(round(self._corr_h * 0.14))))
        self._tail_max_shift = max(12, self._max_shift)
        self._tail_neg_shift = max(4, min(14, self._sh // 8))

        self._timestamp: float | None = None
        self._finished = False
        self._reset_scene_state()

    def _reset_scene_state(self) -> None:
        self._cum_s = 0.0
        self._max_s = 0.0
        self._ref_gy: np.ndarray | None = None
        self._prev_gy: np.ndarray | None = None
        self._prev_full_gy: np.ndarray | None = None
        self._prev_small: np.ndarray | None = None
        self._first_small: np.ndarray | None = None
        self._ref_has_texture = False
        self._ref_s = 0.0
        self._ref_t = 0.0
        self._prev_s = 0.0
        self._prev_t: float | None = None
        self._first_t: float | None = None
        self._first_s: float | None = None
        self._last_moving_t: float | None = None
        self._frozen_since_t: float | None = None
        self._recent_vs: deque[float] = deque(maxlen=12)
        self._adv_s: list[float] = []
        self._adv_t: list[float] = []

        self._last_probe_s: list[float | None] = [None] * self._n_all_probes
        self._pending: dict[int, tuple[np.ndarray, int]] = {}
        self._fin_s_start: int | None = None
        self._fin_raw: list[np.ndarray] = []
        self._fin_late0: list[np.ndarray] = []
        self._fin_late1: list[np.ndarray] = []
        self._fin_cnt: list[int] = []
        self._fin_late_cnt: list[int] = []
        self._chunk_decode_start = 0
        self._col_bg: np.ndarray | None = None
        self._open_bars: dict[int, _OpenBar] = {}
        self._queued_bars: list[_OpenBar] = []

    def _check_timestamp(self, time: float) -> None:
        _check_time(time, 'timestamp')
        if self._finished or (self._timestamp is not None and time <= self._timestamp):
            raise ValueError('timestamp must strictly increase on an unfinished tracker')

    def _record_clock(self, s_val: float, ts: float) -> None:
        if not self._adv_s:
            self._adv_s.append(s_val)
            self._adv_t.append(ts)
            return
        if s_val > self._adv_s[-1] + 0.35:
            self._adv_s.append(s_val)
            self._adv_t.append(ts)

    def _global_velocity(self) -> float | None:
        # Prefer recent multi-frame spans from _adv_s/_adv_t: immune to 1-frame pixel
        # quantization bias AND responsive to smooth scroll speed changes within ~0.25s.
        if len(self._adv_s) >= 2:
            spans: list[float] = []
            for j in range(len(self._adv_s) - 1, 0, -1):
                for i in range(j - 1, -1, -1):
                    ds = self._adv_s[j] - self._adv_s[i]
                    dt = self._adv_t[j] - self._adv_t[i]
                    if ds >= 15.0 and dt >= 0.18:
                        spans.append(ds / dt)
                        break
                if len(spans) >= 7:
                    break
            if spans:
                return float(np.median(spans))
        if self._recent_vs:
            return float(np.median(self._recent_vs))
        if len(self._adv_s) >= 2:
            spans_short: list[float] = []
            for j in range(len(self._adv_s) - 1, 0, -1):
                for i in range(j - 1, -1, -1):
                    ds = self._adv_s[j] - self._adv_s[i]
                    dt = self._adv_t[j] - self._adv_t[i]
                    if ds >= 8.0 and dt > 1e-6:
                        spans_short.append(ds / dt)
                        break
                if len(spans_short) >= 12:
                    break
            if spans_short:
                return float(np.median(spans_short))
            ds = np.diff(self._adv_s)
            dt = np.diff(self._adv_t)
            valid = (dt > 1e-6) & (ds > 0.2)
            if np.any(valid):
                return float(np.median(ds[valid] / dt[valid]))
        return None

    def _strike_time(self, s_val: float, boundary: float | None, *, allow_extrapolate: bool) -> float | None:
        if not self._adv_s:
            return None
        target_s = s_val + self._strike_rel
        v = self._global_velocity()
        if target_s < self._adv_s[0]:
            if v is None or v <= 1e-3:
                return None
            dt = (self._adv_s[0] - target_s) / v
            return float(self._adv_t[0] - dt) if dt <= 2.5 else None
        if target_s <= self._adv_s[-1]:
            return float(np.interp(target_s, self._adv_s, self._adv_t))
        if not allow_extrapolate or v is None or v <= 1e-3 or boundary is None:
            return None
        # Never extrapolate past a sustained freeze (>= 0.15s stationary) or reversal!
        if self._frozen_since_t is not None and (boundary - self._frozen_since_t) >= 0.15:
            return None
        if self._cum_s < self._max_s - 1.0:
            return None
        if self._last_moving_t is None or (boundary - self._last_moving_t) > 0.65:
            return None
        dt = (target_s - self._adv_s[-1]) / v
        max_gap_s = max(0.35, (self._strike_rel - float(self._probe_ys[-1]) + 4.0) / v)
        if dt <= min(1.0, max_gap_s):
            t_est = float(self._adv_t[-1] + dt)
            return t_est if t_est <= boundary + 1e-6 else None
        return None

    def _update_scroll(self, small: np.ndarray, ts: float) -> None:
        full_gy = _make_scroll_strip(small, self._full_corr_h, self._strip_w)
        gy = full_gy[:self._corr_h - 2]
        dt = (ts - self._prev_t) if self._prev_t is not None else 0.0
        if self._first_t is None:
            self._first_t = ts
            self._first_s = self._cum_s
            self._first_small = small.copy()

        # Dynamic tight 1-frame search window minimizes top/bottom dead zones when tracking
        # a single bar exiting near analysis_bottom.
        # Dynamic tight 1-frame search window scaled to actual displacement since the last
        # moving frame: tight (6 px) on smooth video, automatically widens for stair-stepped
        # cadence-2/3 captures (Agra, cadence=3 tests).
        v_est = self._global_velocity()
        dt_eff = (
            ts - self._last_moving_t
            if (self._last_moving_t is not None and 0.0 < ts - self._last_moving_t < 0.25)
            else dt
        )
        est_step = (v_est * dt_eff) if (v_est is not None and dt_eff > 0) else 0.0
        tail_max = max(6, min(self._tail_max_shift, int(math.ceil(max(6.0, est_step * 1.8)))))
        tail_neg = max(4, min(self._tail_neg_shift, int(math.ceil(max(5.0, est_step * 1.5)))))

        # Measure observable cap texture inside a fixed tight interior border so
        # has_observable_caps stays invariant during a true freeze (never shrinks as dt_eff grows).
        obs_top = min(4, max(1, full_gy.shape[0] // 10))
        obs_bot = max(obs_top + 1, full_gy.shape[0] - min(6, max(2, full_gy.shape[0] // 10)))
        obs_slice = full_gy[obs_top:obs_bot]
        min_obs_e = max(9000.0, 0.40 * obs_slice.shape[0] * obs_slice.shape[1])
        obs_sharp = obs_slice[np.abs(obs_slice) >= 7.0]
        has_observable_caps = float(np.sum(obs_sharp * obs_sharp)) >= min_obs_e
        same_picture = self._prev_small is not None and np.array_equal(small, self._prev_small)

        if self._ref_gy is None:
            self._ref_gy = gy
            self._ref_has_texture = has_observable_caps
            self._ref_s = self._cum_s
            self._ref_t = ts
            self._record_clock(self._cum_s, ts)
        elif same_picture and has_observable_caps:
            # Identical frame WITH observable horizontal bar caps = true freeze or held cadence frame!
            if self._frozen_since_t is None:
                self._frozen_since_t = ts
        else:
            base_s = self._ref_s
            base_t = self._ref_t
            used_full_fallback = False
            shift, conf, had_texture = _estimate_scroll_shift(self._ref_gy, gy, self._max_shift, self._neg_shift)
            # If the multi-frame anchor jumps backward relative to cum_s (e.g. stale anchor matching
            # a wrong repeating bar in Agra) OR sees only a stationary/upward distractor while the
            # picture is changing, verify with 1-frame prev_gy and prev_full_gy before accepting.
            suspicious_back = shift is not None and (base_s + shift) < self._cum_s - 1.5
            if suspicious_back and not same_picture and self._prev_gy is not None:
                p_shift, p_conf, _ = _estimate_scroll_shift(
                    self._prev_gy, gy, self._max_shift, min(self._neg_shift, tail_neg)
                )
                if p_shift is not None and p_shift > 0.25:
                    shift, conf = p_shift, p_conf
                    self._ref_gy = self._prev_gy
                    self._ref_has_texture = True
                    self._ref_s = self._prev_s
                    self._ref_t = self._prev_t if self._prev_t is not None else ts
                    base_s = self._ref_s
                    base_t = self._ref_t
                    suspicious_back = False
            if (
                shift is not None
                and (shift <= 0.25 or suspicious_back)
                and not same_picture
                and self._prev_full_gy is not None
            ):
                f_shift, f_conf, _ = _estimate_scroll_shift(self._prev_full_gy, full_gy, tail_max, tail_neg)
                if f_shift is not None and f_shift > 0.5 and f_conf >= 0.5:
                    shift, conf = f_shift, f_conf
                    base_s = self._prev_s
                    base_t = self._prev_t if self._prev_t is not None else ts
                    used_full_fallback = True
            elif shift is None:
                # Prefer clean upper-ROI 1-frame prev_gy first (stays above lower-ROI glow/particles
                # and uses tight tail_neg to avoid top-cap boundary clipping), then fall back to
                # prev_full_gy only when upper ROI has no trackable caps left.
                if self._prev_gy is not None:
                    shift, conf, had_texture = _estimate_scroll_shift(
                        self._prev_gy, gy, self._max_shift, min(self._neg_shift, tail_neg)
                    )
                    if shift is not None:
                        self._ref_gy = self._prev_gy
                        self._ref_has_texture = True
                        self._ref_s = self._prev_s
                        self._ref_t = self._prev_t if self._prev_t is not None else ts
                        base_s = self._ref_s
                        base_t = self._ref_t
                if shift is None and self._prev_full_gy is not None:
                    shift, conf, had_texture = _estimate_scroll_shift(
                        self._prev_full_gy, full_gy, tail_max, tail_neg
                    )
                    if shift is not None:
                        base_s = self._prev_s
                        base_t = self._prev_t if self._prev_t is not None else ts
                        used_full_fallback = True

            if shift is not None:
                new_s = base_s + shift
                if shift < -0.5:
                    self._cum_s = new_s
                    self._frozen_since_t = ts
                    if used_full_fallback or abs(shift) >= max(4.0, self._neg_shift * 0.6):
                        self._ref_gy = gy
                        self._ref_has_texture = has_observable_caps
                        self._ref_s = self._cum_s
                        self._ref_t = ts
                elif shift > 0.25:
                    if new_s < self._cum_s - 1.5:
                        # A positive shift landing behind cum_s means the multi-frame anchor
                        # matched an ambiguous repeat — refresh the anchor without jumping backward.
                        self._ref_gy = gy
                        self._ref_has_texture = has_observable_caps
                        self._ref_s = self._cum_s
                        self._ref_t = ts
                    else:
                        self._cum_s = new_s
                        self._frozen_since_t = None
                        if self._cum_s > self._max_s:
                            self._max_s = self._cum_s
                            self._last_moving_t = ts
                            self._record_clock(self._cum_s, ts)
                        if used_full_fallback:
                            # Do not push 1-frame integer-quantized shifts into _recent_vs;
                            # multi-frame spans in _adv_s/_adv_t remain unbiased.
                            self._ref_gy = gy
                            self._ref_has_texture = has_observable_caps
                            self._ref_s = self._cum_s
                            self._ref_t = ts
                        elif shift >= max(5.0, self._max_shift * 0.40):
                            if ts > base_t:
                                self._recent_vs.append(shift / (ts - base_t))
                            self._ref_gy = gy
                            self._ref_has_texture = has_observable_caps
                            self._ref_s = self._cum_s
                            self._ref_t = ts
                else:
                    if self._frozen_since_t is None:
                        self._frozen_since_t = ts
            else:
                # Observable template interior has no trackable horizontal caps (empty screen,
                # cap in final border pixels, dropped/occluded frame, or full-band smooth hold):
                # coast smoothly ONLY if we were actively moving downward (not frozen/reversed).
                v = self._global_velocity()
                sustained_freeze = self._frozen_since_t is not None and (ts - self._frozen_since_t) >= 0.15
                if (
                    not has_observable_caps
                    and v is not None
                    and dt > 0
                    and not sustained_freeze
                    and self._last_moving_t is not None
                    and (ts - self._last_moving_t) <= 2.0
                    and self._cum_s >= self._max_s - 0.5
                ):
                    self._cum_s += v * dt
                    self._max_s = max(self._max_s, self._cum_s)
                    self._frozen_since_t = None
                    self._record_clock(self._cum_s, ts)
                # Keep a recent textured reference intact across 1-3 dropped/occluded blank frames
                # so the next visible frame re-anchors directly with zero drift!
                if has_observable_caps or not self._ref_has_texture or (ts - self._ref_t) > 0.35:
                    self._ref_gy = gy
                    self._ref_has_texture = has_observable_caps
                    self._ref_s = self._cum_s
                    self._ref_t = ts

        self._prev_gy = gy
        self._prev_full_gy = full_gy
        self._prev_small = small.copy()
        self._prev_s = self._cum_s
        self._prev_t = ts

    def _sample_probes(self, small: np.ndarray) -> None:
        sh = self._sh
        sw = self._sw
        n_all = self._n_all_probes
        cum_s = self._cum_s
        pending = self._pending
        for pi in range(n_all):
            py = float(self._all_probe_ys[pi])
            bit = 1 << pi
            s_now = cum_s - py
            s_prev = self._last_probe_s[pi]
            if s_prev is None:
                si = int(round(s_now))
                y_ex = cum_s - si
                if 0.0 <= y_ex <= sh - 1:
                    y0 = int(math.floor(y_ex))
                    y1 = min(sh - 1, y0 + 1)
                    frac = y_ex - y0
                    row = (
                        small[y0]
                        if frac < 1e-4 or y0 == y1
                        else np.rint(small[y0] * (1.0 - frac) + small[y1] * frac).astype(np.uint8)
                    )
                    entry = pending.get(si)
                    if entry is None:
                        buf = np.empty((n_all, sw, 3), dtype=np.uint8)
                        buf[pi] = row
                        pending[si] = (buf, bit)
                    else:
                        buf, mask = entry
                        buf[pi] = row
                        pending[si] = (buf, mask | bit)
                self._last_probe_s[pi] = s_now
            elif s_now > s_prev + 0.05:
                s_start = math.floor(s_prev) + 1
                s_end = math.floor(s_now)
                if s_end >= s_start:
                    sis = np.arange(s_start, s_end + 1, dtype=np.int64)
                    y_ex = cum_s - sis
                    ok = (y_ex >= 0.0) & (y_ex <= sh - 1)
                    if np.any(ok):
                        ok_sis = sis[ok].tolist()
                        ok_y = y_ex[ok]
                        y0 = np.floor(ok_y).astype(np.int32)
                        y1 = np.minimum(sh - 1, y0 + 1)
                        frac = (ok_y - y0).astype(np.float32)[:, None, None]
                        rows = (small[y0] * (1.0 - frac) + small[y1] * frac + 0.5).astype(np.uint8)
                        for idx, si in enumerate(ok_sis):
                            entry = pending.get(si)
                            if entry is None:
                                buf = np.empty((n_all, sw, 3), dtype=np.uint8)
                                buf[pi] = rows[idx]
                                pending[si] = (buf, bit)
                            else:
                                buf, mask = entry
                                buf[pi] = rows[idx]
                                pending[si] = (buf, mask | bit)
                self._last_probe_s[pi] = s_now

    def _finalize_exited_rows(self, flush_all: bool = False) -> None:
        if not self._pending:
            return
        cutoff = math.inf if flush_all else (math.floor(self._cum_s - float(self._all_probe_ys[-1])) - 2)
        if not flush_all and len(self._pending) < int(self._all_probe_ys[-1]) + 48:
            return
        ready = sorted(si for si in self._pending if si <= cutoff)
        if not ready:
            return

        n_recon = self._n_recon
        recon_full_mask = (1 << n_recon) - 1
        late_full_mask = ((1 << self._n_all_probes) - 1) ^ recon_full_mask
        all_full_mask = (1 << self._n_all_probes) - 1
        min_req = 1 if flush_all else 2

        full_sis: list[int] = []
        full_bufs: list[np.ndarray] = []
        partial_items: list[tuple[int, np.ndarray, int]] = []
        for si in ready:
            buf, mask = self._pending.pop(si)
            if mask == all_full_mask:
                full_sis.append(si)
                full_bufs.append(buf)
            else:
                partial_items.append((si, buf, mask))

        results: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, int, int]] = {}
        if full_bufs:
            stack = np.stack(full_bufs, axis=0)  # (M, n_all, sw, 3) uint8
            mid = n_recon // 2
            med_all = np.partition(stack[:, :n_recon], mid, axis=1)[:, mid]
            late0 = stack[:, n_recon]
            late1 = stack[:, n_recon + 1]
            for idx, si in enumerate(full_sis):
                results[si] = (med_all[idx], late0[idx], late1[idx], n_recon, 2)

        for si, buf, mask in partial_items:
            r_mask = mask & recon_full_mask
            r_cnt = r_mask.bit_count()
            if r_cnt < min_req:
                continue
            r_idx = [pi for pi in range(n_recon) if (r_mask >> pi) & 1]
            med_r = np.median(buf[r_idx], axis=0).astype(np.uint8)
            l_mask = mask & late_full_mask
            l_cnt = l_mask.bit_count()
            if l_cnt == 2:
                l0, l1 = buf[n_recon], buf[n_recon + 1]
            elif l_cnt == 1:
                l_pi = n_recon if ((mask >> n_recon) & 1) else (n_recon + 1)
                l0 = l1 = buf[l_pi]
            else:
                l0 = l1 = med_r
            results[si] = (med_r, l0, l1, r_cnt, l_cnt)

        if not results:
            return
        zero_row = np.zeros((self._sw, 3), dtype=np.uint8)
        for si in sorted(results):
            med_r, l0, l1, r_cnt, l_cnt = results[si]
            if self._fin_s_start is None:
                self._fin_s_start = si
            elif si < self._fin_s_start:
                continue
            target_idx = si - self._fin_s_start
            while len(self._fin_raw) < target_idx:
                self._fin_raw.append(zero_row)
                self._fin_late0.append(zero_row)
                self._fin_late1.append(zero_row)
                self._fin_cnt.append(0)
                self._fin_late_cnt.append(0)
            if target_idx == len(self._fin_raw):
                self._fin_raw.append(med_r)
                self._fin_late0.append(l0)
                self._fin_late1.append(l1)
                self._fin_cnt.append(r_cnt)
                self._fin_late_cnt.append(l_cnt)
            else:
                self._fin_raw[target_idx] = med_r
                self._fin_late0[target_idx] = l0
                self._fin_late1[target_idx] = l1
                self._fin_cnt[target_idx] = r_cnt
                self._fin_late_cnt[target_idx] = l_cnt

    def _extract_chunk(self, *, final_flush: bool) -> None:
        if self._fin_s_start is None or not self._fin_raw:
            return
        roll_h = len(self._fin_raw)
        if not final_flush and roll_h < self._CHUNK_TRIGGER:
            return
        start_rel = min(self._chunk_decode_start, roll_h)
        cut_rel = roll_h if final_flush else (roll_h - self._CHUNK_OVERLAP)
        if cut_rel <= start_rel:
            if final_flush:
                self._advance_buffer(roll_h)
                self._chunk_decode_start = 0
            return

        roll_raw = np.stack(self._fin_raw, axis=0).astype(np.float32)
        roll_late0 = np.stack(self._fin_late0, axis=0).astype(np.float32)
        roll_late1 = np.stack(self._fin_late1, axis=0).astype(np.float32)
        roll_cnt = np.array(self._fin_cnt, dtype=np.int32)
        roll_late_cnt = np.array(self._fin_late_cnt, dtype=np.int32)
        s_min = self._fin_s_start
        sw = self._sw
        n_keys = len(self._key_indices)

        min_cnt = 3 if np.count_nonzero(roll_cnt >= 3) >= 8 else (2 if np.count_nonzero(roll_cnt >= 2) >= 4 else 1)
        valid_rows = roll_cnt >= min_cnt
        if not np.any(valid_rows):
            if final_flush:
                self._advance_buffer(roll_h)
                self._chunk_decode_start = 0
            else:
                drop = max(0, cut_rel - self._CHUNK_PREFIX)
                self._advance_buffer(drop)
                self._chunk_decode_start = cut_rel - drop
            return

        col_bg = _clean_background(roll_raw, valid_rows, self._spacing_x, self._col_bg)
        self._col_bg = col_bg
        resid = roll_raw - col_bg
        resid_late0 = roll_late0 - col_bg
        resid_late1 = roll_late1 - col_bg
        if n_keys >= 4:
            row_med = np.median(resid, axis=1, keepdims=True)
            resid = resid - row_med
            resid_late0 = resid_late0 - np.median(resid_late0, axis=1, keepdims=True)
            resid_late1 = resid_late1 - np.median(resid_late1, axis=1, keepdims=True)

        energy = np.max(np.abs(resid), axis=2).astype(np.float32)
        energy[roll_cnt < min(2, min_cnt)] = 0.0
        # Co-moving persistence energy: a real falling bar appears at BOTH bottom exit probes
        # (0.95 and 0.98 * sh) at the same scroll row, whereas opposing rising spray does not!
        energy_late = np.minimum(
            np.max(np.abs(resid_late0), axis=2),
            np.max(np.abs(resid_late1), axis=2),
        ).astype(np.float32)

        quiet = energy[valid_rows]
        med_e = float(np.median(quiet))
        mad_e = float(np.median(np.abs(quiet - med_e)))
        base_low = max(14.0, med_e + max(10.0, 6.0 * mad_e))
        low_thresh = base_low / self.sensitivity
        min_bar_peak = max(low_thresh * 1.45, 22.0 / self.sensitivity)

        # Per-component top-k peak halo suppression
        coarse = (energy >= low_thresh).astype(np.uint8)
        n_cc, cc_labels, cc_stats, _ = cv2.connectedComponentsWithStats(coarse)
        crisp_u8 = np.zeros((roll_h, sw), dtype=np.uint8)
        for ci in range(1, n_cc):
            x, y, w, h, area = cc_stats[ci]
            if area < 6:
                continue
            sub_mask = (cc_labels[y:y + h, x:x + w] == ci)
            vals = energy[y:y + h, x:x + w][sub_mask]
            top_k = min(16, len(vals))
            peak = float(np.median(np.partition(vals, len(vals) - top_k)[-top_k:]))
            if peak < min_bar_peak:
                continue
            comp_thresh = max(low_thresh, 0.37 * peak)
            crisp_u8[y:y + h, x:x + w][sub_mask & (energy[y:y + h, x:x + w] >= comp_thresh)] = 255

        min_bar_py = max(3, int(round(self._spacing_y * 0.20)))
        filled_u8 = _fill_hollow_bars(crisp_u8, self._pin_xs, self._spacings, self._spacing_x, min_bar_py)

        # Cut persistent vertical color seams inside touching multi-key solid chords
        # without ever slicing through white/colored note-name text printed inside a single bar.
        fg_bool = filled_u8 > 0
        crisp_bool = crisp_u8 > 0
        n_b, b_labels, b_stats, _ = cv2.connectedComponentsWithStats(filled_u8)
        v_len = max(8, int(round(self._spacing_y * 0.55)))
        v_kernel = np.ones((v_len, 1), np.uint8)
        for bi in range(1, n_b):
            bx, by, bw, bh, _ = b_stats[bi]
            if bw <= self._spacing_x * 1.15 or bw < 7 or bh < v_len:
                continue
            sub_m = (b_labels[by:by + bh, bx:bx + bw] == bi)
            sub_c = crisp_bool[by:by + bh, bx:bx + bw] & sub_m
            sub_r = resid[by:by + bh, bx:bx + bw]
            dx2 = np.max(np.abs(sub_r[:, 2:] - sub_r[:, :-2]), axis=2)
            # Require bright crisp pixels on BOTH sides (never cuts hollow dark interiors).
            seam = np.zeros_like(sub_m)
            seam[:, 1:-1] = sub_c[:, :-2] & sub_c[:, 2:] & (dx2 >= 34.0)
            if np.any(seam):
                v_seam = cv2.morphologyEx(seam.astype(np.uint8) * 255, cv2.MORPH_OPEN, v_kernel) > 0
                if np.any(v_seam):
                    cut_cols = np.flatnonzero(v_seam.any(axis=0))
                    is_single_or_pair = bw <= self._spacing_x * 1.48
                    min_wide_side = max(4, int(round(self._spacing_x * 0.35)))
                    for cc in cut_cols:
                        if cc < 3 or (bw - 1 - cc) < 3:
                            continue
                        r_mask = v_seam[:, cc]
                        # Verify genuinely distinct colors across left vs right neighborhoods (not a thin glyph).
                        l_col = np.median(sub_r[r_mask, max(0, cc - 4):cc], axis=(0, 1))
                        r_col = np.median(sub_r[r_mask, cc + 1:min(bw, cc + 5)], axis=(0, 1))
                        if float(np.max(np.abs(l_col - r_col))) < 30.0:
                            continue
                        # For blobs <= 1.48*spacing (either 1 bar with text OR 2 touching keys),
                        # outer left/right margins have the SAME bar color for 1 bar with text,
                        # and DIFFERENT bar colors for 2 touching distinct-color keys (including
                        # a shorter narrow black key beside a taller white key).
                        if is_single_or_pair:
                            out_l = np.median(sub_r[r_mask, :3], axis=(0, 1))
                            out_r = np.median(sub_r[r_mask, -3:], axis=(0, 1))
                            if float(np.max(np.abs(out_l - out_r))) < 28.0:
                                continue
                        else:
                            # Wide merged multi-key blob (> 1.48*spacing): reject internal note-name
                            # glyphs that slice thin border slivers or span only a short patch inside a bar.
                            if cc < min_wide_side or (bw - 1 - cc) < min_wide_side:
                                continue
                            both_present = (
                                sub_c[:, max(0, cc - 3):cc].any(axis=1)
                                & sub_c[:, cc + 1:min(bw, cc + 4)].any(axis=1)
                            )
                            n_both = int(np.count_nonzero(both_present))
                            if n_both > 0 and int(np.count_nonzero(r_mask & both_present)) < n_both * 0.50:
                                continue
                        fg_bool[by:by + bh, bx + cc][r_mask] = False

        # Row-span nearest-pin piano-roll decoding
        active = np.zeros((roll_h, n_keys), dtype=bool)
        min_run_w = max(2, int(round(self._spacing_x * 0.24)))
        padded_fg = np.pad(fg_bool, ((0, 0), (1, 1)), constant_values=False)
        diff_fg = padded_fg[:, 1:].astype(np.int8) - padded_fg[:, :-1].astype(np.int8)
        start_ys, start_xs = np.nonzero(diff_fg == 1)
        _, end_xs = np.nonzero(diff_fg == -1)

        for y, x0, x1 in zip(start_ys.tolist(), start_xs.tolist(), end_xs.tolist()):
            rw = x1 - x0
            if rw < min_run_w:
                continue
            cx = 0.5 * (x0 + x1)
            p_mid = _nearest_pin(self._pin_xs, cx)
            sp = float(self._spacings[p_mid])
            if rw <= sp * 1.40:
                if abs(cx - self._pin_xs[p_mid]) <= sp * 0.48:
                    active[y, p_mid] = True
            else:
                p_lo = max(0, bisect_left(self._pin_xs, x0))
                p_hi = min(n_keys - 1, bisect_left(self._pin_xs, x1))
                covered = []
                for p in range(p_lo, p_hi + 1):
                    px = float(self._pin_xs[p])
                    psp = float(self._spacings[p])
                    is_b = self._key_indices[p] in self.region.black_indices
                    hw = (0.20 if is_b else 0.26) * psp
                    if x0 <= px - hw and px + hw <= x1:
                        covered.append(p)
                if not covered:
                    active[y, p_mid] = True
                else:
                    cov_set = set(covered)
                    for p in covered:
                        is_b = self._key_indices[p] in self.region.black_indices
                        if is_b and (p - 1) in cov_set and (p + 1) in cov_set:
                            px_i = min(sw - 1, max(0, int(round(self._pin_xs[p]))))
                            lx_i = min(sw - 1, max(0, int(round(self._pin_xs[p - 1]))))
                            rx_i = min(sw - 1, max(0, int(round(self._pin_xs[p + 1]))))
                            # Reject a dark halo valley between two flanking white keys!
                            e_mid = float(energy[y, px_i])
                            e_flank = min(float(energy[y, lx_i]), float(energy[y, rx_i]))
                            if not crisp_bool[y, px_i] or e_mid < e_flank * 0.75:
                                continue
                            d_flank = min(
                                float(np.max(np.abs(resid[y, px_i] - resid[y, lx_i]))),
                                float(np.max(np.abs(resid[y, px_i] - resid[y, rx_i]))),
                            )
                            if d_flank < 24.0:
                                continue
                        active[y, p] = True

        # Extract per-key runs strictly inside [start_rel, cut_rel) using full symmetric
        # context [0, roll_h) so hollow bars crossing chunk boundaries retain BOTH caps!
        for k, ki in enumerate(self._key_indices):
            col = active[start_rel:cut_rel, k]
            open_bar = self._open_bars.pop(ki, None)
            if not np.any(col):
                if open_bar is not None:
                    self._queued_bars.append(open_bar)
                continue
            padded = np.r_[False, col, False]
            sts = (np.flatnonzero(~padded[:-1] & padded[1:]) + start_rel).tolist()
            ens = (np.flatnonzero(padded[:-1] & ~padded[1:]) + start_rel).tolist()

            is_black = ki in self.region.black_indices
            hw_c = max(1, int(round(self._spacings[k] * (0.24 if is_black else 0.36))))
            bx0 = max(0, int(round(self._pin_xs[k] - hw_c)))
            bx1 = min(sw, int(round(self._pin_xs[k] + hw_c)) + 1)
            hw_w = max(hw_c, int(round(self._spacings[k] * (0.36 if is_black else 0.62))))
            bx0_w = max(0, int(round(self._pin_xs[k] - hw_w)))
            bx1_w = min(sw, int(round(self._pin_xs[k] + hw_w)) + 1)

            for idx_run, (st, en) in enumerate(zip(sts, ens)):
                run_s0 = float(s_min + st)
                run_s1 = float(s_min + en)
                use_wide = float(np.mean(crisp_bool[st:en, bx0:bx1])) < 0.08
                sb0, sb1 = (bx0_w, bx1_w) if use_wide else (bx0, bx1)
                # Stitch seamlessly if an earlier open bar touched start_rel!
                if idx_run == 0 and open_bar is not None and st <= start_rel + 1:
                    open_bar.end_s = run_s1
                    rgb_sample = self._sample_bar_rgb(roll_raw[st:en, sb0:sb1], crisp_bool[st:en, sb0:sb1])
                    if rgb_sample is not None:
                        open_bar.rgb_samples.append(rgb_sample)
                    if not final_flush and en == cut_rel:
                        self._open_bars[ki] = open_bar
                    else:
                        self._queued_bars.append(open_bar)
                    open_bar = None
                    continue
                if open_bar is not None:
                    self._queued_bars.append(open_bar)
                    open_bar = None

                if (en - st) < min_bar_py and (final_flush or en < cut_rel):
                    continue

                # Mid-air disappearance guard: confirm the bar still has distinct foreground
                # contrast in the lower probe heights (roll_late) relative to its surrounding
                # vertical neighborhood — rejects an object that vanishes mid-air even over
                # uniform flickering vertical texture!
                persisted = self._check_late_persistence(
                    roll_late0,
                    roll_late1,
                    energy_late,
                    crisp_bool,
                    st,
                    en,
                    sb0,
                    sb1,
                    low_thresh,
                    roll_late_cnt,
                    continues_past_end=(not final_flush and en == cut_rel),
                )
                censored = False
                if (
                    self._first_s is not None
                    and self._first_small is not None
                    and run_s0 <= self._first_s - float(self._probe_ys[-2]) + 2.5
                ):
                    bot_strip = self._first_small[max(0, self._sh - 6):, bx0_w:bx1_w].astype(np.float32)
                    bot_e = np.max(np.abs(bot_strip - col_bg[:, bx0_w:bx1_w, :]), axis=2)
                    if bot_e.size > 0 and float(np.percentile(bot_e, 90)) >= low_thresh:
                        censored = True

                rgb_sample = self._sample_bar_rgb(roll_raw[st:en, sb0:sb1], crisp_bool[st:en, sb0:sb1])
                bar = _OpenBar(
                    key_index=ki,
                    pin_pos=k,
                    start_s=run_s0,
                    end_s=run_s1,
                    rgb_samples=[rgb_sample] if rgb_sample is not None else [],
                    persisted_late=persisted,
                    censored_start=censored,
                )
                if not final_flush and en == cut_rel:
                    self._open_bars[ki] = bar
                else:
                    self._queued_bars.append(bar)

            if open_bar is not None:
                self._queued_bars.append(open_bar)

        if final_flush:
            self._advance_buffer(roll_h)
            self._chunk_decode_start = 0
        else:
            drop = max(0, cut_rel - self._CHUNK_PREFIX)
            self._advance_buffer(drop)
            self._chunk_decode_start = cut_rel - drop

    @staticmethod
    def _sample_bar_rgb(patch_bgr: np.ndarray, crisp_mask: np.ndarray) -> np.ndarray | None:
        if patch_bgr.size == 0:
            return None
        pixels = patch_bgr[crisp_mask] if np.any(crisp_mask) else patch_bgr.reshape(-1, 3)
        if pixels.size == 0:
            return None
        # Return RGB median
        return np.median(pixels, axis=0)[::-1]

    def _check_late_persistence(
        self,
        roll_late0: np.ndarray,
        roll_late1: np.ndarray,
        energy_late: np.ndarray,
        crisp_bool: np.ndarray,
        st: int,
        en: int,
        bx0: int,
        bx1: int,
        low_thresh: float,
        roll_late_cnt: np.ndarray,
        *,
        continues_past_end: bool = False,
    ) -> bool:
        """Verify the bar reached BOTH bottom exit probes rather than vanishing/pausing mid-air."""
        swept_mask = roll_late_cnt[st:en] >= 2
        n_swept = int(np.count_nonzero(swept_mask))
        # Enforce whenever a meaningful leading span of the bar has crossed both bottom exit probes.
        if n_swept < max(4, min(10, (en - st + 1) // 2)):
            return True
        swept_rows = np.flatnonzero(swept_mask) + st
        late_e = energy_late[swept_rows, bx0:bx1]
        if late_e.size == 0:
            return True
        sub_crisp = crisp_bool[swept_rows, bx0:bx1]
        e_samples = late_e[sub_crisp] if np.any(sub_crisp) else late_e.ravel()
        # p80 tolerates an occluded leading cap (surviving upper rim >= 20% of bar) and 1-2 dropped
        # frames while rejecting paused/reversed bars even under heavy opposing spray (since min(e0, e1) ~ 0!).
        if float(np.percentile(e_samples, 80)) < low_thresh * 0.70:
            return False
        # Also reject uniform/flickering vertical-stripe texture replacing a vanished bar:
        # compare per-column temporal mean across swept rows vs immediate 3-row gap margins.
        # Periodic temporal flicker averages to ~0 difference, while any real bar (even partially
        # occluded) shifts the column mean cleanly above background.
        active_cols = sub_crisp.any(axis=0)
        end_swept = (not continues_past_end) and (en + 2 <= len(roll_late0)) and bool(roll_late_cnt[en - 1] >= 2)
        for rl in (roll_late0, roll_late1):
            outs = []
            if st >= 2 and bool(roll_late_cnt[st] >= 2):
                outs.append(rl[max(0, st - 3):st, bx0:bx1])
            if end_swept:
                outs.append(rl[en:min(len(rl), en + 3), bx0:bx1])
            if outs:
                outside_mean = np.mean(np.concatenate(outs, axis=0), axis=0)  # (bw, 3)
                inside_mean = np.mean(rl[swept_rows, bx0:bx1], axis=0)  # (bw, 3)
                col_diff = np.max(np.abs(inside_mean - outside_mean), axis=1)
                vals = col_diff[active_cols] if np.any(active_cols) else col_diff
                if float(np.max(vals)) < low_thresh * 0.75:
                    return False
        return True

    def _advance_buffer(self, cut_rel: int) -> None:
        if cut_rel <= 0 or self._fin_s_start is None:
            return
        self._fin_raw = self._fin_raw[cut_rel:]
        self._fin_late0 = self._fin_late0[cut_rel:]
        self._fin_late1 = self._fin_late1[cut_rel:]
        self._fin_cnt = self._fin_cnt[cut_rel:]
        self._fin_late_cnt = self._fin_late_cnt[cut_rel:]
        self._fin_s_start += cut_rel
        if not self._fin_raw:
            self._fin_s_start = None

    def _emit_ready_notes(self, current_t: float, *, closing_boundary: float | None = None, allow_extrapolate: bool = False) -> list[TimedNote]:
        emitted: list[TimedNote] = []
        still_pending: list[_OpenBar] = []
        min_bar_len = max(3.0, self._spacing_y * 0.20)
        boundary = closing_boundary if closing_boundary is not None else current_t

        for bar in self._queued_bars:
            if not bar.persisted_late or (bar.end_s - bar.start_s) < min_bar_len:
                continue
            t_on = self._strike_time(bar.start_s, boundary, allow_extrapolate=allow_extrapolate)
            t_off = self._strike_time(bar.end_s, boundary, allow_extrapolate=allow_extrapolate)
            # A hold already spanning the bottom of the ROI at session start has a censored leading
            # edge. Once real downward velocity is confirmed by its trailing cap (or other bars),
            # establish the conservative visible-part onset without fabricating an earlier start.
            v = self._global_velocity()
            if bar.censored_start and v is not None and v > 1e-3 and self._first_t is not None:
                visible_on = self._first_t + max(0.0, self._strike_rel - float(self._sh - 1)) / v
                t_on = visible_on if t_on is None else min(t_on, visible_on)
            if closing_boundary is not None:
                # Final flush / scene cut: emit only notes whose onset actually reached strike <= boundary!
                if t_on is None or t_on >= closing_boundary:
                    continue
                t_end = min(closing_boundary, t_off) if t_off is not None else closing_boundary
                if t_end > t_on:
                    rgb = self._bar_rgb(bar)
                    ch = self.channel_for(bar.key_index, rgb)
                    emitted.append(TimedNote(bar.key_index, ch, t_on, t_end - t_on))
            else:
                if t_on is not None and t_off is not None and t_off <= current_t:
                    if t_off > t_on:
                        rgb = self._bar_rgb(bar)
                        ch = self.channel_for(bar.key_index, rgb)
                        emitted.append(TimedNote(bar.key_index, ch, t_on, t_off - t_on))
                else:
                    still_pending.append(bar)

        self._queued_bars = still_pending
        # Prune old clock entries that precede all open/queued bars to keep O(1) memory!
        if closing_boundary is None and len(self._adv_s) > 400:
            min_needed = math.inf
            for b in self._queued_bars:
                min_needed = min(min_needed, b.start_s + self._strike_rel)
            for b in self._open_bars.values():
                min_needed = min(min_needed, b.start_s + self._strike_rel)
            if self._fin_s_start is not None:
                min_needed = min(min_needed, self._fin_s_start + self._strike_rel)
            keep_from = max(0, bisect_left(self._adv_s, min_needed - 50.0) - 2)
            if keep_from > 100:
                self._adv_s = self._adv_s[keep_from:]
                self._adv_t = self._adv_t[keep_from:]

        return emitted

    @staticmethod
    def _bar_rgb(bar: _OpenBar) -> tuple[int, int, int]:
        if not bar.rgb_samples:
            return (0, 0, 0)
        med = np.median(np.stack(bar.rgb_samples, axis=0), axis=0)
        return tuple(int(round(max(0.0, min(255.0, float(v))))) for v in med)

    def process(self, frame: np.ndarray, timestamp: float) -> TrackingResult:
        self._check_timestamp(timestamp)
        region = self.region
        if (
            not isinstance(frame, np.ndarray)
            or frame.dtype != np.uint8
            or frame.shape != (region.source_height, region.source_width, 3)
        ):
            raise ValueError('Expected BGR uint8 frame matching calibrated source dimensions')
        self._timestamp = float(timestamp)

        crop = frame[region.top:region.bottom, region.left:region.right]
        small = (
            cv2.resize(crop, (self._sw, self._sh), interpolation=cv2.INTER_AREA)
            if (self._sw != crop.shape[1] or self._sh != crop.shape[0])
            else crop
        )
        self._update_scroll(small, self._timestamp)
        self._sample_probes(small)
        self._finalize_exited_rows(flush_all=False)
        self._extract_chunk(final_flush=False)
        notes = self._emit_ready_notes(self._timestamp)
        return TrackingResult(self._timestamp, tuple(notes), ())

    def reset(self, boundary: float) -> tuple[TimedNote, ...]:
        """Scene cut: close established sounding notes at boundary and discard future bars."""
        _check_time(boundary, 'boundary')
        if self._finished or (self._timestamp is not None and boundary <= self._timestamp):
            raise ValueError('Scene boundary must follow the last source timestamp')
        self._finalize_exited_rows(flush_all=True)
        self._extract_chunk(final_flush=True)
        for bar in self._open_bars.values():
            self._queued_bars.append(bar)
        self._open_bars.clear()
        # At a scene cut, NEVER extrapolate future bars into the new shot!
        notes = self._emit_ready_notes(boundary, closing_boundary=boundary, allow_extrapolate=False)
        self._reset_scene_state()
        return tuple(notes)

    def finish(self, boundary: float) -> tuple[TimedNote, ...]:
        _check_time(boundary, 'boundary')
        if self._timestamp is not None and boundary < self._timestamp:
            raise ValueError('boundary cannot precede the last source timestamp')
        if self._finished:
            return ()
        self._finalize_exited_rows(flush_all=True)
        self._extract_chunk(final_flush=True)
        for bar in self._open_bars.values():
            self._queued_bars.append(bar)
        self._open_bars.clear()
        notes = self._emit_ready_notes(boundary, closing_boundary=boundary, allow_extrapolate=True)
        self._reset_scene_state()
        self._finished = True
        return tuple(notes)
