"""Regression tests for ListenScopeController shutdown callback cleanup & weakref collection."""

from __future__ import annotations

import gc
import os
from pathlib import Path
import time
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets
import pytest

from core.resource_manager import ResourceManager
import main as main_mod


def test_controller_and_window_collect_immediately_while_resource_sampler_is_slow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    """Slow ResourceManager.sample() on background daemon thread must not pin controller or window past shutdown."""
    del isolate_ai_python_discovery
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    orig_sample = ResourceManager.sample

    def _slow_sample(rm_self: ResourceManager):
        time.sleep(0.15)
        return orig_sample(rm_self)

    monkeypatch.setattr(ResourceManager, "sample", _slow_sample)

    ctrl = main_mod.ListenScopeController(use_mock_ai_for_demo=True, work_dir=tmp_path / "ws")
    ctrl._timer.stop()
    cref = weakref.ref(ctrl)
    wref = weakref.ref(ctrl.window)

    ctrl.window.close()
    ctrl.shutdown()
    ctrl = None  # type: ignore[assignment]
    app.processEvents()
    gc.collect()
    app.processEvents()

    assert cref() is None
    assert wref() is None


def test_controller_shutdown_clears_callbacks_and_breaks_cycles_without_cyclic_gc(
    tmp_path: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    """shutdown() must unregister all callbacks/closures so refcounting collects controller without cyclic GC."""
    del isolate_ai_python_discovery
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    ctrl = main_mod.ListenScopeController(use_mock_ai_for_demo=True, work_dir=tmp_path / "ws2")
    ctrl._timer.stop()
    ai_mgr = ctrl.ai_job_manager
    live_sep = ctrl.live_separator
    chroma_w = ctrl.window.chroma_widget
    spec_w = ctrl.window.spectrum_widget
    cref = weakref.ref(ctrl)

    ctrl.window.close()
    ctrl.shutdown()

    assert ai_mgr._progress_callbacks == []
    assert ai_mgr._completion_callbacks == []
    assert ai_mgr._gpu_readiness_provider is None
    assert live_sep._is_offline_job_busy_fn is None
    assert chroma_w._practice_before_play is None
    assert chroma_w._chroma_piano._on_preview is None
    assert spec_w._piano_keyboard._on_preview is None

    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        ctrl = None  # type: ignore[assignment]
        app.processEvents()
        assert cref() is None
    finally:
        if gc_was_enabled:
            gc.enable()
        gc.collect()
