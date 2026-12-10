"""P3-UX-2: A/B nudge steps, playhead marks, continuous speed, WSOLA 0.25x, beat snap."""

from __future__ import annotations

import os
from pathlib import Path
import time
import wave

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from core.appearance import Appearance

from audio.time_stretch import StreamingTimeStretcher
from ui.ab_nudge_utils import (
    nudge_step_seconds,
    snap_ago_to_grid,
    snap_song_sec_to_nearest_beat,
    snap_song_sec_to_nearest_onset_or_beat,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent
P3_UX2_SHOT_DIR = REPO_ROOT / "docs" / "review" / "screens"


def _ensure_qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app  # type: ignore[return-value]


def _mean_luminance(pix: QtGui.QPixmap) -> float:
    img = pix.toImage()
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return 0.0
    total = 0.0
    n = 0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            c = img.pixelColor(x, y)
            total += 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()
            n += 1
    return (total / max(1, n)) * 255.0


def _find_ab_speed_caption_label(win: QtWidgets.QWidget) -> QtWidgets.QLabel:
    for lbl in win._history_box.findChildren(QtWidgets.QLabel):
        if lbl.text().strip() == "倍速" and lbl.isVisible():
            return lbl
    raise AssertionError("Missing visible 倍速 label in A/B dock")


def _grab_ab_speed_nudge_strip(win: QtWidgets.QWidget, *, bg: QtGui.QColor, pad: int = 16) -> QtGui.QPixmap:
    """Composite grab of speed slider, speed label, and nudge-step combo (not the status/footer bar)."""
    app = QtWidgets.QApplication.instance()
    assert app is not None
    speed_caption = _find_ab_speed_caption_label(win)
    widgets = [
        speed_caption,
        win.ab_speed_slider,
        win.ab_speed_value_lbl,
        win.ab_nudge_step_combo,
        win.ab_a_back_btn,
        win.ab_a_fwd_btn,
    ]
    for w in widgets:
        assert w.isVisibleTo(win._history_box), f"Control not visible for screenshot: {w}"
        w.ensurePolished()
    app.processEvents()
    global_rect: QtCore.QRect | None = None
    chunks: list[tuple[int, int, QtGui.QPixmap]] = []
    for w in widgets:
        top_left = w.mapToGlobal(QtCore.QPoint(0, 0))
        pm = w.grab()
        assert not pm.isNull(), f"grab() failed for {w}"
        chunks.append((top_left.x(), top_left.y(), pm))
        piece = QtCore.QRect(top_left, pm.size())
        global_rect = piece if global_rect is None else global_rect.united(piece)
    assert global_rect is not None
    global_rect = global_rect.adjusted(-pad, -pad, pad, pad)
    out = QtGui.QPixmap(global_rect.width(), global_rect.height())
    out.fill(bg)
    painter = QtGui.QPainter(out)
    try:
        for gx, gy, pm in chunks:
            painter.drawPixmap(gx - global_rect.left(), gy - global_rect.top(), pm)
    finally:
        painter.end()
    return out


def _prepare_window_for_ab_speed_shots(win: QtWidgets.QWidget) -> None:
    app = QtWidgets.QApplication.instance()
    assert app is not None
    win.set_bottom_panel_collapsed(False)
    win.resize(1180, 520)
    splitter = win._main_splitter
    splitter.setSizes([120, max(360, splitter.height() - 120)])
    win.ab_more_btn.setChecked(True)
    win._on_ab_more_toggled(True)
    win._set_ab_speed_value(0.85, emit=False)
    win.ab_nudge_step_combo.setCurrentIndex(1)
    win.ab_speed_slider.setVisible(True)
    win.ab_nudge_step_combo.setVisible(True)
    win.show()
    app.processEvents()


def test_p3_ux2_review_screenshots_ab_speed_and_nudge() -> None:
    from audio.playback import StemMixerEngine
    from core.config import AIConfig, ResourceLimits
    from core.system_probe import probe_system
    from ui.main_window import ListenScopeMainWindow

    app = _ensure_qapp()
    win = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=StemMixerEngine(),
    )
    P3_UX2_SHOT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _prepare_window_for_ab_speed_shots(win)
        for theme, fname, lum_min, lum_max in (
            ("light", "p3_ux2_ab_speed_light.png", 180.0, 255.0),
            ("dark", "p3_ux2_ab_speed_dark.png", 0.0, 80.0),
        ):
            win.apply_appearance(Appearance(theme_mode=theme, language="zh"))
            app.processEvents()
            _prepare_window_for_ab_speed_shots(win)
            bg = win.palette().color(QtGui.QPalette.ColorRole.Window)
            pix = _grab_ab_speed_nudge_strip(win, bg=bg)
            assert pix.width() >= 280 and pix.height() >= 40
            lum = _mean_luminance(pix)
            assert lum_min < lum < lum_max, f"{fname} luminance {lum:.1f} outside ({lum_min}, {lum_max})"
            out_path = P3_UX2_SHOT_DIR / fname
            assert pix.save(str(out_path)), f"failed to write {out_path}"
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()


