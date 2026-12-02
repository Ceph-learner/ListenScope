"""Regression tests for P0-2: merged MainWindow.showEvent across cold start, tray restore, and un-minimize."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest
from PySide6 import QtWidgets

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


@pytest.mark.xfail(strict=True, reason="P0-2: duplicate MainWindow.showEvent shadows initial centering/taskbar/frame-clock logic")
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

        assert "center_on_screen" in calls
        assert "_apply_windows_taskbar_and_rounding" in calls
        assert "_sync_frame_clock" in calls
        assert "_apply_responsive_layout" in calls
        assert calls.index("center_on_screen") < calls.index("_apply_responsive_layout")
        assert calls.index("_apply_windows_taskbar_and_rounding") < calls.index("_apply_responsive_layout")
    finally:
        win.close()
        mixer.close()
