"""Regression tests for P2-4: dismissed system-loopback warning banner stays dismissed until cleared or changed."""

from __future__ import annotations

import os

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


def test_p2_4_dismissed_loopback_warning_stays_hidden_across_refresh_ticks() -> None:
    app, win, mixer = _make_window()
    try:
        win.show()
        app.processEvents()

        warn_txt = "系统环回当前无音频输入或处于静音状态"
        win.update_capture_stats(_loopback_stats(is_running=True, warning=warn_txt), 4.0)
        assert win._notice_bar.isVisible() is True
        assert win.notice_banner.isVisible() is True
        assert warn_txt in win.notice_banner.text()

        win.dismiss_banner()
        app.processEvents()
        assert win._notice_bar.isVisible() is False
        assert win.notice_banner.isVisible() is False

        # Persistent identical warning on repeated refresh ticks must remain suppressed
        for sec in (4.1, 4.2, 4.3):
            win.update_capture_stats(_loopback_stats(is_running=True, warning=warn_txt), sec)
            assert win._notice_bar.isVisible() is False
            assert win.notice_banner.isVisible() is False
    finally:
        win.close()
        mixer.close()


def test_p2_4_changed_warning_recurrence_after_clear_and_stop_repop_banner() -> None:
    app, win, mixer = _make_window()
    try:
        win.show()
        app.processEvents()

        warn_1 = "系统环回当前无音频输入或处于静音状态"
        warn_2 = "默认播放设备已断开，正在尝试重新连接…"

        # 1) Show warn_1 -> dismiss -> stay hidden -> switch to different warn_2 -> re-pops immediately
        win.update_capture_stats(_loopback_stats(is_running=True, warning=warn_1), 5.0)
        assert win.notice_banner.isVisible() is True
        win.dismiss_banner()
        assert win.notice_banner.isVisible() is False

        win.update_capture_stats(_loopback_stats(is_running=True, warning=warn_2), 5.1)
        assert win._notice_bar.isVisible() is True
        assert win.notice_banner.isVisible() is True
        assert warn_2 in win.notice_banner.text()

        # 2) Dismiss warn_2 -> condition clears (warning=None) -> same warn_2 later recurs -> re-pops normally
        win.dismiss_banner()
        assert win.notice_banner.isVisible() is False
        win.update_capture_stats(_loopback_stats(is_running=True, warning=None), 5.2)
        assert win.notice_banner.isVisible() is False

        win.update_capture_stats(_loopback_stats(is_running=True, warning=warn_2), 5.3)
        assert win._notice_bar.isVisible() is True
        assert win.notice_banner.isVisible() is True
        assert warn_2 in win.notice_banner.text()

        # 3) Dismiss warn_2 -> capture stops -> next capture session with warn_2 re-pops normally
        win.dismiss_banner()
        assert win.notice_banner.isVisible() is False
        win.update_capture_stats(_loopback_stats(is_running=False, warning=None), 5.4)
        assert win.notice_banner.isVisible() is False

        win.update_capture_stats(_loopback_stats(is_running=True, warning=warn_2), 5.5)
        assert win._notice_bar.isVisible() is True
        assert win.notice_banner.isVisible() is True
        assert warn_2 in win.notice_banner.text()
    finally:
        win.close()
        mixer.close()
