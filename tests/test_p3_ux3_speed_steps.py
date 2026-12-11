"""P3-UX-3: gradual speed-step trainer, bookmark color/section, settings schema 2."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from audio.bookmarks import ABBookmarkManager
from audio.playback import HistoryABPlayer
from audio.ring_buffer import FixedRingBuffer
from audio.speed_trainer import GradualSpeedTrainer, clamp_speed_trainer_config, speed_for_step_index
from core.config import AudioConfig
from core.settings_store import PersistedSettings, load_settings, save_settings
from core.config import ResourceLimits
from core.config import AIConfig


REPO_ROOT = Path(__file__).resolve().parents[1]
SCREEN_DIR = REPO_ROOT / "docs" / "review" / "screens"


def _ensure_qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app  # type: ignore[return-value]


def _mean_luma_255(pix: QtGui.QPixmap) -> float:
    img = pix.toImage().convertToFormat(QtGui.QImage.Format.Format_RGB32)
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return 0.0
    total = 0.0
    count = 0
    step_x = max(1, w // 80)
    step_y = max(1, h // 48)
    for y in range(0, h, step_y):
        for x in range(0, w, step_x):
            c = QtGui.QColor(img.pixel(x, y))
            total += 0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()
            count += 1
    return total / max(1, count)


def _grab_trainer_strip(win: QtWidgets.QWidget, *, pad: int = 12) -> QtGui.QPixmap:
    widgets = [
        win.speed_trainer_chk,
        win.speed_trainer_start_spin,
        win.speed_trainer_end_spin,
        win.speed_trainer_steps_spin,
        win.speed_trainer_loops_spin,
        win.speed_trainer_status_lbl,
        win.ab_speed_slider,
        win.ab_speed_value_lbl,
    ]
    def _rect_in_win(w: QtWidgets.QWidget) -> QtCore.QRect:
        origin = w.mapTo(win, QtCore.QPoint(0, 0))
        return QtCore.QRect(origin, w.rect().size())

    rects = [_rect_in_win(w) for w in widgets if w.isVisible()]
    if not rects:
        for w in widgets:
            w.setVisible(True)
        rects = [_rect_in_win(w) for w in widgets]
    union = rects[0]
    for r in rects[1:]:
        union = union.united(r)
    target = QtCore.QRect(union.x() - pad, union.y() - pad, union.width() + 2 * pad, union.height() + 2 * pad)
    return win.grab(target)


def _prepare_window_for_trainer_shots(win: QtWidgets.QWidget) -> None:
    win.ab_more_btn.setChecked(True)
    if hasattr(win, "_ab_more_panel"):
        win._ab_more_panel.setVisible(True)
    win.speed_trainer_chk.setChecked(True)
    win.speed_trainer_start_spin.setValue(0.6)
    win.speed_trainer_end_spin.setValue(1.0)
    win.speed_trainer_steps_spin.setValue(5)
    win.speed_trainer_loops_spin.setValue(3)
    win.set_ab_playback_speed(0.7)
    win.refresh_speed_trainer_status(speed=0.7, step_index=0, loops_in_step=1)
    for w in (
        win.speed_trainer_chk,
        win.speed_trainer_start_spin,
        win.speed_trainer_end_spin,
        win.speed_trainer_steps_spin,
        win.speed_trainer_loops_spin,
        win.speed_trainer_status_lbl,
        win.ab_speed_slider,
        win.ab_speed_value_lbl,
    ):
        w.setVisible(True)


def test_trainer_advances_after_loops_per_step() -> None:
    cfg = clamp_speed_trainer_config(enabled=True, start_speed=0.6, end_speed=1.0, step_count=3, loops_per_step=2)
    trainer = GradualSpeedTrainer(cfg)
    assert trainer.current_speed() == pytest.approx(0.6)
    assert trainer.on_loop_completed() is None
    new_spd = trainer.on_loop_completed()
    assert new_spd == pytest.approx(0.8)
    assert trainer.step_index == 1
    assert trainer.on_loop_completed() is None
    new_spd2 = trainer.on_loop_completed()
    assert new_spd2 == pytest.approx(1.0)
    assert trainer.on_loop_completed() is None
    assert trainer.on_loop_completed() is not None
    assert trainer.finished


def test_n_steps_land_on_end_speed() -> None:
    start, end, steps = 0.6, 1.0, 5
    last = speed_for_step_index(start, end, steps, steps - 1)
    assert last == pytest.approx(end)
    mid = speed_for_step_index(start, end, steps, 2)
    assert start < mid < end


def test_settings_schema2_and_missing_fields_default_off(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"schema_version": 2, "ai_config": {}}), encoding="utf-8")
    loaded = load_settings(legacy)
    assert loaded.schema_version == 2
    assert loaded.speed_trainer_enabled is False
    assert loaded.speed_trainer_start_speed == pytest.approx(0.6)
    assert loaded.speed_trainer_loops_per_step == 3

    full = PersistedSettings(
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        speed_trainer_enabled=True,
        speed_trainer_start_speed=0.55,
        speed_trainer_end_speed=1.05,
        speed_trainer_step_count=6,
        speed_trainer_loops_per_step=4,
    )
    path = save_settings(full, tmp_path / "full.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 2
    restored = load_settings(path)
    assert restored.speed_trainer_enabled is True
    assert restored.speed_trainer_step_count == 6
    assert restored.speed_trainer_loops_per_step == 4


def test_bookmark_color_and_section_round_trip() -> None:
    mgr = ABBookmarkManager()
    bm = mgr.add_bookmark(1000, 5000, label="Solo", color="#aabbcc", section_name="副歌")
    got = mgr.get_bookmark(bm.bookmark_id)
    assert got is not None
    assert got.color == "#AABBCC"
    assert got.section_name == "副歌"
    items = mgr.list_bookmarks(sample_rate=48000, newest_abs_frame=6000, oldest_abs_frame=0)
    assert items[0]["color"] == "#AABBCC"
    assert items[0]["section_name"] == "副歌"


def test_player_loop_completion_drain() -> None:
    ring = FixedRingBuffer(audio_config=AudioConfig())
    stereo = np.zeros((48000, 2), dtype=np.float32)
    ring.write(stereo)
    player = HistoryABPlayer(ring)
    player.set_ab_range(0, 24000)
    player.set_loop(True)
    player._is_playing = True  # type: ignore[attr-defined]
    player._cursor_frame = 23900  # type: ignore[attr-defined]
    block = player.render_block(2048)
    assert block.shape[0] == 2048
    assert player.drain_loop_completions() >= 1


def test_p3_ux3_review_screenshots_trainer_controls(
    tmp_path: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    app = _ensure_qapp()
    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        win = ctrl.window
        win.resize(1280, 860)
        win._apply_responsive_layout()
        app.processEvents()
        _prepare_window_for_trainer_shots(win)
        app.processEvents()

        SCREEN_DIR.mkdir(parents=True, exist_ok=True)
        cases = [
            ("light", "p3_ux3_speed_steps_light.png", 180.0, 255.0),
            ("dark", "p3_ux3_speed_steps_dark.png", 0.0, 80.0),
        ]
        for mode, fname, lo, hi in cases:
            win.apply_appearance(replace(win.appearance, theme_mode=mode), force_theme=True)
            app.processEvents()
            _prepare_window_for_trainer_shots(win)
            app.processEvents()
            pix = _grab_trainer_strip(win)
            assert not pix.isNull()
            assert pix.width() >= 120 and pix.height() >= 24
            luma = _mean_luma_255(pix)
            assert lo < luma < hi, f"{fname} mean luma {luma:.1f} outside ({lo}, {hi})"
            out = SCREEN_DIR / fname
            pix.save(str(out))
            assert out.stat().st_size <= 200_000
    finally:
        ctrl.shutdown()
        win.close()
        app.processEvents()