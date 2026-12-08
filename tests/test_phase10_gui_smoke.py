"""Phase 10 headless PySide6 + PyQtGraph GUI smoke test."""

from __future__ import annotations

import gc
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

import core.storage_janitor as storage_janitor_mod
import main as main_mod
from core.models import CaptureMode, ResourceStatus
from core.resource_manager import SimulationOverrides
from main import ListenScopeController


def test_desktop_gui_headless_smoke_capture_settings_and_emergency_stop(
    tmp_path, monkeypatch, isolate_ai_python_discovery
) -> None:
    import psutil

    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=16 * 1024**3, available=12 * 1024**3, percent=25.0, used=4 * 1024**3),
    )
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    ctrl = ListenScopeController(use_mock_ai_for_demo=True, work_dir=tmp_path / "ws")
    ctrl.resource_manager.set_simulation_overrides(
        SimulationOverrides(system_ram_available_mb=12000.0, main_ram_mb=256.0)
    )

    try:
        ctrl.window.show()
        ctrl.start_capture({"kind": "synthetic", "pattern": "switching"})

        # Pump event loop for ~0.45s so capture -> ring buffer -> CPU AnalysisWorker -> UI timer fire cleanly
        deadline = time.monotonic() + 0.45
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)

        assert ctrl.ring_buffer.available_seconds > 0.1
        snap = ctrl.analysis_worker.latest_snapshot()
        assert snap is not None
        assert ctrl.window.resource_bar.status_badge.text() == ResourceStatus.NORMAL.value

        # Trigger A/B range selection (returns prompt, does not open device crash in headless VM)
        ctrl.window.recent_10_btn.click()
        app.processEvents()
        assert ctrl.window.notice_banner.isVisible()

        # Click Emergency Stop AI button directly from top bar
        ctrl.window.emergency_stop_btn.click()
        for _ in range(15):
            app.processEvents()
            time.sleep(0.02)

        assert ctrl.ai_job_manager.is_busy is False
        assert ctrl.analysis_worker.is_running is True
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        ctrl = None  # type: ignore[assignment]
        app.processEvents()
        gc.collect()
        app.processEvents()


def test_gui_refuses_live_monitor_when_process_capture_falls_back(
    tmp_path, monkeypatch, isolate_ai_python_discovery
) -> None:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    ctrl = ListenScopeController(use_mock_ai_for_demo=True, work_dir=tmp_path / "ws")
    button = None
    try:
        ctrl._timer.stop()
        ctrl._capture_backend = SimpleNamespace(
            is_running=True,
            get_stats=lambda: SimpleNamespace(mode=CaptureMode.SYSTEM_LOOPBACK),
            stop=Mock(),
        )
        launch = Mock(return_value=(True, "test"))
        with monkeypatch.context() as mp:
            mp.setattr(ctrl.live_separator, "start", launch)
            ctrl.window.live_widget.toggle_btn.click()

        launch.assert_not_called()
        button = ctrl.window.live_widget.toggle_btn
        assert button.isEnabled() and not button.isChecked()
        assert "系统环回" in ctrl.window.notice_banner.text()
        assert ctrl._capture_backend.is_running
    finally:
        button = None
        ctrl.window.close()
        ctrl.shutdown()
        ctrl = None  # type: ignore[assignment]
        app.processEvents()
        gc.collect()
        app.processEvents()


def test_stopping_capture_invalidates_and_stops_live_before_backend(
    tmp_path, monkeypatch, isolate_ai_python_discovery
) -> None:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    ctrl = ListenScopeController(use_mock_ai_for_demo=True, work_dir=tmp_path / "ws")
    calls = []
    try:
        ctrl._timer.stop()
        ctrl._capture_backend = SimpleNamespace(stop=lambda: calls.append("capture"))
        ctrl.live_separator._starting = True

        def stop_live(*, status_message):
            assert ctrl._capture_backend is None
            calls.append("live")
            ctrl.live_separator._starting = False

        with monkeypatch.context() as mp:
            mp.setattr(ctrl.live_separator, "stop", stop_live)
            ctrl.stop_capture()
        assert calls == ["live", "capture"]
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        ctrl = None  # type: ignore[assignment]
        app.processEvents()
        gc.collect()
        app.processEvents()


def test_startup_storage_janitor_deferred_until_after_main_window_init(
    tmp_path, monkeypatch, isolate_ai_python_discovery
) -> None:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.processEvents()

    events: list[str] = []
    sweep_calls: list[dict[str, object]] = []
    sweep_done = threading.Event()

    orig_win_init = main_mod.ListenScopeMainWindow.__init__

    def _spy_win_init(win_self, *args, **kwargs):
        events.append("window_init_enter")
        try:
            return orig_win_init(win_self, *args, **kwargs)
        finally:
            events.append("window_init_exit")

    orig_thread = threading.Thread

    class _SpyThread(orig_thread):
        def start(self) -> None:
            if self.name == "ListenScope-StorageJanitor":
                events.append("janitor_thread_start")
            super().start()

    def _spy_sweep(**kwargs):
        sweep_calls.append(dict(kwargs))
        sweep_done.set()
        return storage_janitor_mod.JanitorReport()

    monkeypatch.setattr(main_mod.ListenScopeMainWindow, "__init__", _spy_win_init)
    monkeypatch.setattr(main_mod.threading, "Thread", _SpyThread)
    monkeypatch.setattr(storage_janitor_mod.StorageJanitor, "sweep", staticmethod(_spy_sweep))

    ctrl = None
    ctrl2 = None
    try:
        ctrl = ListenScopeController(use_mock_ai_for_demo=True, work_dir=tmp_path / "ws1")
        assert "window_init_enter" in events
        assert "window_init_exit" in events
        assert "janitor_thread_start" not in events

        app.processEvents()
        assert "janitor_thread_start" in events
        assert events.index("window_init_exit") < events.index("janitor_thread_start")
        assert sweep_done.wait(timeout=2.0)
        assert len(sweep_calls) == 1
    finally:
        if ctrl is not None:
            ctrl.window.close()
            ctrl.shutdown()
            ctrl = None
        app.processEvents()
        gc.collect()
        app.processEvents()

    try:
        ctrl2 = ListenScopeController(use_mock_ai_for_demo=True, work_dir=tmp_path / "ws2")
        ctrl2.window.close()
        ctrl2.shutdown()
    finally:
        ctrl2 = None
        app.processEvents()
        gc.collect()
        app.processEvents()

    assert events.count("janitor_thread_start") == 1


def test_gui_smoke_tests_leave_no_uncollected_controller_or_window_cycle(
    tmp_path, monkeypatch, isolate_ai_python_discovery
) -> None:
    created: list[tuple[weakref.ReferenceType, weakref.ReferenceType]] = []
    orig_init = ListenScopeController.__init__

    def _tracking_init(ctrl_self, *args, **kwargs):
        orig_init(ctrl_self, *args, **kwargs)
        created.append((weakref.ref(ctrl_self), weakref.ref(ctrl_self.window)))

    monkeypatch.setattr(ListenScopeController, "__init__", _tracking_init)

    test_gui_refuses_live_monitor_when_process_capture_falls_back(
        tmp_path / "t2", monkeypatch, isolate_ai_python_discovery
    )
    assert len(created) == 1
    assert created[-1][0]() is None
    assert created[-1][1]() is None

    test_stopping_capture_invalidates_and_stops_live_before_backend(
        tmp_path / "t3", monkeypatch, isolate_ai_python_discovery
    )
    assert len(created) == 2
    assert created[-1][0]() is None
    assert created[-1][1]() is None
