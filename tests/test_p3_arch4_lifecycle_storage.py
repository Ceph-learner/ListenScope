"""Issue #74: background thread lifecycle and storage janitor."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from core.storage_janitor import StorageJanitor
from core.worker_lifecycle import BackgroundThreadLifecycle


def test_lifecycle_old_stop_event_set_on_restart() -> None:
    seen: list[tuple[int, threading.Event]] = []
    started = threading.Event()

    def _blocker(bound_ev: threading.Event) -> None:
        seen.append((lc.generation, bound_ev))
        started.set()
        bound_ev.wait(timeout=5.0)

    lc = BackgroundThreadLifecycle()
    lc.begin_run(_blocker, name="Test-Blocker-1")
    assert started.wait(timeout=2.0)
    old_ev = seen[0][1]
    old_gen = seen[0][0]

    lc.begin_run(lambda ev: seen.append((lc.generation, ev)), name="Test-Blocker-2")
    time.sleep(0.05)
    assert old_ev.is_set()
    assert lc.stop_event is not old_ev
    assert not lc.stop_event.is_set()
    assert lc.generation > old_gen


def test_lifecycle_bound_event_seen_after_second_begin_run() -> None:
    """Thread must use its bound event, not lifecycle.stop_event after a second begin_run."""
    lc = BackgroundThreadLifecycle()
    first_ready = threading.Event()
    second_started = threading.Event()
    observed: dict[str, object] = {}

    def first_run(bound_ev: threading.Event) -> None:
        first_ready.set()
        assert second_started.wait(timeout=2.0)
        observed["is_set"] = bound_ev.is_set()
        observed["not_current"] = bound_ev is not lc.stop_event

    lc.begin_run(first_run, name="Test-Bound-1")
    assert first_ready.wait(timeout=2.0)

    def second_run(_bound_ev: threading.Event) -> None:
        second_started.set()

    lc.begin_run(second_run, name="Test-Bound-2")
    assert second_started.wait(timeout=2.0)
    deadline = time.monotonic() + 2.0
    while "is_set" not in observed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert observed.get("is_set") is True
    assert observed.get("not_current") is True


def test_join_async_does_not_block_caller() -> None:
    lc = BackgroundThreadLifecycle()

    def _slow(stop_event: threading.Event) -> None:
        stop_event.wait(timeout=1.0)

    lc.begin_run(_slow, name="Test-SlowJoin")
    time.sleep(0.02)
    t0 = time.monotonic()
    lc.join_async(timeout=2.0)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.25
    lc.stop(timeout=2.0)

    def _finisher(_stop_event: threading.Event) -> None:
        pass

    lc.begin_run(_finisher, name="Test-JoinWait")
    lc.join_async(timeout=2.0)
    time.sleep(0.3)


def test_janitor_stems_exports_and_perf(tmp_path: Path) -> None:
    now = time.time()
    stems = tmp_path / "stems"
    exports = tmp_path / "exports"
    perf = tmp_path / "logs" / "performance"
    stems.mkdir(parents=True)
    exports.mkdir(parents=True)
    perf.mkdir(parents=True)

    old_big = stems / "job_old"
    old_big.mkdir()
    with open(old_big / "payload.bin", "wb") as sparse:
        sparse.seek(2 * 1024**3 - 1)
        sparse.write(b"\0")
    old_time = now - 7200

    os.utime(old_big, (old_time, old_time))

    newest = stems / "job_new"
    newest.mkdir()
    (newest / "keep.bin").write_bytes(b"y" * (512 * 1024))
    os.utime(newest, (now - 30, now - 30))

    fresh_export = exports / "fresh.wav"
    fresh_export.write_bytes(b"z" * 1024)
    os.utime(fresh_export, (now - 10, now - 10))

    stem_report = StorageJanitor.sweep_stems(stems, now=now)
    assert stem_report.dirs_removed >= 1
    assert not old_big.exists()
    assert newest.exists()
    assert fresh_export.exists()

    export_report = StorageJanitor.sweep_exports(exports, now=now)
    assert fresh_export.exists()
    assert export_report.files_removed == 0

    old_perf = perf / "ai_perf_20250101.jsonl"
    old_perf.write_text('{"task_id":"old"}\n' * 2000)
    new_perf = perf / f"ai_perf_{time.strftime('%Y%m%d')}.jsonl"
    new_perf.write_text('{"task_id":"new"}\n')

    for month in range(2, 18):
        p = perf / f"ai_perf_2025{month:02d}01.jsonl"
        p.write_text("{}\n")

    perf_report = StorageJanitor.sweep_perf_logs(perf)
    assert perf_report.files_removed >= 1
    assert not old_perf.exists()
    assert new_perf.exists()


def test_janitor_keeps_oversized_newest_perf_file(tmp_path: Path) -> None:
    perf = tmp_path / "logs" / "performance"
    perf.mkdir(parents=True)
    newest = perf / f"ai_perf_{time.strftime('%Y%m%d')}.jsonl"
    with open(newest, "wb") as huge:
        huge.seek(33 * 1024**2)
        huge.write(b"\0")
    report = StorageJanitor.sweep_perf_logs(perf)
    assert newest.exists()
    assert report.files_removed == 0