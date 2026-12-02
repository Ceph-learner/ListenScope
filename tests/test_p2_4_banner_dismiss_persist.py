"""Regression tests for P2-4: dismissed system-loopback warning banner stays dismissed until cleared or changed."""

from __future__ import annotations

import os

import pytest
from PySide6 import QtWidgets

from core.models import CaptureMode, CaptureStats

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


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


def _loopback_stats(*, is_running: bool = True, warning: str | None = None, error: str | None = None) -> CaptureStats:
    return CaptureStats(
        mode=CaptureMode.SYSTEM_LOOPBACK,
        pid=None,
        process_name="Speakers (Loopback)",
        sample_rate=48000,
        channels=2,
        dtype="float32",
        is_silent=bool(warning),
        is_running=is_running,
        warning_message=warning,
        last_error=error,
    )


@pytest.mark.xfail(strict=True, reason="P2-4: dismiss_banner resets _last_capture_banner=None causing immediate re-popup on next update_capture_stats tick")
def test_p2_4_dismissed_loopback_warning_stays_hidden_across_refresh_ticks() -> None:
    app, win, mixer = _make_window()
    try:
        win.show()
        app.processEvents()

        warn_txt = "系统环回当前无音频输入或处于静音状态"
        stats = _loopback_stats(is_running=True, warning=warn_txt)
        win.update_capture_stats(stats, 4.0)
        assert win._notice_bar.isVisible() is True
        assert win.notice_banner.isVisible() is True
        assert warn_txt in win.notice_banner.text()

        win.dismiss_banner()
        app.processEvents()
        assert win._notice_bar.isVisible() is False
        assert win.notice_banner.isVisible() is False

        # Subsequent 45ms ticks with the same persistent warning must keep the banner dismissed
        win.update_capture_stats(_loopback_stats(is_running=True, warning=warn_txt), 4.1)
        assert win._notice_bar.isVisible() is False
        assert win.notice_banner.isVisible() is False
    finally:
        win.close()
        mixer.close()
