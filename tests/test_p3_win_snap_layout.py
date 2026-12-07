"""Issue #76: Windows 11 Snap Layout hit-test helper and minimum window width."""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ui.snap_layout import (
    HTCAPTION,
    HTLEFT,
    HTMAXBUTTON,
    HTTOP,
    logical_rect_to_device,
    snap_hit_test,
)


def test_snap_hit_test_max_caption_and_left_edge() -> None:
    w, h = 1600, 900
    max_rect = (800, 8, 46, 32)
    assert snap_hit_test(820, 20, w, h, max_rect) == HTMAXBUTTON
    assert snap_hit_test(750, 20, w, h, max_rect) == HTCAPTION
    assert snap_hit_test(3, 400, w, h, max_rect) == HTLEFT


def test_snap_hit_test_max_button_wins_over_top_edge() -> None:
    w, h = 1600, 900
    max_rect = (800, 0, 46, 32)
    assert snap_hit_test(810, 2, w, h, max_rect, border_px=7) == HTMAXBUTTON
    assert snap_hit_test(10, 2, w, h, max_rect, border_px=7) == HTTOP


def test_logical_rect_scaling_at_dpr_1_1_25_1_5() -> None:
    logical = QtCore.QRect(800, 8, 46, 32)
    for dpr, exp in (
        (1.0, (800, 8, 46, 32)),
        (1.25, (1000, 10, 58, 40)),
        (1.5, (1200, 12, 69, 48)),
    ):
        assert logical_rect_to_device(logical, dpr) == exp


def test_max_button_hit_center_and_miss_one_pixel_outside() -> None:
    w, h = 2000, 1000
    logical = QtCore.QRect(800, 8, 46, 32)
    for dpr in (1.0, 1.25, 1.5):
        rx, ry, rw, rh = logical_rect_to_device(logical, dpr)
        cx = rx + rw // 2
        cy = ry + rh // 2
        assert snap_hit_test(cx, cy, w, h, (rx, ry, rw, rh)) == HTMAXBUTTON
        outside_x = rx + rw
        assert snap_hit_test(outside_x, cy, w, h, (rx, ry, rw, rh)) != HTMAXBUTTON


def test_main_window_minimum_size_allows_snap_zone() -> None:
    from audio.playback import StemMixerEngine
    from core.config import AIConfig, ResourceLimits
    from core.system_probe import probe_system
    from ui.main_window import ListenScopeMainWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    mixer = StemMixerEngine(sample_rate=48000, channels=2)
    win = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=mixer,
    )
    try:
        assert win.minimumWidth() <= 500
        assert win.minimumHeight() <= 540
    finally:
        win.close()
        app.processEvents()