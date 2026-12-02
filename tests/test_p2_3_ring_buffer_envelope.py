"""Regression tests for P2-3: chunked min/max envelope cache in FixedRingBuffer."""

from __future__ import annotations

import numpy as np
import pytest

from audio.ring_buffer import FixedRingBuffer
from core.config import AudioConfig


@pytest.mark.xfail(strict=True, reason="P2-3: snapshot_envelope subsamples 96 frames per bin and misses 1ms transients")
def test_p2_3_snapshot_envelope_captures_1ms_transient_in_120s_buffer() -> None:
    cfg = AudioConfig(sample_rate=48000, channels=2, dtype="float32", ring_buffer_seconds=120)
    rb = FixedRingBuffer(cfg)
    assert rb.capacity_frames == 5_760_000

    # Fill 120s in 1s chunks with a single 1 ms (48-frame) full-scale transient placed
    # strictly between the 96 linspace sample points of bin 52 ([998_400, 1_017_600)).
    pulse_start = 999_050
    pulse_end = pulse_start + 48
    block_frames = 48000
    silence_block = np.zeros((block_frames, 2), dtype=np.float32)

    for offset in range(0, rb.capacity_frames, block_frames):
        if offset <= pulse_start < offset + block_frames:
            chunk = silence_block.copy()
            chunk[pulse_start - offset : pulse_end - offset, :] = 1.0
            rb.write(chunk)
        else:
            rb.write(silence_block)

    mins, maxs, avail_sec = rb.snapshot_envelope(300)
    assert avail_sec == pytest.approx(120.0)
    assert float(np.max(maxs)) >= 0.99
    assert float(np.min(mins)) >= -1e-6
