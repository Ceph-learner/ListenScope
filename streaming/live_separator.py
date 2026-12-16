"""Phase 8 Experimental near-real-time 2-stem separator (disabled by default).

Strict safeguards:
- Default OFF; must be explicitly started by the user.
- 2-stem only (vocals + instrumental), default low-VRAM MDX model.
- Inference runs inside a dedicated isolated subprocess (`spawn` OR external `.venv-ai`).
- Strictly bounded input lag and bounded output ring buffer (`live_max_buffer_seconds`).
- Automatically stops if ResourceManager enters Warning or Critical state, or if
  the worker fails, leaving CPU capture & spectrum untouched.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import asdict
import json
import logging
import multiprocessing
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Optional

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai.backend import build_separation_backend
from ai.models import MODEL_REGISTRY
from ai.resource_guard import release_torch_and_memory
from audio.ring_buffer import FixedRingBuffer
from core.config import AIConfig, AudioConfig, TargetHardwareSpec
from core.worker_lifecycle import BackgroundThreadLifecycle
from core.models import LiveSeparationMetrics, ResourceStatus
from core.paths import (
    check_ffmpeg_for_ai_separation,
    format_ffmpeg_missing_message,
    get_bundle_root,
    is_missing_ffmpeg_error,
    popen_external_python,
    prepend_ffmpeg_path_env,
    subprocess_no_window_kwargs,
)
from core.pcm_transport import (
    PcmSharedBuffer,
    chunk_control_from_array,
    read_chunk_control,
    read_stem_reply,
    release_all,
    stem_reply_control,
)
from core.resource_manager import ResourceManager
from core.system_probe import (
    _probe_gpus_nvml,
    _probe_gpus_nvidia_smi,
    _probe_onnxruntime,
    _probe_pytorch,
    evaluate_gpu_ai_readiness,
)

from .benchmark import LiveBenchmarkResult, benchmark_live_model, benchmark_live_model_isolated, live_frame_sizes
from .overlap_add import OverlapAddAccumulator

logger = logging.getLogger(__name__)


def _live_worker_entry(
    ai_cfg_dict: dict[str, Any],
    model_id: str,
    sample_rate: int,
    use_gpu: bool,
    use_mock_backend: bool,
    simulate_delay_sec: float,
    req_q: Any,
    res_q: Any,
    stop_ev: Any,
) -> None:
    """Subprocess running single 2-stem model continuously while live mode is enabled."""
    cfg = AIConfig(**ai_cfg_dict)
    backend = None
    try:
        if use_gpu and not use_mock_backend:
            gpus, _, _ = _probe_gpus_nvml()
            if not gpus:
                gpus, _, _ = _probe_gpus_nvidia_smi()
            ready, reason = evaluate_gpu_ai_readiness(
                gpus,
                _probe_pytorch(),
                _probe_onnxruntime(),
                target=TargetHardwareSpec(),
            )
            if not ready:
                res_q.put({"type": "error", "error": reason or "GPU AI 环境未就绪"})
                return

        backend = build_separation_backend(
            model_id,
            use_gpu=use_gpu,
            overlap=cfg.mdx_overlap,
            ai_config=cfg,
            use_mock_backend=use_mock_backend,
            simulate_delay_sec=simulate_delay_sec,
        )
        backend.load_model()
        res_q.put({"type": "ready"})

        while not stop_ev.is_set():
            try:
                item = req_q.get(timeout=0.08)
            except queue.Empty:
                continue
            if item is None:
                break
            seq, chunk_bytes, shape = item
            chunk = np.frombuffer(chunk_bytes, dtype=np.float32).reshape(shape)
            t0 = time.monotonic()
            stems = backend.separate_chunk(chunk, sample_rate)
            infer_sec = time.monotonic() - t0
            voc = np.asarray(stems["vocals"], dtype=np.float32)
            inst = np.asarray(stems["instrumental"], dtype=np.float32)
            try:
                res_q.put_nowait(
                    {
                        "type": "chunk",
                        "seq": seq,
                        "vocals": voc.tobytes(),
                        "instrumental": inst.tobytes(),
                        "shape": voc.shape,
                        "infer_sec": infer_sec,
                    }
                )
            except queue.Full:
                pass
    except Exception as exc:
        err_msg = format_ffmpeg_missing_message() if is_missing_ffmpeg_error(exc) else str(exc)
        try:
            res_q.put({"type": "error", "error": f"实时分轨 worker 异常: {err_msg}"})
        except Exception:
            logger.debug("Failed to enqueue live worker error", exc_info=True)
    finally:
        if backend is not None:
            try:
                backend.unload_model()
            except Exception:
                pass  # intentional cleanup: unload model in worker finally
            del backend
        release_torch_and_memory()


def _external_worker_cli(config_json: Path) -> int:
    """External `.venv-ai` live 2-stem worker: JSON control + shared-memory PCM over stdin/stdout."""
    sys.stdout.flush()
    sys.stderr.flush()
    ipc_fd = os.dup(1)
    os.dup2(2, 1)
    ipc_out = os.fdopen(ipc_fd, "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr

    def _send(obj: dict[str, Any]) -> None:
        print(json.dumps(obj), file=ipc_out, flush=True)

    backend = None
    held_stems: list[PcmSharedBuffer] = []

    def _drop_held_stems() -> None:
        while held_stems:
            buf = held_stems.pop()
            try:
                buf.close(unlink=False)
            except Exception:
                pass  # intentional cleanup: close worker-held stem shared memory

    try:
        cfg_payload = json.loads(config_json.read_text(encoding="utf-8"))
        ai_cfg = AIConfig(**(cfg_payload.get("ai_config") or {}))
        model_id = str(cfg_payload["model_id"])
        sample_rate = int(cfg_payload["sample_rate"])
        use_gpu = bool(cfg_payload.get("use_gpu", True))
        use_mock_backend = bool(cfg_payload.get("use_mock_backend", False))
        simulate_delay_sec = float(cfg_payload.get("simulate_delay_sec", 0.0))

        if use_gpu and not use_mock_backend:
            gpus, _, _ = _probe_gpus_nvml()
            if not gpus:
                gpus, _, _ = _probe_gpus_nvidia_smi()
            ready, reason = evaluate_gpu_ai_readiness(
                gpus,
                _probe_pytorch(),
                _probe_onnxruntime(),
                target=TargetHardwareSpec(),
            )
            if not ready:
                _send({"type": "error", "error": reason or "GPU AI 环境未就绪"})
                return 1

        backend = build_separation_backend(
            model_id,
            use_gpu=use_gpu,
            overlap=ai_cfg.mdx_overlap,
            ai_config=ai_cfg,
            use_mock_backend=use_mock_backend,
            simulate_delay_sec=simulate_delay_sec,
        )
        backend.load_model()
        _send({"type": "ready"})

        for line in sys.stdin:
            # Windows drops a named mapping when the last handle closes.
            # Close the previous reply only after the parent has moved on,
            # which happens after it has copied the segment.
            _drop_held_stems()
            text = line.strip()
            if not text:
                continue
            try:
                req = json.loads(text)
            except Exception:
                continue
            mtype = req.get("type")
            if mtype == "stop":
                break
            if mtype != "chunk":
                continue

            if "shm" not in req:
                continue
            try:
                chunk = read_chunk_control(req)
            except Exception:
                continue
            seq = int(req["seq"])
            t0 = time.monotonic()
            stems = backend.separate_chunk(chunk, sample_rate)
            infer_sec = time.monotonic() - t0
            voc = np.asarray(stems["vocals"], dtype=np.float32)
            inst = np.asarray(stems["instrumental"], dtype=np.float32)
            ctrl, voc_buf, inst_buf = stem_reply_control(seq, voc, inst, infer_sec)
            held_stems.extend((voc_buf, inst_buf))
            _send(ctrl)
        _drop_held_stems()
        return 0
    except Exception as exc:
        err_msg = format_ffmpeg_missing_message() if is_missing_ffmpeg_error(exc) else str(exc)
        _send({"type": "error", "error": f"实时分轨 worker 异常: {err_msg}"})
        return 1
    finally:
        _drop_held_stems()
        if backend is not None:
            try:
                backend.unload_model()
            except Exception:
                pass  # intentional cleanup: unload model in external worker finally
            del backend
        release_torch_and_memory()
        sys.stdout = ipc_out


class ExperimentalLiveSeparator:
    """Near-real-time 2-stem processor reading recent chunks from FixedRingBuffer."""

    _EXTERNAL_GRACEFUL_STOP_TIMEOUT_SEC = 3.0

    def __init__(
        self,
        ring_buffer: FixedRingBuffer,
        resource_manager: ResourceManager,
        *,
        ai_config: Optional[AIConfig] = None,
        audio_config: Optional[AudioConfig] = None,
        is_offline_job_busy_fn: Optional[Callable[[], bool]] = None,
        ai_python_executable: Optional[str | Path] = None,
    ) -> None:
        self.ring_buffer = ring_buffer
        self.resource_manager = resource_manager
        self.ai_config = ai_config or AIConfig()
        self.audio_config = audio_config or ring_buffer.audio_config
        self._is_offline_job_busy_fn = is_offline_job_busy_fn
        self.ai_python_executable = str(ai_python_executable) if ai_python_executable else None

        sr = self.audio_config.sample_rate
        ch = self.audio_config.channels
        self._chunk_frames, self._overlap_frames, self._hop_frames = live_frame_sizes(self.ai_config, sr)

        # Bounded output circular storage for assembled vocals & instrumental
        self._out_cap_frames = max(sr * 2, int(round(self.ai_config.live_max_buffer_seconds * sr)))
        self._out_vocals = np.zeros((self._out_cap_frames, ch), dtype=np.float32)
        self._out_inst = np.zeros((self._out_cap_frames, ch), dtype=np.float32)
        self._mix_scratch = np.empty((min(self._out_cap_frames, 4096), ch), dtype=np.float32)
        self._out_write_pos = 0
        self._out_available = 0
        self._output_primed = False
        self._output_overwritten_frames = 0
        self._playback_rebuffers = 0
        self._device_underflows = 0

        self._lock = threading.RLock()
        self._active = False
        self._starting = False
        self._cancel_start_requested = False
        self._stop_event = threading.Event()
        self._feed_lifecycle = BackgroundThreadLifecycle()
        self._feed_thread: Optional[threading.Thread] = None
        self._stream: Any = None
        self._output_stream_error: Optional[str] = None

        # Spawn multiprocessing worker handles
        self._proc: Optional[multiprocessing.Process] = None
        self._req_q: Any = None
        self._res_q: Any = None
        self._proc_stop_ev: Any = None

        # External AI venv Popen worker handles
        self._subproc: Optional[subprocess.Popen[str]] = None
        self._subproc_tmp: Optional[tempfile.TemporaryDirectory[str]] = None
        self._subproc_writer_thread: Optional[threading.Thread] = None
        self._subproc_reader_thread: Optional[threading.Thread] = None
        self._subproc_stderr_thread: Optional[threading.Thread] = None
        self._subproc_stderr_tail: deque[str] = deque(maxlen=30)
        self._worker_pid: Optional[int] = None
        self._last_worker_exitcode: Optional[int] = None
        self._last_worker_terminated_forcibly: bool = False

        self._model_id = "mdx_low_vram_2stem"
        self._last_read_abs_frame = 0
        self._dropped_chunks = 0
        self._latest_rtf = 0.0
        self._latest_latency_ms = 0.0
        self._vocals_gain = 1.0
        self._inst_gain = 1.0
        self._status_message = "实验功能已关闭 (默认关闭)"
        self._overlap_add = OverlapAddAccumulator(channels=ch, overlap_frames=self._overlap_frames)

    def _uses_external_python(self) -> bool:
        if not self.ai_python_executable:
            return False
        try:
            return Path(self.ai_python_executable).resolve() != Path(sys.executable).resolve()
        except Exception:
            return str(self.ai_python_executable).strip() != str(sys.executable).strip()

    def set_gains(self, vocals_gain: float, inst_gain: float) -> None:
        with self._lock:
            self._vocals_gain = max(0.0, min(1.5, float(vocals_gain)))
            self._inst_gain = max(0.0, min(1.5, float(inst_gain)))

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def is_starting(self) -> bool:
        with self._lock:
            return self._starting

    @property
    def output_stream_error(self) -> Optional[str]:
        with self._lock:
            return self._output_stream_error

    @property
    def last_worker_exitcode(self) -> Optional[int]:
        return self._last_worker_exitcode

    @property
    def last_worker_terminated_forcibly(self) -> bool:
        return self._last_worker_terminated_forcibly

    def latest_metrics(self) -> LiveSeparationMetrics:
        snap = self.resource_manager.sample()
        with self._lock:
            buf_sec = self._out_available / float(self.audio_config.sample_rate)
            status = self._status_message
            if self._starting and not self._active and not status:
                status = "正在运行基准测试 / 初始化..."
            return LiveSeparationMetrics(
                active=self._active,
                model_id=self._model_id,
                latency_ms=round(self._latest_latency_ms, 1),
                rtf=round(self._latest_rtf, 3),
                main_ram_mb=round(snap.main_ram_mb, 1),
                worker_ram_mb=round(snap.ai_worker_ram_mb, 1),
                vram_free_mb=round(snap.vram_free_mb, 1) if snap.vram_free_mb is not None else None,
                gpu_util_pct=snap.gpu_utilization_pct,
                buffer_seconds=round(buf_sec, 2),
                max_buffer_seconds=self.ai_config.live_max_buffer_seconds,
                dropped_chunks=self._dropped_chunks,
                status_message=status,
                playback_rebuffers=self._playback_rebuffers,
                device_underflows=self._device_underflows,
                output_overwritten_frames=self._output_overwritten_frames,
            )

    def run_benchmark(
        self,
        model_id: str = "mdx_low_vram_2stem",
        *,
        use_gpu: bool = True,
        use_mock_backend: bool = False,
        simulate_delay_sec: float = 0.0,
    ) -> LiveBenchmarkResult:
        if self._uses_external_python() or not use_mock_backend:
            return benchmark_live_model_isolated(
                model_id=model_id,
                ai_python_executable=self.ai_python_executable,
                use_gpu=use_gpu,
                use_mock_backend=use_mock_backend,
                simulate_delay_sec=simulate_delay_sec,
                ai_config=self.ai_config,
                audio_config=self.audio_config,
                cancel_event=self._stop_event,
            )
        return benchmark_live_model(
            model_id=model_id,
            use_gpu=use_gpu,
            use_mock_backend=use_mock_backend,
            simulate_delay_sec=simulate_delay_sec,
            ai_config=self.ai_config,
            audio_config=self.audio_config,
        )

    def _is_worker_alive(self) -> bool:
        if self._proc is not None:
            return self._proc.is_alive()
        if self._subproc is not None:
            return self._subproc.poll() is None
        return False

    def _worker_exitcode(self) -> Optional[int]:
        if self._proc is not None:
            return self._proc.exitcode
        if self._subproc is not None:
            return self._subproc.poll()
        return None

    def _launch_external_worker_locked(
        self,
        *,
        model_id: str,
        use_gpu: bool,
        use_mock_backend: bool,
        simulate_delay_sec: float,
    ) -> tuple[queue.Queue[Any], queue.Queue[dict[str, Any]], int]:
        assert self.ai_python_executable is not None
        bundle_root = get_bundle_root()
        tmp_dir = tempfile.TemporaryDirectory(prefix="ls_live_ipc_")
        cfg_path = Path(tmp_dir.name) / "live_config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "ai_config": asdict(self.ai_config),
                    "model_id": model_id,
                    "sample_rate": self.audio_config.sample_rate,
                    "use_gpu": use_gpu,
                    "use_mock_backend": use_mock_backend,
                    "simulate_delay_sec": simulate_delay_sec,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        env = prepend_ffmpeg_path_env(os.environ.copy())

        self._subproc_stderr_tail.clear()
        self._last_worker_exitcode = None
        self._last_worker_terminated_forcibly = False
        proc = popen_external_python(
            [
                self.ai_python_executable,
                "-m",
                "streaming.live_separator",
                "--worker",
                "--config-json",
                str(cfg_path),
            ],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **subprocess_no_window_kwargs(),
        )
        req_q: queue.Queue[Any] = queue.Queue(maxsize=2)
        res_q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=4)
        run_stop = self._stop_event
        pending_inputs_lock = threading.Lock()
        pending_inputs: dict[int, PcmSharedBuffer] = {}
        # Parent must finish copying a stem reply before the next stdin line,
        # or the worker would close that mapping while Windows still needs it.
        stem_reply_copied = threading.Event()
        stem_reply_copied.set()

        def _wait_stem_reply_copied() -> bool:
            while not stem_reply_copied.is_set():
                if run_stop.is_set() or proc.poll() is not None:
                    return False
                stem_reply_copied.wait(timeout=0.05)
            return True

        def _write_stdin() -> None:
            pipe = proc.stdin
            if pipe is None:
                return
            sent_stop = False
            try:
                while not run_stop.is_set() and proc.poll() is None:
                    try:
                        item = req_q.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if not _wait_stem_reply_copied():
                        break
                    if item is None:
                        pipe.write(json.dumps({"type": "stop"}) + "\n")
                        pipe.flush()
                        sent_stop = True
                        break
                    seq, chunk_bytes, shape = item
                    pcm = np.frombuffer(chunk_bytes, dtype=np.float32).reshape(shape)
                    ctrl, buf = chunk_control_from_array(int(seq), pcm)
                    with pending_inputs_lock:
                        pending_inputs[int(seq)] = buf
                    # Drop the local frame reference so only pending_inputs holds the creator handle.
                    del buf
                    stem_reply_copied.clear()
                    pipe.write(json.dumps(ctrl) + "\n")
                    pipe.flush()
            except Exception:
                logger.debug("Live external stdin writer failed", exc_info=True)
            finally:
                if not sent_stop and proc.poll() is None:
                    try:
                        pipe.write(json.dumps({"type": "stop"}) + "\n")
                        pipe.flush()
                        sent_stop = True
                    except Exception:
                        pass  # intentional cleanup: send stop control before closing stdin pipe
                with pending_inputs_lock:
                    leftover_bufs = list(pending_inputs.values())
                    pending_inputs.clear()
                for leftover_buf in leftover_bufs:
                    leftover_buf.close(unlink=True)
                try:
                    pipe.close()
                except Exception:
                    pass  # intentional cleanup: close stdin pipe

        def _read_stdout() -> None:
            pipe = proc.stdout
            if pipe is None:
                return
            try:
                for line in pipe:
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        msg = json.loads(text)
                    except Exception:
                        brace = text.find("{")
                        if brace <= 0:
                            continue
                        try:
                            msg = json.loads(text[brace:])
                        except Exception:
                            continue
                    if not isinstance(msg, dict):
                        continue
                    mtype = msg.get("type")
                    if mtype == "chunk":
                        try:
                            if "vocals_shm" in msg and "instrumental_shm" in msg:
                                voc, inst, seq, infer_sec = read_stem_reply(msg)
                                with pending_inputs_lock:
                                    input_buf = pending_inputs.pop(seq, None)
                                if input_buf is not None:
                                    input_buf.close(unlink=True)
                                stem_reply_copied.set()
                                decoded = {
                                    "type": "chunk",
                                    "seq": seq,
                                    "vocals": voc.tobytes(),
                                    "instrumental": inst.tobytes(),
                                    "shape": voc.shape,
                                    "infer_sec": infer_sec,
                                }
                            else:
                                logger.warning("Ignoring malformed external live stdout chunk JSON")
                                stem_reply_copied.set()
                                continue
                        except Exception:
                            if run_stop.is_set():
                                logger.debug("Ignoring external live stdout chunk error during shutdown", exc_info=True)
                            else:
                                logger.warning("Ignoring malformed external live stdout chunk JSON")
                            stem_reply_copied.set()
                            continue
                        out_item = decoded
                    else:
                        out_item = msg
                        if mtype == "error":
                            stem_reply_copied.set()
                    try:
                        res_q.put_nowait(out_item)
                    except queue.Full:
                        if out_item.get("type") in ("ready", "error"):
                            try:
                                res_q.get_nowait()
                            except queue.Empty:
                                pass
                            try:
                                res_q.put_nowait(out_item)
                            except queue.Full:
                                pass
            except Exception:
                logger.debug("Live external stdout reader failed", exc_info=True)
            finally:
                stem_reply_copied.set()
                try:
                    pipe.close()
                except Exception:
                    pass  # intentional cleanup: close stdout pipe

        def _read_stderr() -> None:
            pipe = proc.stderr
            if pipe is None:
                return
            try:
                for line in pipe:
                    text = line.strip()
                    if text:
                        self._subproc_stderr_tail.append(text[-400:])
            except Exception:
                logger.debug("Live external stderr drain failed", exc_info=True)
            finally:
                try:
                    pipe.close()
                except Exception:
                    pass  # intentional cleanup: close stderr pipe

        self._subproc = proc
        self._subproc_tmp = tmp_dir
        self._req_q = req_q
        self._res_q = res_q
        self._worker_pid = proc.pid
        self._subproc_writer_thread = threading.Thread(
            target=_write_stdin, name="ListenScope-LiveStdinWriter", daemon=True
        )
        self._subproc_reader_thread = threading.Thread(
            target=_read_stdout, name="ListenScope-LiveStdoutReader", daemon=True
        )
        self._subproc_stderr_thread = threading.Thread(
            target=_read_stderr, name="ListenScope-LiveStderrDrain", daemon=True
        )
        self._subproc_writer_thread.start()
        self._subproc_reader_thread.start()
        self._subproc_stderr_thread.start()
        return req_q, res_q, proc.pid

    def start(
        self,
        *,
        model_id: str = "mdx_low_vram_2stem",
        use_gpu: bool = True,
        use_mock_backend: bool = False,
        simulate_delay_sec: float = 0.0,
        skip_benchmark: bool = False,
        open_audio_device: bool = False,
        gpu_ai_ready: Optional[bool] = None,
        gpu_block_reason: Optional[str] = None,
        source_is_current: Optional[Callable[[], bool]] = None,
    ) -> tuple[bool, str]:
        with self._lock:
            if source_is_current is not None and not source_is_current():
                return False, "捕获源已变化，实时分轨启动已取消。"
            if self._active:
                return True, "实验性实时分轨已在运行中。"
            if self._starting:
                return False, "实验性实时分轨正在启动或运行基准测试中，请稍候。"
            if self._is_offline_job_busy_fn is not None and self._is_offline_job_busy_fn():
                return False, "已有离线 AI 分轨任务运行中（硬限制=1），请先停止或等待其完成。"

            spec = MODEL_REGISTRY.get(model_id)
            if spec is None or spec.stem_mode != "2stem":
                return False, "实验性实时分轨仅支持 2-stem 模型。"

            if getattr(sys, "frozen", False) and not self._uses_external_python() and not use_mock_backend:
                msg = (
                    "独立 AI 环境 (.venv-ai) 未配置：Windows 打包版主程序不包含 PyTorch/ONNX Runtime，"
                    "请在「设置 -> 资源安全阈值 & AI 配置」中指定 .venv-ai\\Scripts\\python.exe。"
                )
                self._status_message = msg
                return False, msg

            allowed, reason = self.resource_manager.can_start_ai_job(
                stem_mode="2stem",
                require_gpu=(use_gpu and not use_mock_backend),
                gpu_ai_ready=gpu_ai_ready,
                gpu_block_reason=gpu_block_reason,
            )
            if not allowed:
                self._status_message = f"拒绝启动: {reason}"
                return False, reason

            pre_snap = self.resource_manager.sample()
            if pre_snap.status != ResourceStatus.NORMAL:
                detail = "；".join(pre_snap.status_reasons) or pre_snap.status.value
                msg = f"当前资源处于 {pre_snap.status.value} 状态（{detail}），禁止开启实验性持续实时分轨。"
                self._status_message = msg
                return False, msg

            if not use_mock_backend:
                ok_ff, ff_or_msg = check_ffmpeg_for_ai_separation()
                if not ok_ff:
                    self._status_message = ff_or_msg
                    logger.warning("Live separation start rejected before worker launch (model=%s): %s", model_id, ff_or_msg)
                    return False, ff_or_msg

            self._starting = True
            self._cancel_start_requested = False
            self._output_stream_error = None
            self._stop_event.set()
            run_stop = threading.Event()
            self._stop_event = run_stop
            self._status_message = "正在运行基准测试与启动实时分轨..."

        try:
            if not skip_benchmark:
                bench = self.run_benchmark(
                    model_id=model_id,
                    use_gpu=use_gpu,
                    use_mock_backend=use_mock_backend,
                    simulate_delay_sec=simulate_delay_sec,
                )
                with self._lock:
                    self._latest_rtf = bench.rtf
                    if self._cancel_start_requested:
                        msg = "实时分轨启动已被用户取消"
                        self._status_message = msg
                        return False, msg
                    if not bench.can_run_realtime:
                        self._status_message = bench.message
                        return False, bench.message

            with self._lock:
                if self._cancel_start_requested or self._stop_event.is_set():
                    msg = "实时分轨启动已被用户取消"
                    self._status_message = msg
                    return False, msg
                if self._is_offline_job_busy_fn is not None and self._is_offline_job_busy_fn():
                    msg = "已有离线 AI 分轨任务运行中（硬限制=1），请先停止或等待其完成。"
                    self._status_message = msg
                    return False, msg

                self._model_id = model_id
                self._dropped_chunks = 0
                self._latest_rtf = 0.0
                self._latest_latency_ms = 0.0
                self._out_vocals.fill(0.0)
                self._out_inst.fill(0.0)
                self._out_write_pos = 0
                self._out_available = 0
                self._output_primed = False
                self._output_overwritten_frames = 0
                self._playback_rebuffers = 0
                self._device_underflows = 0
                self._overlap_add.reset()
                self._last_read_abs_frame = self.ring_buffer.total_written_frames
                self._last_worker_exitcode = None
                self._last_worker_terminated_forcibly = False

                if self._uses_external_python():
                    req_q, res_q, worker_pid = self._launch_external_worker_locked(
                        model_id=model_id,
                        use_gpu=use_gpu,
                        use_mock_backend=use_mock_backend,
                        simulate_delay_sec=simulate_delay_sec,
                    )
                else:
                    ctx = multiprocessing.get_context("spawn")
                    req_q = ctx.Queue(maxsize=2)
                    res_q = ctx.Queue(maxsize=4)
                    stop_ev = ctx.Event()
                    proc = ctx.Process(
                        target=_live_worker_entry,
                        args=(
                            asdict(self.ai_config),
                            model_id,
                            self.audio_config.sample_rate,
                            use_gpu,
                            use_mock_backend,
                            simulate_delay_sec,
                            req_q,
                            res_q,
                            stop_ev,
                        ),
                        name="ListenScope-LiveSepWorker",
                        daemon=True,
                    )
                    proc.start()

                    self._proc = proc
                    self._req_q = req_q
                    self._res_q = res_q
                    self._proc_stop_ev = stop_ev
                    worker_pid = proc.pid or 0
                    self._worker_pid = proc.pid

            # Wait briefly for worker model ready signal (up to 15s) without holding self._lock
            ready_deadline = time.monotonic() + 15.0
            ready_ok = False
            err_msg = "实时分轨 worker 启动超时"
            while time.monotonic() < ready_deadline:
                with self._lock:
                    if self._cancel_start_requested or self._stop_event.is_set():
                        err_msg = "实时分轨启动已被用户取消"
                        break
                try:
                    msg = res_q.get(timeout=0.1)
                    if msg.get("type") == "ready":
                        ready_ok = True
                        break
                    if msg.get("type") == "error":
                        err_msg = str(msg.get("error", err_msg))
                        break
                except queue.Empty:
                    if not self._is_worker_alive():
                        if self._subproc_reader_thread is not None and self._subproc_reader_thread.is_alive():
                            self._subproc_reader_thread.join(timeout=0.3)
                        if self._subproc_stderr_thread is not None and self._subproc_stderr_thread.is_alive():
                            self._subproc_stderr_thread.join(timeout=0.3)
                        try:
                            msg = res_q.get_nowait()
                            if msg.get("type") == "ready":
                                ready_ok = True
                                break
                            if msg.get("type") == "error":
                                err_msg = str(msg.get("error", err_msg))
                                break
                        except queue.Empty:
                            pass
                        code = self._worker_exitcode()
                        err_tail = list(self._subproc_stderr_tail)[-5:]
                        detail = f" ({' | '.join(err_tail)})" if err_tail else ""
                        err_msg = f"实时分轨 worker 意外退出 (exitcode={code}){detail}"
                        break

            if not ready_ok:
                if self._subproc_stderr_thread is not None and self._subproc_stderr_thread.is_alive():
                    self._subproc_stderr_thread.join(timeout=0.3)
                stderr_tail = list(self._subproc_stderr_tail)[-10:]
                logger.warning(
                    "Live separation start failed (model=%s): %s | worker_stderr_tail=%s",
                    model_id,
                    err_msg,
                    " | ".join(stderr_tail) if stderr_tail else "<empty>",
                )
                self._cleanup_worker_only()
                with self._lock:
                    self._active = False
                    self._status_message = err_msg
                return False, err_msg

            with self._lock:
                if self._cancel_start_requested or self._stop_event.is_set():
                    ready_ok = False
                    err_msg = "实时分轨启动已被用户取消"
                else:
                    self._active = True
                    self._status_message = f"实验性 2-stem 近实时分轨运行中 ({model_id})"
                    self.resource_manager.update_runtime_state(
                        active_ai_jobs=1,
                        loaded_models=1,
                        current_model=model_id,
                        current_task="experimental_live_2stem",
                        ai_worker_pid=worker_pid or self._worker_pid,
                        ai_buffer_seconds=0.0,
                    )
                    def _feed_run(_lc_stop: threading.Event) -> None:
                        self._run_loop(run_stop)

                    self._feed_lifecycle.begin_run(_feed_run, name="ListenScope-LiveSepCoordinator")
                    self._feed_thread = self._feed_lifecycle.thread

            if not ready_ok:
                if self._subproc_stderr_thread is not None and self._subproc_stderr_thread.is_alive():
                    self._subproc_stderr_thread.join(timeout=0.3)
                stderr_tail = list(self._subproc_stderr_tail)[-10:]
                logger.warning(
                    "Live separation start failed (model=%s): %s | worker_stderr_tail=%s",
                    model_id,
                    err_msg,
                    " | ".join(stderr_tail) if stderr_tail else "<empty>",
                )
                self._cleanup_worker_only()
                with self._lock:
                    self._active = False
                    self._status_message = err_msg
                return False, err_msg

            if open_audio_device:
                self._ensure_output_stream(source_is_current)

            return True, self._status_message
        except Exception as exc:
            stderr_tail = list(self._subproc_stderr_tail)[-10:]
            logger.warning(
                "Live separation start raised exception (model=%s): %s | worker_stderr_tail=%s",
                model_id,
                exc,
                " | ".join(stderr_tail) if stderr_tail else "<empty>",
            )
            self._cleanup_worker_only()
            with self._lock:
                self._active = False
                self._status_message = f"实时分轨启动失败: {exc}"
            return False, self._status_message
        finally:
            with self._lock:
                self._starting = False

    def _append_output(self, vocals: np.ndarray, inst: np.ndarray) -> None:
        n = int(min(vocals.shape[0], inst.shape[0]))
        if n <= 0:
            return
        with self._lock:
            capacity = self._out_cap_frames
            if n >= capacity:
                self._out_vocals[:] = vocals[n - capacity : n]
                self._out_inst[:] = inst[n - capacity : n]
                self._out_write_pos = 0
            else:
                end = self._out_write_pos + n
                if end <= capacity:
                    self._out_vocals[self._out_write_pos : end] = vocals[:n]
                    self._out_inst[self._out_write_pos : end] = inst[:n]
                else:
                    first = capacity - self._out_write_pos
                    self._out_vocals[self._out_write_pos :] = vocals[:first]
                    self._out_inst[self._out_write_pos :] = inst[:first]
                    self._out_vocals[: n - first] = vocals[first:n]
                    self._out_inst[: n - first] = inst[first:n]
                self._out_write_pos = end % capacity
            pending = self._out_available + n
            self._output_overwritten_frames += max(0, pending - capacity)
            self._out_available = min(capacity, pending)

    def pull_mixed_block(
        self,
        num_frames: int,
        *,
        vocals_gain: Optional[float] = None,
        inst_gain: Optional[float] = None,
    ) -> np.ndarray:
        """Consume the oldest unread frames and pad the tail with silence if needed."""
        out = np.empty((num_frames, self.audio_config.channels), dtype=np.float32)
        with self._lock:
            vg = self._vocals_gain if vocals_gain is None else float(vocals_gain)
            ig = self._inst_gain if inst_gain is None else float(inst_gain)
            self._fill_mixed_locked(out, vg, ig)
        return out

    def _mix_output_span(self, dest: np.ndarray, start: int, vg: float, ig: float) -> None:
        """Mix one contiguous span using scratch shared under the output lock."""
        end = start + len(dest)
        vocals = self._out_vocals[start:end]
        inst = self._out_inst[start:end]
        if vg == 1.0 and ig == 1.0:
            np.add(vocals, inst, out=dest)
            return

        scratch_frames = len(self._mix_scratch)
        for offset in range(0, len(dest), scratch_frames):
            stop = min(offset + scratch_frames, len(dest))
            output = dest[offset:stop]
            scratch = self._mix_scratch[: len(output)]
            np.multiply(vocals[offset:stop], vg, out=output)
            np.multiply(inst[offset:stop], ig, out=scratch)
            np.add(output, scratch, out=output)

    def _fill_mixed_locked(self, out: np.ndarray, vg: float, ig: float) -> None:
        take = min(len(out), self._out_available)
        if take:
            capacity = self._out_cap_frames
            start = (self._out_write_pos - self._out_available) % capacity
            first = min(take, capacity - start)
            self._mix_output_span(out[:first], start, vg, ig)
            if first < take:
                self._mix_output_span(out[first:take], 0, vg, ig)
            valid = out[:take]
            np.clip(valid, -1.0, 1.0, out=valid)
            self._out_available -= take
        out[take:].fill(0.0)

    def _pull_playback_block(self, frames: int, *, device_underflow: bool = False) -> np.ndarray:
        out = np.empty((frames, self.audio_config.channels), dtype=np.float32)
        self._fill_playback_block(out, device_underflow=device_underflow)
        return out

    def _fill_playback_block(self, out: np.ndarray, *, device_underflow: bool = False) -> None:
        """Let the playback queue recover between bursts of inference output."""
        frames = len(out)
        with self._lock:
            if device_underflow:
                self._device_underflows += 1
            if not self._output_primed:
                target = min(self._out_cap_frames, max(frames, self._hop_frames * 2))
                if self._out_available < target:
                    out.fill(0.0)
                    return
            elif self._out_available < frames:
                self._playback_rebuffers += 1
            self._output_primed = self._out_available >= frames
            self._fill_mixed_locked(out, self._vocals_gain, self._inst_gain)

    def _run_loop(self, stop_event: Optional[threading.Event] = None) -> None:
        ev = stop_event if stop_event is not None else self._stop_event
        sr = self.audio_config.sample_rate
        hop_duration = self._hop_frames / sr
        seq = 0
        first_valid_seq = 0
        last_result_seq = -1
        last_request_start: int | None = None

        while not ev.is_set():
            snap = self.resource_manager.sample()
            if snap.status in (ResourceStatus.WARNING, ResourceStatus.CRITICAL):
                reason = "；".join(snap.status_reasons) or f"资源状态进入 {snap.status.value}"
                logger.warning("ExperimentalLiveSeparator auto-stopping: %s", reason)
                self.close_output_stream()
                self._cleanup_worker_only()
                with self._lock:
                    self._active = False
                    self._status_message = f"已自动停止实时分轨（{reason}）；基础频谱分析继续运行。"
                self.resource_manager.update_runtime_state(
                    active_ai_jobs=0,
                    loaded_models=0,
                    current_model=None,
                    current_task=None,
                    ai_worker_pid=None,
                    ai_buffer_seconds=0.0,
                )
                return

            # Drain any completed separated chunks from worker
            newest = self.ring_buffer.total_written_frames
            oldest = self.ring_buffer.oldest_abs_frame
            if newest < self._last_read_abs_frame:
                # Outstanding results belong to the source timeline before the clear.
                first_valid_seq = seq
                last_request_start = None
                self._overlap_add.reset()
                self._last_read_abs_frame = max(oldest, newest - self._chunk_frames)
                with self._lock:
                    self._out_available = 0
                    self._output_primed = False

            if self._res_q is not None:
                while True:
                    try:
                        msg = self._res_q.get_nowait()
                    except queue.Empty:
                        break
                    except Exception:
                        break
                    if not isinstance(msg, dict):
                        logger.warning("Ignoring non-dict live IPC payload")
                        continue
                    mtype = msg.get("type")
                    if mtype == "error":
                        err = str(msg.get("error", "Worker 异常"))
                        stderr_tail = list(self._subproc_stderr_tail)[-10:]
                        logger.warning(
                            "Live separation worker reported error: %s | worker_stderr_tail=%s",
                            err,
                            " | ".join(stderr_tail) if stderr_tail else "<empty>",
                        )
                        self.close_output_stream()
                        self._cleanup_worker_only()
                        with self._lock:
                            self._active = False
                            self._status_message = f"实时分轨异常停止: {err}"
                        self.resource_manager.update_runtime_state(
                            active_ai_jobs=0,
                            loaded_models=0,
                            current_model=None,
                            current_task=None,
                            ai_worker_pid=None,
                            ai_buffer_seconds=0.0,
                        )
                        return
                    if mtype == "chunk":
                        result_seq = msg.get("seq")
                        if type(result_seq) is not int or result_seq < first_valid_seq or result_seq <= last_result_seq:
                            continue
                        raw_shape = msg.get("shape")
                        voc_bytes = msg.get("vocals")
                        inst_bytes = msg.get("instrumental")
                        if (
                            not isinstance(raw_shape, (list, tuple))
                            or len(raw_shape) != 2
                            or not isinstance(voc_bytes, (bytes, bytearray, memoryview))
                            or not isinstance(inst_bytes, (bytes, bytearray, memoryview))
                        ):
                            logger.warning("Ignoring malformed live IPC chunk payload")
                            continue
                        try:
                            shape = (int(raw_shape[0]), int(raw_shape[1]))
                            infer_sec = float(msg.get("infer_sec", 0.0))
                        except (TypeError, ValueError):
                            logger.warning("Ignoring unparseable live IPC chunk metadata")
                            continue
                        if not np.isfinite(infer_sec) or infer_sec < 0.0:
                            infer_sec = 0.0
                        expected_bytes = shape[0] * shape[1] * 4
                        if (
                            shape[0] != self._chunk_frames
                            or shape[1] != self.audio_config.channels
                            or len(voc_bytes) != expected_bytes
                            or len(inst_bytes) != expected_bytes
                        ):
                            logger.warning(
                                "Ignoring mismatched live IPC chunk bytes (shape=%s, voc=%d, inst=%d)",
                                shape,
                                len(voc_bytes),
                                len(inst_bytes),
                            )
                            continue
                        voc = np.frombuffer(voc_bytes, dtype=np.float32).reshape(shape)
                        inst = np.frombuffer(inst_bytes, dtype=np.float32).reshape(shape)
                        if not np.all(np.isfinite(voc)):
                            voc = np.nan_to_num(voc, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32, copy=False)
                        if not np.all(np.isfinite(inst)):
                            inst = np.nan_to_num(inst, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32, copy=False)
                        if result_seq != last_result_seq + 1:
                            self._overlap_add.reset()
                        assembled = self._overlap_add.process_chunk({"vocals": voc, "instrumental": inst})
                        last_result_seq = result_seq
                        self._append_output(assembled["vocals"], assembled["instrumental"])
                        rtf = infer_sec / hop_duration
                        with self._lock:
                            self._latest_rtf = rtf
                            self._latest_latency_ms = infer_sec * 1000.0 + (self._overlap_frames / float(sr)) * 1000.0
                        if rtf >= 1.25:
                            logger.warning("Live separation RTF=%.2f >= 1.25, output may underrun", rtf)

            if not self._is_worker_alive():
                if self._subproc_reader_thread is not None and self._subproc_reader_thread.is_alive():
                    self._subproc_reader_thread.join(timeout=0.3)
                if self._subproc_stderr_thread is not None and self._subproc_stderr_thread.is_alive():
                    self._subproc_stderr_thread.join(timeout=0.3)
                err = ""
                if self._res_q is not None:
                    while True:
                        try:
                            msg = self._res_q.get_nowait()
                        except Exception:
                            break
                        if isinstance(msg, dict) and msg.get("type") == "error":
                            err = str(msg.get("error", ""))
                code = self._worker_exitcode()
                tail = list(self._subproc_stderr_tail)[-5:]
                detail = err or (f"worker 意外退出 (exitcode={code})" + (f" ({' | '.join(tail)})" if tail else ""))
                logger.warning(
                    "Live separation worker exited unexpectedly (exitcode=%s): %s | worker_stderr_tail=%s",
                    code,
                    detail,
                    " | ".join(tail) if tail else "<empty>",
                )
                self.close_output_stream()
                self._cleanup_worker_only()
                with self._lock:
                    self._active = False
                    self._status_message = f"实时分轨异常停止: {detail}"
                self.resource_manager.update_runtime_state(
                    active_ai_jobs=0,
                    loaded_models=0,
                    current_model=None,
                    current_task=None,
                    ai_worker_pid=None,
                    ai_buffer_seconds=0.0,
                )
                return

            newest = self.ring_buffer.total_written_frames
            oldest = self.ring_buffer.oldest_abs_frame
            if self._last_read_abs_frame < oldest:
                self._last_read_abs_frame = oldest

            backlog_frames = newest - self._last_read_abs_frame
            max_buf_frames = int(round(self.ai_config.live_max_buffer_seconds * sr))

            if backlog_frames > max_buf_frames:
                # Drop older input so latency remains bounded.
                with self._lock:
                    self._dropped_chunks += 1
                self._last_read_abs_frame = max(oldest, newest - self._chunk_frames)
                backlog_frames = newest - self._last_read_abs_frame

            if backlog_frames >= self._chunk_frames and self._req_q is not None:
                read_start = max(oldest, self._last_read_abs_frame)
                read_end = min(newest, read_start + self._chunk_frames)
                pcm = self.ring_buffer.read_range(read_start, read_end)
                if pcm.shape[0] == self._chunk_frames:
                    # Skip an ID when the submitted audio is no longer adjacent.
                    request_seq = seq + int(last_request_start is not None and read_start != last_request_start + self._hop_frames)
                    try:
                        self._req_q.put_nowait((request_seq, pcm.tobytes(), pcm.shape))
                        seq = request_seq + 1
                        last_request_start = read_start
                        self._last_read_abs_frame = read_start + self._hop_frames
                    except queue.Full:
                        with self._lock:
                            self._dropped_chunks += 1
                        self._last_read_abs_frame = max(oldest, newest - self._overlap_frames)

            backlog_sec = max(0.0, (newest - self._last_read_abs_frame) / float(sr))
            self.resource_manager.update_runtime_state(
                ai_buffer_seconds=min(self.ai_config.live_max_buffer_seconds, backlog_sec)
            )
            self._stop_event.wait(timeout=0.05)

    def _ensure_output_stream(self, source_is_current: Optional[Callable[[], bool]] = None) -> bool:
        with self._lock:
            self._output_stream_error = None
            if self._stream is not None:
                return True
            if self._stop_event.is_set() or not self._active:
                return False
            if source_is_current is not None and not source_is_current():
                return False
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except (ImportError, OSError) as exc:
            logger.warning("Live separator monitor audio unavailable (sounddevice import failed): %s", exc)
            with self._lock:
                self._output_stream_error = str(exc)
            return False

        def _callback(outdata, _frames, _time_info, _status) -> None:
            if self._stop_event.is_set() or (source_is_current is not None and not source_is_current()):
                outdata.fill(0.0)
                return
            self._fill_playback_block(outdata, device_underflow=getattr(_status, "output_underflow", False))

        stream = None
        try:
            stream = sd.OutputStream(
                samplerate=self.audio_config.sample_rate,
                channels=self.audio_config.channels,
                dtype="float32",
                callback=_callback,
            )
            stream.start()
            discard = False
            with self._lock:
                if self._stream is not None or self._stop_event.is_set() or not self._active:
                    discard = True
                elif source_is_current is not None and not source_is_current():
                    discard = True
                else:
                    self._stream = stream
            if discard:
                stream.stop()
                stream.close()
                return False
            return True
        except Exception as exc:
            logger.warning("Failed to open live separator monitor output stream: %s", exc)
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass  # intentional cleanup: close live output stream after open failure
            with self._lock:
                self._stream = None
                self._output_stream_error = str(exc)
            return False

    def close_output_stream(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass  # intentional cleanup: close live output stream

    def _cleanup_worker_only(self, *, graceful_timeout: Optional[float] = None) -> None:
        wait_timeout = (
            self._EXTERNAL_GRACEFUL_STOP_TIMEOUT_SEC
            if graceful_timeout is None
            else max(0.05, float(graceful_timeout))
        )
        self._stop_event.set()
        if self._proc_stop_ev is not None:
            try:
                self._proc_stop_ev.set()
            except Exception:
                logger.debug("Failed to signal live worker stop event", exc_info=True)
        if self._req_q is not None:
            try:
                self._req_q.put_nowait(None)
            except queue.Full:
                try:
                    self._req_q.get_nowait()
                except Exception:
                    pass  # intentional cleanup: free queue slot for stop sentinel
                try:
                    self._req_q.put_nowait(None)
                except Exception:
                    logger.debug("Failed to enqueue live worker stop sentinel", exc_info=True)
            except Exception:
                logger.debug("Failed to enqueue live worker stop sentinel", exc_info=True)
        if self._proc is not None:
            proc = self._proc
            proc.join(timeout=max(1.0, wait_timeout))
            if proc.is_alive():
                self._last_worker_terminated_forcibly = True
                try:
                    proc.terminate()
                except Exception:
                    pass  # intentional cleanup: terminate spawn worker
                proc.join(timeout=0.5)
            if proc.is_alive():
                try:
                    proc.kill()
                except Exception:
                    pass  # intentional cleanup: kill spawn worker
                proc.join(timeout=0.3)
            self._last_worker_exitcode = proc.exitcode
            self._proc = None

        if self._subproc is not None:
            sub = self._subproc
            writer = self._subproc_writer_thread
            if writer is not None and writer.is_alive() and writer is not threading.current_thread():
                writer.join(timeout=0.5)
            self._subproc_writer_thread = None

            if sub.poll() is None:
                stdin_pipe = getattr(sub, "stdin", None)
                if stdin_pipe is not None and not getattr(stdin_pipe, "closed", False):
                    try:
                        stdin_pipe.write(json.dumps({"type": "stop"}) + "\n")
                        stdin_pipe.flush()
                    except Exception:
                        pass  # intentional cleanup: send stop control before graceful wait
                    try:
                        stdin_pipe.close()
                    except Exception:
                        pass  # intentional cleanup: close stdin pipe before waiting for exit
                try:
                    sub.wait(timeout=wait_timeout)
                except Exception:
                    logger.warning(
                        "Live external worker did not exit within %.2fs after stop; terminating",
                        wait_timeout,
                    )
                    self._last_worker_terminated_forcibly = True
                    try:
                        sub.terminate()
                        sub.wait(timeout=0.5)
                    except Exception:
                        try:
                            sub.kill()
                            sub.wait(timeout=0.3)
                        except Exception:
                            pass  # intentional cleanup: kill subprocess after failed terminate
            self._last_worker_exitcode = sub.poll()

            for attr in ("_subproc_reader_thread", "_subproc_stderr_thread"):
                th = getattr(self, attr, None)
                if th is not None and th.is_alive() and th is not threading.current_thread():
                    th.join(timeout=0.5)
                setattr(self, attr, None)

            for pipe_name in ("stdin", "stdout", "stderr"):
                pipe = getattr(sub, pipe_name, None)
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass  # intentional cleanup: close subprocess pipe
            self._subproc = None

        for attr in ("_subproc_writer_thread", "_subproc_reader_thread", "_subproc_stderr_thread"):
            th = getattr(self, attr, None)
            if th is not None and th.is_alive() and th is not threading.current_thread():
                th.join(timeout=0.4)
            setattr(self, attr, None)

        # Wait until worker processes and IPC reader/writer threads have closed their
        # handles before sweeping remaining registered segments (Windows handle lifetime).
        release_all()

        if self._subproc_tmp is not None:
            try:
                self._subproc_tmp.cleanup()
            except Exception:
                pass  # intentional cleanup: remove live subprocess temp dir
            self._subproc_tmp = None

        for q in (self._req_q, self._res_q):
            if q is not None:
                try:
                    while True:
                        q.get_nowait()
                except Exception:
                    pass  # intentional cleanup: drain IPC queue before close
                close_fn = getattr(q, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        pass  # intentional cleanup: close IPC queue
        self._req_q = None
        self._res_q = None
        self._proc_stop_ev = None
        self._worker_pid = None

    def stop(self, *, status_message: str = "实验功能已停止", graceful_timeout: Optional[float] = None) -> None:
        with self._lock:
            self._cancel_start_requested = True
            self._stop_event.set()
            thread = self._feed_thread
            self._feed_thread = None
        self.close_output_stream()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._cleanup_worker_only(graceful_timeout=graceful_timeout)
        with self._lock:
            self._active = False
            self._status_message = status_message
        self.resource_manager.update_runtime_state(
            active_ai_jobs=0,
            loaded_models=0,
            current_model=None,
            current_task=None,
            ai_worker_pid=None,
            ai_buffer_seconds=0.0,
        )

    def clear_callbacks(self) -> None:
        """Clear controller callback hooks to break shutdown reference cycles."""
        self._is_offline_job_busy_fn = None


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description="ListenScope Isolated Live 2-Stem Worker")
    parser.add_argument("--worker", action="store_true", help="Run external live worker stdin/stdout loop")
    parser.add_argument("--config-json", type=Path, required=True)
    args = parser.parse_args()
    if args.worker:
        return _external_worker_cli(args.config_json)
    return 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())
