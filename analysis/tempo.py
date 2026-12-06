"""CPU-only real-time onset envelope BPM estimator with Ellis-style DP beat tracking."""

from __future__ import annotations

from collections import deque
import logging
import threading
import time
from typing import Optional

import numpy as np

from core.config import AnalysisConfig
from core.models import TempoEstimate

logger = logging.getLogger(__name__)


def _estimate_downbeat_offset_sec(env: np.ndarray, bpm: float, rate_hz: float) -> float:
    """Pick phase within one beat that best aligns onset envelope peaks with the BPM grid."""
    beat_period_frames = (60.0 / float(bpm)) * float(rate_hz)
    if beat_period_frames < 1.5 or env.size < 8:
        return 0.0
    step = max(0.25, beat_period_frames / max(24, int(beat_period_frames * 2)))
    best_off = 0.0
    best_score = -1.0
    off = 0.0
    while off < beat_period_frames - 1e-6:
        score = 0.0
        hits = 0
        k = 0
        while True:
            idx = int(round(off + k * beat_period_frames))
            if idx >= env.shape[0]:
                break
            score += float(env[idx])
            hits += 1
            k += 1
        if hits > 0:
            score /= hits
        if score > best_score:
            best_score = score
            best_off = off
        off += step
    beat_period_sec = 60.0 / float(bpm)
    return float((best_off / rate_hz) % beat_period_sec)


def _onset_peak_indices(env: np.ndarray, rate_hz: float) -> np.ndarray:
    """Hop-synchronous onset peaks for beat-path candidates."""
    if env.size < 5:
        return np.array([], dtype=np.int64)
    lo = float(np.percentile(env, 55))
    hi = float(np.max(env))
    thresh = lo + 0.28 * max(hi - lo, 1e-9)
    min_dist = max(1, int(round(0.07 * rate_hz)))
    peaks: list[int] = []
    for i in range(1, env.size - 1):
        if env[i] < thresh:
            continue
        if env[i] < env[i - 1] or env[i] <= env[i + 1]:
            continue
        if peaks and i - peaks[-1] < min_dist:
            if env[i] > env[peaks[-1]]:
                peaks[-1] = i
            continue
        peaks.append(i)
    return np.asarray(peaks, dtype=np.int64)


def _grid_onset_score(env: np.ndarray, period_frames: float) -> float:
    """Mean onset strength on a fixed grid across all phase offsets."""
    n = env.size
    if n < 4 or period_frames < 1.5:
        return -np.inf
    max_phase = max(1, int(round(period_frames)))
    best = -np.inf
    for phase in range(max_phase):
        idx = np.arange(phase, n, period_frames, dtype=np.int64)
        if idx.size < 3:
            continue
        val = float(np.mean(env[idx]))
        if val > best:
            best = val
    return best


def _dp_beat_score(
    peaks: np.ndarray,
    env: np.ndarray,
    period_frames: float,
) -> tuple[float, np.ndarray]:
    """Viterbi-style path over peaks with period prior (Ellis 2007 spirit)."""
    n = int(peaks.size)
    if n < 2 or period_frames < 1.5:
        return -np.inf, np.array([], dtype=np.int64)
    tol = max(1.2, 0.11 * period_frames)
    onset = env[peaks].astype(np.float64)
    scale = float(np.median(onset)) + 1e-9

    dp = onset.copy()
    prev = np.full(n, -1, dtype=np.int64)

    for i in range(1, n):
        best_j = -1
        best_val = -np.inf
        pi = int(peaks[i])
        for j in range(i):
            gap = float(pi - peaks[j])
            err = abs(gap - period_frames)
            if err > tol:
                continue
            trans = dp[j] - 2.8 * (err / max(period_frames, 1e-9)) ** 2 * scale
            if trans > best_val:
                best_val = trans
                best_j = j
        if best_j >= 0:
            dp[i] = best_val + onset[i]
            prev[i] = best_j

    end = int(np.argmax(dp))
    if dp[end] <= scale * 0.5:
        return -np.inf, np.array([], dtype=np.int64)

    idxs: list[int] = []
    cur = end
    while cur >= 0:
        idxs.append(cur)
        cur = int(prev[cur])
    idxs.reverse()
    beat_frames = peaks[np.asarray(idxs, dtype=np.int64)]
    return float(dp[end]) / max(1, len(idxs)), beat_frames


