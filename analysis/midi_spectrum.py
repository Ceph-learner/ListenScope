"""MIDI-log frequency mapping, FFT averaging, and piano-key energy helpers (CPU-only)."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from analysis.chroma import PITCH_CLASSES
from analysis.pitch import freq_to_note_and_cents

A4_HZ = 440.0
MIDI_A4 = 69


def hz_to_midi(freq_hz: float) -> float:
    if not np.isfinite(freq_hz) or freq_hz <= 0.0:
        return float("nan")
    return MIDI_A4 + 12.0 * math.log2(freq_hz / A4_HZ)


def midi_to_hz(midi: float) -> float:
    if not np.isfinite(midi):
        return 0.0
    return float(A4_HZ * (2.0 ** ((midi - MIDI_A4) / 12.0)))


def hz_array_to_midi(freqs: np.ndarray) -> np.ndarray:
    freqs = np.asarray(freqs, dtype=np.float64)
    out = np.full(freqs.shape, np.nan, dtype=np.float64)
    mask = freqs > 0.0
    out[mask] = MIDI_A4 + 12.0 * np.log2(freqs[mask] / A4_HZ)
    return out.astype(np.float32)


def midi_axis_ticks(
    midi_min: float,
    midi_max: float,
    *,
    step: int = 2,
) -> list[tuple[float, str]]:
    """Build axis ticks with Hz and note name for each semitone step."""
    lo = int(math.floor(midi_min))
    hi = int(math.ceil(midi_max))
    step = max(1, int(step))
    ticks: list[tuple[float, str]] = []
    for midi in range(lo, hi + 1, step):
        hz = midi_to_hz(float(midi))
        note, _ = freq_to_note_and_cents(hz)
        if note == "-":
            note = PITCH_CLASSES[midi % 12]
        ticks.append((float(midi), f"{hz:.0f} Hz {note}"))
    return ticks


def average_fft_db(spectra_db: Sequence[np.ndarray]) -> np.ndarray:
    """Element-wise arithmetic mean of equal-length FFT dB vectors."""
    if not spectra_db:
        return np.empty(0, dtype=np.float32)
    stack = np.stack([np.asarray(s, dtype=np.float32) for s in spectra_db], axis=0)
    return np.mean(stack, axis=0).astype(np.float32)


def average_fft_db_from_mono(
    mono: np.ndarray,
    *,
    fft_size: int,
    window: np.ndarray,
    window_norm: float,
    hop: int | None = None,
) -> np.ndarray:
    """Mean FFT dB across Hann-windowed slices of *mono* (linear power mean → dB)."""
    mono = np.asarray(mono, dtype=np.float32)
    if mono.size < fft_size:
        frame = np.zeros(fft_size, dtype=np.float32)
        if mono.size > 0:
            frame[-mono.size :] = mono
        mono = frame
    hop = hop if hop is not None else max(fft_size // 4, 256)
    hop = max(1, min(hop, fft_size))
    if mono.size < fft_size:
        slices = [mono]
    else:
        starts = range(0, mono.size - fft_size + 1, hop)
        slices = [mono[s : s + fft_size] for s in starts]
        if not slices:
            slices = [mono[-fft_size:]]
    lin_powers: list[np.ndarray] = []
    for sl in slices:
        if sl.shape[0] < fft_size:
            pad = np.zeros(fft_size, dtype=np.float32)
            pad[-sl.shape[0] :] = sl
            sl = pad
        windowed = sl * window
        spec = np.fft.rfft(windowed)
        mag = np.abs(spec) * (2.0 / window_norm)
        lin_powers.append(np.square(mag).astype(np.float32))
    mean_power = np.mean(np.stack(lin_powers, axis=0), axis=0)
    return (10.0 * np.log10(np.maximum(mean_power, 1e-12))).astype(np.float32)


def semitone_energies_from_fft_db(
    fft_db: np.ndarray,
    fft_freqs_hz: np.ndarray,
    midi_lo: int,
    midi_hi: int,
) -> np.ndarray:
    """Per-semitone peak dB in [midi_lo, midi_hi] (inclusive), shifted to 0..1 for UI."""
    fft_db = np.asarray(fft_db, dtype=np.float32)
    freqs = np.asarray(fft_freqs_hz, dtype=np.float32)
    n_keys = midi_hi - midi_lo + 1
    out = np.full(n_keys, -120.0, dtype=np.float32)
    midi = hz_array_to_midi(freqs)
    valid = np.isfinite(midi) & (freqs > 0.0)
    if not np.any(valid):
        return np.zeros(n_keys, dtype=np.float32)
    midi_v = midi[valid]
    db_v = fft_db[valid]
    for i in range(n_keys):
        m = midi_lo + i
        mask = (midi_v >= m - 0.5) & (midi_v < m + 0.5)
        if np.any(mask):
            out[i] = float(np.max(db_v[mask]))
    peak = float(np.max(out))
    floor = peak - 48.0
    scaled = (out - floor) / max(1e-6, peak - floor)
    return np.clip(scaled, 0.0, 1.0).astype(np.float32)


def inject_fft_tone(
    fft_db: np.ndarray,
    fft_freqs_hz: np.ndarray,
    tone_hz: float,
    boost_db: float = 24.0,
) -> np.ndarray:
    """Return a copy with energy boosted at bins nearest *tone_hz* (for tests)."""
    out = np.asarray(fft_db, dtype=np.float32).copy()
    freqs = np.asarray(fft_freqs_hz, dtype=np.float32)
    if freqs.size == 0:
        return out
    idx = int(np.argmin(np.abs(freqs - float(tone_hz))))
    out[idx] = out[idx] + float(boost_db)
    return out