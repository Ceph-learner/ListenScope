"""Shared-memory transport for large float32 PCM chunks (live separator IPC)."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Optional

logger = logging.getLogger(__name__)

import numpy as np
from multiprocessing import shared_memory

_REGISTRY_LOCK = threading.Lock()
_REGISTRY: dict[str, Optional[PcmSharedBuffer]] = {}


def register(name: str, buf: Optional[PcmSharedBuffer] = None) -> None:
    with _REGISTRY_LOCK:
        if buf is not None or name not in _REGISTRY:
            _REGISTRY[name] = buf


def release_name(name: str) -> None:
    """Drop from registry (if present), close owned handle, and unlink (idempotent)."""
    with _REGISTRY_LOCK:
        buf = _REGISTRY.pop(name, None)
    if buf is not None:
        buf.close(unlink=True)
    else:
        _unlink_quiet(name)


def release_all() -> None:
    with _REGISTRY_LOCK:
        entries = list(_REGISTRY.items())
        _REGISTRY.clear()
    for name, buf in entries:
        if buf is not None:
            buf.close(unlink=True)
        else:
            _unlink_quiet(name)


def registered_names() -> frozenset[str]:
    with _REGISTRY_LOCK:
        return frozenset(_REGISTRY.keys())


def _unlink_quiet(name: str) -> None:
    try:
        shm = shared_memory.SharedMemory(name=name)
    except FileNotFoundError:
        return
    except Exception:
        logger.debug("pcm_transport: attach for unlink failed (name=%s)", name, exc_info=True)
        return
    try:
        shm.close()
    except FileNotFoundError:
        pass
    except Exception:
        logger.debug("pcm_transport: close before unlink failed (name=%s)", name, exc_info=True)
    try:
        shm.unlink()
    except FileNotFoundError:
        pass
    except Exception:
        logger.debug("pcm_transport: unlink failed (name=%s)", name, exc_info=True)


def chunk_control_from_array(seq: int, array: np.ndarray) -> tuple[dict[str, Any], PcmSharedBuffer]:
    """Build a small JSON control dict and owning buffer for one input chunk."""
    buf = PcmSharedBuffer(array)
    register(buf.name, buf)
    ctrl = {
        "type": "chunk",
        "seq": int(seq),
        "shape": list(array.shape),
        "dtype": "float32",
        "shm": buf.name,
        "nbytes": buf.nbytes,
    }
    return ctrl, buf


def read_chunk_control(control: dict[str, Any]) -> np.ndarray:
    """Attach as reader, copy float32 PCM, close without unlink."""
    name = str(control["shm"])
    shape = tuple(int(x) for x in control["shape"])
    nbytes = int(control["nbytes"])
    buf = PcmSharedBuffer.attach(name, shape, nbytes)
    try:
        return buf.copy_array()
    finally:
        buf.close(unlink=False)


def stem_reply_control(
    seq: int,
    vocals: np.ndarray,
    instrumental: np.ndarray,
    infer_sec: float,
) -> tuple[dict[str, Any], PcmSharedBuffer, PcmSharedBuffer]:
    voc = PcmSharedBuffer(np.ascontiguousarray(vocals, dtype=np.float32))
    inst = PcmSharedBuffer(np.ascontiguousarray(instrumental, dtype=np.float32))
    ctrl: dict[str, Any] = {
        "type": "chunk",
        "seq": int(seq),
        "shape": list(voc.shape),
        "dtype": "float32",
        "infer_sec": float(infer_sec),
        "vocals_shm": voc.name,
        "vocals_nbytes": voc.nbytes,
        "instrumental_shm": inst.name,
        "instrumental_nbytes": inst.nbytes,
    }
    return ctrl, voc, inst


def read_stem_reply(control: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, int, float]:
    seq = int(control["seq"])
    shape = tuple(int(x) for x in control["shape"])
    infer_sec = float(control.get("infer_sec", 0.0))
    voc = _read_named_segment(str(control["vocals_shm"]), shape, int(control["vocals_nbytes"]))
    inst = _read_named_segment(str(control["instrumental_shm"]), shape, int(control["instrumental_nbytes"]))
    # Parent unlinks worker-created segments after copy.
    release_name(str(control["vocals_shm"]))
    release_name(str(control["instrumental_shm"]))
    return voc, inst, seq, infer_sec


def _read_named_segment(name: str, shape: tuple[int, ...], nbytes: int) -> np.ndarray:
    buf = PcmSharedBuffer.attach(name, shape, nbytes)
    try:
        return buf.copy_array()
    finally:
        buf.close(unlink=False)


def control_json_size(control: dict[str, Any]) -> int:
    return len(json.dumps(control, separators=(",", ":")).encode("utf-8"))


class PcmSharedBuffer:
    """Owns or attaches to one float32 C-contiguous PCM segment in shared memory."""

    def __init__(self, array: np.ndarray) -> None:
        arr = np.ascontiguousarray(array, dtype=np.float32)
        self._shape = tuple(int(x) for x in arr.shape)
        self._nbytes = int(arr.nbytes)
        self._owner = True
        self._closed = False
        self._close_lock = threading.Lock()
        self._shm = shared_memory.SharedMemory(create=True, size=self._nbytes)
        self._name = self._shm.name
        dst = np.ndarray(self._shape, dtype=np.float32, buffer=self._shm.buf)
        np.copyto(dst, arr)

    @classmethod
    def attach(cls, name: str, shape: tuple[int, ...], nbytes: int) -> PcmSharedBuffer:
        inst = cls.__new__(cls)
        inst._shape = tuple(int(x) for x in shape)
        inst._nbytes = int(nbytes)
        inst._owner = False
        inst._closed = False
        inst._close_lock = threading.Lock()
        inst._shm = shared_memory.SharedMemory(name=name)
        inst._name = name
        return inst

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def name(self) -> str:
        return self._name

    @property
    def shape(self) -> tuple[int, ...]:
        return self._shape

    @property
    def nbytes(self) -> int:
        return self._nbytes

    def copy_array(self) -> np.ndarray:
        src = np.ndarray(self._shape, dtype=np.float32, buffer=self._shm.buf)
        return np.array(src, copy=True)

    def close(self, *, unlink: Optional[bool] = None) -> None:
        with self._close_lock:
            if unlink is None:
                unlink = self._owner
            if not self._closed:
                self._closed = True
                try:
                    self._shm.close()
                except FileNotFoundError:
                    pass
                except Exception:
                    logger.debug("pcm_transport: buffer close failed (name=%s)", self._name, exc_info=True)
            if unlink:
                try:
                    self._shm.unlink()
                except FileNotFoundError:
                    pass
                except Exception:
                    logger.debug("pcm_transport: buffer unlink failed (name=%s)", self._name, exc_info=True)
                with _REGISTRY_LOCK:
                    _REGISTRY.pop(self._name, None)