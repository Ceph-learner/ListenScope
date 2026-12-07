"""Issue #152: graceful stop and shutdown timeout handling for live external workers."""

from __future__ import annotations

import json
import sys
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from ai.resource_guard import release_torch_and_memory
from audio.ring_buffer import FixedRingBuffer
from core.config import AIConfig, AudioConfig, ResourceLimits
from core.pcm_transport import PcmSharedBuffer, register, registered_names, release_all
from core.resource_manager import ResourceManager, SimulationOverrides
import streaming.live_separator as ls
from streaming.live_separator import ExperimentalLiveSeparator


class _StdinWriteSpy:
    """Proxy proc.stdin while recording serialized control lines written to it."""

    def __init__(self, wrapped: Any, sink: list[str]) -> None:
        self._wrapped = wrapped
        self._sink = sink

    def write(self, data: str) -> int:
        self._sink.append(data)
        return self._wrapped.write(data)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)


def test_external_worker_graceful_stop_sends_stop_control_and_avoids_terminate_during_slow_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rm = ResourceManager(ResourceLimits())
    rm.set_simulation_overrides(SimulationOverrides(system_ram_available_mb=12000.0, main_ram_mb=256.0))
    rb = FixedRingBuffer(AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=10))
    sep = ExperimentalLiveSeparator(
        rb,
        rm,
        ai_config=AIConfig(live_chunk_seconds=1.0, live_overlap_seconds=0.2, live_max_buffer_seconds=4.0),
        ai_python_executable=sys.executable,
    )
    monkeypatch.setattr(sep, "_uses_external_python", lambda: True)

    captured: dict[str, Any] = {
        "stdin_writes": [],
        "terminated": False,
        "killed": False,
        "proc": None,
    }
    orig_popen = ls.popen_external_python

    def _spy_popen(*args: Any, **kwargs: Any):
        proc = orig_popen(*args, **kwargs)
        if proc.stdin is not None:
            proc.stdin = _StdinWriteSpy(proc.stdin, captured["stdin_writes"])
        orig_terminate = proc.terminate
        orig_kill = proc.kill

        def _spy_terminate() -> None:
            captured["terminated"] = True
            orig_terminate()

        def _spy_kill() -> None:
            captured["killed"] = True
            orig_kill()

        proc.terminate = _spy_terminate  # type: ignore[method-assign]
        proc.kill = _spy_kill  # type: ignore[method-assign]
        captured["proc"] = proc
        return proc

    monkeypatch.setattr(ls, "popen_external_python", _spy_popen)

    try:
        ok, msg = sep.start(
            model_id="mdx_low_vram_2stem",
            use_gpu=False,
            use_mock_backend=True,
            simulate_delay_sec=0.65,
            skip_benchmark=True,
        )
        assert ok is True, msg

        t = np.arange(48000 * 4, dtype=np.float32) / 48000.0
        tone = (0.3 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
        rb.write(np.column_stack([tone, tone]))
        time.sleep(0.25)

        sep.stop()

        raw_written = "".join(captured["stdin_writes"])
        parsed_types: list[str] = []
        for line in raw_written.splitlines():
            text = line.strip()
            if not text:
                continue
            try:
                parsed_types.append(str(json.loads(text).get("type", "")))
            except Exception:
                continue

        proc = captured["proc"]
        assert proc is not None
        assert "stop" in parsed_types, f"Expected stop control message in stdin, got: {parsed_types}"
        assert captured["terminated"] is False
        assert captured["killed"] is False
        assert proc.returncode == 0
        assert getattr(sep, "last_worker_exitcode", None) == 0
        assert getattr(sep, "last_worker_terminated_forcibly", True) is False
        assert not registered_names()
    finally:
        sep.stop()
        release_all()
        rm.close()


def test_release_torch_and_memory_does_not_cold_import_torch(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    for mod_name in [k for k in list(sys.modules) if k == "torch" or k.startswith("torch.")]:
        monkeypatch.delitem(sys.modules, mod_name, raising=False)

    attempted: list[str] = []
    orig_import = builtins.__import__

    def _spy_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "torch" or name.startswith("torch."):
            attempted.append(name)
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _spy_import)
    release_torch_and_memory()
    assert not attempted, f"Unexpected cold import(s) during release_torch_and_memory(): {attempted}"


def test_release_torch_and_memory_clears_cuda_when_torch_already_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    fake_cuda = SimpleNamespace(
        is_available=lambda: True,
        empty_cache=lambda: calls.append("empty_cache"),
        ipc_collect=lambda: calls.append("ipc_collect"),
    )
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=fake_cuda))
    release_torch_and_memory()
    assert calls == ["empty_cache", "ipc_collect"]


