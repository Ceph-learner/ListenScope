"""AI model cache directory resolution, legacy reuse, stale .partial cleanup, and download progress."""

from __future__ import annotations

import functools
import inspect
import logging
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from typing import Any, Callable, Optional

from core.paths import default_ai_model_dir

logger = logging.getLogger(__name__)

ModelProgressCallback = Callable[[str, Optional[float]], None]
_LARGE_MODEL_SUFFIXES = frozenset({".onnx", ".ckpt", ".pth", ".th", ".safetensors"})
_TQDM_HOOK_LOCK = threading.RLock()


class ModelDownloadError(RuntimeError):
    """Raised when downloading an AI model fails so backends/workers surface a clear error."""


def resolve_model_cache_dir(explicit_dir: Optional[str | Path] = None) -> Path:
    """Resolve and create the app-managed AI model cache directory."""
    if explicit_dir is not None and str(explicit_dir).strip():
        target = Path(explicit_dir).expanduser().resolve()
    else:
        target = default_ai_model_dir()
    target.mkdir(parents=True, exist_ok=True)
    return target


def cleanup_stale_partial_downloads(model_dir: Path, model_filename: str) -> list[Path]:
    """Delete leftover `.partial` or `.copy.tmp` artifacts for `model_filename` inside `model_dir`."""
    if not model_dir.is_dir() or not model_filename:
        return []
    removed: list[Path] = []
    candidates: list[Path] = []
    for pattern in (
        f"{model_filename}.partial",
        f"{model_filename}.*.partial",
        f"{model_filename}.*.copy.tmp",
    ):
        candidates.extend(model_dir.glob(pattern))
    seen: set[Path] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        try:
            if cand.is_file():
                cand.unlink()
                removed.append(cand)
        except OSError as exc:
            logger.warning("Failed to remove stale partial model file %s: %s", cand, exc, exc_info=True)
    return removed


def legacy_model_cache_candidates(model_dir: Path) -> list[Path]:
    """Return existing legacy `/tmp/audio-separator-models` directories distinct from `model_dir`."""
    resolved_target = model_dir.resolve()
    raw_cands: list[Path] = [Path("/tmp/audio-separator-models")]
    if sys.platform == "win32" or model_dir.drive:
        for anchor in (model_dir, Path.cwd()):
            drv = anchor.drive
            if drv:
                raw_cands.append(Path(f"{drv}\\tmp\\audio-separator-models"))

    unique: list[Path] = []
    seen: set[Path] = set()
    for cand in raw_cands:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved == resolved_target or resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        unique.append(resolved)
    return unique


def _atomic_copy_file(src: Path, dst: Path) -> bool:
    tmp_dst = dst.parent / f"{dst.name}.{os.getpid()}.copy.tmp"
    try:
        shutil.copy2(src, tmp_dst)
        os.replace(tmp_dst, dst)
        return True
    except Exception as exc:
        logger.warning("Failed to copy legacy cached model %s -> %s: %s", src, dst, exc, exc_info=True)
        try:
            if tmp_dst.exists():
                tmp_dst.unlink()
        except Exception:
            pass  # intentional cleanup: remove incomplete legacy copy temp file
        return False


def reuse_legacy_model_if_present(
    model_dir: Path,
    model_filename: str,
    *,
    extra_legacy_dirs: Optional[tuple[Path, ...]] = None,
) -> Optional[Path]:
    """Copy a complete model from legacy `/tmp/audio-separator-models` without deleting source files."""
    if not model_filename:
        return None
    dst = model_dir / model_filename
    try:
        if dst.is_file() and dst.stat().st_size > 0:
            return dst
    except OSError:
        return None

    candidates = (
        list(extra_legacy_dirs)
        if extra_legacy_dirs is not None
        else legacy_model_cache_candidates(model_dir)
    )
    for legacy_dir in candidates:
        if not legacy_dir.is_dir():
            continue
        if any(legacy_dir.glob(f"{model_filename}*.partial")):
            continue
        cand = legacy_dir / model_filename
        try:
            if not cand.is_file() or cand.stat().st_size <= 0:
                continue
        except OSError:
            continue
        if _atomic_copy_file(cand, dst):
            logger.info("Copied existing AI model from legacy cache (source kept): %s -> %s", cand, dst)
            if model_filename.endswith(".yaml"):
                for companion in sorted(legacy_dir.glob("*.th")):
                    if any(legacy_dir.glob(f"{companion.name}*.partial")):
                        continue
                    comp_dst = model_dir / companion.name
                    try:
                        if companion.is_file() and companion.stat().st_size > 0 and not comp_dst.exists():
                            _atomic_copy_file(companion, comp_dst)
                    except OSError:
                        continue
            return dst
    return None


