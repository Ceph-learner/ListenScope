"""Pure-NumPy pitch-preserving time-stretch via identity phase-locked phase vocoder (Laroche & Dolson).

Playback defaults remain WSOLA in ``audio.time_stretch``; this module is an alternate offline-quality path.
"""

from __future__ import annotations

import numpy as np

PLAYBACK_STRETCH_ENGINE_WSOLA = "wsola"
PLAYBACK_STRETCH_ENGINE_PHASE_VOCODER = "phase_vocoder"

# Bound STFT frame history for long inputs (~25 s at 48 kHz / hop 512).
_MAX_ANALYSIS_FRAMES = 2400


def _identity_phase_lock(phase: np.ndarray, mag: np.ndarray) -> np.ndarray:
    """Identity phase locking: snap side-lobe phases to a linear continuation from each spectral peak."""
    if phase.ndim == 1:
        return _identity_phase_lock_frame(phase, mag)
    out = phase.copy()
    for t in range(phase.shape[0]):
        out[t] = _identity_phase_lock_frame(phase[t], mag[t] if mag.ndim > 1 else mag)
    return out


def _identity_phase_lock_frame(phase: np.ndarray, mag: np.ndarray) -> np.ndarray:
    out = phase.copy()
    n = len(mag)
    if n < 4:
        return out

    peak_bins: list[int] = []
    for k in range(2, n - 2):
        if mag[k] >= mag[k - 1] and mag[k] > mag[k + 1] and mag[k] > 1e-8:
            peak_bins.append(k)
    if not peak_bins:
        return out

    claimed = np.zeros(n, dtype=bool)
    ordered = sorted(peak_bins, key=lambda p: float(mag[p]), reverse=True)
    peak_floor = max(float(np.max(mag)) * 0.02, 1e-9)
    max_span = 4
    for p in ordered:
        if claimed[p] or mag[p] < peak_floor:
            continue
        left = p
        while left > 1 and (p - left) < max_span and mag[left - 1] <= mag[left] and not claimed[left - 1]:
            left -= 1
        right = p
        while right < n - 2 and (right - p) < max_span and mag[right + 1] <= mag[right] and not claimed[right + 1]:
            right += 1
        step = phase[p] - phase[p - 1] if p > 0 else 0.0
        for k in range(left, right + 1):
            if not claimed[k] and mag[k] >= peak_floor * 0.35:
                out[k] = phase[p] + float(k - p) * step
                claimed[k] = True
    return out


