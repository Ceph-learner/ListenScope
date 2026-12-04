"""Issue #72 — Qt-free controller service extractions."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from core.ai_job_orchestrator import decide_ai_launch
from core.export_service import plan_ab_export
from core.media_session import MediaSessionSnapshot, TrackChangeTracker
from core.track_monitor_service import TrackMonitorService


def test_plan_ab_export_refusals_and_success_tag() -> None:
    empty = plan_ab_export(
        out_path="",
        available_seconds=10.0,
        export_busy=False,
        loop_start=0,
        loop_end=1000,
        speed=1.0,
        include_metronome=False,
        bpm=120.0,
    )
    assert not empty.proceed and empty.refuse_reason == "empty_path"

    short = plan_ab_export(
        out_path="/tmp/out.wav",
        available_seconds=0.1,
        export_busy=False,
        loop_start=0,
        loop_end=1000,
        speed=1.0,
        include_metronome=False,
        bpm=120.0,
    )
    assert not short.proceed and short.refuse_reason == "buffer_too_short"
    assert short.refuse_message

    busy = plan_ab_export(
        out_path="/tmp/out.wav",
        available_seconds=5.0,
        export_busy=True,
        loop_start=0,
        loop_end=1000,
        speed=1.0,
        include_metronome=False,
        bpm=120.0,
    )
    assert not busy.proceed and busy.refuse_reason == "export_busy"
    assert busy.refuse_message

    ok = plan_ab_export(
        out_path="/tmp/out.wav",
        available_seconds=5.0,
        export_busy=False,
        loop_start=0,
        loop_end=44100,
        speed=0.5,
        include_metronome=True,
        bpm=120.0,
    )
    assert ok.proceed
    assert "0.50x不变调" in ok.tag_suffix
    assert "节拍器120BPM" in ok.tag_suffix


def test_decide_ai_launch_gates() -> None:
    ok, msg = decide_ai_launch(live_separator_active=False, resource_allowed=True, resource_reason="")
    assert ok and msg == ""

    ok, msg = decide_ai_launch(live_separator_active=True, resource_allowed=True, resource_reason="")
    assert not ok and "近实时分轨" in msg

    ok, msg = decide_ai_launch(live_separator_active=False, resource_allowed=False, resource_reason="RAM low")
    assert not ok and msg == "RAM low"


class _FakeReader:
    def __init__(self, sessions_per_poll: list[list[Any]]) -> None:
        self._polls = list(sessions_per_poll)
        self.closed = False

    def query_sessions(self) -> tuple[list[Any], str]:
        if not self._polls:
            return [], "fake"
        return self._polls.pop(0), "fake"

    def close(self) -> None:
        self.closed = True


def test_track_monitor_service_emits_and_stops() -> None:
    tracker = TrackChangeTracker(confirm_polls=1, target_process_name=None)
    decisions: list[Any] = []
    sess_a = [MediaSessionSnapshot("player.exe", "Song A", "Artist", playback_status="playing", position_sec=1.0)]
    sess_b = [MediaSessionSnapshot("player.exe", "Song B", "Artist", playback_status="playing", position_sec=2.0)]
    reader = _FakeReader([[], sess_a, sess_b])
    svc = TrackMonitorService(tracker)
    svc.start(None, reader, decisions.append)
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(decisions) < 1:
        time.sleep(0.05)
    svc.request_stop()
    svc.join(timeout=2.0)
    assert reader.closed
    assert len(decisions) >= 1


def _make_start_ai_controller(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    resource_result: tuple[bool, str],
):
    from types import SimpleNamespace
    import types
    import numpy as np
    from audio.ring_buffer import FixedRingBuffer
    from core.config import AIConfig, AudioConfig
    from core.logging import PerformanceLogger
    from core.resource_manager import ResourceManager
    from ai.job_manager import AIJobManager
    from main import ListenScopeController

    banners: list[tuple[str, str]] = []
    badge_state = {"text": ""}
    progress_state = {"value": -1}
    status_lbl_props: dict[str, Any] = {}
    status_lbl_text = {"text": ""}
    can_start_calls = {"count": 0}

    class _FakeLabel:
        def setProperty(self, name: str, value: Any) -> None:
            status_lbl_props[name] = value

        def setText(self, text: str) -> None:
            status_lbl_text["text"] = text

    class _FakeBadge:
        def setText(self, text: str) -> None:
            badge_state["text"] = text

    class _FakeProgress:
        def setValue(self, value: int) -> None:
            progress_state["value"] = value

    class _FakeTabs:
        def setCurrentWidget(self, _widget: Any) -> None:
            pass

    rb = FixedRingBuffer(AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=10))
    rb.write(np.zeros((48000 * 2, 2), dtype=np.float32))

    rm = ResourceManager()
    monkeypatch.setattr(
        rm,
        "sample",
        lambda: rm.latest_snapshot or SimpleNamespace(),
    )

    def _can_start(**_kwargs: Any) -> tuple[bool, str]:
        can_start_calls["count"] += 1
        return resource_result

    monkeypatch.setattr(rm, "can_start_ai_job", _can_start)
    ai_cfg = AIConfig()
    perf = PerformanceLogger(log_dir=tmp_path / "perf")
    hw = SimpleNamespace(gpu_ai_ready=False, gpu_ai_block_reason="GPU未就绪")
    mgr = AIJobManager(
        rm,
        ai_config=ai_cfg,
        performance_logger=perf,
        gpu_readiness_provider=lambda: (hw.gpu_ai_ready, hw.gpu_ai_block_reason),
    )

    mixer_widget = SimpleNamespace(
        job_progress=_FakeProgress(),
        job_status_lbl=_FakeLabel(),
    )
    window = SimpleNamespace(
        ai_status_badge=_FakeBadge(),
        mixer_widget=mixer_widget,
        tabs=_FakeTabs(),
        update_resource_snapshot=lambda *_a, **_k: None,
        show_banner_message=lambda msg, tone="info": banners.append((str(msg), str(tone))),
    )

    ctrl = SimpleNamespace(
        work_dir=tmp_path,
        ring_buffer=rb,
        ai_config=ai_cfg,
        use_mock_ai_for_demo=False,
        hardware_report=hw,
        resource_manager=rm,
        ai_job_manager=mgr,
        perf_logger=SimpleNamespace(recent_records=lambda: []),
        log_handler=SimpleNamespace(recent=lambda: []),
        live_separator=SimpleNamespace(is_active=False, is_starting=False),
        ab_player=SimpleNamespace(loop_range=(0, 48000), select_recent_seconds=lambda _s: None),
        mixer_engine=SimpleNamespace(_tracks={}),
        _last_ai_request=None,
        window=window,
    )
    ctrl._active_stem_dirs = types.MethodType(ListenScopeController._active_stem_dirs, ctrl)
    ctrl._prepare_stem_work_dir = types.MethodType(ListenScopeController._prepare_stem_work_dir, ctrl)
    ctrl._refresh_resource_ui_now = types.MethodType(ListenScopeController._refresh_resource_ui_now, ctrl)

    def _invoke(stem_mode: str, model_id: str, segment: int, use_gpu: bool) -> None:
        ListenScopeController._on_start_ai_separation(ctrl, stem_mode, model_id, segment, use_gpu)

    def _cleanup() -> None:
        mgr.shutdown()
        rm.close()

    return SimpleNamespace(
        ctrl=ctrl,
        invoke=_invoke,
        cleanup=_cleanup,
        banners=banners,
        badge_state=badge_state,
        progress_state=progress_state,
        status_lbl_text=status_lbl_text,
        can_start_calls=can_start_calls,
    )


@pytest.mark.xfail(
    strict=True,
    reason="Controller pre-checks can_start_ai_job before submit_job(), inverting higher-priority gate order",
)
def test_start_ai_separation_preserves_submit_job_precedence_and_cleans_task_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    ctx = _make_start_ai_controller(tmp_path, monkeypatch, resource_result=(False, "RAM不足"))
    try:
        ctx.invoke("2stem", "unknown_model_xyz", 10, True)
        assert ctx.can_start_calls["count"] == 0
        assert len(ctx.banners) == 1
        assert "未知模型 ID" in ctx.banners[0][0]
        assert list((tmp_path / "stems").iterdir()) == []
        assert ctx.badge_state["text"] == "AI: Blocked"
        assert ctx.progress_state["value"] == 0

        ctx.banners.clear()
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        ctx.ctrl.ai_job_manager._ai_python_executable = None
        ctx.invoke("2stem", "mdx_low_vram_2stem", 10, True)
        assert ctx.can_start_calls["count"] == 0
        assert len(ctx.banners) == 1
        assert ".venv-ai" in ctx.banners[0][0]
        assert list((tmp_path / "stems").iterdir()) == []
    finally:
        ctx.cleanup()


@pytest.mark.xfail(
    strict=True,
    reason="Controller calls can_start_ai_job once before submit_job(), duplicating resource gate sampling",
)
def test_start_ai_separation_calls_resource_gate_once_and_cleans_up_on_reject(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai.job_manager as jm

    ctx = _make_start_ai_controller(tmp_path, monkeypatch, resource_result=(True, ""))
    try:
        def _bad_wav(*_args: Any, **_kwargs: Any) -> Any:
            raise ValueError("bad wav header")

        monkeypatch.setattr(jm, "inspect_wav_header", _bad_wav)
        ctx.invoke("2stem", "mdx_low_vram_2stem", 10, False)
        assert ctx.can_start_calls["count"] == 1
        assert len(ctx.banners) == 1
        assert "bad wav header" in ctx.banners[0][0]
        assert list((tmp_path / "stems").iterdir()) == []
        assert ctx.badge_state["text"] == "AI: Blocked"
        assert ctx.progress_state["value"] == 0
    finally:
        ctx.cleanup()

    ctx2 = _make_start_ai_controller(tmp_path / "reject", monkeypatch, resource_result=(False, "RAM < 3072 MiB"))
    try:
        ctx2.invoke("2stem", "mdx_low_vram_2stem", 10, False)
        assert ctx2.can_start_calls["count"] == 1
        assert len(ctx2.banners) == 1
        assert "RAM < 3072 MiB" in ctx2.banners[0][0]
        assert list((tmp_path / "reject" / "stems").iterdir()) == []
        assert ctx2.badge_state["text"] == "AI: Blocked"
        assert ctx2.progress_state["value"] == 0
    finally:
        ctx2.cleanup()