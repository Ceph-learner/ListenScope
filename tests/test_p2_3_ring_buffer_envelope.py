"""Regression tests for P2-3: chunked min/max envelope cache in FixedRingBuffer."""

from __future__ import annotations

import statistics
import time

import numpy as np
import pytest

from audio.ring_buffer import FixedRingBuffer
from core.config import AudioConfig


def _write_silence_with_pulse(
    rb: FixedRingBuffer,
    total_frames: int,
    pulse_start: int,
    pulse_frames: int,
    pulse_val: float,
    *,
    block_frames: int = 48000,
) -> None:
    silence = np.zeros((block_frames, rb.channels), dtype=np.float32)
    pulse_end = pulse_start + pulse_frames
    offset = 0
    while offset < total_frames:
        n = min(block_frames, total_frames - offset)
        if offset < pulse_end and offset + n > pulse_start:
            chunk = np.zeros((n, rb.channels), dtype=np.float32)
            lo = max(0, pulse_start - offset)
            hi = min(n, pulse_end - offset)
            chunk[lo:hi, :] = pulse_val
            rb.write(chunk)
        else:
            rb.write(silence if n == block_frames else silence[:n])
        offset += n


def test_p2_3_snapshot_envelope_captures_1ms_transient_overview_zoom_and_wrap() -> None:
    cfg = AudioConfig(sample_rate=48000, channels=2, dtype="float32", ring_buffer_seconds=120)
    rb = FixedRingBuffer(cfg)
    assert rb.buffer_nbytes == 46_080_000
    assert rb.capacity_frames == 5_760_000

    buf_ptr = rb._buffer.ctypes.data
    cmin_ptr = rb._chunk_mins.ctypes.data
    cmax_ptr = rb._chunk_maxs.ctypes.data

    # 1) Full 120s overview catches 1ms (+1.0) pulse between linspace points
    pulse_start = 999_050
    _write_silence_with_pulse(rb, rb.capacity_frames, pulse_start, 48, 1.0)
    mins, maxs, avail_sec = rb.snapshot_envelope(300)
    assert avail_sec == pytest.approx(120.0)
    assert float(np.max(maxs)) >= 0.99
    assert float(np.min(mins)) >= -1e-6

    # 2) Zoomed view covering [100s ago .. 98s ago] catches the same pulse
    # Frame pulse_start is at (5_760_000 - 999_050) / 48000 = ~99.186s ago.
    z_mins, z_maxs, z_span = rb.snapshot_envelope(300, ago_range=(100.0, 98.0))
    assert z_span == pytest.approx(2.0)
    assert float(np.max(z_maxs)) >= 0.99
    assert float(np.min(z_mins)) >= -1e-6

    # 3) Wrap-around scenarios:
    # 3a) Advance 30s of silence so original pulse moves into wrapped history (~20.8s..120s range -> still retained at ~129.2s? Wait: push 10s so ~109.2s ago)
    rb.write(np.zeros((10 * 48000, 2), dtype=np.float32))
    w_mins, w_maxs, w_sec = rb.snapshot_envelope(300)
    assert w_sec == pytest.approx(120.0)
    assert float(np.max(w_maxs)) >= 0.99
    zw_mins, zw_maxs, _ = rb.snapshot_envelope(300, ago_range=(110.5, 108.5))
    assert float(np.max(zw_maxs)) >= 0.99

    # 3b) Negative 1ms (-1.0) pulse placed directly across physical ring boundary index 0
    rb.clear()
    # Write up to capacity - 24 frames of silence, then a 48-frame -1.0 impulse wrapping across index 0
    rb.write(np.zeros((rb.capacity_frames - 24, 2), dtype=np.float32))
    rb.write(np.full((48, 2), -1.0, dtype=np.float32))
    rb.write(np.zeros((480_000, 2), dtype=np.float32))
    b_mins, b_maxs, b_sec = rb.snapshot_envelope(300)
    assert b_sec == pytest.approx(120.0)
    assert float(np.min(b_mins)) <= -0.99
    assert float(np.max(b_maxs)) <= 1e-6

    # Verify zero buffer/cache reallocations occurred
    assert rb._buffer.ctypes.data == buf_ptr
    assert rb._chunk_mins.ctypes.data == cmin_ptr
    assert rb._chunk_maxs.ctypes.data == cmax_ptr