def format_model_download_start(approx_size_mb: int) -> str:
    return f"首次使用正在下载模型（约 {max(1, int(approx_size_mb))} MB）..."


def format_model_download_progress(
    approx_size_mb: int,
    done_bytes: int,
    total_bytes: Optional[int],
) -> tuple[str, Optional[float]]:
    approx_mb = max(1, int(approx_size_mb))
    done_mb = max(0.0, float(done_bytes) / (1024.0 * 1024.0))
    if total_bytes is not None and total_bytes > 0:
        total_mb = max(0.1, float(total_bytes) / (1024.0 * 1024.0))
        ratio = max(0.0, min(1.0, float(done_bytes) / float(total_bytes)))
        pct = max(0, min(100, int(round(ratio * 100.0))))
        frac = 0.08 + 0.035 * ratio
        return f"首次使用正在下载模型（约 {approx_mb} MB）：{done_mb:.1f} / {total_mb:.1f} MB ({pct}%)", frac
    return f"首次使用正在下载模型（约 {approx_mb} MB）：已下载 {done_mb:.1f} MB", 0.09


def format_model_download_error(model_filename: str, exc: BaseException) -> str:
    return f"首次下载 AI 模型失败（{model_filename}）：{exc}。请检查网络连接后重试。"


def is_model_download_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ModelDownloadError):
            return True
        text = f"{type(cur).__name__} {cur}".lower()
        if any(
            token in text
            for token in (
                "failed to download",
                "connectionerror",
                "connectionreseterror",
                "readtimeout",
                "connecttimeout",
                "httperror",
                "urlerror",
                "chunkedencodingerror",
                "timed out",
                "name resolution",
                "max retries exceeded",
            )
        ):
            return True
        cur = cur.__cause__ if cur.__cause__ is not None else cur.__context__
    return False


def _is_primary_weight_path(target: Path, model_filename: str) -> bool:
    if target.name == model_filename:
        return True
    return target.suffix.lower() in _LARGE_MODEL_SUFFIXES


