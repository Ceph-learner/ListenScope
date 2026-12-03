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