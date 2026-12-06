"""Short local sine reference tone for piano-key audition (no network)."""

from __future__ import annotations

import numpy as np


def render_reference_sine(
    freq_hz: float,
    sample_rate: int,
    channels: int = 2,
    *,
    duration_ms: float = 240.0,
    amplitude: float = 0.28,
) -> np.ndarray:
    if freq_hz <= 0.0 or not np.isfinite(freq_hz):
        return np.empty((0, max(1, channels)), dtype=np.float32)
    n = max(32, int(round(sample_rate * (duration_ms / 1000.0))))
    t = np.arange(n, dtype=np.float32) / float(sample_rate)
    attack = min(n // 6, max(8, int(0.004 * sample_rate)))
    release = min(n // 5, max(8, int(0.020 * sample_rate)))
    env = np.ones(n, dtype=np.float32)
    if attack > 0:
        env[:attack] *= np.linspace(0.0, 1.0, attack, dtype=np.float32)
    if release > 0:
        env[-release:] *= np.linspace(1.0, 0.0, release, dtype=np.float32)
    phase = (2.0 * np.pi * float(freq_hz) * t).astype(np.float32)
    mono = (amplitude * env * np.sin(phase)).astype(np.float32)
    ch = max(1, int(channels))
    return np.repeat(mono[:, None], ch, axis=1)