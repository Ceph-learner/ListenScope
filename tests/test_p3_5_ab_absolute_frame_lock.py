"""Regression tests for locking A/B selection to absolute audio frames during continuous capture."""

from __future__ import annotations

import os
from pathlib import Path
import time
import wave

import numpy as np
import pytest
from PySide6 import QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _ensure_qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app  # type: ignore[return-value]


def _make_tagged_stream(total_sec: int, sr: int) -> np.ndarray:
    """Build stereo stream where each 1s bucket `s` has a distinct frequency `160 + 30*s` Hz."""
    chunks: list[np.ndarray] = []
    t_sec = np.arange(sr, dtype=np.float64) / float(sr)
    for sec_idx in range(total_sec):
        freq_hz = 160.0 + 30.0 * float(sec_idx)
        mono = (0.30 * np.sin(2.0 * np.pi * freq_hz * t_sec)).astype(np.float32)
        chunks.append(np.column_stack([mono, mono]))
    return np.vstack(chunks)


def _read_wav_f32(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    return arr.reshape(-1, ch), sr


def _dominant_freq_hz(samples_mono: np.ndarray, sr: int) -> float:
    n = int(samples_mono.shape[0])
    win = np.hanning(n)
    spec = np.abs(np.fft.rfft(samples_mono * win))
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    return float(freqs[int(np.argmax(spec))])


def _pump_ticks(app: QtWidgets.QApplication, ctrl, count: int = 3) -> None:
    for _ in range(count):
        ctrl._on_ui_tick()
        app.processEvents()


def _run_2stem_and_get_input_wav(app: QtWidgets.QApplication, ctrl) -> Path:
    ctrl.window.mixer_widget._empty_quick_2stem_btn.click()
    app.processEvents()
    req = ctrl._last_ai_request
    assert req is not None
    input_wav = Path(req.input_wav_path)
    assert input_wav.exists()
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline and ctrl.ai_job_manager.is_busy:
        ctrl._on_ui_tick()
        app.processEvents()
        time.sleep(0.02)
    ctrl._on_ui_tick()
    app.processEvents()
    return input_wav


def test_append_a_nudge_during_live_capture_does_not_shift_locked_selection(
    tmp_path: Path,
    fake_ample_resources,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    app = _ensure_qapp()
    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        win = ctrl.window
        sr = ctrl.ring_buffer.sample_rate
        stream = _make_tagged_stream(40, sr)

        # Write initial 28.4s -> newest is frame 28.4 * sr
        init_frames = int(round(28.4 * sr))
        ctrl.ring_buffer.write(stream[:init_frames])
        _pump_ticks(app, ctrl)

        # Select ago [20.4s, 8.0s] => absolute frames [8.0s, 20.4s]
        win.start_ago_spin.setValue(20.4)
        win.end_ago_spin.setValue(8.0)
        win.apply_ab_btn.click()
        _pump_ticks(app, ctrl)
        expected_b = init_frames - int(round(8.0 * sr))
        assert ctrl.ab_player.loop_range == (init_frames - int(round(20.4 * sr)), expected_b)

        # Simulate 8.0s of ongoing live capture spanning multiple UI ticks (28.4s -> 36.4s)
        cur = init_frames
        end_live = int(round(36.4 * sr))
        step = sr
        while cur < end_live:
            nxt = min(end_live, cur + step)
            ctrl.ring_buffer.write(stream[cur:nxt])
            cur = nxt
            _pump_ticks(app, ctrl, count=2)

        # One-beat nudge (120 BPM = 0.5s): extend ONLY A back and keep B locked at 20.4s
        win.ab_nudge_step_combo.setCurrentIndex(2)
        win.ab_a_back_btn.click()
        _pump_ticks(app, ctrl)

        expected_a = init_frames - int(round(20.9 * sr))
        assert ctrl.ab_player.loop_range == (expected_a, expected_b)

        # Verify actual exported A/B WAV head/tail audio frames
        exported_wav = tmp_path / "ab_nudged.wav"
        ctrl._on_export_ab_wav(str(exported_wav))
        ctrl.wait_pending_io()
        app.processEvents()
        pcm, wav_sr = _read_wav_f32(exported_wav)
        assert wav_sr == sr
        assert pcm.shape[0] / float(wav_sr) == pytest.approx(12.9, abs=0.05)

        seg_len = int(0.25 * wav_sr)
        head_freq = _dominant_freq_hz(pcm[int(0.1 * wav_sr) : int(0.1 * wav_sr) + seg_len, 0], wav_sr)
        tail_freq = _dominant_freq_hz(pcm[-seg_len - int(0.05 * wav_sr) : -int(0.05 * wav_sr), 0], wav_sr)
        assert head_freq == pytest.approx(160.0 + 30.0 * 7.5, abs=15.0)
        assert tail_freq == pytest.approx(160.0 + 30.0 * 20.0, abs=15.0)

        # Also verify actual input WAV fed into 2-Stem separation
        sep_wav = _run_2stem_and_get_input_wav(app, ctrl)
        sep_pcm, sep_sr = _read_wav_f32(sep_wav)
        assert sep_pcm.shape[0] / float(sep_sr) == pytest.approx(12.9, abs=0.05)
        sep_head = _dominant_freq_hz(sep_pcm[int(0.1 * sep_sr) : int(0.1 * sep_sr) + seg_len, 0], sep_sr)
        sep_tail = _dominant_freq_hz(sep_pcm[-seg_len - int(0.05 * sep_sr) : -int(0.05 * sep_sr), 0], sep_sr)
        assert sep_head == pytest.approx(160.0 + 30.0 * 7.0, abs=15.0)
        assert sep_tail == pytest.approx(160.0 + 30.0 * 20.0, abs=15.0)
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()


def test_append_a_all_nudge_directions_and_shortcuts_preserve_locked_frames(
    tmp_path: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod
    from PySide6 import QtCore

    app = _ensure_qapp()
    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work2",
        settings_path=tmp_path / "settings2.json",
    )
    try:
        ctrl._timer.stop()
        win = ctrl.window
        sr = ctrl.ring_buffer.sample_rate
        stream = _make_tagged_stream(45, sr)

        # Write 24.0s and select frames [6.0s, 18.0s] (ago 18.0s .. 6.0s)
        cur = 24 * sr
        ctrl.ring_buffer.write(stream[:cur])
        _pump_ticks(app, ctrl)

        win.start_ago_spin.setValue(18.0)
        win.end_ago_spin.setValue(6.0)
        win.apply_ab_btn.click()
        _pump_ticks(app, ctrl)
        base_a = 6 * sr
        base_b = 18 * sr
        assert ctrl.ab_player.loop_range == (base_a, base_b)
        win.ab_nudge_step_combo.setCurrentIndex(2)  # ±1 beat @120 BPM = 0.5s

        # Advance live capture by 3.0s -> trigger B −0.5s -> only B moves to 17.5s
        nxt = cur + 3 * sr
        ctrl.ring_buffer.write(stream[cur:nxt])
        cur = nxt
        _pump_ticks(app, ctrl)
        win.ab_b_back_btn.click()
        _pump_ticks(app, ctrl)
        assert ctrl.ab_player.loop_range == (base_a, int(round(17.5 * sr)))

        # Advance live capture by 4.0s -> trigger A +0.5s -> only A moves to 6.5s
        nxt = cur + 4 * sr
        ctrl.ring_buffer.write(stream[cur:nxt])
        cur = nxt
        _pump_ticks(app, ctrl)
        win.ab_a_fwd_btn.click()
        _pump_ticks(app, ctrl)
        assert ctrl.ab_player.loop_range == (int(round(6.5 * sr)), int(round(17.5 * sr)))

        # Advance live capture by 3.0s -> trigger B +0.5s -> only B moves to 18.0s
        nxt = cur + 3 * sr
        ctrl.ring_buffer.write(stream[cur:nxt])
        cur = nxt
        _pump_ticks(app, ctrl)
        win.ab_b_fwd_btn.click()
        _pump_ticks(app, ctrl)
        assert ctrl.ab_player.loop_range == (int(round(6.5 * sr)), 18 * sr)

        # Advance live capture by 2.0s -> keyboard "[" / "]" mark A/B at playhead while playing
        nxt = cur + 2 * sr
        ctrl.ring_buffer.write(stream[cur:nxt])
        cur = nxt
        _pump_ticks(app, ctrl)
        ctrl.ab_player.start_playback(open_audio_device=False)
        mark_a = 8 * sr
        mark_b = 16 * sr
        ctrl.ab_player.seek(mark_a)
        sc_map = {sc.key().toString(): sc for sc in win._practice_shortcuts}
        sc_map["["].activated.emit()
        _pump_ticks(app, ctrl)
        assert ctrl.ab_player.loop_range[0] == pytest.approx(mark_a, abs=2)
        assert ctrl.ab_player.loop_range[1] == 18 * sr
        ctrl.ab_player.seek(mark_b)
        sc_map["]"].activated.emit()
        _pump_ticks(app, ctrl)
        assert ctrl.ab_player.loop_range == (pytest.approx(mark_a, abs=2), pytest.approx(mark_b, abs=2))

        # Verify actual exported WAV head/tail correspond to playhead marks at 8s and 16s
        out_wav = tmp_path / "multi_nudge.wav"
        ctrl._on_export_ab_wav(str(out_wav))
        ctrl.wait_pending_io()
        app.processEvents()
        pcm, wav_sr = _read_wav_f32(out_wav)
        assert pcm.shape[0] / float(wav_sr) == pytest.approx(8.0, abs=0.05)
        seg_len = int(0.25 * wav_sr)
        head_freq = _dominant_freq_hz(pcm[int(0.05 * wav_sr) : int(0.05 * wav_sr) + seg_len, 0], wav_sr)
        tail_freq = _dominant_freq_hz(pcm[-seg_len - int(0.05 * wav_sr) : -int(0.05 * wav_sr), 0], wav_sr)
        b_frame = ctrl.ab_player.loop_range[1]
        tail_sec = b_frame / float(sr)
        # Tagged-tone buckets are 1 Hz wide; tail slice sits just before B (still in prior second).
        tail_tag_sec = max(0.0, tail_sec - 0.25)
        assert head_freq == pytest.approx(160.0 + 30.0 * 8.0, abs=15.0)
        assert tail_freq == pytest.approx(160.0 + 30.0 * int(tail_tag_sec), abs=15.0)
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()
