"""P3-ARCH-3: shared-memory PCM transport for live separator IPC."""

from __future__ import annotations

import time
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np
import pytest

from core.pcm_transport import (
    PcmSharedBuffer,
    chunk_control_from_array,
    control_json_size,
    read_stem_reply,
    registered_names,
    release_all,
    release_name,
    register,
)
from core.pcm_transport import read_chunk_control


def test_pcm_round_trip_control_json_compact() -> None:
    arr = np.linspace(-0.5, 0.5, 48000 * 2, dtype=np.float32).reshape(48000, 2)
    raw_nbytes = arr.nbytes
    ctrl, owner = chunk_control_from_array(7, arr)
    assert "pcm_b64" not in ctrl
    assert ctrl["shm"] and ctrl["nbytes"] == raw_nbytes
    payload_bytes = control_json_size(ctrl)
    assert payload_bytes < raw_nbytes // 2
    assert payload_bytes < raw_nbytes * 0.2

    copy = read_chunk_control(ctrl)
    np.testing.assert_array_equal(copy, arr)
    owner.close(unlink=True)
    release_name(owner.name)


def test_owner_close_unlinks_second_attach_fails() -> None:
    arr = np.zeros((128, 2), dtype=np.float32)
    owner = PcmSharedBuffer(arr)
    name = owner.name
    register(name)
    reader = PcmSharedBuffer.attach(name, owner.shape, owner.nbytes)
    reader.close(unlink=False)
    owner.close(unlink=True)
    release_name(name)
    with pytest.raises(FileNotFoundError):
        shared_memory.SharedMemory(name=name)


def test_release_all_after_worker_exit_without_unlink() -> None:
    arr = np.ones((64, 2), dtype=np.float32)
    owner = PcmSharedBuffer(arr)
    name = owner.name
    register(name)
    owner.close(unlink=False)

    assert name in registered_names()
    release_all()
    assert not registered_names()
    with pytest.raises(FileNotFoundError):
        shared_memory.SharedMemory(name=name)


def test_ai_job_manager_emergency_stop_clears_pcm_registry(tmp_path: Path) -> None:
    from core.logging import PerformanceLogger
    from core.models import AIJobRequest
    from core.resource_manager import ResourceManager
    from ai.job_manager import AIJobManager

    import wave

    wav_path = tmp_path / "estop_pcm.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(b"\x00\x00" * 48000)

    arr = np.zeros((2048, 2), dtype=np.float32)
    buf = PcmSharedBuffer(arr)
    register(buf.name)
    buf.close(unlink=False)
    assert buf.name in registered_names()

    rm = ResourceManager()
    mgr = AIJobManager(rm, performance_logger=PerformanceLogger(log_dir=tmp_path / "perf"))
    try:
        out_dir = tmp_path / "out"
        req = AIJobRequest(
            task_id="pcm_registry_estop",
            input_wav_path=str(wav_path),
            output_dir=str(out_dir),
            stem_mode="2stem",
            model_id="mdx_low_vram_2stem",
            use_gpu=False,
            chunk_seconds=2.0,
            simulate_delay_sec=0.35,
            use_mock_backend=True,
        )
        ok, _ = mgr.submit_job(req)
        assert ok
        time.sleep(0.2)
        mgr.emergency_stop("registry cleanup test")
        assert not registered_names()
    finally:
        release_all()
        mgr.shutdown()
        rm.close()


def test_stem_reply_parent_unlinks_worker_segments() -> None:
    from core.pcm_transport import stem_reply_control

    voc = np.full((32, 2), 0.25, dtype=np.float32)
    inst = np.full((32, 2), 0.1, dtype=np.float32)
    ctrl, voc_buf, inst_buf = stem_reply_control(3, voc, inst, 0.05)
    assert "vocals_shm" in ctrl
    # The creator handle must stay open until the parent copies. Windows
    # destroys the name when the last handle closes, even without unlink.
    v2, i2, seq, infer = read_stem_reply(ctrl)
    voc_buf.close(unlink=False)
    inst_buf.close(unlink=False)
    assert seq == 3
    assert infer == pytest.approx(0.05)
    np.testing.assert_array_equal(v2, voc)
    np.testing.assert_array_equal(i2, inst)
    with pytest.raises(FileNotFoundError):
        shared_memory.SharedMemory(name=str(ctrl["vocals_shm"]))


