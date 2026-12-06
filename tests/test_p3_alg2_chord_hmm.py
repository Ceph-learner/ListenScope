"""Issue #86: causal fixed-lag Viterbi chord smoothing and beat-synchronous chroma."""

from __future__ import annotations

import numpy as np

from analysis.chords import ChordDetector, beat_synchronous_chroma


def _major_chroma(root_pc: int) -> np.ndarray:
    maj = np.array([1.0, 0, 0, 0, 0.85, 0, 0, 0.90, 0, 0, 0, 0], dtype=np.float32)
    maj /= float(np.linalg.norm(maj))
    return np.roll(maj, int(root_pc) % 12)


def test_single_c_major_frame_returns_c() -> None:
    det = ChordDetector(ema_alpha=0.35)
    est = det.update(_major_chroma(0), is_silent=False)
    assert est.primary == "C"
    assert not est.is_silent


def test_viterbi_switches_to_g_within_two_frames_after_change() -> None:
    """EMA alpha 0.35 would still lean toward C two frames after a C→G change; Viterbi should not."""
    det = ChordDetector(ema_alpha=0.35)
    c_chroma = _major_chroma(0)
    g_chroma = _major_chroma(7)
    last = None
    for _ in range(20):
        last = det.update(c_chroma, is_silent=False)
    assert last is not None and last.primary == "C"
    switch_at = 20
    for offset in range(20):
        last = det.update(g_chroma, is_silent=False)
        frame_ix = switch_at + offset
        if frame_ix <= switch_at + 1:
            assert last.primary == "G", f"frame {frame_ix}: expected G, got {last.primary}"


def test_beat_synchronous_chroma_two_beats() -> None:
    c = _major_chroma(0)
    g = _major_chroma(7)
    frames = np.stack([c, c, g, g], axis=0)
    out = beat_synchronous_chroma(frames, np.array([0.5, 1.0], dtype=np.float64), frame_hz=4.0)
    assert out.shape == (2, 12)
    assert float(np.dot(out[0], c)) > 0.95
    assert float(np.dot(out[1], g)) > 0.95


def test_silence_returns_no_chord_estimate() -> None:
    det = ChordDetector()
    est = det.update(np.zeros(12, dtype=np.float32), is_silent=True)
    assert est.is_silent
    assert est.primary == "N (静音)"