def test_external_worker_cleanup_terminates_truly_hung_worker_and_cleans_shm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    rm = ResourceManager(ResourceLimits())
    rm.set_simulation_overrides(SimulationOverrides(system_ram_available_mb=12000.0, main_ram_mb=256.0))
    rb = FixedRingBuffer(AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=10))
    sep = ExperimentalLiveSeparator(rb, rm, ai_python_executable=sys.executable)
    monkeypatch.setattr(sep, "_uses_external_python", lambda: True)

    orig_popen = ls.popen_external_python
    hung_code = (
        "import json, time; "
        "print(json.dumps({'type': 'ready'}), flush=True); "
        "time.sleep(30)"
    )

    def _hung_popen(_cmd: list[str], **kwargs: Any):
        return orig_popen([sys.executable, "-c", hung_code], **kwargs)

    monkeypatch.setattr(ls, "popen_external_python", _hung_popen)
    shm_buf = PcmSharedBuffer(np.zeros((64, 2), dtype=np.float32))
    register(shm_buf.name)
    shm_buf.close(unlink=False)

    try:
        ok, msg = sep.start(
            model_id="mdx_low_vram_2stem",
            use_gpu=False,
            use_mock_backend=True,
            skip_benchmark=True,
        )
        assert ok is True, msg
        t = np.arange(48000 * 4, dtype=np.float32) / 48000.0
        tone = np.column_stack([np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)] * 2)
        rb.write(tone)
        time.sleep(0.1)

        sep.stop(graceful_timeout=0.2)
        assert sep.last_worker_terminated_forcibly is True
        assert sep.last_worker_exitcode is not None and sep.last_worker_exitcode != 0
        assert not registered_names()
    except subprocess.TimeoutExpired:
        pytest.fail("stop() should have terminated hung worker before raising TimeoutExpired")
    finally:
        sep.stop(graceful_timeout=0.2)
        release_all()
        rm.close()


def test_cleanup_worker_only_drains_final_reply_before_closing_stdout_and_releases_shm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _FakePipe:
        def __init__(self, name: str) -> None:
            self._name = name
            self.closed = False

        def write(self, _data: str) -> int:
            events.append(f"{self._name}_write")
            return len(_data)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            if not self.closed:
                self.closed = True
                events.append(f"{self._name}_close")

    class _FakeSubproc:
        def __init__(self) -> None:
            self.stdin = _FakePipe("stdin")
            self.stdout = _FakePipe("stdout")
            self.stderr = _FakePipe("stderr")
            self._alive = True

        def poll(self):
            return None if self._alive else 0

        def wait(self, timeout: float = 3.0) -> int:
            events.append(f"subproc_wait_{timeout:.1f}")
            self._alive = False
            return 0

    class _FakeThread:
        def __init__(self, label: str) -> None:
            self._label = label

        def is_alive(self) -> bool:
            return True

        def join(self, timeout: float = 0.5) -> None:
            events.append(self._label)

    monkeypatch.setattr(ls, "release_all", lambda: events.append("release_all"))

    rm = ResourceManager(ResourceLimits())
    rb = FixedRingBuffer(AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=10))
    sep = ExperimentalLiveSeparator(rb, rm)
    try:
        sep._subproc = _FakeSubproc()  # type: ignore[assignment]
        sep._subproc_writer_thread = _FakeThread("writer_join")  # type: ignore[assignment]
        sep._subproc_reader_thread = _FakeThread("reader_join")  # type: ignore[assignment]
        sep._subproc_stderr_thread = _FakeThread("stderr_join")  # type: ignore[assignment]

        sep._cleanup_worker_only()

        assert sep.last_worker_exitcode == 0
        assert sep.last_worker_terminated_forcibly is False
        assert events.index("writer_join") < events.index("subproc_wait_3.0")
        assert events.index("subproc_wait_3.0") < events.index("reader_join")
        assert events.index("reader_join") < events.index("stdout_close")
        assert events.index("stderr_join") < events.index("stderr_close")
        assert events.index("stdout_close") < events.index("release_all")
    finally:
        rm.close()
