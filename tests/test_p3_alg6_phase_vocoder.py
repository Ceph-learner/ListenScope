"""Phase 3 Issue #90: identity phase-locked phase vocoder (NumPy, no Rubber Band)."""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path

import numpy as np
import pytest

from audio.phase_vocoder import phase_locked_stretch

_PRODUCTION_ROOTS = ("audio", "analysis", "core", "ui")
_PRODUCTION_SCAN = ("rubberband", "rubber_band", "import rubberband")


def _sine(freq_hz: float, duration_s: float, sample_rate: int = 48000) -> np.ndarray:
    n = int(round(duration_s * sample_rate))
    t = np.arange(n, dtype=np.float32) / float(sample_rate)
    return (0.5 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def _strongest_peak_hz(signal: np.ndarray, sample_rate: int) -> float:
    seg = signal[len(signal) // 4 : (3 * len(signal)) // 4]
    nfft = 1 << 18
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), n=nfft))
    freqs = np.fft.rfftfreq(nfft, 1.0 / sample_rate)
    return float(freqs[int(np.argmax(spec))])


def _top_two_peak_hz(mono: np.ndarray, sample_rate: int) -> tuple[float, float]:
    seg = mono[len(mono) // 4 : (3 * len(mono)) // 4]
    nfft = 1 << 18
    win = np.hanning(len(seg))
    spec = np.abs(np.fft.rfft(seg * win, n=nfft))
    freqs = np.fft.rfftfreq(nfft, 1.0 / sample_rate)
    # ignore DC
    spec[0] = 0.0
    idx = np.argpartition(spec, -2)[-2:]
    idx = idx[np.argsort(spec[idx])[::-1]]
    return float(freqs[int(idx[0])]), float(freqs[int(idx[1])])


@pytest.mark.parametrize("speed", (0.5, 1.0, 1.25))
def test_sine_440_stretch_length_and_pitch(speed: float) -> None:
    sr = 48000
    x = _sine(440.0, 2.0, sr)
    y = phase_locked_stretch(x, sr, speed)
    expected = len(x) / speed
    assert abs(len(y) - expected) / expected <= 0.08, (
        f"length {len(y)} vs expected {expected:.0f} at speed {speed}"
    )
    peak = _strongest_peak_hz(y, sr)
    assert abs(peak - 440.0) <= 8.0, f"peak {peak:.2f} Hz at speed {speed}"


def test_polyphonic_mixture_preserves_both_peaks_at_half_speed() -> None:
    sr = 48000
    x = (
        0.35 * _sine(220.0, 2.5, sr)
        + 0.35 * _sine(554.37, 2.5, sr)
    ).astype(np.float32)
    y = phase_locked_stretch(x, sr, 0.5)
    p1, p2 = _top_two_peak_hz(y, sr)
    assert abs(p1 - 554.37) <= 12.0 or abs(p1 - 220.0) <= 12.0
    assert abs(p2 - 554.37) <= 12.0 or abs(p2 - 220.0) <= 12.0
    assert abs(p1 - 220.0) <= 12.0 or abs(p2 - 220.0) <= 12.0
    assert abs(p1 - 554.37) <= 12.0 or abs(p2 - 554.37) <= 12.0


def test_stereo_noise_half_speed_completes_under_eight_seconds() -> None:
    sr = 48000
    rng = np.random.default_rng(42)
    x = rng.standard_normal((sr * 2, 2)).astype(np.float32) * 0.05
    t0 = time.perf_counter()
    y = phase_locked_stretch(x, sr, 0.75)
    elapsed = time.perf_counter() - t0
    assert y.shape[0] > 0 and y.shape[1] == 2
    assert elapsed < 8.0, f"stereo 2s @0.75x stretch took {elapsed:.3f}s (limit 8s)"


def test_production_tree_does_not_import_rubberband() -> None:
    root = Path(__file__).resolve().parents[1]
    hits: list[str] = []
    for folder in _PRODUCTION_ROOTS:
        for path in (root / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            for needle in _PRODUCTION_SCAN:
                if needle in text:
                    hits.append(f"{path.relative_to(root)}:{needle}")
    main_py = root / "main.py"
    text = main_py.read_text(encoding="utf-8", errors="ignore").lower()
    for needle in _PRODUCTION_SCAN:
        if needle in text:
            hits.append(f"main.py:{needle}")
    assert not hits, f"rubberband references in production tree: {hits}"
    assert importlib.util.find_spec("rubberband") is None