"""Tests for P3-5: mixer empty-state selection semantics, hidden idle 0% progress, and 125% 1093x566 usability."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import subprocess
import sys
import time
import wave

import numpy as np
import pytest
from PySide6 import QtCore, QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent


def _ensure_qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app  # type: ignore[return-value]


def _write_wav(path: Path, *, duration_sec: float = 1.0, freq_hz: float = 220.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sr = 48000
    t = np.arange(int(sr * duration_sec), dtype=np.float32) / float(sr)
    sig = 0.25 * np.sin(2.0 * np.pi * freq_hz * t)
    pcm = (np.column_stack([sig, sig]) * 32767.0).clip(-32767, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _pump_until(app: QtWidgets.QApplication, ctrl, pred, *, timeout_sec: float = 12.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        ctrl._on_ui_tick()
        app.processEvents()
        if pred():
            ctrl._on_ui_tick()
            app.processEvents()
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for controller condition")


def test_p3_5_idle_hides_zero_progress_and_separates_selected_vs_recent30_and_4lang_i18n(
    tmp_path: Path, fake_ample_resources
) -> None:
    import main as main_mod
    from core.appearance import Appearance
    from core.models import AIJobProgress, AIJobState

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
        mw = win.mixer_widget
        win.resize(1093, 566)
        win.show()
        win.tabs.setCurrentWidget(mw)
        app.processEvents()

        # 1) Idle state: 0% progress bar & cancel button are hidden; no-audio buttons visible
        assert mw.job_progress.isVisible() is False
        assert mw.cancel_btn.isVisible() is False
        assert mw._empty_start_capture_btn.isVisible() is True
        assert mw._empty_open_midi_btn.isVisible() is True
        assert mw._empty_quick_2stem_btn.isVisible() is True
        assert mw._empty_quick_2stem_btn.text() == "分离最近 30 秒"
        assert mw._empty_recent_30_btn.isVisible() is False

        # Progress bar appears only during active AI work and hides again when done
        mw.update_ai_progress(AIJobProgress(task_id="t1", state=AIJobState.INFERRING, progress=0.45, message="Inferring"))
        app.processEvents()
        assert mw.job_progress.isVisible() is True
        assert mw.cancel_btn.isVisible() is True
        mw.update_ai_progress(AIJobProgress(task_id="t1", state=AIJobState.COMPLETED, progress=1.0, message="Done"))
        app.processEvents()
        assert mw.job_progress.isVisible() is False
        assert mw.cancel_btn.isVisible() is False

        # 2) Buffer 45s of synthetic audio, select 12.4s chorus manually -> preserves 12.4s selection
        sr = ctrl.ring_buffer.sample_rate
        t = np.arange(45 * sr, dtype=np.float32) / float(sr)
        wave_arr = np.column_stack([0.2 * np.sin(2.0 * np.pi * 220.0 * t)] * 2).astype(np.float32)
        ctrl.ring_buffer.write(wave_arr)

        win.start_ago_spin.setValue(22.4)
        win.end_ago_spin.setValue(10.0)
        win.apply_ab_btn.click()
        ctrl._on_ui_tick()
        app.processEvents()

        assert mw._empty_start_capture_btn.isVisible() is False
        assert mw._empty_quick_2stem_btn.text() == "分离所选 12.4 秒"
        assert mw._empty_recent_30_btn.isVisible() is True
        assert mw._empty_recent_30_btn.text() == "分离最近 30 秒"

        # 4-language check on selected state + test_f5 consistency invariant
        cjk_re = __import__("re").compile(r"[\u4e00-\u9fff]")
        for lang in ("zh", "en", "ko", "ja"):
            win.apply_appearance(Appearance(theme_mode="light", language=lang))
            app.processEvents()
            disp_btn = mw._empty_quick_2stem_btn.text().replace("&&", "&")
            assert disp_btn in mw._empty_tracks_hint_lbl.text(), f"[{lang}] {disp_btn!r} not in {mw._empty_tracks_hint_lbl.text()!r}"
            assert mw._empty_recent_30_btn.text() != ""
            if lang in ("en", "ko"):
                assert not cjk_re.search(mw._empty_quick_2stem_btn.text())
                assert not cjk_re.search(mw._empty_recent_30_btn.text())
                assert not cjk_re.search(mw._empty_tracks_hint_lbl.text())

        win.apply_appearance(Appearance(theme_mode="light", language="zh"))
        app.processEvents()

        # Verify clicking "分离所选 12.4 秒" separates 12.4s (NOT 30s!)
        a0, b0 = ctrl.ab_player.loop_range
        assert (b0 - a0) / float(sr) == pytest.approx(12.4, abs=0.05)

        mw._empty_quick_2stem_btn.click()
        app.processEvents()
        a1, b1 = ctrl.ab_player.loop_range
        assert (b1 - a1) / float(sr) == pytest.approx(12.4, abs=0.05)
        assert ctrl._last_ai_request is not None
        with wave.open(ctrl._last_ai_request.input_wav_path, "rb") as wf:
            assert wf.getnframes() / float(wf.getframerate()) == pytest.approx(12.4, abs=0.05)

        _pump_until(app, ctrl, lambda: not ctrl.ai_job_manager.is_busy and len(mw._rows) > 0)
        assert mw.job_progress.isVisible() is False

        # Clear results cleanly, then verify clicking "分离最近 30 秒" selects 30.0s
        ctrl._on_clear_stem_results()
        app.processEvents()
        win.start_ago_spin.setValue(22.4)
        win.end_ago_spin.setValue(10.0)
        win.apply_ab_btn.click()
        app.processEvents()
        assert mw._empty_recent_30_btn.isVisible() is True

        mw._empty_recent_30_btn.click()
        app.processEvents()
        a2, b2 = ctrl.ab_player.loop_range
        assert (b2 - a2) / float(sr) == pytest.approx(30.0, abs=0.05)
        _pump_until(app, ctrl, lambda: not ctrl.ai_job_manager.is_busy and len(mw._rows) > 0)
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()


def _png_size(path: Path) -> tuple[int, int]:
    with open(path, "rb") as f:
        hdr = f.read(24)
    return struct.unpack(">II", hdr[16:24])


def test_p3_5_narrow_1093x566_at_125_scale_both_flows_visible_and_actionable(
    tmp_path: Path,
) -> None:
    """Subprocess verify logical 1093x566@1.25 (1366x708 phys), minSize 874x520@1.25 (1093x650 phys), and 1093x566@1.0 exact."""
    shot_dir = os.environ.get("LISTENSCOPE_P3_5_SCREENSHOT_DIR", "").strip()
    wav_path = tmp_path / "bass_chorus.wav"
    _write_wav(wav_path, duration_sec=0.8, freq_hz=110.0)

    def _run_case(scale_factor: str, req_w: int, req_h: int, mode: str) -> None:
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QT_SCALE_FACTOR"] = scale_factor
        script = f"""
