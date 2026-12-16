"""Shared path resolution & Windows subprocess helpers for source and PyInstaller frozen layouts."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Lock
import traceback
from typing import Any, Optional

_logger = logging.getLogger(__name__)

_external_launch_lock = Lock()
_active_subprocs_lock = Lock()
_ACTIVE_SUBPROCS: set[subprocess.Popen[Any]] = set()
_win_job_handle: Optional[int] = None
_win_self_job_attempted: bool = False


def _configure_win32_job_api():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _make_job_extended_limit_info(limit_flags: int):
    import ctypes
    from ctypes import wintypes

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = int(limit_flags)
    return info


def _ensure_windows_kill_job() -> Optional[int]:
    """Create a Windows Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE so child processes never outlive parent."""
    global _win_job_handle
    if sys.platform != "win32":
        return None
    if _win_job_handle is not None:
        return _win_job_handle
    try:
        import ctypes

        kernel32 = _configure_win32_job_api()
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            _logger.warning("CreateJobObjectW failed (winerror=%s)", ctypes.get_last_error())
            return None
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (0x2000) | JOB_OBJECT_LIMIT_BREAKAWAY_OK (0x0800)
        info = _make_job_extended_limit_info(0x2000 | 0x0800)
        ok = kernel32.SetInformationJobObject(
            job,
            9,  # JobObjectExtendedLimitInformation
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            _logger.warning("SetInformationJobObject failed (winerror=%s)", ctypes.get_last_error())
            kernel32.CloseHandle(job)
            return None
        _win_job_handle = int(job)
        return _win_job_handle
    except Exception as exc:
        _logger.warning("Failed to initialize Windows Job Object: %s", exc)
        return None


def relax_kill_on_close_for_restart() -> bool:
    """Drop JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (keeping BREAKAWAY_OK) so a non-breakaway restarted child survives parent exit."""
    if sys.platform != "win32" or _win_job_handle is None:
        return False
    try:
        import ctypes

        kernel32 = _configure_win32_job_api()
        # Keep only JOB_OBJECT_LIMIT_BREAKAWAY_OK (0x0800), removing KILL_ON_JOB_CLOSE (0x2000).
        info = _make_job_extended_limit_info(0x0800)
        ok = kernel32.SetInformationJobObject(
            _win_job_handle,
            9,  # JobObjectExtendedLimitInformation
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            _logger.warning(
                "relax_kill_on_close_for_restart SetInformationJobObject failed (winerror=%s)",
                ctypes.get_last_error(),
            )
            return False
        _logger.info("Relaxed JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE on current Job Object for restart")
        return True
    except Exception as exc:
        _logger.warning("Failed to relax Windows Job Object for restart: %s", exc)
        return False


def ensure_current_process_in_kill_job() -> bool:
    """Assign the current process to the kill-on-close Job Object so all descendants inherit it."""
    global _win_self_job_attempted
    if sys.platform != "win32":
        return False
    job = _ensure_windows_kill_job()
    if not job:
        return False
    if _win_self_job_attempted:
        return True
    _win_self_job_attempted = True
    try:
        import ctypes

        kernel32 = _configure_win32_job_api()
        ok = kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
        if not ok:
            _logger.warning(
                "AssignProcessToJobObject(self) failed (winerror=%s); per-subprocess fallback remains active",
                ctypes.get_last_error(),
            )
            return False
        return True
    except Exception as exc:
        _logger.warning("AssignProcessToJobObject(self) error: %s", exc)
        return False


def register_active_subprocess(proc: subprocess.Popen[Any]) -> subprocess.Popen[Any]:
    with _active_subprocs_lock:
        exited = [p for p in _ACTIVE_SUBPROCS if p.poll() is not None]
        for p in exited:
            _ACTIVE_SUBPROCS.discard(p)
        _ACTIVE_SUBPROCS.add(proc)
    if sys.platform == "win32":
        job = _ensure_windows_kill_job()
        handle = getattr(proc, "_handle", None)
        if job and handle:
            try:
                import ctypes

                kernel32 = _configure_win32_job_api()
                ok = kernel32.AssignProcessToJobObject(job, int(handle))
                if not ok:
                    _logger.warning(
                        "AssignProcessToJobObject(pid=%s) failed (winerror=%s)",
                        getattr(proc, "pid", None),
                        ctypes.get_last_error(),
                    )
            except Exception as exc:
                _logger.warning("AssignProcessToJobObject(pid=%s) error: %s", getattr(proc, "pid", None), exc)
    return proc


def unregister_active_subprocess(proc: subprocess.Popen[Any]) -> None:
    with _active_subprocs_lock:
        _ACTIVE_SUBPROCS.discard(proc)


def kill_all_active_subprocesses() -> None:
    """Immediately kill all tracked external subprocesses (watchdog last-resort cleanup)."""
    with _active_subprocs_lock:
        procs = list(_ACTIVE_SUBPROCS)
        _ACTIVE_SUBPROCS.clear()
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass  # intentional cleanup: kill tracked subprocess


def terminate_all_active_subprocesses(timeout: float = 1.0) -> None:
    """Terminate and reap all tracked external subprocesses during shutdown."""
    with _active_subprocs_lock:
        procs = list(_ACTIVE_SUBPROCS)
        _ACTIVE_SUBPROCS.clear()
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass  # intentional cleanup: terminate tracked subprocess
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.wait(timeout=max(0.05, float(timeout)))
        except Exception:
            try:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=0.1)
            except Exception:
                pass  # intentional cleanup: wait/kill tracked subprocess


def launch_detached(cmd: Any, *, allow_job_relax: bool = False, **kwargs: Any) -> subprocess.Popen[Any]:
    """Launch a detached subprocess (e.g. app restart, external tools) that survives parent exit.

    On Windows, breaks away from the parent's KILL_ON_JOB_CLOSE Job Object via
    CREATE_BREAKAWAY_FROM_JOB and never registers into _ACTIVE_SUBPROCS.
    """
    spawn_kw = dict(kwargs)
    if sys.platform == "win32":
        create_breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
        detached_process = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        caller_flags = int(spawn_kw.pop("creationflags", 0) or 0)
        flags = caller_flags | create_breakaway | new_group
        if not (caller_flags & create_no_window):
            flags |= detached_process
        spawn_kw["creationflags"] = flags
        try:
            return subprocess.Popen(cmd, **spawn_kw)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 5 and (flags & create_breakaway):
                _logger.warning(
                    "launch_detached with CREATE_BREAKAWAY_FROM_JOB failed (winerror=5, likely nested in a non-breakaway outer Job); "
                    "retrying without breakaway (allow_job_relax=%s): %s",
                    allow_job_relax,
                    exc,
                )
                if allow_job_relax:
                    relax_kill_on_close_for_restart()
                spawn_kw["creationflags"] = flags & ~create_breakaway
                return subprocess.Popen(cmd, **spawn_kw)
            raise
    spawn_kw.setdefault("start_new_session", True)
    return subprocess.Popen(cmd, **spawn_kw)


def _strip_bundle_from_path_var(raw_val: str, bundle_paths: tuple[Path, ...]) -> str:
    kept: list[str] = []
    for entry in raw_val.split(os.pathsep):
        if not entry:
            continue
        try:
            resolved = Path(entry).resolve()
            if any(resolved.is_relative_to(bp) for bp in bundle_paths):
                continue
        except (OSError, ValueError):
            pass
        kept.append(entry)
    return os.pathsep.join(kept)


def _prepare_external_launch(
    args: list[str], env: Optional[dict[str, str]] = None
) -> tuple[list[str], dict[str, str], str]:
    """Prepare command, cleaned env, and interpreter-local cwd for external Python in frozen builds."""
    prepared_env = dict(os.environ if env is None else env)
    for var in (
        "PYTHONHOME",
        "_MEIPASS",
        "_MEIPASS2",
        "TCL_LIBRARY",
        "TK_LIBRARY",
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
    ):
        prepared_env.pop(var, None)
    prepared_env.setdefault("PYTHONUTF8", "1")
    prepared_env.setdefault("PYTHONIOENCODING", "utf-8")
    prepared_env["PYTHONNOUSERSITE"] = "1"

    bundle = str(get_bundle_root())
    bundle_paths_list = [Path(bundle)]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        try:
            mp = Path(meipass).resolve()
            if mp not in bundle_paths_list:
                bundle_paths_list.append(mp)
        except OSError:
            pass
    bundle_paths = tuple(bundle_paths_list)

    for key in ("PATH", "PYTHONPATH"):
        if key in prepared_env:
            cleaned = _strip_bundle_from_path_var(prepared_env[key], bundle_paths)
            if cleaned:
                prepared_env[key] = cleaned
            elif key == "PYTHONPATH":
                prepared_env.pop(key, None)
            else:
                prepared_env[key] = ""

    # Bundled source modules must be below the external interpreter's stdlib and
    # site-packages. The bundle also contains Python 3.12 extensions such as _socket.
    if len(args) >= 2 and args[1] == "-m":
        launcher = (
            "import runpy, sys; root, mod = sys.argv[1:3]; sys.argv = sys.argv[2:]; "
            "sys.path.append(root); runpy.run_module(mod, run_name='__main__', alter_sys=True)"
        )
        command = [args[0], "-c", launcher, bundle, *args[2:]]
    elif len(args) >= 2 and args[1] == "-c":
        command = [args[0], "-c", *args[2:]]
    else:
        command = [args[0], *args[1:]]

    cwd = str(Path(args[0]).resolve().parent)
    return command, prepared_env, cwd


def run_external_python(
    args: list[str], *, timeout: float, check: bool, **kwargs: Any
) -> subprocess.CompletedProcess[str]:
    """Launch external Python without inheriting the frozen Windows DLL directory."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        kwargs.setdefault("capture_output", True)
        return subprocess.run(args, timeout=timeout, check=check, **kwargs)

    import ctypes

    kwargs.pop("capture_output", None)
    raw_env = kwargs.pop("env", None)
    command, env, cwd = _prepare_external_launch(args, raw_env)
    bundle = str(get_bundle_root())

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    set_dll_directory = kernel32.SetDllDirectoryW
    set_dll_directory.argtypes = [ctypes.c_wchar_p]

    kwargs.update(env=env, cwd=cwd)
    no_win = subprocess_no_window_kwargs()
    if "creationflags" in no_win:
        kwargs.setdefault("creationflags", no_win["creationflags"])
    with _external_launch_lock:
        if not set_dll_directory(None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            proc = register_active_subprocess(
                subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
            )
        finally:
            set_dll_directory(bundle)

    try:
        with proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                proc.kill()
                exc.stdout, exc.stderr = proc.communicate()
                raise
            except BaseException:
                proc.kill()
                raise
            result = subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
            if check:
                result.check_returncode()
            return result
    finally:
        unregister_active_subprocess(proc)


def popen_external_python(cmd: list[str], **kwargs: Any) -> subprocess.Popen[Any]:
    """Launch an external Python subprocess without inheriting PyInstaller/frozen env pollution."""
    frozen = bool(getattr(sys, "frozen", False))
    if sys.platform == "win32" and frozen:
        import ctypes

        raw_env = kwargs.pop("env", None)
        kwargs.pop("cwd", None)
        command, env, cwd = _prepare_external_launch(cmd, raw_env)
        bundle = str(get_bundle_root())

        caller_flags = int(kwargs.pop("creationflags", 0) or 0)
        no_win_flags = int(subprocess_no_window_kwargs().get("creationflags", 0) or 0)
        merged_flags = caller_flags | no_win_flags
        if merged_flags:
            kwargs["creationflags"] = merged_flags

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        set_dll_directory = kernel32.SetDllDirectoryW
        set_dll_directory.argtypes = [ctypes.c_wchar_p]
        with _external_launch_lock:
            if not set_dll_directory(None):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                return register_active_subprocess(subprocess.Popen(command, env=env, cwd=cwd, **kwargs))
            finally:
                set_dll_directory(bundle)

    raw_env = kwargs.pop("env", None)
    env = dict(raw_env if raw_env is not None else os.environ)
    for var in (
        "PYTHONHOME",
        "PYTHONPATH",
        "_MEIPASS",
        "_MEIPASS2",
        "TCL_LIBRARY",
        "TK_LIBRARY",
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
    ):
        env.pop(var, None)

    if frozen:
        meipass = getattr(sys, "_MEIPASS", None)
        bundle_path = Path(meipass).resolve() if meipass else get_bundle_root()
        if "PATH" in env:
            env["PATH"] = _strip_bundle_from_path_var(env["PATH"], (bundle_path,))
        if sys.platform != "win32" and "LD_LIBRARY_PATH" in env:
            cleaned_ld = _strip_bundle_from_path_var(env["LD_LIBRARY_PATH"], (bundle_path,))
            if cleaned_ld:
                env["LD_LIBRARY_PATH"] = cleaned_ld
            else:
                env.pop("LD_LIBRARY_PATH", None)
    elif sys.platform != "win32" and "LD_LIBRARY_PATH" in env:
        parts = [p for p in env["LD_LIBRARY_PATH"].split(os.pathsep) if p and "_MEI" not in p]
        if parts:
            env["LD_LIBRARY_PATH"] = os.pathsep.join(parts)
        else:
            env.pop("LD_LIBRARY_PATH", None)

    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONUTF8"] = "1"
    kwargs.setdefault("cwd", str(get_bundle_root()))

    caller_flags = int(kwargs.pop("creationflags", 0) or 0)
    no_win_flags = int(subprocess_no_window_kwargs().get("creationflags", 0) or 0)
    merged_flags = caller_flags | no_win_flags
    if merged_flags:
        kwargs["creationflags"] = merged_flags

    return register_active_subprocess(subprocess.Popen(cmd, env=env, **kwargs))


def get_bundle_root() -> Path:
    """Return the root directory containing source modules / bundled datas.

    Works identically in editable source trees (`Path(__file__).resolve().parent.parent`)
    and Windows PyInstaller 6 frozen builds (`sys._MEIPASS` / `_internal/`).
    """
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_app_root() -> Path:
    """Return the application directory (executable dir when frozen, current working dir in source runs)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd().resolve()


def _is_writable_dir(directory: Path) -> bool:
    """Check directory writability safely without leaving probe files or directories behind."""
    if not directory.exists() or not directory.is_dir():
        return False
    try:
        with tempfile.TemporaryFile(dir=str(directory)):
            return True
    except Exception:
        return False


def default_work_dir() -> Path:
    """Return sibling workspace_outputs when app directory is writable; otherwise fall back safely."""
    frozen = bool(getattr(sys, "frozen", False))
    app_dir = Path(sys.executable).resolve().parent if frozen else Path.cwd()
    if _is_writable_dir(app_dir):
        return (app_dir / "workspace_outputs") if frozen else Path("workspace_outputs")
    return Path.home() / ".listenscope" / "workspace_outputs"


def default_export_dir() -> Path:
    """Return sibling exports folder when app directory is writable; otherwise fall back safely."""
    frozen = bool(getattr(sys, "frozen", False))
    app_dir = Path(sys.executable).resolve().parent if frozen else Path.cwd()
    if _is_writable_dir(app_dir):
        return (app_dir / "exports") if frozen else Path("exports")
    docs = Path.home() / "Documents"
    if _is_writable_dir(docs):
        return docs / "ListenScope" / "exports"
    return Path.home() / ".listenscope" / "exports"


def default_ai_model_dir() -> Path:
    """Return app-managed AI model cache directory independent of current working directory.

    Priority:
    1. ``LISTENSCOPE_MODELS_DIR`` environment override (inherited by external AI workers).
    2. Sibling ``models`` directory next to ``sys.executable`` (frozen) or repo root (source),
       matching beside-app storage conventions (``m/``, ``workspace_outputs/``).
    3. User home fallback ``~/.listenscope/models`` when app dir is not writable.
    """
    env_dir = str(os.environ.get("LISTENSCOPE_MODELS_DIR", "") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    frozen = bool(getattr(sys, "frozen", False))
    base_dir = Path(sys.executable).resolve().parent if frozen else get_bundle_root()
    models_candidate = base_dir / "models"
    if _is_writable_dir(base_dir) or (models_candidate.is_dir() and _is_writable_dir(models_candidate)):
        return models_candidate.resolve()
    return (Path.home() / ".listenscope" / "models").resolve()


def prepare_ai_worker_env(
    env: dict[str, str],
    *,
    configured_ffmpeg: Optional[str] = None,
    model_dir: Optional[str | Path] = None,
) -> dict[str, str]:
    """Prepare FFmpeg PATH/override and app-managed AI model cache dir for worker subprocesses."""
    out = prepend_ffmpeg_path_env(env, configured_ffmpeg)
    target_models = (
        str(Path(model_dir).expanduser().resolve())
        if model_dir is not None and str(model_dir).strip()
        else str(default_ai_model_dir())
    )
    out.setdefault("LISTENSCOPE_MODELS_DIR", target_models)
    return out


_FFMPEG_MISSING_ZH_FALLBACK = (
    "AI 分轨需要 FFmpeg，但当前未检测到。"
    "请安装 FFmpeg 并加入系统 PATH，将 ffmpeg.exe 放到 <程序目录>\\tools\\ffmpeg\\bin\\，"
    "或在「设置 -> AI 与 MIDI 环境」中手动指定 FFmpeg 路径。"
)
_configured_ffmpeg_executable: Optional[str] = None


def set_configured_ffmpeg_executable(path: Optional[str]) -> None:
    """Register optional user-configured FFmpeg executable or directory path."""
    global _configured_ffmpeg_executable
    cleaned = str(path or "").strip()
    _configured_ffmpeg_executable = cleaned or None
    if cleaned:
        os.environ["LISTENSCOPE_FFMPEG_PATH"] = cleaned
    else:
        os.environ.pop("LISTENSCOPE_FFMPEG_PATH", None)


def get_configured_ffmpeg_executable() -> str:
    """Return user-configured FFmpeg path override, if any."""
    if _configured_ffmpeg_executable:
        return _configured_ffmpeg_executable
    return str(os.environ.get("LISTENSCOPE_FFMPEG_PATH", "") or "").strip()


def _resolve_ffmpeg_candidate(raw_path: str | Path) -> Optional[str]:
    text = str(raw_path or "").strip().strip('"')
    if not text:
        return None
    cand_path = Path(text).expanduser()
    try:
        if cand_path.is_file():
            return str(cand_path.resolve())
        if cand_path.is_dir():
            exe_names = ("ffmpeg.exe", "ffmpeg") if sys.platform == "win32" else ("ffmpeg", "ffmpeg.exe")
            for base in (cand_path, cand_path / "bin", cand_path / "ffmpeg" / "bin", cand_path / "tools" / "ffmpeg" / "bin"):
                for name in exe_names:
                    hit = base / name
                    if hit.is_file():
                        return str(hit.resolve())
    except OSError:
        return None
    return None


def find_ffmpeg_executable(configured_path: Optional[str] = None) -> Optional[str]:
    """Locate ffmpeg binary prioritizing user-configured path, then PATH, app dir, and bundle root."""
    if configured_path is not None:
        overrides: tuple[Optional[str], ...] = (configured_path,)
    else:
        overrides = (_configured_ffmpeg_executable, os.environ.get("LISTENSCOPE_FFMPEG_PATH"))

    for raw_override in overrides:
        resolved = _resolve_ffmpeg_candidate(raw_override or "")
        if resolved:
            return resolved

    found = shutil.which("ffmpeg")
    if found:
        return str(Path(found).resolve())

    exe_names = ("ffmpeg.exe", "ffmpeg") if sys.platform == "win32" else ("ffmpeg", "ffmpeg.exe")
    search_bases: list[Path] = []
    for base in (
        get_app_root(),
        Path(sys.executable).resolve().parent,
        get_bundle_root(),
        Path.cwd(),
    ):
        for rel in (
            base,
            base / "ffmpeg",
            base / "ffmpeg" / "bin",
            base / "tools" / "ffmpeg" / "bin",
            base.parent,
            base.parent / "tools" / "ffmpeg" / "bin",
        ):
            if rel not in search_bases:
                search_bases.append(rel)

    for directory in search_bases:
        for exe_name in exe_names:
            cand = directory / exe_name
            if cand.is_file():
                return str(cand.resolve())
    return None


def prepend_ffmpeg_path_env(
    env: dict[str, str],
    configured_path: Optional[str] = None,
) -> dict[str, str]:
    """Ensure discovered FFmpeg parent folder is first on subprocess PATH and export override."""
    ff = find_ffmpeg_executable(configured_path)
    if ff:
        ff_dir = str(Path(ff).resolve().parent)
        existing = env.get("PATH", "")
        parts = [p for p in existing.split(os.pathsep) if p and p != ff_dir]
        env["PATH"] = f"{ff_dir}{os.pathsep}{os.pathsep.join(parts)}" if parts else ff_dir
        env["LISTENSCOPE_FFMPEG_PATH"] = ff
    return env


def format_ffmpeg_missing_message() -> str:
    """Return user-facing guidance when FFmpeg is absent, safe in headless non-Qt workers."""
    try:
        from .i18n import tr_key

        return tr_key("ai.ffmpeg_missing_banner")
    except ImportError:
        return _FFMPEG_MISSING_ZH_FALLBACK


def check_ffmpeg_for_ai_separation(configured_path: Optional[str] = None) -> tuple[bool, str]:
    """Check whether FFmpeg is reachable before launching a non-mock AI separation worker."""
    ff = find_ffmpeg_executable(configured_path)
    if ff:
        return True, ff
    return False, format_ffmpeg_missing_message()


def is_missing_ffmpeg_error(
    exc: Optional[BaseException],
    *,
    during_separator_init: bool = False,
) -> bool:
    """Detect FileNotFoundError / WinError 2 caused by missing ffmpeg in audio-separator."""
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        tb_text = ""
        if cur.__traceback__ is not None:
            try:
                tb_text = "".join(traceback.format_tb(cur.__traceback__)).lower()
            except Exception:
                tb_text = ""
        msg = (
            f"{cur} {getattr(cur, 'filename', '') or ''} {getattr(cur, 'filename2', '') or ''}"
        ).lower()
        if "ffmpeg" in msg or "check_ffmpeg" in tb_text:
            return True
        if isinstance(cur, FileNotFoundError) and during_separator_init and find_ffmpeg_executable() is None:
            return True
        cur = cur.__cause__ if cur.__cause__ is not None else cur.__context__
    return False


def subprocess_no_window_kwargs() -> dict[str, Any]:
    """Suppress console window flicker when GUI-only Windows apps spawn helper Python processes."""
    if sys.platform == "win32" and os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}