def test_nudge_step_seconds_ms_and_beats() -> None:
    assert nudge_step_seconds("10ms", 120.0) == pytest.approx(0.01)
    assert nudge_step_seconds("50ms", 90.0) == pytest.approx(0.05)
    assert nudge_step_seconds("1beat", 120.0) == pytest.approx(0.5)
    assert nudge_step_seconds("1beat", None) == pytest.approx(0.5)


def test_bracket_keys_mark_ab_at_playhead_while_playing(
    tmp_path: Path,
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
        n = 20 * sr
        tone = (0.2 * np.sin(2 * np.pi * 440 * np.arange(n) / sr)).astype(np.float32)
        stereo = np.column_stack([tone, tone])
        ctrl.ring_buffer.write(stereo)
        win.start_ago_spin.setValue(12.0)
        win.end_ago_spin.setValue(2.0)
        win.apply_ab_btn.click()
        app.processEvents()
        a0, b0 = ctrl.ab_player.loop_range
        ctrl.ab_player.start_playback(open_audio_device=False)
        mid = a0 + (b0 - a0) // 3
        ctrl.ab_player.seek(mid)
        sc_map = {sc.key().toString(): sc for sc in win._practice_shortcuts}
        sc_map["["].activated.emit()
        app.processEvents()
        a1, b1 = ctrl.ab_player.loop_range
        assert b1 == b0
        assert a1 == pytest.approx(mid, abs=2)
        tail = b0 - (b0 - a0) // 4
        ctrl.ab_player.seek(tail)
        sc_map["]"].activated.emit()
        app.processEvents()
        a2, b2 = ctrl.ab_player.loop_range
        assert a2 == a1
        assert b2 == pytest.approx(tail, abs=2)
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()


def test_ab_speed_slider_clamps_and_shortcut_steps() -> None:
    from audio.playback import StemMixerEngine
    from core.config import AIConfig, ResourceLimits
    from core.system_probe import probe_system
    from ui.main_window import ListenScopeMainWindow

    app = _ensure_qapp()
    win = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=StemMixerEngine(),
    )
    try:
        win._set_ab_speed_value(2.0)
        assert win._ab_speed_value() == pytest.approx(1.5)
        win._set_ab_speed_value(0.1)
        assert win._ab_speed_value() == pytest.approx(0.25)
        win._set_ab_speed_value(1.0)
        win._bump_ab_speed(1.05)
        assert win._ab_speed_value() == pytest.approx(1.05, rel=1e-3)
        win._bump_ab_speed(0.95)
        assert win._ab_speed_value() == pytest.approx(0.9975, rel=1e-3)
        win._bump_ab_speed(1.01)
        assert win._ab_speed_value() == pytest.approx(0.9975 * 1.01, rel=5e-3)
        win._bump_ab_speed(0.99)
        assert win._ab_speed_value() == pytest.approx(0.9975 * 1.01 * 0.99, rel=5e-3)
        win._reset_ab_speed()
        assert win._ab_speed_value() == pytest.approx(1.0)
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()