@pytest.mark.parametrize("channels", [1, 2])
def test_p2_3_chunked_envelope_matches_bruteforce_across_unaligned_writes_and_wrap(channels: int) -> None:
    cfg = AudioConfig(sample_rate=1000, channels=channels, dtype="float32", ring_buffer_seconds=1)
    # Non-multiple-of-256 total capacity test via custom capacity (1000 frames)
    rb = FixedRingBuffer(cfg)
    rng = np.random.default_rng(12345)

    # Write in odd primes to cross 256-frame boundaries and wrap past 1000 twice (2300 frames total)
    stream = (rng.standard_normal((2300, channels), dtype=np.float32) * 0.4)
    # Inject sharp outliers across various non-aligned frames
    stream[1133, :] = 0.98
    stream[1999, :] = -0.97
    pos = 0
    sizes = (137, 509, 33, 255, 257, 111)
    idx = 0
    while pos < stream.shape[0]:
        step = min(sizes[idx % len(sizes)], stream.shape[0] - pos)
        rb.write(stream[pos : pos + step])
        pos += step
        idx += 1

    tail = stream[-rb.capacity_frames :]
    mono = tail[:, 0] if channels == 1 else (tail[:, 0] + tail[:, 1]) * np.float32(0.5)

    for num_pts, ago in ((17, None), (300, None), (29, (0.77, 0.13)), (5, (0.95, 0.05))):
        got_min, got_max, got_sec = rb.snapshot_envelope(num_pts, ago_range=ago)
        avail = rb.capacity_frames
        newer = 0
        if ago is not None:
            older_f = min(avail, max(0, round(ago[0] * rb.sample_rate)))
            newer = min(avail, max(0, round(ago[1] * rb.sample_rate)))
            avail = older_f - newer
        start_idx = rb.capacity_frames - newer - avail
        assert got_sec == pytest.approx(avail / float(rb.sample_rate))
        exp_min = np.zeros(num_pts, dtype=np.float32)
        exp_max = np.zeros(num_pts, dtype=np.float32)
        for i in range(num_pts):
            b0 = (i * avail) // num_pts
            b1 = ((i + 1) * avail) // num_pts
            if b1 <= b0:
                b1 = min(avail, b0 + 1)
            seg = mono[start_idx + b0 : start_idx + b1]
            exp_min[i] = float(np.min(seg))
            exp_max[i] = float(np.max(seg))
        np.testing.assert_allclose(got_min, exp_min, atol=1e-6, rtol=0)
        np.testing.assert_allclose(got_max, exp_max, atol=1e-6, rtol=0)


def test_p2_3_write_path_realtime_overhead_within_budget() -> None:
    cfg = AudioConfig(sample_rate=48000, channels=2, dtype="float32", ring_buffer_seconds=120)
    rb = FixedRingBuffer(cfg)
    block = (np.random.default_rng(7).standard_normal((1024, 2), dtype=np.float32) * 0.2)

    for _ in range(50):
        rb.write(block)

    samples_ns: list[int] = []
    for _ in range(500):
        t0 = time.perf_counter_ns()
        rb.write(block)
        samples_ns.append(time.perf_counter_ns() - t0)

    mean_ms = (statistics.mean(samples_ns) / 1e6)
    p95_ms = (sorted(samples_ns)[int(0.95 * len(samples_ns))] / 1e6)
    # 1024 frames @ 48 kHz = 21.33 ms callback period; incremental chunk update must stay < 1.0 ms
    assert mean_ms < 1.0, f"Write mean {mean_ms:.3f} ms exceeds 1.0 ms real-time budget"
    assert p95_ms < 2.0, f"Write p95 {p95_ms:.3f} ms exceeds 2.0 ms"