import os, struct, time, wave
from pathlib import Path
import numpy as np
from PySide6 import QtCore, QtWidgets
import main as main_mod
from core.appearance import Appearance
from core.resource_manager import SimulationOverrides

# Keep any external AI/MIDI Python auto-discovery inside tmp_path (same intent as
# the isolate_ai_python_discovery fixture); sys.executable stays real because the
# AI worker subprocess below must actually run.
iso_root = Path({str(tmp_path / f"iso_{mode}")!r})
iso_root.mkdir(parents=True, exist_ok=True)
for _k in ("LISTENSCOPE_AI_PYTHON", "LISTENSCOPE_MIDI_PYTHON"):
    os.environ.pop(_k, None)
main_mod.ROOT = iso_root
Path.home = lambda: iso_root

def _png_dim(p: Path):
    with open(p, "rb") as f:
        return struct.unpack(">II", f.read(24)[16:24])

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
ctrl = main_mod.ListenScopeController(
    use_mock_ai_for_demo=True,
    ai_python_executable="",
    midi_python_executable="",
    work_dir=Path({str(tmp_path / f"work_{mode}")!r}),
    settings_path=Path({str(tmp_path / f"settings_{mode}.json")!r}),
)
ctrl.resource_manager.set_simulation_overrides(
    SimulationOverrides(
        system_ram_total_mb=16384.0,
        system_ram_available_mb=12000.0,
        main_ram_mb=256.0,
        vram_total_mb=8192.0,
        vram_used_mb=1024.0,
        vram_free_mb=7168.0,
    )
)
try:
    ctrl._timer.stop()
    win = ctrl.window
    mw = win.mixer_widget
    win.apply_appearance(Appearance(theme_mode="light", language="zh"))
    win.resize({req_w}, {req_h})
    win.tabs.setCurrentWidget(mw)
    win.show()
    app.processEvents()

    assert mw.job_progress.isVisible() is False
    vp = mw._track_scroll.viewport()
    for b in (mw._empty_start_capture_btn, mw._empty_quick_2stem_btn, mw._empty_open_midi_btn):
        assert b.isVisibleTo(mw), f"Button hidden: {{b.text()}}"
        br_mw = b.mapTo(mw, QtCore.QPoint(b.width(), b.height()))
        br_vp = b.mapTo(vp, QtCore.QPoint(b.width(), b.height()))
        assert br_mw.x() <= mw.width() + 2 and br_mw.y() <= mw.height() + 2, f"Clipped in mw: {{b.text()}} {{br_mw}}"
        assert br_vp.y() <= vp.height() + 2, f"Pushed below scroll viewport: {{b.text()}} {{br_vp.y()}} > {{vp.height()}}"
    goto_br = mw.goto_drums_btn.mapTo(mw, QtCore.QPoint(mw.goto_drums_btn.width(), 0))
    assert goto_br.x() <= mw.width() + 2, f"goto_drums_btn clipped on right edge: {{goto_br.x()}} > {{mw.width()}}"

    shot_dir = {shot_dir!r}
    mode = {mode!r}
    if shot_dir:
        Path(shot_dir).mkdir(parents=True, exist_ok=True)
        pix = win.grab()
        fname = f"p3_5_no_audio_logical{{win.width()}}x{{win.height()}}_{mode}_phys{{pix.width()}}x{{pix.height()}}.png"
        out_p = Path(shot_dir) / fname
        pix.save(str(out_p))
        assert _png_dim(out_p) == (pix.width(), pix.height())
        if mode == "scale100":
            assert (pix.width(), pix.height()) == (1093, 566)
        else:
            assert (pix.width(), pix.height()) == (1366, 708)

    # Path 1: Buffer audio + select 12.4s chorus -> "分离所选 12.4 秒" -> 2-Stem completes
    sr = ctrl.ring_buffer.sample_rate
    t = np.arange(45 * sr, dtype=np.float32) / float(sr)
    pcm = np.column_stack([0.2 * np.sin(2.0 * np.pi * 261.63 * t)] * 2).astype(np.float32)
    ctrl.ring_buffer.write(pcm)
    win.start_ago_spin.setValue(22.4)
    win.end_ago_spin.setValue(10.0)
    win.apply_ab_btn.click()
    ctrl._on_ui_tick()
    app.processEvents()

    assert mw._empty_quick_2stem_btn.text() == "分离所选 12.4 秒"
    assert mw._empty_recent_30_btn.isVisibleTo(mw)
    if shot_dir and mode == "scale125":
        pix = win.grab()
        fname = f"p3_5_selected_chorus_logical{{win.width()}}x{{win.height()}}_{mode}_phys{{pix.width()}}x{{pix.height()}}.png"
        out_p = Path(shot_dir) / fname
        pix.save(str(out_p))
        assert _png_dim(out_p) == (1366, 708)

    mw._empty_quick_2stem_btn.click()
    app.processEvents()
    a1, b1 = ctrl.ab_player.loop_range
    assert abs((b1 - a1) / float(sr) - 12.4) < 0.05
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        ctrl._on_ui_tick()
        app.processEvents()
        if (not ctrl.ai_job_manager.is_busy) and len(mw._rows) > 0:
            break
        time.sleep(0.02)
    assert len(mw._rows) >= 2

    # Path 2: Clear stems -> click "打开单轨 WAV 转 MIDI…" -> MIDI finishes cleanly
    ctrl._on_clear_stem_results()
    ctrl._on_ui_tick()
    app.processEvents()
    orig_get_open = QtWidgets.QFileDialog.getOpenFileName
    QtWidgets.QFileDialog.getOpenFileName = staticmethod(lambda *a, **kw: ({str(wav_path)!r}, "WAV Audio (*.wav)"))
    try:
        mw._empty_open_midi_btn.click()
    finally:
        QtWidgets.QFileDialog.getOpenFileName = orig_get_open

    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        ctrl._on_ui_tick()
        app.processEvents()
        if ctrl._latest_midi_result is not None and ctrl._ui_midi_result_q.empty():
            break
        time.sleep(0.02)
    ctrl._on_ui_tick()
    app.processEvents()
    assert ctrl._latest_midi_result is not None
    assert mw._last_midi_stem_name == "bass"

    def _check_loaded_geometry(tag: str) -> None:
        app.processEvents()
        def _rect_in_mw(w: QtWidgets.QWidget) -> QtCore.QRect:
            tl = w.mapTo(mw, QtCore.QPoint(0, 0))
            return QtCore.QRect(tl, w.size())
        r_play = _rect_in_mw(mw.play_btn)
        r_boost = _rect_in_mw(mw.bass_monitor_boost_chk)
        r_speed = _rect_in_mw(mw.speed_combo)
        r_seek = _rect_in_mw(mw.seek_slider)
        assert r_play.bottom() <= r_boost.top() + 1, f"[{{tag}}] ctrl_bar overlaps monitor_bar: {{r_play}} vs {{r_boost}}"
        assert r_boost.bottom() <= r_speed.top() + 1, f"[{{tag}}] monitor_bar overlaps practice_bar: {{r_boost}} vs {{r_speed}}"
        assert r_speed.bottom() <= r_seek.top() + 1, f"[{{tag}}] practice_bar overlaps scrub_bar: {{r_speed}} vs {{r_seek}}"
        bass_row = mw._rows["bass"]
        vp_loaded = mw._track_scroll.viewport()
        for w_row in (bass_row.wave_plot, bass_row.analyze_btn, bass_row.midi_btn):
            assert w_row.isVisibleTo(vp_loaded), f"[{{tag}}] Row control hidden: {{w_row}}"
            br_row = w_row.mapTo(vp_loaded, QtCore.QPoint(w_row.width(), w_row.height()))
            assert br_row.y() <= vp_loaded.height() + 2, f"[{{tag}}] Row control clipped vertically: {{br_row}}"
        save_br = mw.save_midi_btn.mapTo(mw, QtCore.QPoint(mw.save_midi_btn.width(), 0))
        assert save_br.x() <= mw.width() + 2, f"[{{tag}}] save_midi_btn clipped: {{save_br.x()}} > {{mw.width()}}"

    _check_loaded_geometry(mode)
    if shot_dir:
        pix = win.grab()
        fname = f"p3_5_midi_from_wav_logical{{win.width()}}x{{win.height()}}_{mode}_phys{{pix.width()}}x{{pix.height()}}.png"
        out_p = Path(shot_dir) / fname
        pix.save(str(out_p))
        assert _png_dim(out_p) == (pix.width(), pix.height())

    if mode == "scale125":
        # Resize to minimum usable height (874x453 requested -> clamped by setMinimumSize(760, 520) -> 874x520 logical = 1093x650 phys)
        win.resize(874, 453)
        app.processEvents()
        assert (win.width(), win.height()) == (874, 520)
        _check_loaded_geometry("min_874x520_scale125")
        if shot_dir:
            pix = win.grab()
            fname = f"p3_5_midi_from_wav_logical{{win.width()}}x{{win.height()}}_{mode}_phys{{pix.width()}}x{{pix.height()}}.png"
            out_p = Path(shot_dir) / fname
            pix.save(str(out_p))
            assert _png_dim(out_p) == (1093, 650)
