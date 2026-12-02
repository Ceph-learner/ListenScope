"""Regression tests for P0-2: merged MainWindow.showEvent across cold start, tray restore, and un-minimize."""

from __future__ import annotations

import ast
import ctypes
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_window():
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
    return app, win, mixer


def test_p0_2_show_event_defined_once_and_runs_all_four_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    src_path = REPO_ROOT / "ui" / "main_window.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
    main_cls = next(
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ListenScopeMainWindow"
    )
    show_defs = [
        n for n in main_cls.body if isinstance(n, ast.FunctionDef) and n.name == "showEvent"
    ]
    assert len(show_defs) == 1, f"Expected single showEvent on ListenScopeMainWindow, found {len(show_defs)}"

    app, win, mixer = _make_window()
    try:
        win._initial_centered = False
        calls: list[str] = []
        orig_center = win.center_on_screen
        orig_taskbar = win._apply_windows_taskbar_and_rounding
        orig_clock = win._sync_frame_clock
        orig_layout = win._apply_responsive_layout

        monkeypatch.setattr(win, "center_on_screen", lambda: (calls.append("center_on_screen"), orig_center())[1])
        monkeypatch.setattr(
            win,
            "_apply_windows_taskbar_and_rounding",
            lambda: (calls.append("_apply_windows_taskbar_and_rounding"), orig_taskbar())[1],
        )
        monkeypatch.setattr(win, "_sync_frame_clock", lambda: (calls.append("_sync_frame_clock"), orig_clock())[1])
        monkeypatch.setattr(win, "_apply_responsive_layout", lambda: (calls.append("_apply_responsive_layout"), orig_layout())[1])

        win.show()
        app.processEvents()

        assert calls[-4:] == [
            "center_on_screen",
            "_apply_windows_taskbar_and_rounding",
            "_sync_frame_clock",
            "_apply_responsive_layout",
        ]
        assert win._initial_centered is True
        assert win._has_explicit_layout is True
        assert win._frame_clock.is_active() is True
    finally:
        win.close()
        mixer.close()


def test_p0_2_cold_start_tray_restore_and_unminimize_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    import ui.main_window as mw_mod

    app, win, mixer = _make_window()
    try:
        # Spy Win32 taskbar/DWM path alongside call order
        dwm_calls: list[tuple[int, int]] = []
        sendmsg_calls: list[tuple[int, int, int]] = []

        class _FakeUser32:
            def LoadImageW(self, *_args):
                return 0

            def SendMessageW(self, hwnd, msg, wparam, _lparam):
                sendmsg_calls.append((int(hwnd), int(msg), int(wparam)))
                return 0

        class _FakeDwmApi:
            def DwmSetWindowAttribute(self, hwnd, attr, pref_ref, _size):
                dwm_calls.append((int(hwnd), int(attr)))
                return 0

        monkeypatch.setattr(mw_mod.sys, "platform", "win32")
        monkeypatch.setattr(mw_mod.sys, "getwindowsversion", lambda: SimpleNamespace(build=22621), raising=False)
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=_FakeUser32(), dwmapi=_FakeDwmApi()), raising=False)

        calls: list[str] = []
        orig_center = win.center_on_screen
        orig_taskbar = win._apply_windows_taskbar_and_rounding
        orig_clock = win._sync_frame_clock
        orig_layout = win._apply_responsive_layout

        monkeypatch.setattr(win, "center_on_screen", lambda: (calls.append("center_on_screen"), orig_center())[1])
        monkeypatch.setattr(
            win,
            "_apply_windows_taskbar_and_rounding",
            lambda: (calls.append("_apply_windows_taskbar_and_rounding"), orig_taskbar())[1],
        )
        monkeypatch.setattr(win, "_sync_frame_clock", lambda: (calls.append("_sync_frame_clock"), orig_clock())[1])
        monkeypatch.setattr(win, "_apply_responsive_layout", lambda: (calls.append("_apply_responsive_layout"), orig_layout())[1])

        # Path 1: Cold start first show (simulate saved geometry didn't skip first-show hooks)
        win._initial_centered = False
        win._win11_dwm_rounded = False
        win.show()
        app.processEvents()

        assert "center_on_screen" in calls
        assert "_apply_windows_taskbar_and_rounding" in calls
        assert "_sync_frame_clock" in calls
        assert "_apply_responsive_layout" in calls
        assert win._initial_centered is True
        assert win._frame_clock.is_active() is True
        if win._frameless_applied:
            assert any(attr == 33 for _hwnd, attr in dwm_calls)
            assert win._win11_dwm_rounded is True
        screen = win.screen() or QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            geom = win.geometry()
            assert abs(geom.center().x() - avail.center().x()) <= 20
            assert abs(geom.center().y() - avail.center().y()) <= 20

        # Path 2: Hide to system tray -> restore via show_from_tray()
        win.hide()
        app.processEvents()
        assert win._frame_clock.is_active() is False

        calls.clear()
        dwm_calls.clear()
        win._win11_dwm_rounded = False
        win.show_from_tray()
        app.processEvents()

        assert "center_on_screen" not in calls  # already initially centered
        assert "_apply_windows_taskbar_and_rounding" in calls
        assert "_sync_frame_clock" in calls
        assert "_apply_responsive_layout" in calls
        assert win._frame_clock.is_active() is True
        if win._frameless_applied:
            assert any(attr == 33 for _hwnd, attr in dwm_calls)
            assert win._win11_dwm_rounded is True

        # Path 3: Minimize -> restore via showNormal() / show_from_tray()
        win.showMinimized()
        app.processEvents()
        assert win._frame_clock.is_active() is False

        calls.clear()
        dwm_calls.clear()
        win._win11_dwm_rounded = False
        win.show_from_tray()
        app.processEvents()

        assert win.isMinimized() is False
        assert "_apply_windows_taskbar_and_rounding" in calls
        assert "_sync_frame_clock" in calls
        assert "_apply_responsive_layout" in calls
        assert win._frame_clock.is_active() is True
        if win._frameless_applied:
            assert any(attr == 33 for _hwnd, attr in dwm_calls)
            assert win._win11_dwm_rounded is True
    finally:
        win.close()
        mixer.close()
