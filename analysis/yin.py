"""FFT-accelerated YIN (CMNDF) fundamental frequency estimator and offline pYIN tracker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

# Offline multi-threshold grid (pYIN); realtime ``yin_frame_f0`` still uses 0.18 only.
_YIN_THRESHOLDS = np.linspace(0.01, 0.45, 30, dtype=np.float64)
_BETA_PRIOR_ALPHA = 2.0
_BETA_PRIOR_BETA = 8.0

_SINGLE_THRESH = 0.18
_GLOBAL_MIN_REJECT = 0.42
_MIN_CONF = 0.50


def _beta_threshold_weights(thresholds: np.ndarray) -> np.ndarray:
    """Beta(2, 8) prior over threshold values (favors lower thresholds)."""
    from scipy.stats import beta as beta_dist

    w = beta_dist.pdf(np.clip(thresholds, 1e-6, 1.0 - 1e-6), _BETA_PRIOR_ALPHA, _BETA_PRIOR_BETA)
    w = np.where(np.isfinite(w) & (w > 0.0), w, 0.0)
    total = float(np.sum(w))
    if total <= 0.0:
        return np.ones_like(thresholds) / float(len(thresholds))
    return w / total


_THRESHOLD_WEIGHTS = _beta_threshold_weights(_YIN_THRESHOLDS)


@dataclass(frozen=True)
class YinCmndfContext:
    cmndf: np.ndarray
    tau_min: int
    tau_max: int
    sample_rate: int
    n: int
    w: int
    e0: float
    frame: np.ndarray


def yin_compute_cmndf(
    frame: np.ndarray,
    *,
    sample_rate: int = 48000,
    min_hz: float = 28.0,
    max_hz: float = 350.0,
) -> Optional[YinCmndfContext]:
    """Build CMNDF for one window (shared by single-threshold YIN and pYIN)."""
    n = int(frame.shape[0])
    w = n // 2
    tau_min = max(2, int(round(sample_rate / float(max_hz))))
    tau_max = min(w - 2, int(round(sample_rate / float(min_hz))))
    if tau_max <= tau_min + 2:
        return None

    xf = frame.astype(np.float64)
    xf = xf - float(np.mean(xf))
    e0 = float(np.dot(xf[:w], xf[:w]))
    if e0 <= 1e-12:
        return None

    fft_n = n * 2
    acf = np.fft.irfft(np.conj(np.fft.rfft(xf[:w], n=fft_n)) * np.fft.rfft(xf, n=fft_n), n=fft_n)
    cs = np.empty(n + 1, dtype=np.float64)
    cs[0] = 0.0
    np.cumsum(xf * xf, out=cs[1:])

    e_tau = cs[w : w + tau_max + 1] - cs[: tau_max + 1]
    diff = np.maximum(0.0, e0 + e_tau - 2.0 * acf[: tau_max + 1])

    cmndf = np.ones(tau_max + 1, dtype=np.float64)
    running = np.cumsum(diff[1:])
    taus = np.arange(1, tau_max + 1, dtype=np.float64)
    valid = running > 1e-12
    cmndf[1:][valid] = diff[1:][valid] * taus[valid] / running[valid]

    return YinCmndfContext(
        cmndf=cmndf,
        tau_min=tau_min,
        tau_max=tau_max,
        sample_rate=sample_rate,
        n=n,
        w=w,
        e0=e0,
        frame=frame,
    )


def yin_first_minimum_below_threshold(cmndf: np.ndarray, tau_min: int, tau_max: int, thresh: float) -> int:
    """Return period index of the first local CMNDF minimum below ``thresh``, else -1."""
    tau = -1
    idx = tau_min
    while idx < tau_max:
        if cmndf[idx] < thresh:
            while idx + 1 < tau_max and cmndf[idx + 1] < cmndf[idx]:
                idx += 1
            tau = idx
            break
        idx += 1
    return tau


def yin_parabolic_tau_est(cmndf: np.ndarray, tau: int, tau_min: int, tau_max: int) -> float:
    if tau_min < tau < tau_max:
        alpha = float(cmndf[tau - 1])
        beta = float(cmndf[tau])
        gamma = float(cmndf[tau + 1])
        denom = alpha - 2.0 * beta + gamma
        delta = max(-0.5, min(0.5, 0.5 * (alpha - gamma) / denom)) if abs(denom) > 1e-12 else 0.0
        return float(tau) + delta
    return float(tau)


def yin_apply_octave_guard(
    cmndf: np.ndarray,
    tau: int,
    *,
    tau_max: int,
    frame: np.ndarray,
    mag: Optional[np.ndarray],
    sample_rate: int,
    bin_hz: Optional[float],
    max_hz: float,
    n: int,
) -> int:
    """Guard against octave-up lock on overtone-heavy notes where 2nd harmonic momentarily dips <0.18."""
    cand2 = tau * 2
    if cand2 + 3 <= tau_max:
        if mag is None:
            win = np.hanning(n).astype(np.float32)
            mag = np.abs(np.fft.rfft(frame.astype(np.float32, copy=False) * win)).astype(np.float32)
        eff_bin_hz = float(bin_hz) if bin_hz is not None else float(sample_rate) / float(max(1, n))
        win2 = cmndf[cand2 - 3 : cand2 + 4]
        local_off = int(np.argmin(win2)) - 3
        c2 = cand2 + local_off
        if cmndf[c2] < 0.08 and cmndf[c2] < cmndf[tau] * 0.65:
            sub_bin = max(1, min(mag.shape[0] - 1, int(round((sample_rate / float(c2)) / eff_bin_hz))))
            spec_med = float(np.median(mag[1 : min(mag.shape[0], int(round(max_hz / eff_bin_hz)) + 2)])) + 1e-9
            lo_b = max(1, sub_bin - 1)
            hi_b = min(mag.shape[0], sub_bin + 2)
            if float(np.max(mag[lo_b:hi_b])) > max(1.8 * spec_med, 0.1 * float(np.max(mag))):
                tau = c2
    return tau


def _tau_to_freq(ctx: YinCmndfContext, tau: int) -> float:
    tau_est = yin_parabolic_tau_est(ctx.cmndf, tau, ctx.tau_min, ctx.tau_max)
    if tau_est <= 0.0:
        return 0.0
    return float(ctx.sample_rate) / tau_est


def yin_frame_f0(
    frame: np.ndarray,
    mag: Optional[np.ndarray] = None,
    *,
    sample_rate: int = 48000,
    bin_hz: Optional[float] = None,
    min_hz: float = 28.0,
    max_hz: float = 350.0,
) -> tuple[float, float]:
    """Estimate fundamental frequency using FFT-accelerated YIN (CMNDF) + octave-up guard."""
    ctx = yin_compute_cmndf(frame, sample_rate=sample_rate, min_hz=min_hz, max_hz=max_hz)
    if ctx is None:
        return 0.0, 0.0

    tau = yin_first_minimum_below_threshold(ctx.cmndf, ctx.tau_min, ctx.tau_max, _SINGLE_THRESH)
    if tau < 0:
        rel = int(np.argmin(ctx.cmndf[ctx.tau_min : ctx.tau_max + 1]))
        tau = ctx.tau_min + rel
        if ctx.cmndf[tau] > _GLOBAL_MIN_REJECT:
            return 0.0, 0.0

    tau = yin_apply_octave_guard(
        ctx.cmndf,
        tau,
        tau_max=ctx.tau_max,
        frame=ctx.frame,
        mag=mag,
        sample_rate=sample_rate,
        bin_hz=bin_hz,
        max_hz=max_hz,
        n=ctx.n,
    )

    tau_est = yin_parabolic_tau_est(ctx.cmndf, tau, ctx.tau_min, ctx.tau_max)
    if tau_est <= 0.0:
        return 0.0, 0.0
    freq = float(sample_rate) / tau_est
    conf = min(1.0, max(0.0, 1.0 - float(ctx.cmndf[tau])))
    if not np.isfinite(freq) or freq < min_hz - 1.0 or freq > max_hz + 5.0 or conf < _MIN_CONF:
        return 0.0, 0.0
    return freq, conf


def hz_to_midi_pitch(hz: float) -> float:
    if not np.isfinite(hz) or hz <= 0.0:
        return float("nan")
    return float(69.0 + 12.0 * np.log2(hz / 440.0))


def f0_overlay_plot_arrays(
    f0_track: list[tuple[float, float]],
    *,
    gap_break_sec: float = 0.03,
    transpose_semitones: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """Build piano-roll Y series with NaN gaps; unvoiced frames must already be dropped from f0_track."""
    if not f0_track:
        return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)
    times: list[float] = []
    mids: list[float] = []
    prev_t: Optional[float] = None
    semi = float(transpose_semitones)
    for t_sec, hz in f0_track:
        if hz <= 0.0 or not np.isfinite(hz):
            continue
        t = float(t_sec)
        if prev_t is not None and t - prev_t > float(gap_break_sec):
            times.append(t)
            mids.append(float("nan"))
        midi = hz_to_midi_pitch(hz)
        if not np.isfinite(midi):
            continue
        times.append(t)
        mids.append(midi + semi)
        prev_t = t
    return np.asarray(times, dtype=np.float64), np.asarray(mids, dtype=np.float64)


def pyin_frame_observation(
    ctx: YinCmndfContext,
    *,
    min_hz: float = 28.0,
    max_hz: float = 350.0,
    max_candidates: int = 8,
) -> tuple[list[tuple[float, float]], float]:
    """Multi-threshold YIN candidates for one frame: ``([(freq, prob), ...], unvoiced_prob)``."""
    tau_buckets: dict[int, float] = {}
    unvoiced_mass = 0.0

    for thresh, wt in zip(_YIN_THRESHOLDS, _THRESHOLD_WEIGHTS, strict=True):
        tau = yin_first_minimum_below_threshold(ctx.cmndf, ctx.tau_min, ctx.tau_max, float(thresh))
        if tau < 0:
            unvoiced_mass += float(wt)
            continue
        freq = _tau_to_freq(ctx, tau)
        if freq <= 0.0 or not np.isfinite(freq) or freq < min_hz - 1.0 or freq > max_hz + 5.0:
            unvoiced_mass += float(wt)
            continue
        tau_buckets[tau] = tau_buckets.get(tau, 0.0) + float(wt)

    if not tau_buckets:
        return [], 1.0 if unvoiced_mass <= 0.0 else min(1.0, unvoiced_mass)

    items = sorted(tau_buckets.items(), key=lambda kv: kv[1], reverse=True)[:max_candidates]
    voiced_mass = float(sum(w for _, w in items))
    total = voiced_mass + unvoiced_mass
    if total <= 1e-15:
        return [], 1.0

    candidates = [(_tau_to_freq(ctx, tau), w / total) for tau, w in items]
    uv = max(0.0, min(1.0, unvoiced_mass / total))
    # Renormalize so emission masses sum to 1
    norm = uv + sum(p for _, p in candidates)
    if norm > 1e-15:
        candidates = [(f, p / norm) for f, p in candidates]
        uv = uv / norm
    return candidates, uv


def _cents_delta(f1: float, f2: float) -> float:
    if f1 <= 0.0 or f2 <= 0.0 or not np.isfinite(f1) or not np.isfinite(f2):
        return 1e6
    return abs(1200.0 * np.log2(f2 / f1))


def _transition_log(prev_hz: float, curr_hz: float) -> float:
    """HMM transition: favor staying unvoiced and small pitch steps; penalize octave jumps."""
    if prev_hz <= 0.0 and curr_hz <= 0.0:
        return 0.0
    if prev_hz <= 0.0 < curr_hz:
        return -1.2
    if prev_hz > 0.0 and curr_hz <= 0.0:
        return -2.0
    cents = _cents_delta(prev_hz, curr_hz)
    if cents <= 100.0:
        return -0.002 * cents
    if abs(cents - 1200.0) <= 90.0 or abs(cents + 1200.0) <= 90.0:
        return -10.0
    if cents <= 300.0:
        return -0.015 * cents
    return -0.04 * cents


def pyin_viterbi_track(
    observations: list[tuple[list[tuple[float, float]], float]],
    *,
    min_emit: float = 1e-8,
) -> list[float]:
    """Viterbi smoother over pYIN frame observations; returns one Hz per frame (0 = unvoiced)."""
    if not observations:
        return []

    n_frames = len(observations)
    states_per_frame: list[list[tuple[float, float]]] = []
    for cand, uv in observations:
        frame_states: list[tuple[float, float]] = [(0.0, float(uv))]
        for f_hz, p in cand:
            frame_states.append((float(f_hz), float(p)))
        states_per_frame.append(frame_states)

    n0 = len(states_per_frame[0])
    log_init = np.full(n0, -1e12, dtype=np.float64)
    for si, (_, p) in enumerate(states_per_frame[0]):
        log_init[si] = np.log(max(min_emit, p))
    backptr: list[np.ndarray] = []

    log_cur = log_init
    for t in range(1, n_frames):
        states = states_per_frame[t]
        n_states = len(states)
        log_next = np.full(n_states, -1e12, dtype=np.float64)
        bp = np.zeros(n_states, dtype=np.int32)
        prev_states = states_per_frame[t - 1]
        for sj, (f_j, p_j) in enumerate(states):
            emit = np.log(max(min_emit, p_j))
            best = -1e300
            best_i = 0
            for si, (f_i, _) in enumerate(prev_states):
                tr = _transition_log(f_i, f_j)
                score = log_cur[si] + tr + emit
                if score > best:
                    best = score
                    best_i = si
            log_next[sj] = best
            bp[sj] = best_i
        backptr.append(bp)
        log_cur = log_next

    path_idx = [int(np.argmax(log_cur))]
    for bp in reversed(backptr):
        path_idx.append(int(bp[path_idx[-1]]))
    path_idx.reverse()

    out: list[float] = []
    for t, si in enumerate(path_idx):
        f_hz, _ = states_per_frame[t][si]
        out.append(0.0 if f_hz <= 0.0 else float(f_hz))
    return out


def pyin_disagrees_with_yin(yin_hz: float, pyin_hz: float, *, cents_tol: float = 55.0) -> bool:
    if yin_hz <= 0.0 or pyin_hz <= 0.0:
        return yin_hz > 0.0 != pyin_hz > 0.0
    return _cents_delta(yin_hz, pyin_hz) > cents_tol


def pyin_merge_yin_fallback(
    yin_freq: float,
    yin_conf: float,
    pyin_freq: float,
    *,
    high_conf: float = 0.78,
) -> float:
    """Prefer legacy YIN when pYIN disagrees and single-threshold confidence is high."""
    if pyin_freq <= 0.0:
        return yin_freq
    if yin_freq <= 0.0:
        return pyin_freq
    if pyin_disagrees_with_yin(yin_freq, pyin_freq) and yin_conf >= high_conf:
        return yin_freq
    return pyin_freq


def pyin_observation_from_frame(
    frame: np.ndarray,
    *,
    sample_rate: int = 48000,
    min_hz: float = 28.0,
    max_hz: float = 350.0,
) -> tuple[list[tuple[float, float]], float]:
    ctx = yin_compute_cmndf(frame, sample_rate=sample_rate, min_hz=min_hz, max_hz=max_hz)
    if ctx is None:
        return [], 1.0
    return pyin_frame_observation(ctx, min_hz=min_hz, max_hz=max_hz)