def test_wsola_025x_finite_peak_and_length() -> None:
    sr = 48000
    stretcher = StreamingTimeStretcher(sample_rate=sr, channels=2, syn_hop=1024)
    hop = int(stretcher.syn_hop)
    t = np.arange(hop, dtype=np.float32) / float(sr)
    mono = (0.35 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    pcm = np.column_stack([mono, mono])
    span = pcm.shape[0]

    def _read(rel_start: int, count: int) -> np.ndarray:
        return pcm[rel_start : min(span, rel_start + count)]

    chunks: list[np.ndarray] = []
    eof = False
    for _ in range(300):
        blk, _cur, eof = stretcher.render_block(
            1024,
            speed=0.25,
            span_frames=span,
            rel_cursor=0,
            loop_enabled=False,
            read_rel_fn=_read,
        )
        chunks.append(blk)
        if eof and not np.any(blk):
            break
    out = np.vstack(chunks) if chunks else np.zeros((0, 2), dtype=np.float32)
    assert np.all(np.isfinite(out))
    assert float(np.max(np.abs(out))) <= 1.0 + 1e-6
    # Linux/offscreen: one hop of input at 0.25x yields ~7× hop frames (overlap tail); 4× is the stretch factor target.
    assert float(out.shape[0]) == pytest.approx(7.0 * float(hop), rel=0.15)


def test_shift_snap_picks_nearest_beat_grid() -> None:
    sr = 48000
    oldest = 0
    newest = 10 * sr
    bpm = 120.0
    beat = 0.5
    # 1.23s song sec from newest -> ago = 10 - 1.23 = 8.77
    song_sec = 1.23
    ago = (newest - int(song_sec * sr)) / float(sr)
    snapped_ago = snap_ago_to_grid(
        ago,
        oldest_frame=oldest,
        newest_frame=newest,
        sample_rate=sr,
        bpm=bpm,
        onset_ago_secs=None,
    )
    snapped_song = (newest - int(round(snapped_ago * sr))) / float(sr)
    assert snap_song_sec_to_nearest_beat(song_sec, bpm) == pytest.approx(1.0, abs=1e-9)
    assert snapped_song == pytest.approx(1.0, abs=0.02)


def test_onset_or_beat_snap_picks_closest_candidate() -> None:
    bpm = 120.0
    song_sec = 1.2
    snapped = snap_song_sec_to_nearest_onset_or_beat(
        song_sec,
        bpm=bpm,
        onset_song_secs=[5.0],
    )
    assert snapped == pytest.approx(1.0, abs=1e-9)


def test_alt_arrow_uses_selected_nudge_step(
    tmp_path: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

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
        ctrl.ring_buffer.write(np.zeros((sr * 30, 2), dtype=np.float32))
        win.start_ago_spin.setValue(10.0)
        win.end_ago_spin.setValue(2.0)
        win.apply_ab_btn.click()
        app.processEvents()
        a0, _ = ctrl.ab_player.loop_range
        win.ab_nudge_step_combo.setCurrentIndex(0)  # 10ms
        sc_map = {sc.key().toString(): sc for sc in win._practice_shortcuts}
        sc_map["Alt+Right"].activated.emit()
        app.processEvents()
        a1, _ = ctrl.ab_player.loop_range
        assert (a1 - a0) == pytest.approx(int(round(0.01 * sr)), abs=2)
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()


def test_ux1_settings_panel_exposes_and_rebinds_ux2_shortcuts(
    tmp_path: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    """Verify P3-UX-2 actions are exposed in P3-UX-1 Settings -> Shortcuts and trigger live after rebinding."""
    del isolate_ai_python_discovery
    import main as main_mod
    from core.config import AIConfig, ResourceLimits
    from core.settings_store import load_settings
    from core.shortcut_bindings import DEFAULT_SHORTCUT_BINDINGS, defaults_are_conflict_free
    from core.system_probe import probe_system
    from ui.settings_dialog import SettingsDialog

    app = _ensure_qapp()
    assert defaults_are_conflict_free()

    expected_defaults = {
        "ab_mark_a": "[",
        "ab_mark_b": "]",
        "nudge_a_minus": "Alt+Left",
        "nudge_a_plus": "Alt+Right",
        "nudge_b_minus": "Shift+Alt+Left",
        "nudge_b_plus": "Shift+Alt+Right",
        "speed_down": "-",
        "speed_up": "=",
        "speed_down_fine": "Ctrl+-",
        "speed_up_fine": "Ctrl+=",
        "speed_reset": "0",
    }
    for action_id, seq in expected_defaults.items():
        assert DEFAULT_SHORTCUT_BINDINGS[action_id] == seq

    settings_file = tmp_path / "settings_shortcuts.json"
    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work_ux1_ux2",
        settings_path=settings_file,
    )
    try:
        ctrl._timer.stop()
        win = ctrl.window
        sr = ctrl.ring_buffer.sample_rate
        n = 20 * sr
        tone = (0.2 * np.sin(2 * np.pi * 440 * np.arange(n) / sr)).astype(np.float32)
        ctrl.ring_buffer.write(np.column_stack([tone, tone]))
        win.start_ago_spin.setValue(12.0)
        win.end_ago_spin.setValue(2.0)
        win.apply_ab_btn.click()
        app.processEvents()

        dlg = SettingsDialog(
            probe_system(),
            ResourceLimits(),
            AIConfig(),
            shortcut_bindings=dict(win._shortcut_binding_overrides),
            parent=win,
        )
        try:
            dlg.focus_shortcuts()
            edits = dlg._shortcut_key_edits
            for action_id, seq in expected_defaults.items():
                assert action_id in edits, f"missing {action_id} in SettingsDialog shortcuts"
                expected_portable = QtGui.QKeySequence(seq).toString(QtGui.QKeySequence.SequenceFormat.PortableText)
                actual_portable = edits[action_id].keySequence().toString(QtGui.QKeySequence.SequenceFormat.PortableText)
                assert actual_portable == expected_portable

            rebound = {
                "ab_mark_a": "Q",
                "nudge_a_plus": "Alt+D",
                "speed_down_fine": "Ctrl+[",
                "speed_up_fine": "Ctrl+]",
            }
            for action_id, new_seq in rebound.items():
                edits[action_id].setKeySequence(QtGui.QKeySequence(new_seq))
            dlg._on_accept()
            assert dlg.result() == QtWidgets.QDialog.DialogCode.Accepted
            overrides = dlg.updated_shortcut_bindings
            assert overrides == rebound
        finally:
            dlg.close()
            dlg.deleteLater()

        win.apply_shortcut_bindings(overrides)
        win.shortcut_bindings_changed.emit()
        app.processEvents()

        loaded = load_settings(settings_file)
        assert loaded.schema_version == 2
        assert loaded.shortcut_bindings == rebound

        sc_map = {sc.key().toString(): sc for sc in win._practice_shortcuts}
        assert "Q" in sc_map and "[" not in sc_map
        assert "Alt+D" in sc_map and "Alt+Right" not in sc_map
        assert "Ctrl+[" in sc_map and "Ctrl+-" not in sc_map
        assert "Ctrl+]" in sc_map and "Ctrl+=" not in sc_map
        assert "-" in sc_map and "=" in sc_map and "0" in sc_map

        # Rebound Ctrl+= -> Ctrl+] bumps speed by +1% and rebound Ctrl+- -> Ctrl+[ by -1%
        win._set_ab_speed_value(1.0)
        sc_map["Ctrl+]"].activated.emit()
        app.processEvents()
        assert win._ab_speed_value() == pytest.approx(1.01, rel=2e-3)
        sc_map["Ctrl+["].activated.emit()
        app.processEvents()
        assert win._ab_speed_value() == pytest.approx(1.01 * 0.99, rel=2e-3)
        sc_map["0"].activated.emit()
        app.processEvents()
        assert win._ab_speed_value() == pytest.approx(1.0)

        # Rebound Alt+Right -> Alt+D nudges A using ab_nudge_step_combo (10ms)
        a0, b0 = ctrl.ab_player.loop_range
        win.ab_nudge_step_combo.setCurrentIndex(0)
        sc_map["Alt+D"].activated.emit()
        app.processEvents()
        a1, _ = ctrl.ab_player.loop_range
        assert (a1 - a0) == pytest.approx(int(round(0.01 * sr)), abs=2)

        # Rebound [ -> Q marks A at live playhead while playing
        ctrl.ab_player.start_playback(open_audio_device=False)
        target = a1 + (b0 - a1) // 3
        ctrl.ab_player.seek(target)
        sc_map["Q"].activated.emit()
        app.processEvents()
        a2, b2 = ctrl.ab_player.loop_range
        assert b2 == b0
        assert a2 == pytest.approx(target, abs=2)
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()