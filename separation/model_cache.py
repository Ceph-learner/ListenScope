"""AI model cache directory resolution, legacy reuse, stale .partial cleanup, and download progress."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Callable, Optional

from core.paths import default_ai_model_dir

logger = logging.getLogger(__name__)

ModelProgressCallback = Callable[[str, Optional[float]], None]
_LARGE_MODEL_SUFFIXES = frozenset({".onnx", ".ckpt", ".pth", ".th", ".safetensors"})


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
                "readtimeout",
                "connecttimeout",
                "httperror",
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


def _stream_download_with_progress(
    url: str,
    target: Path,
    *,
    model_filename: str,
    approx_size_mb: int,
    progress_cb: Optional[ModelProgressCallback],
    requests_mod: Any,
) -> None:
    cleanup_stale_partial_downloads(target.parent, target.name)
    try:
        if target.is_file() and target.stat().st_size > 0:
            return
    except OSError:
        pass

    target.parent.mkdir(parents=True, exist_ok=True)
    partial_path = target.parent / f"{target.name}.{os.getpid()}.partial"
    is_weight = _is_primary_weight_path(target, model_filename)
    if is_weight and progress_cb is not None:
        progress_cb(format_model_download_start(approx_size_mb), 0.08)

    try:
        with requests_mod.get(url, stream=True, timeout=(15.0, 60.0)) as resp:
            resp.raise_for_status()
            raw_len = resp.headers.get("content-length") if getattr(resp, "headers", None) else None
            try:
                total_bytes = int(raw_len) if raw_len is not None and int(raw_len) > 0 else None
            except (TypeError, ValueError):
                total_bytes = None
            report_progress = bool(is_weight or (total_bytes is not None and total_bytes >= 1_000_000))
            done_bytes = 0
            last_emit_bytes = 0
            last_emit_ts = 0.0
            with open(partial_path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    done_bytes += len(chunk)
                    if report_progress and progress_cb is not None:
                        now = time.monotonic()
                        if (
                            last_emit_bytes == 0
                            or (done_bytes - last_emit_bytes) >= 262_144
                            or (now - last_emit_ts) >= 0.25
                        ):
                            msg, frac = format_model_download_progress(approx_size_mb, done_bytes, total_bytes)
                            progress_cb(msg, frac)
                            last_emit_bytes = done_bytes
                            last_emit_ts = now
            if report_progress and progress_cb is not None:
                msg, frac = format_model_download_progress(
                    approx_size_mb,
                    done_bytes,
                    total_bytes or (done_bytes if done_bytes > 0 else None),
                )
                progress_cb(msg, frac)
        os.replace(partial_path, target)
    except InterruptedError:
        try:
            if partial_path.exists():
                partial_path.unlink()
        except Exception:
            pass  # intentional cleanup: remove cancelled download partial file
        raise
    except Exception as exc:
        try:
            if partial_path.exists():
                partial_path.unlink()
        except Exception:
            pass  # intentional cleanup: remove failed download partial file
        raise ModelDownloadError(format_model_download_error(model_filename, exc)) from exc


def install_download_progress_hook(
    separator: Any,
    *,
    model_dir: Path,
    model_filename: str,
    approx_size_mb: int,
    progress_cb: Optional[ModelProgressCallback] = None,
) -> None:
    """Wrap `separator.download_file_if_not_exists` to clean stale `.partial` files & report MB/% progress."""
    orig_download = getattr(separator, "download_file_if_not_exists", None)
    if not callable(orig_download):
        return

    mod_name = str(getattr(getattr(orig_download, "__func__", orig_download), "__module__", "") or "")

    def _hooked_download(url: str, output_path: str) -> Any:
        target = Path(output_path)
        cleanup_stale_partial_downloads(target.parent if target.parent != Path("") else model_dir, target.name)
        try:
            if target.is_file() and target.stat().st_size > 0:
                return str(target)
        except OSError:
            pass

        is_http = isinstance(url, str) and url.startswith(("http://", "https://"))
        if is_http and mod_name.startswith("audio_separator"):
            try:
                import requests  # type: ignore[import-untyped]
            except ImportError:
                requests = None
            if requests is not None:
                _stream_download_with_progress(
                    url,
                    target,
                    model_filename=model_filename,
                    approx_size_mb=approx_size_mb,
                    progress_cb=progress_cb,
                    requests_mod=requests,
                )
                return str(target)

        if _is_primary_weight_path(target, model_filename) and progress_cb is not None:
            progress_cb(format_model_download_start(approx_size_mb), 0.08)
        try:
            return orig_download(url, output_path)
        except Exception as exc:
            cleanup_stale_partial_downloads(target.parent if target.parent != Path("") else model_dir, target.name)
            raise ModelDownloadError(format_model_download_error(model_filename, exc)) from exc

    separator.download_file_if_not_exists = _hooked_download
