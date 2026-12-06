"""Best-effort workspace disk budget sweeps (stems, exports, performance JSONL)."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
import shutil
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_STEM_CAP_BYTES = 2 * 1024**3
_EXPORT_CAP_BYTES = 4 * 1024**3
_PERF_MAX_FILES = 14
_PERF_MAX_BYTES = 32 * 1024**2
_STEM_MIN_AGE_SEC = 3600.0
_EXPORT_MIN_AGE_SEC = 24 * 3600.0
_PERF_NAME_RE = re.compile(r"^ai_perf_(\d{8})\.jsonl$")


@dataclass
class JanitorReport:
    dirs_removed: int = 0
    files_removed: int = 0
    bytes_freed: int = 0

    def merge(self, other: JanitorReport) -> None:
        self.dirs_removed += other.dirs_removed
        self.files_removed += other.files_removed
        self.bytes_freed += other.bytes_freed


def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _safe_unlink_file(path: Path) -> int:
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    try:
        path.unlink(missing_ok=True)
        return size
    except OSError:
        return 0


def _safe_rmtree(path: Path) -> int:
    size = _dir_size(path)
    try:
        shutil.rmtree(path, ignore_errors=True)
        if path.exists():
            return 0
        return size
    except OSError:
        return 0


class StorageJanitor:
    """Enforces coarse on-disk retention caps for stems, exports, and perf JSONL logs."""

    @staticmethod
    def sweep_stems(stems_root: Path, *, now: Optional[float] = None) -> JanitorReport:
        report = JanitorReport()
        if not stems_root.is_dir():
            return report
        t0 = time.time() if now is None else float(now)
        subdirs: list[tuple[float, Path, int]] = []
        total = 0
        for entry in stems_root.iterdir():
            if not entry.is_dir():
                continue
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                mtime = 0.0
            size = _dir_size(entry)
            subdirs.append((mtime, entry, size))
            total += size
        if total <= _STEM_CAP_BYTES:
            return report
        subdirs.sort(key=lambda item: item[0])
        for mtime, path, size in subdirs:
            if total <= _STEM_CAP_BYTES:
                break
            if (t0 - mtime) < _STEM_MIN_AGE_SEC:
                continue
            freed = _safe_rmtree(path)
            if freed > 0:
                report.dirs_removed += 1
                report.bytes_freed += freed
                total -= size
        return report

    @staticmethod
    def sweep_exports(export_dir: Path, *, now: Optional[float] = None) -> JanitorReport:
        report = JanitorReport()
        if not export_dir.is_dir():
            return report
        t0 = time.time() if now is None else float(now)
        files: list[tuple[float, Path, int]] = []
        total = 0
        for entry in export_dir.rglob("*"):
            if not entry.is_file():
                continue
            try:
                mtime = entry.stat().st_mtime
                size = entry.stat().st_size
            except OSError:
                continue
            files.append((mtime, entry, size))
            total += size
        if total <= _EXPORT_CAP_BYTES:
            return report
        files.sort(key=lambda item: item[0])
        for mtime, path, size in files:
            if total <= _EXPORT_CAP_BYTES:
                break
            if (t0 - mtime) < _EXPORT_MIN_AGE_SEC:
                continue
            freed = _safe_unlink_file(path)
            if freed > 0:
                report.files_removed += 1
                report.bytes_freed += freed
                total -= size
        return report

    @staticmethod
    def sweep_perf_logs(perf_log_dir: Path) -> JanitorReport:
        report = JanitorReport()
        if not perf_log_dir.is_dir():
            return report
        entries: list[tuple[str, Path, int]] = []
        total_bytes = 0
        for path in perf_log_dir.iterdir():
            if not path.is_file():
                continue
            m = _PERF_NAME_RE.match(path.name)
            if not m:
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            entries.append((m.group(1), path, size))
            total_bytes += size
        if len(entries) <= _PERF_MAX_FILES and total_bytes <= _PERF_MAX_BYTES:
            return report
        entries.sort(key=lambda item: item[0])
        while entries and (len(entries) > _PERF_MAX_FILES or total_bytes > _PERF_MAX_BYTES):
            if len(entries) <= 1:
                break
            _day, path, size = entries.pop(0)
            freed = _safe_unlink_file(path)
            if freed > 0:
                report.files_removed += 1
                report.bytes_freed += freed
                total_bytes -= size
        return report

    @classmethod
    def sweep(
        cls,
        *,
        work_dir: Optional[Path] = None,
        export_dir: Optional[Path] = None,
        performance_log_dir: Optional[Path] = None,
    ) -> JanitorReport:
        report = JanitorReport()
        if work_dir is not None:
            report.merge(cls.sweep_stems(Path(work_dir) / "stems"))
        if export_dir is not None:
            report.merge(cls.sweep_exports(Path(export_dir)))
        if performance_log_dir is not None:
            report.merge(cls.sweep_perf_logs(Path(performance_log_dir)))
        if report.dirs_removed or report.files_removed:
            logger.info(
                "StorageJanitor sweep removed %d dirs, %d files, freed ~%.1f MiB",
                report.dirs_removed,
                report.files_removed,
                report.bytes_freed / (1024 * 1024),
            )
        return report