def _analyze_frames(
    x: np.ndarray,
    *,
    n_fft: int,
    hop_a: int,
    window: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    mags: list[np.ndarray] = []
    phis: list[np.ndarray] = []
    pad = np.pad(x, (0, n_fft), mode="constant")
    pos = 0
    while pos + n_fft <= len(pad):
        frame = pad[pos : pos + n_fft] * window
        spec = np.fft.rfft(frame.astype(np.float64))
        mag = np.abs(spec)
        phi = _identity_phase_lock_frame(np.angle(spec), mag)
        mags.append(mag.astype(np.float32))
        phis.append(phi.astype(np.float64))
        pos += hop_a
    if not mags:
        n_bins = n_fft // 2 + 1
        return np.zeros((0, n_bins), dtype=np.float32), np.zeros((0, n_bins), dtype=np.float64)
    return np.stack(mags), np.stack(phis)


def _principal_argument(x: np.ndarray) -> np.ndarray:
    return np.arctan2(np.sin(x), np.cos(x))


def _interp_rows(arr: np.ndarray, src_idx: np.ndarray) -> np.ndarray:
    last = max(0, arr.shape[0] - 1)
    src_idx = np.clip(src_idx, 0.0, max(0.0, arr.shape[0] - 1.001 if arr.shape[0] > 1 else 0.0))
    i0 = np.floor(src_idx).astype(np.int64)
    i1 = np.minimum(i0 + 1, last)
    w = (src_idx - i0).astype(np.float64)
    return ((1.0 - w)[:, None] * arr[i0]) + (w[:, None] * arr[i1])


def _synthesize_frames(
    mag_arr: np.ndarray,
    phi_arr: np.ndarray,
    *,
    speed: float,
    n_fft: int,
    hop_a: int,
    window: np.ndarray,
    n_in: int,
) -> np.ndarray:
    n_in_frames = int(mag_arr.shape[0])
    if n_in_frames == 0:
        return np.zeros(max(1, int(round(n_in / speed))), dtype=np.float32)

    n_bins = mag_arr.shape[1]
    omega = 2.0 * np.pi * np.arange(n_bins, dtype=np.float64) * hop_a / float(n_fft)
    inst = np.broadcast_to(omega, phi_arr.shape).copy()
    for t in range(1, n_in_frames):
        delta = _principal_argument(phi_arr[t] - phi_arr[t - 1] - omega)
        inst[t] = omega + delta

    n_out_frames = max(1, int(round(n_in_frames / speed)))
    src_idx = np.arange(n_out_frames, dtype=np.float64) * float(speed)
    mag_out = _interp_rows(mag_arr, src_idx)
    inst_out = _interp_rows(inst, src_idx)

    synth_phi = _interp_rows(phi_arr, np.zeros(1, dtype=np.float64))[0]
    phi_frames = np.zeros((n_out_frames, n_bins), dtype=np.float64)
    for m in range(n_out_frames):
        if m > 0:
            synth_phi = synth_phi + inst_out[m]
        phi_frames[m] = _identity_phase_lock_frame(synth_phi, mag_out[m])

    n_out_est = max(n_fft, hop_a * n_out_frames + n_fft)
    y = np.zeros(n_out_est, dtype=np.float32)
    wsum = np.zeros(n_out_est, dtype=np.float32)
    win_sq = (window * window).astype(np.float32)

    for m in range(n_out_frames):
        spec = mag_out[m] * np.exp(1j * phi_frames[m])
        grain = np.fft.irfft(spec, n=n_fft).astype(np.float32) * window
        out_pos = m * hop_a
        end = out_pos + n_fft
        y[out_pos:end] += grain
        wsum[out_pos:end] += win_sq

    nz = wsum > 1e-8
    y[nz] /= wsum[nz]

    target = max(1, int(round(n_in / speed)))
    if y.shape[0] > target:
        y = y[:target]
    elif y.shape[0] < target:
        y = np.pad(y, (0, target - y.shape[0]))
    return y.astype(np.float32)


def _stretch_mono_channel(
    x: np.ndarray,
    *,
    speed: float,
    n_fft: int,
    hop_a: int,
    window: np.ndarray,
) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    n_in = int(x.shape[0])
    if n_in == 0:
        return x.copy()

    est_frames = max(0, (n_in + n_fft) // hop_a)
    if est_frames <= _MAX_ANALYSIS_FRAMES:
        mag_arr, phi_arr = _analyze_frames(x, n_fft=n_fft, hop_a=hop_a, window=window)
        return _synthesize_frames(
            mag_arr,
            phi_arr,
            speed=speed,
            n_fft=n_fft,
            hop_a=hop_a,
            window=window,
            n_in=n_in,
        )

    # Long inputs: process analysis blocks with overlap so STFT frame lists stay bounded.
    block_samples = max(n_fft, _MAX_ANALYSIS_FRAMES * hop_a)
    overlap = n_fft
    chunks: list[np.ndarray] = []
    start = 0
    while start < n_in:
        end = min(n_in, start + block_samples)
        segment = x[start:end]
        mag_arr, phi_arr = _analyze_frames(segment, n_fft=n_fft, hop_a=hop_a, window=window)
        stretched = _synthesize_frames(
            mag_arr,
            phi_arr,
            speed=speed,
            n_fft=n_fft,
            hop_a=hop_a,
            window=window,
            n_in=segment.shape[0],
        )
        if start > 0 and overlap > 0:
            stretch_ov = int(round(overlap / speed))
            stretched = stretched[stretch_ov:]
        if end < n_in and overlap > 0:
            stretched = stretched[: max(1, stretched.shape[0] - int(round(overlap / speed)))]
        chunks.append(stretched)
        if end >= n_in:
            break
        start = end - overlap
    if not chunks:
        return np.zeros(max(1, int(round(n_in / speed))), dtype=np.float32)
    y = np.concatenate(chunks)
    target = max(1, int(round(n_in / speed)))
    if y.shape[0] > target:
        y = y[:target]
    elif y.shape[0] < target:
        y = np.pad(y, (0, target - y.shape[0]))
    return y.astype(np.float32)


def phase_locked_stretch(
    pcm: np.ndarray,
    sample_rate: int,
    speed: float,
) -> np.ndarray:
    """Time-stretch *pcm* by playback rate *speed* while preserving pitch.

    *speed* ``0.5`` yields roughly twice the output length; ``1.25`` yields roughly ``0.8×``.
    Accepts mono ``(n,)`` or stereo ``(n, channels)`` float32; returns the same layout.
    """
    speed = float(np.clip(speed, 0.5, 1.25))

    arr = np.asarray(pcm, dtype=np.float32)
    mono = arr.ndim == 1
    if mono:
        samples = arr
        channels = 1
    else:
        if arr.shape[0] < arr.shape[1]:
            arr = arr.T
        samples = arr
        channels = int(samples.shape[1])

    sr = max(8000, int(sample_rate))
    n_fft = 4096 if sr >= 22050 else 2048
    hop_a = n_fft // 8

    phase = 2.0 * np.pi * (np.arange(n_fft, dtype=np.float64) + 0.5) / float(n_fft)
    window = (0.5 - 0.5 * np.cos(phase)).astype(np.float32)

    if mono:
        return _stretch_mono_channel(samples, speed=speed, n_fft=n_fft, hop_a=hop_a, window=window)

    outs = [
        _stretch_mono_channel(samples[:, ch], speed=speed, n_fft=n_fft, hop_a=hop_a, window=window)
        for ch in range(channels)
    ]
    min_len = min(o.shape[0] for o in outs)
    stacked = np.stack([o[:min_len] for o in outs], axis=1).astype(np.float32)
    return stacked