@pytest.mark.xfail(
    strict=True,
    reason="release_name/release_all currently unlink by name without closing the creator handle",
)
def test_release_name_and_release_all_close_owned_creator_handle() -> None:
    arr = np.ones((64, 2), dtype=np.float32)
    ctrl1, owner1 = chunk_control_from_array(1, arr)
    ctrl2, owner2 = chunk_control_from_array(2, arr)
    try:
        release_name(str(ctrl1["shm"]))
        assert owner1._shm._buf is None
        assert owner1._shm._mmap is None
        with pytest.raises(FileNotFoundError):
            shared_memory.SharedMemory(name=str(ctrl1["shm"]))

        release_all()
        assert owner2._shm._buf is None
        assert owner2._shm._mmap is None
        with pytest.raises(FileNotFoundError):
            shared_memory.SharedMemory(name=str(ctrl2["shm"]))
    finally:
        owner1.close(unlink=True)
        owner2.close(unlink=True)


@pytest.mark.xfail(
    strict=True,
    reason="live_separator._write_stdin retains _buf without explicitly closing on reply",
)
def test_live_separator_closes_input_creator_buffer_on_reply_before_next_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json
    import queue
    import threading
    import streaming.live_separator as ls
    from audio.ring_buffer import FixedRingBuffer
    from core.config import AudioConfig
    from core.pcm_transport import stem_reply_control
    from core.resource_manager import ResourceManager
    from streaming.live_separator import ExperimentalLiveSeparator

    class _QueueTextStream:
        def __init__(self, on_write=None) -> None:
            self._q: queue.Queue[Optional[str]] = queue.Queue()
            self._closed = False
            self._on_write = on_write

        def write(self, data: str) -> int:
            if self._on_write is not None:
                self._on_write(data)
            else:
                self._q.put(data)
            return len(data)

        def flush(self) -> None:
            pass

        def push_line(self, line: str) -> None:
            self._q.put(line)

        def close(self) -> None:
            if not self._closed:
                self._closed = True
                self._q.put(None)

        def __iter__(self):
            return self

        def __next__(self) -> str:
            item = self._q.get()
            if item is None:
                raise StopIteration
            return item

    created_bufs: list[PcmSharedBuffer] = []
    reply_bufs: list[PcmSharedBuffer] = []
    orig_chunk = ls.chunk_control_from_array

    def _capture_chunk(seq: int, array: np.ndarray):
        ctrl, buf = orig_chunk(seq, array)
        created_bufs.append(buf)
        return ctrl, buf

    monkeypatch.setattr(ls, "chunk_control_from_array", _capture_chunk)

    rm = ResourceManager()
    rb = FixedRingBuffer(AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=10))
    sep = ExperimentalLiveSeparator(rb, rm, ai_python_executable="fake-ai-python")

    in_queue: queue.Queue[Optional[str]] = queue.Queue()
    stdout_stream = _QueueTextStream()
    stderr_stream = _QueueTextStream()
    stop_worker = threading.Event()
    alive = {"flag": True}

    def _stdin_write(data: str) -> None:
        in_queue.put(data)

    stdin_stream = _QueueTextStream(on_write=_stdin_write)

    def _worker_sim() -> None:
        stdout_stream.push_line(json.dumps({"type": "ready"}) + "\n")
        while not stop_worker.is_set():
            try:
                line = in_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None:
                break
            req = json.loads(line.strip())
            if req.get("type") == "stop":
                break
            if req.get("type") == "chunk":
                pcm = read_chunk_control(req)
                ctrl, voc_buf, inst_buf = stem_reply_control(int(req["seq"]), pcm, pcm, 0.01)
                reply_bufs.extend((voc_buf, inst_buf))
                stdout_stream.push_line(json.dumps(ctrl) + "\n")
        alive["flag"] = False
        stdout_stream.close()
        stderr_stream.close()

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = stdin_stream
            self.stdout = stdout_stream
            self.stderr = stderr_stream
            self.pid = 42424

        def poll(self):
            return None if alive["flag"] else 0

        def wait(self, timeout: float = 1.0) -> int:
            stop_worker.set()
            in_queue.put(None)
            return 0

        def terminate(self) -> None:
            stop_worker.set()
            in_queue.put(None)

        def kill(self) -> None:
            stop_worker.set()
            in_queue.put(None)

    worker_thread = threading.Thread(target=_worker_sim, daemon=True)

    def _fake_popen(*_args, **_kwargs):
        worker_thread.start()
        return _FakeProc()

    monkeypatch.setattr(ls, "popen_external_python", _fake_popen)

    try:
        with sep._lock:
            req_q, res_q, _pid = sep._launch_external_worker_locked(
                model_id="mdx_low_vram_2stem",
                use_gpu=False,
                use_mock_backend=True,
                simulate_delay_sec=0.0,
            )
        ready_msg = res_q.get(timeout=5.0)
        assert ready_msg["type"] == "ready"

        chunk = np.full((256, 2), 0.25, dtype=np.float32)
        req_q.put((0, chunk.tobytes(), chunk.shape))
        reply_msg = res_q.get(timeout=5.0)
        assert reply_msg["type"] == "chunk" and reply_msg["seq"] == 0

        # Worker stays alive and no second chunk is sent; the creator handle
        # for chunk 0 must already be closed without waiting for overwrite/GC.
        assert len(created_bufs) == 1
        assert created_bufs[0]._shm._buf is None
        assert created_bufs[0]._shm._mmap is None
        assert created_bufs[0].name not in registered_names()
    finally:
        stop_worker.set()
        in_queue.put(None)
        sep._cleanup_worker_only()
        worker_thread.join(timeout=2.0)
        for b in created_bufs:
            b.close(unlink=True)
        for b in reply_bufs:
            b.close(unlink=True)
        release_all()
        rm.close()


