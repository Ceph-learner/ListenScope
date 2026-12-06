"""P3-ALG-1: Ellis-style DP beat tracking on the onset envelope."""

from __future__ import annotations

import numpy as np
import pytest

from analysis.tempo import TempoEstimator, track_beats_from_onset_envelope
from core.config import AnalysisConfig


def _synth_onset_train(bpm: float, duration_sec: float, rate_hz: float, *, phase_sec: float = 0.02) -> np.ndarray:
    n = int(round(duration_sec * rate_hz))
    env = np.zeros(n, dtype=np.float32)
    period = (60.0 / bpm) * rate_hz
    t = phase_sec * rate_hz
    while t < n - 1:
        idx = int(round(t))
        env[idx] = 1.0
        if idx + 1 < n:
            env[idx + 1] = 0.35
        t += period
    return env + np.float32(0.04)


def _feed_envelope_through_estimator(env: np.ndarray, rate_hz: float) -> tuple[TempoEstimator, object]:
    hop = max(64, int(round(48000.0 / rate_hz)))
    cfg = AnalysisConfig(tempo_window_seconds=max(12.0, env.size / rate_hz))
    te = TempoEstimator(config=cfg, hop_frames=hop)
    log_db = np.full(cfg.log_freq_bins, -55.0, dtype=np.float32)
    est = te.update(log_db, is_silent=True)
    # Directly replace deque with synthetic envelope (same hop grid)
    with te._lock:
        te._onsets.clear()
        for v in env:
            te._onsets.append(float(v))
        te._frames_since_est = te._est_interval_frames
    est = te.estimate()
    return te, est


def test_p3_alg1_174_bpm_not_half_tempo() -> None:
    rate_hz = 48000.0 / 512.0
    env = _synth_onset_train(174.0, 14.0, rate_hz)
    bpm, beats, downbeat, _conf = track_beats_from_onset_envelope(env, rate_hz)
    assert bpm is not None
    assert 160.0 <= bpm <= 190.0, f"174 BPM train reported as {bpm}"
    assert bpm is None or abs(bpm - 87.0) > 15.0

    _, est = _feed_envelope_through_estimator(env, rate_hz)
    assert est.bpm is not None and 160.0 <= est.bpm <= 190.0


def test_p3_alg1_120_bpm_stays_octave_correct() -> None:
    rate_hz = 48000.0 / 512.0
    env = _synth_onset_train(120.0, 16.0, rate_hz)
    bpm, beats, downbeat, _ = track_beats_from_onset_envelope(env, rate_hz)
    assert bpm is not None
    assert 112.0 <= bpm <= 128.0, f"120 BPM train reported as {bpm}"
    assert not (55.0 <= (bpm or 0) <= 65.0) and not (230.0 <= (bpm or 0) <= 250.0)

    _, est = _feed_envelope_through_estimator(env, rate_hz)
    assert est.bpm is not None and 112.0 <= est.bpm <= 128.0


def test_p3_alg1_beat_spacing_and_downbeat_phase() -> None:
    rate_hz = 48000.0 / 512.0
    target_bpm = 128.0
    env = _synth_onset_train(target_bpm, 18.0, rate_hz, phase_sec=0.05)
    bpm, beats, downbeat, _ = track_beats_from_onset_envelope(env, rate_hz)
    assert bpm is not None and beats.size >= 4
    assert np.all(np.diff(beats) > 0), "beat times must be monotonic"
    period_sec = 60.0 / bpm
    spacings = np.diff(beats)
    assert np.median(spacings) == pytest.approx(period_sec, rel=0.12)
    assert downbeat is not None
    assert 0.0 <= downbeat < period_sec + 1e-6


def test_p3_alg1_empty_or_silent_envelope_safe() -> None:
    rate_hz = 48000.0 / 512.0
    for env in (np.array([], dtype=np.float32), np.zeros(200, dtype=np.float32)):
        bpm, beats, downbeat, conf = track_beats_from_onset_envelope(env, rate_hz)
        assert bpm is None or conf == 0.0
        assert beats.size == 0
        assert downbeat is None

    cfg = AnalysisConfig()
    te = TempoEstimator(config=cfg)
    silent = np.zeros(cfg.log_freq_bins, dtype=np.float32)
    for _ in range(80):
        est = te.update(silent, is_silent=True)
    assert est.bpm is None
    assert est.stability == "Unknown"