"""Phase 3 A-ALG3: offline pYIN multi-threshold + Viterbi (issue #87)."""

from __future__ import annotations

import numpy as np
import pytest

from analysis.yin import (
    pyin_frame_observation,
    pyin_viterbi_track,
    yin_compute_cmndf,
    yin_frame_f0,
    pyin_observation_from_frame,
)


def _pulse_train_hz(hz: float, *, duration_sec: float = 1.2, sr: int = 48000) -> np.ndarray:
    period = int(round(sr / hz))
    n = int(duration_sec * sr)
    x = np.zeros(n, dtype=np.float64)
    for i in range(0, n, period):
        end = min(i + max(1, period // 8), n)
        x[i:end] = 1.0
    return x.astype(np.float32)


def _frame_observations(signal: np.ndarray, *, fft_size: int = 8192, hop: int = 512, sr: int = 48000):
    obs = []
    for off in range(0, max(1, len(signal) - fft_size), hop):
        obs.append(pyin_observation_from_frame(signal[off : off + fft_size], sample_rate=sr))
    return obs


def test_pyin_55hz_pulse_stays_near_fundamental_not_octave() -> None:
    sr = 48000
    fft_size = 8192
    sig = _pulse_train_hz(55.0, duration_sec=1.5, sr=sr)
    obs = _frame_observations(sig, fft_size=fft_size, sr=sr)
    track = pyin_viterbi_track(obs)
    voiced = [f for f in track if f > 0.0]
    assert voiced, "expected voiced frames on 55 Hz pulse train"
    med = float(np.median(voiced))
    assert 48.0 < med < 62.0, f"median f0 {med:.1f} Hz should stay near 55, not ~110"
    assert abs(med - 110.0) > abs(med - 55.0)


def test_pyin_viterbi_prefers_stable_f_over_flipping_2f_candidate() -> None:
    f0 = 82.0
    obs_seq: list[tuple[list[tuple[float, float]], float]] = []
    for flip in (False, True, False, True, False, True, False):
        if flip:
            obs_seq.append(([(2.0 * f0, 0.55), (f0, 0.35)], 0.10))
        else:
            obs_seq.append(([(f0, 0.62), (2.0 * f0, 0.28)], 0.10))
    track = pyin_viterbi_track(obs_seq)
    voiced = [x for x in track if x > 0.0]
    assert voiced
    assert all(abs(v - f0) < 8.0 for v in voiced), f"expected ~{f0} Hz track, got {voiced}"


def test_pyin_viterbi_silent_observation_yields_no_voiced_frames() -> None:
    assert pyin_viterbi_track([]) == []
    assert pyin_viterbi_track([([], 1.0), ([], 0.95)]) == [0.0, 0.0]


def test_yin_frame_f0_440hz_sine_unchanged_for_realtime_path() -> None:
    sr = 48000
    n = 7200
    t = np.arange(n, dtype=np.float64) / float(sr)
    frame = (0.6 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    freq, conf = yin_frame_f0(frame, sample_rate=sr, min_hz=38.0, max_hz=1600.0)
    assert conf >= 0.50
    assert freq == pytest.approx(440.0, rel=0.04)


def test_pyin_frame_observation_respects_max_eight_candidates() -> None:
    sr = 48000
    frame = _pulse_train_hz(100.0, duration_sec=0.2, sr=sr)[:8192]
    ctx = yin_compute_cmndf(frame, sample_rate=sr)
    assert ctx is not None
    cand, uv = pyin_frame_observation(ctx)
    assert len(cand) <= 8
    assert 0.0 <= uv <= 1.0
    if cand:
        assert abs(sum(p for _, p in cand) + uv - 1.0) < 0.05