@pytest.mark.xfail(
    strict=True,
    reason="_cleanup_worker_only calls release_all() before terminating worker and joining IPC threads",
)
def test_cleanup_worker_only_releases_shm_after_subproc_kill_and_thread_join(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    import streaming.live_separator as ls
    from audio.ring_buffer import FixedRingBuffer
    from core.config import AudioConfig
    from core.resource_manager import ResourceManager
    from streaming.live_separator import ExperimentalLiveSeparator

    events: list[str] = []

    class _FakeSubproc:
        def __init__(self) -> None:
            self._terminated = False
            self._waits = 0

        def poll(self):
            return 0 if self._terminated else None

        def wait(self, timeout: float = 0.5) -> int:
            self._waits += 1
            if self._waits == 1 and not self._terminated:
                raise subprocess.TimeoutExpired("worker", timeout)
            events.append("subproc_wait")
            return 0

        def terminate(self) -> None:
            self._terminated = True
            events.append("subproc_terminate")

    class _FakeThread:
        def __init__(self, label: str) -> None:
            self._label = label

        def is_alive(self) -> bool:
            return True

        def join(self, timeout: float = 0.4) -> None:
            events.append(self._label)

    monkeypatch.setattr(ls, "release_all", lambda: events.append("release_all"))

    rm = ResourceManager()
    rb = FixedRingBuffer(AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=10))
    sep = ExperimentalLiveSeparator(rb, rm)
    try:
        sep._subproc = _FakeSubproc()  # type: ignore[assignment]
        sep._subproc_writer_thread = _FakeThread("writer_join")  # type: ignore[assignment]
        sep._subproc_reader_thread = _FakeThread("reader_join")  # type: ignore[assignment]
        sep._subproc_stderr_thread = _FakeThread("stderr_join")  # type: ignore[assignment]

        sep._cleanup_worker_only()

        assert "release_all" in events
        r_idx = events.index("release_all")
        assert r_idx > events.index("subproc_terminate")
        assert r_idx > events.index("writer_join")
        assert r_idx > events.index("reader_join")
        assert r_idx > events.index("stderr_join")
    finally:
        rm.close()