finally:
    ctrl.window.close()
    ctrl.shutdown()
    app.processEvents()
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert proc.returncode == 0, f"{mode} ({req_w}x{req_h}) failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    _run_case("1.25", 1093, 566, "scale125")
    _run_case("1.0", 1093, 566, "scale100")

    if shot_dir:
        # Remove any stale misnamed screenshots if regenerating into artifacts dir
        for old_name in ("p3_5_no_audio_125.png", "p3_5_selected_chorus_125.png", "p3_5_midi_from_wav_125.png"):
            p_old = Path(shot_dir) / old_name
            if p_old.exists():
                p_old.unlink()
        expected = {
            "p3_5_no_audio_logical1093x566_scale125_phys1366x708.png": (1366, 708),
            "p3_5_selected_chorus_logical1093x566_scale125_phys1366x708.png": (1366, 708),
            "p3_5_midi_from_wav_logical1093x566_scale125_phys1366x708.png": (1366, 708),
            "p3_5_midi_from_wav_logical874x520_scale125_phys1093x650.png": (1093, 650),
            "p3_5_no_audio_logical1093x566_scale100_phys1093x566.png": (1093, 566),
            "p3_5_midi_from_wav_logical1093x566_scale100_phys1093x566.png": (1093, 566),
        }
        for name, dims in expected.items():
            p = Path(shot_dir) / name
            assert p.exists(), f"Missing screenshot {p}"
            assert _png_size(p) == dims
