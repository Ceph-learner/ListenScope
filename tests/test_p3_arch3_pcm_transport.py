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