def _acf_core(
    env: np.ndarray, rate_hz: float, min_bpm: float, max_bpm: float, *, half_tempo_disambiguate: bool
) -> tuple[float, float, float, float, int, int]:
    """
    Return (refined_lag, raw_acf, acf_prominence, best_rel, min_lag, max_lag) on smoothed env.
    refined_lag is 0 when unusable.
    """
    centered = env - float(np.mean(env))
    energy = float(np.dot(centered, centered))
    if energy < 1e-6:
        return 0.0, 0.0, 0.0, 0.0, 0, 0

    n_fft = 1 << (2 * centered.size - 1).bit_length()
    spec = np.fft.rfft(centered, n=n_fft)
    acf = np.fft.irfft(np.square(np.abs(spec)), n=n_fft)[: centered.size]
    acf = acf / max(energy, 1e-9)

    min_lag = max(2, int(round((60.0 / max_bpm) * rate_hz)))
    max_lag = min(acf.shape[0] - 1, int(round((60.0 / min_bpm) * rate_hz)))
    if max_lag <= min_lag:
        return 0.0, 0.0, 0.0, 0.0, min_lag, max_lag

    lags = np.arange(min_lag, max_lag + 1, dtype=np.float32)
    bpms = 60.0 * rate_hz / lags
    prior = np.maximum(
        np.exp(-0.5 * (np.log2(bpms / 100.0) / 0.45) ** 2),
        0.8 * np.exp(-0.5 * (np.log2(bpms / 170.0) / 0.15) ** 2),
    ).astype(np.float32)
    acf_slice = acf[min_lag : max_lag + 1]
    weighted = acf_slice * prior
    best_rel = int(np.argmax(weighted))
    best_lag = min_lag + best_rel
    raw_acf = float(acf[best_lag])
    acf_prominence = raw_acf - float(np.median(acf_slice))

    if half_tempo_disambiguate:
        cand_bpm = 60.0 * rate_hz / max(1, best_lag)
        if cand_bpm < 95.0:
            half_lag = int(round(best_lag * 0.5))
            if min_lag <= half_lag <= max_lag:
                lo_h = max(min_lag, half_lag - 1)
                hi_h = min(max_lag, half_lag + 1)
                sub_rel = lo_h + int(np.argmax(acf[lo_h : hi_h + 1]))
                sub_acf = float(acf[sub_rel])
                if (cand_bpm < 68.0 and sub_acf >= 0.06) or (sub_acf >= max(0.12, 0.35 * raw_acf)):
                    best_lag = sub_rel
                    best_rel = best_lag - min_lag
                    raw_acf = float(acf[best_lag])

    refined_lag = float(best_lag)
    if 0 < best_rel < weighted.shape[0] - 1:
        y0, y1, y2 = float(weighted[best_rel - 1]), float(weighted[best_rel]), float(weighted[best_rel + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-9:
            delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
            refined_lag += delta

    return refined_lag, raw_acf, acf_prominence, float(best_rel), min_lag, max_lag


def _acf_period_hint(env: np.ndarray, rate_hz: float, min_bpm: float, max_bpm: float) -> tuple[float, float, float]:
    """Return (refined_lag_frames, raw_acf_peak, acf_prominence)."""
    refined_lag, raw_acf, acf_prominence, _, _, _ = _acf_core(
        env, rate_hz, min_bpm, max_bpm, half_tempo_disambiguate=False
    )
    return refined_lag, raw_acf, acf_prominence


def _acf_bpm_from_envelope(
    env: np.ndarray,
    rate_hz: float,
    *,
    min_bpm: float,
    max_bpm: float,
) -> tuple[Optional[float], float, float, Optional[float]]:
    """Legacy peakiness ACF BPM with half-tempo disambiguation (main-branch estimate path)."""
    arr = np.asarray(env, dtype=np.float32)
    if arr.size >= 3:
        arr = np.convolve(arr, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")

    centered = arr - float(np.mean(arr))
    energy = float(np.dot(centered, centered))
    if energy < 1e-6:
        return None, 0.0, 0.0, None

    n_fft = 1 << (2 * centered.size - 1).bit_length()
    spec = np.fft.rfft(centered, n=n_fft)
    acf = np.fft.irfft(np.square(np.abs(spec)), n=n_fft)[: centered.size]
    acf = acf / max(energy, 1e-9)

    min_lag = max(2, int(round((60.0 / max_bpm) * rate_hz)))
    max_lag = min(acf.shape[0] - 1, int(round((60.0 / min_bpm) * rate_hz)))
    if max_lag <= min_lag:
        return None, 0.0, 0.0, None

    lags = np.arange(min_lag, max_lag + 1, dtype=np.float32)
    bpms = 60.0 * rate_hz / lags
    prior = np.maximum(
        np.exp(-0.5 * (np.log2(bpms / 100.0) / 0.45) ** 2),
        0.8 * np.exp(-0.5 * (np.log2(bpms / 170.0) / 0.15) ** 2),
    ).astype(np.float32)
    acf_slice = acf[min_lag : max_lag + 1]
    weighted = acf_slice * prior
    best_rel = int(np.argmax(weighted))
    best_lag = min_lag + best_rel
    raw_acf = float(acf[best_lag])
    acf_prominence = raw_acf - float(np.median(acf_slice))

    if raw_acf < 0.12 or acf_prominence < 0.08:
        return None, raw_acf, acf_prominence, None

    cand_bpm = 60.0 * rate_hz / max(1, best_lag)
    if cand_bpm < 95.0:
        half_lag = int(round(best_lag * 0.5))
        if min_lag <= half_lag <= max_lag:
            lo_h = max(min_lag, half_lag - 1)
            hi_h = min(max_lag, half_lag + 1)
            sub_rel = lo_h + int(np.argmax(acf[lo_h : hi_h + 1]))
            sub_acf = float(acf[sub_rel])
            if (cand_bpm < 68.0 and sub_acf >= 0.06) or (sub_acf >= max(0.12, 0.35 * raw_acf)):
                best_lag = sub_rel
                best_rel = best_lag - min_lag
                raw_acf = float(acf[best_lag])

    refined_lag = float(best_lag)
    if 0 < best_rel < weighted.shape[0] - 1:
        y0, y1, y2 = float(weighted[best_rel - 1]), float(weighted[best_rel]), float(weighted[best_rel + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-9:
            delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
            refined_lag += delta

    bpm = round(60.0 * rate_hz / max(1.0, refined_lag), 1)
    alt_bpm: Optional[float] = None
    if bpm * 2.0 <= max_bpm:
        alt_bpm = round(bpm * 2.0, 1)
    elif bpm * 0.5 >= min_bpm:
        alt_bpm = round(bpm * 0.5, 1)
    return bpm, raw_acf, acf_prominence, alt_bpm


def _bpms_agree_within_pct(a: float, b: float, pct: float = 0.04) -> bool:
    if a <= 0 or b <= 0:
        return False
    ref = max(a, b)
    return abs(a - b) / ref <= pct


def track_beats_from_onset_envelope(
    env: np.ndarray,
    rate_hz: float,
    *,
    min_bpm: float = 55.0,
    max_bpm: float = 190.0,
) -> tuple[Optional[float], np.ndarray, Optional[float], float]:
    """
    DP beat track on a hop-synchronous onset envelope.

    Returns (bpm, beat_times_sec, downbeat_offset_sec, confidence_score).
    """
    arr = np.asarray(env, dtype=np.float32)
    if arr.size < 8 or float(np.max(arr)) < 1e-4 or float(np.std(arr)) < 1e-3:
        return None, np.array([], dtype=np.float64), None, 0.0

    if arr.size >= 3:
        arr = np.convolve(arr, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")

    refined_lag, raw_acf, acf_prominence = _acf_period_hint(arr, rate_hz, min_bpm, max_bpm)
    if refined_lag < 1.5 or raw_acf < 0.12 or acf_prominence < 0.08:
        return None, np.array([], dtype=np.float64), None, raw_acf

    min_lag = max(2.0, (60.0 / max_bpm) * rate_hz)
    max_lag = min(arr.size - 1.0, (60.0 / min_bpm) * rate_hz)
    peaks = _onset_peak_indices(arr, rate_hz)
    if peaks.size < 3:
        return None, np.array([], dtype=np.float64), None, raw_acf

    period_slow = refined_lag  # 2T if true tempo is double (half-time lock)
    period_fast = refined_lag * 0.5  # T

    median_ioi = refined_lag
    if peaks.size >= 3:
        median_ioi = float(np.median(np.diff(peaks)))

    candidates: list[tuple[float, float, float]] = []
    for pf, prior_w in ((period_fast, 1.08), (period_slow, 1.0)):
        if not (min_lag <= pf <= max_lag):
            continue
        dp_score, beat_frames = _dp_beat_score(peaks, arr, pf)
        if beat_frames.size < 3 or not np.isfinite(dp_score):
            continue
        grid = _grid_onset_score(arr, pf)
        ioi_sigma = max(2.0, 0.18 * median_ioi)
        ioi_prior = float(np.exp(-0.5 * ((pf - median_ioi) / ioi_sigma) ** 2))
        merged = (0.5 * dp_score + 0.35 * grid + 0.15 * float(np.mean(env[peaks]))) * prior_w * (0.55 + 0.45 * ioi_prior)
        candidates.append((merged, pf, dp_score))

    if not candidates:
        bpm = round(60.0 * rate_hz / max(1.0, refined_lag), 1)
        return bpm, np.array([], dtype=np.float64), None, raw_acf

    candidates.sort(key=lambda x: x[0], reverse=True)
    _best_score, win_period, _ = candidates[0]
    for score, pf, _dp in candidates[1:]:
        if pf < win_period and score >= _best_score * 0.85:
            win_period = pf
            _best_score = score
    _, beat_frames = _dp_beat_score(peaks, arr, win_period)
    beat_times = beat_frames.astype(np.float64) / rate_hz
    period_sec = win_period / rate_hz
    downbeat = float(beat_times[0] % period_sec) if beat_times.size else None
    bpm = round(60.0 / max(period_sec, 1e-6), 1)
    conf = min(1.0, 0.55 * raw_acf + 0.45 * min(1.0, _best_score / (float(np.mean(arr[peaks])) + 1e-9)))
    return bpm, beat_times, downbeat, conf


class TempoEstimator:
    """Estimates BPM from bounded sample-clock spectral-flux onset envelope."""

    def __init__(
        self,
        config: Optional[AnalysisConfig] = None,
        *,
        sample_rate: int = 48000,
        hop_frames: int = 512,
        min_bpm: float = 55.0,
        max_bpm: float = 190.0,
    ) -> None:
        self.config = config or AnalysisConfig()
        self.sample_rate = max(8000, int(sample_rate))
        self.hop_frames = max(64, int(hop_frames))
        self.min_bpm = min_bpm
        self.max_bpm = max_bpm
        self._rate_hz = float(self.sample_rate) / float(self.hop_frames)
        max_frames = max(16, int(self.config.tempo_window_seconds * self._rate_hz))

        self._lock = threading.Lock()
        self._onsets: deque[float] = deque(maxlen=max_frames)
        self._prev_log_spec: Optional[np.ndarray] = None
        self._previous_silence = False
        self._frames_since_est = 0
        self._est_interval_frames = max(1, int(round(0.5 * self._rate_hz)))
        self._last_debug_log_ts: float = 0.0
        self._last_beat_times_sec: np.ndarray = np.array([], dtype=np.float64)
        self._cached_estimate = TempoEstimate(bpm=None, stability="Unknown", confidence_score=0.0, alt_bpm=None)

    def reset(self) -> None:
        with self._lock:
            self._onsets.clear()
            self._prev_log_spec = None
            self._previous_silence = False
            self._frames_since_est = 0
            self._last_beat_times_sec = np.array([], dtype=np.float64)
            self._cached_estimate = TempoEstimate(bpm=None, stability="Unknown", confidence_score=0.0, alt_bpm=None)

    def push_frame(self, log_spectrum_db: np.ndarray, *, is_silent: bool = False) -> None:
        with self._lock:
            if is_silent or log_spectrum_db.size == 0 or not np.all(np.isfinite(log_spectrum_db)):
                self._onsets.append(0.0)
                self._prev_log_spec = None
                self._previous_silence = is_silent
            else:
                clipped_db = np.clip(log_spectrum_db, -120.0, 20.0)
                mag_like = np.power(10.0, clipped_db / 20.0)
                if self._previous_silence:
                    flux = float(np.sum(mag_like - 1e-6))
                elif self._prev_log_spec is None or self._prev_log_spec.shape != mag_like.shape:
                    flux = 0.0
                else:
                    diff = mag_like - self._prev_log_spec
                    flux = float(np.sum(np.maximum(0.0, diff)))
                self._prev_log_spec = mag_like.astype(np.float32, copy=True)
                self._previous_silence = False
                self._onsets.append(flux)
            self._frames_since_est += 1

    def estimate(self) -> TempoEstimate:
        with self._lock:
            env = np.asarray(self._onsets, dtype=np.float32)

        min_samples = max(24, int(4.0 * self._rate_hz))
        if env.shape[0] < min_samples or float(np.max(env)) < 1e-4 or float(np.std(env)) < 1e-3:
            est = TempoEstimate(bpm=None, stability="Unknown", confidence_score=0.0, alt_bpm=None)
            with self._lock:
                self._cached_estimate = est
                self._last_beat_times_sec = np.array([], dtype=np.float64)
                self._frames_since_est = 0
            return est
        p50 = float(np.percentile(env, 50))
        peakiness = float(np.percentile(env, 95)) / (p50 + 1e-9)
        pulseiness = float(np.max(env)) / (p50 + 1e-9)
        if peakiness < 1.8 and pulseiness < 2.2:
            est = TempoEstimate(bpm=None, stability="Unknown", confidence_score=0.0, alt_bpm=None)
            with self._lock:
                self._cached_estimate = est
                self._last_beat_times_sec = np.array([], dtype=np.float64)
                self._frames_since_est = 0
            return est

        dp_bpm, beat_times, downbeat, conf = track_beats_from_onset_envelope(
            env,
            self._rate_hz,
            min_bpm=self.min_bpm,
            max_bpm=self.max_bpm,
        )

        acf_bpm, raw_acf, _acf_prom, acf_alt = _acf_bpm_from_envelope(
            env,
            self._rate_hz,
            min_bpm=self.min_bpm,
            max_bpm=self.max_bpm,
        )

        if dp_bpm is None and acf_bpm is None:
            est = TempoEstimate(bpm=None, stability="Unknown", confidence_score=max(conf, raw_acf), alt_bpm=None)
            with self._lock:
                self._cached_estimate = est
                self._last_beat_times_sec = beat_times
                self._frames_since_est = 0
            return est

        if acf_bpm is None or (dp_bpm is not None and _bpms_agree_within_pct(dp_bpm, acf_bpm)):
            report_bpm = dp_bpm if dp_bpm is not None else acf_bpm
            alt_bpm: Optional[float] = None
            if report_bpm is not None:
                if report_bpm * 2.0 <= self.max_bpm:
                    alt_bpm = round(report_bpm * 2.0, 1)
                elif report_bpm * 0.5 >= self.min_bpm:
                    alt_bpm = round(report_bpm * 0.5, 1)
            conf_score = conf
        else:
            report_bpm = acf_bpm
            alt_bpm = acf_alt
            conf_score = max(conf, raw_acf)

        now = time.monotonic()
        if now - self._last_debug_log_ts >= 5.0:
            self._last_debug_log_ts = now
            logger.debug(
                "TempoEstimator: peakiness=%.2f conf=%.3f dp_bpm=%s acf_bpm=%s report=%.1f alt_bpm=%s beats=%d",
                peakiness,
                conf_score,
                dp_bpm,
                acf_bpm,
                report_bpm,
                alt_bpm,
                int(beat_times.size),
            )

        stability = "High" if conf_score >= 0.35 else ("Medium" if conf_score >= 0.2 else "Low")
        used_dp = acf_bpm is None or (dp_bpm is not None and _bpms_agree_within_pct(dp_bpm, acf_bpm))
        resolved_downbeat = downbeat if (used_dp and downbeat is not None) else (
            _estimate_downbeat_offset_sec(env, report_bpm, self._rate_hz) if report_bpm is not None else None
        )
        est = TempoEstimate(
            bpm=report_bpm,
            stability=stability,
            confidence_score=conf_score,
            alt_bpm=alt_bpm,
            downbeat_offset_sec=resolved_downbeat,
        )
        with self._lock:
            self._cached_estimate = est
            self._last_beat_times_sec = beat_times
            self._frames_since_est = 0
        return est

    def maybe_estimate(self) -> TempoEstimate:
        with self._lock:
            due = self._frames_since_est >= self._est_interval_frames or self._cached_estimate.bpm is None
            cached = self._cached_estimate
        if due:
            return self.estimate()
        return cached

    def update(self, log_spectrum_db: np.ndarray, *, is_silent: bool) -> TempoEstimate:
        self.push_frame(log_spectrum_db, is_silent=is_silent)
        return self.maybe_estimate()