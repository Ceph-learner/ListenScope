"""Issue #88: global tuning offset, chroma retuning, HMM key segments, diatonic profile smoke test."""

from __future__ import annotations

import numpy as np

from analysis.chroma import ChromaExtractor, estimate_global_tuning_cents
from analysis.key_detection import KeyDetector
from core.config import AnalysisConfig


def _tone_magnitude(
    freqs: np.ndarray,
    fundamental_hz: float,
    *,
    harmonics: int = 8,
    peak: float = 1.0,
) -> np.ndarray:
    mag = np.zeros(freqs.shape[0], dtype=np.float32)
    for h in range(1, harmonics + 1):
        f = fundamental_hz * h
        if f >= freqs[-1]:
            break
        idx = int(np.argmin(np.abs(freqs - f)))
        for j in (idx - 1, idx, idx + 1):
            if 0 <= j < mag.shape[0]:
                d = abs(float(freqs[j]) - f)
                mag[j] = max(mag[j], peak / (h ** 1.1) * float(np.exp(-0.5 * (d / (f * 0.002 + 1e-6)) ** 2)))
    return mag


def _major_chroma_frame(root_pc: int) -> np.ndarray:
    vec = np.array(
        [1.0, 0.04, 0.38, 0.04, 0.88, 0.42, 0.04, 0.92, 0.04, 0.62, 0.04, 0.38],
        dtype=np.float32,
    )
    vec = np.roll(vec, root_pc)
    return vec / float(np.linalg.norm(vec))


def _synthetic_c_major_chroma_vector() -> np.ndarray:
    return _major_chroma_frame(0)


def test_tuning_cents_from_spectral_peaks() -> None:
    cfg = AnalysisConfig(fft_size=8192)
    sr = 48000
    freqs = np.fft.rfftfreq(cfg.fft_size, d=1.0 / sr)

    mag_440 = _tone_magnitude(freqs, 440.0, harmonics=12)
    cents_et = estimate_global_tuning_cents(freqs, mag_440)
    assert abs(cents_et) <= 8.0

    f_sharp = 440.0 * (2.0 ** (30.0 / 1200.0))
    mag_sharp = _tone_magnitude(freqs, f_sharp, harmonics=12)
    cents_sharp = estimate_global_tuning_cents(freqs, mag_sharp)
    assert 22.0 <= cents_sharp <= 38.0
    assert -50.0 <= cents_sharp <= 50.0


def test_chroma_filterbank_tuning_puts_sharp_c4_on_c_pitch_class() -> None:
    sr = 48000
    cfg = AnalysisConfig(fft_size=8192)
    freqs = np.fft.rfftfreq(cfg.fft_size, d=1.0 / sr)
    f_c4_sharp = 440.0 * (2.0 ** ((60.0 - 69.0 + 30.0 / 100.0) / 12.0))
    mag = _tone_magnitude(freqs, f_c4_sharp, harmonics=10)

    untuned = ChromaExtractor(sample_rate=sr, config=cfg)
    tuned = ChromaExtractor(sample_rate=sr, config=cfg)
    tuned.set_tuning_cents(30.0)

    comp = np.log1p(12.0 * np.maximum(mag / float(np.max(mag)), 0.0)).astype(np.float32)
    c_untuned = float((untuned._chroma_fb @ comp)[0])
    c_tuned = float((tuned._chroma_fb @ comp)[0])
    assert c_tuned > c_untuned


def test_hmm_segments_modulation_c_then_g_major() -> None:
    n_each = 48
    c_frames = np.stack([_major_chroma_frame(0) for _ in range(n_each)], axis=0)
    g_frames = np.stack([_major_chroma_frame(7) for _ in range(n_each)], axis=0)
    seq = np.vstack([c_frames, g_frames])
    kd = KeyDetector(min_active_frames=1, min_correlation=0.2)
    segments = kd.track_key_modulations(seq)
    assert len(segments) == 2
    assert segments[0][2] == "C major"
    assert segments[1][2] == "G major"
    assert segments[0][0] == 0
    assert segments[0][1] <= segments[1][0]
    assert segments[1][1] == seq.shape[0]


def test_hmm_single_segment_stable_c_major() -> None:
    frames = np.stack([_major_chroma_frame(0) for _ in range(64)], axis=0)
    kd = KeyDetector(min_active_frames=1, min_correlation=0.2)
    segments = kd.track_key_modulations(frames)
    assert len(segments) == 1
    assert segments[0][2] == "C major"
    assert segments[0] == (0, frames.shape[0], "C major")


def test_shaath_and_diatonic_profiles_agree_on_synthetic_c_major() -> None:
    vec = _synthetic_c_major_chroma_vector()
    mat = np.stack([vec] * 24, axis=0)
    shaath = KeyDetector(min_active_frames=1, min_correlation=0.1, profile="shaath")
    diatonic = KeyDetector(min_active_frames=1, min_correlation=0.1, profile="diatonic")
    label_shaath = shaath.estimate(mat).primary
    label_diatonic = diatonic.estimate(mat).primary
    assert label_shaath == "C major"
    assert label_diatonic == "C major"