def _extract_output_path(orig_fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Optional[Path]:
    raw: Any = None
    try:
        bound = inspect.signature(orig_fn).bind_partial(*args, **kwargs)
        raw = bound.arguments.get("output_path")
    except (TypeError, ValueError):
        raw = None
    if raw is None:
        raw = kwargs.get("output_path")
    if raw is None and len(args) >= 2 and isinstance(args[1], (str, os.PathLike)):
        raw = args[1]
    if raw is None:
        return None
    if isinstance(raw, (str, os.PathLike)):
        text = os.fspath(raw)
        if isinstance(text, str) and text.strip():
            return Path(text)
    return None


class _TqdmProgressProxy:
    """Wrap upstream `tqdm` progress bars inside `orig_download` to emit throttled MB/% updates."""

    def __init__(
        self,
        orig_tqdm: Any,
        *,
        is_weight: bool,
        approx_size_mb: int,
        progress_cb: ModelProgressCallback,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> None:
        self._inner = orig_tqdm(*args, **kwargs)
        raw_total = kwargs.get("total", args[2] if len(args) >= 3 else None)
        try:
            parsed_total = int(raw_total) if raw_total is not None else 0
        except (TypeError, ValueError):
            parsed_total = 0
        self._total_bytes: Optional[int] = parsed_total if parsed_total > 0 else None
        self._report_progress = bool(
            is_weight or (self._total_bytes is not None and self._total_bytes >= 1_000_000)
        )
        self._approx_size_mb = approx_size_mb
        self._progress_cb = progress_cb
        self._done_bytes = 0
        self._last_emit_bytes = 0
        self._last_emit_ts = 0.0
        self._emitted_final = False

    def _emit(self, total_bytes: Optional[int]) -> None:
        msg, frac = format_model_download_progress(
            self._approx_size_mb,
            self._done_bytes,
            total_bytes,
        )
        self._progress_cb(msg, frac)
        self._last_emit_bytes = self._done_bytes
        self._last_emit_ts = time.monotonic()

    def update(self, n: Any = 1) -> Any:
        res = self._inner.update(n)
        try:
            delta = int(n) if n is not None else 0
        except (TypeError, ValueError):
            delta = 0
        if delta > 0:
            self._done_bytes += delta
            if self._report_progress:
                now = time.monotonic()
                reached_end = self._total_bytes is not None and self._done_bytes >= self._total_bytes
                if (
                    self._last_emit_bytes == 0
                    or (self._done_bytes - self._last_emit_bytes) >= 262_144
                    or (now - self._last_emit_ts) >= 0.25
                    or reached_end
                ):
                    self._emit(self._total_bytes)
                    if reached_end:
                        self._emitted_final = True
        return res

    def close(self) -> Any:
        if self._report_progress and self._done_bytes > 0 and not self._emitted_final:
            self._emit(self._total_bytes or self._done_bytes)
            self._emitted_final = True
        close_fn = getattr(self._inner, "close", None)
        if callable(close_fn):
            return close_fn()
        return None

    def __enter__(self) -> "_TqdmProgressProxy":
        enter_fn = getattr(self._inner, "__enter__", None)
        if callable(enter_fn):
            enter_fn()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        exit_fn = getattr(self._inner, "__exit__", None)
        if callable(exit_fn):
            try:
                return exit_fn(exc_type, exc, tb)
            finally:
                if exc_type is None and self._report_progress and self._done_bytes > 0 and not self._emitted_final:
                    self._emit(self._total_bytes or self._done_bytes)
                    self._emitted_final = True
        if exc_type is None:
            self.close()
        return False

    def __iter__(self) -> Any:
        return iter(self._inner)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def install_download_progress_hook(
    separator: Any,
    *,
    model_dir: Path,
    model_filename: str,
    approx_size_mb: int,
    progress_cb: Optional[ModelProgressCallback] = None,
) -> None:
    """Wrap download methods on `separator`, forwarding all args/kwargs cleanly."""
    orig_download = getattr(separator, "download_file_if_not_exists", None)
    if not callable(orig_download):
        return
    if getattr(orig_download, "_listenscope_download_hook", False):
        return

    orig_mod_name = str(getattr(getattr(orig_download, "__func__", orig_download), "__module__", "") or "")
    multi_url_depth = 0

    def _cleanup_for_target(target: Optional[Path]) -> None:
        if target is None:
            cleanup_stale_partial_downloads(model_dir, model_filename)
            return
        target_dir = target.parent if target.parent != Path("") else model_dir
        cleanup_stale_partial_downloads(target_dir, target.name)

    @functools.wraps(orig_download)
    def _hooked_download(*args: Any, **kwargs: Any) -> Any:
        target = _extract_output_path(orig_download, args, kwargs)
        _cleanup_for_target(target)

        already_present = False
        if target is not None:
            try:
                already_present = target.is_file() and target.stat().st_size > 0
            except OSError:
                already_present = False

        is_weight = bool(target is not None and _is_primary_weight_path(target, model_filename))
        if not already_present and is_weight and progress_cb is not None:
            progress_cb(format_model_download_start(approx_size_mb), 0.08)

        orig_mod = sys.modules.get(orig_mod_name) if orig_mod_name else None
        prev_tqdm = getattr(orig_mod, "tqdm", None) if orig_mod is not None else None
        patch_tqdm = progress_cb is not None and orig_mod is not None and callable(prev_tqdm)

        try:
            if patch_tqdm and orig_mod is not None and prev_tqdm is not None:
                def _tqdm_proxy(*t_args: Any, **t_kwargs: Any) -> _TqdmProgressProxy:
                    return _TqdmProgressProxy(
                        prev_tqdm,
                        is_weight=is_weight,
                        approx_size_mb=approx_size_mb,
                        progress_cb=progress_cb,
                        args=t_args,
                        kwargs=t_kwargs,
                    )

                with _TQDM_HOOK_LOCK:
                    setattr(orig_mod, "tqdm", _tqdm_proxy)
                    try:
                        return orig_download(*args, **kwargs)
                    finally:
                        setattr(orig_mod, "tqdm", prev_tqdm)
            return orig_download(*args, **kwargs)
        except InterruptedError:
            _cleanup_for_target(target)
            raise
        except Exception as exc:
            _cleanup_for_target(target)
            if multi_url_depth > 0 or isinstance(exc, ModelDownloadError):
                raise
            raise ModelDownloadError(format_model_download_error(model_filename, exc)) from exc

    setattr(_hooked_download, "_listenscope_download_hook", True)
    separator.download_file_if_not_exists = _hooked_download

    orig_multi = getattr(separator, "download_file_from_first_available", None)
    if callable(orig_multi) and not getattr(orig_multi, "_listenscope_download_hook", False):

        @functools.wraps(orig_multi)
        def _hooked_multi(*args: Any, **kwargs: Any) -> Any:
            nonlocal multi_url_depth
            target = _extract_output_path(orig_multi, args, kwargs)
            multi_url_depth += 1
            try:
                return orig_multi(*args, **kwargs)
            except InterruptedError:
                _cleanup_for_target(target)
                raise
            except ModelDownloadError:
                _cleanup_for_target(target)
                raise
            except Exception as exc:
                _cleanup_for_target(target)
                raise ModelDownloadError(format_model_download_error(model_filename, exc)) from exc
            finally:
                multi_url_depth -= 1

        setattr(_hooked_multi, "_listenscope_download_hook", True)
        separator.download_file_from_first_available = _hooked_multi
