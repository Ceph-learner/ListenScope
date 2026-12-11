import csv
import gc
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import IO, Any

import pytest

_WINDOWS_FONTS_DIR = r"C:\Windows\Fonts"


def _ensure_windows_qt_fontdir(
    *,
    platform: str | None = None,
    fonts_dir: str = _WINDOWS_FONTS_DIR,
) -> None:
    """Ensure Windows offscreen Qt can locate system fonts before any Qt import.

    Only populates ``QT_QPA_FONTDIR`` when running on ``win32``, the variable is
    not already set, and ``C:\\Windows\\Fonts`` exists. Never overwrites an
    explicit user/CI value.
    """
    eff_platform = sys.platform if platform is None else platform
    if eff_platform == "win32" and "QT_QPA_FONTDIR" not in os.environ and os.path.isdir(fonts_dir):
        os.environ.setdefault("QT_QPA_FONTDIR", fonts_dir)


_ensure_windows_qt_fontdir()


def _restore_zh_ui_language() -> None:
    """Put the process language back to Chinese between tests.

    ``tr_key`` follows the process language. A case that finishes in English
    or Japanese would otherwise make the next case read the wrong copy.
    """
    try:
        from core.i18n import set_current_language

        set_current_language("zh")
    except Exception:
        return
    try:
        from ui.help_badge import set_help_language

        set_help_language("zh")
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _ui_language_zh():
    _restore_zh_ui_language()
    yield
    _restore_zh_ui_language()


@pytest.fixture
def external_python(tmp_path):
    env_dir = tmp_path / "worker venv"
    subprocess.run([sys.executable, "-m", "venv", "--copies", "--without-pip", str(env_dir)], check=True)
    if sys.platform == "win32":
        site = env_dir / "Lib/site-packages"
        executable = env_dir / "Scripts/python.exe"
    else:
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        site = env_dir / "lib" / version / "site-packages"
        executable = env_dir / "bin/python"
    dependency_paths = [path for path in sys.path if Path(path).name == "site-packages"]
    (site / "test_dependencies.pth").write_text("\n".join(dependency_paths) + "\n", encoding="utf-8")
    return str(executable)


@pytest.fixture
def stub_worker_cli(monkeypatch, external_python):
    real_popen = subprocess.Popen

    def configure(script):
        def launch(args, *rest, **kwargs):
            if args[:3] == [external_python, "-m", "ai.worker"]:
                args = [external_python, str(script), *args[3:]]
            return real_popen(args, *rest, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", launch)
        return external_python

    return configure


@pytest.fixture
def isolate_ai_python_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep external AI/MIDI Python auto-discovery strictly inside ``tmp_path``.

    Intentionally NOT ``autouse`` so dedicated auto-discovery tests keep full
    control. Use explicitly in GUI smoke and startup tests so a real sibling
    ``.venv-ai`` (found via ``main.ROOT``, ``sys.executable`` ancestors up to
    ``exe_dir.parent.parent``, ``Path.home()``, or ``LISTENSCOPE_*_PYTHON``)
    cannot leak into tests or spawn ``ListenScope-ExtAIProbe`` threads.
    """
    import main as main_mod

    iso_root = tmp_path / "_isolated_ai_env"
    if sys.platform == "win32":
        fake_exe = iso_root / "venv" / "Scripts" / "python.exe"
    else:
        fake_exe = iso_root / "venv" / "bin" / "python"
    fake_exe.parent.mkdir(parents=True, exist_ok=True)
    fake_exe.write_text("", encoding="utf-8")

    monkeypatch.delenv("LISTENSCOPE_AI_PYTHON", raising=False)
    monkeypatch.delenv("LISTENSCOPE_MIDI_PYTHON", raising=False)
    monkeypatch.setattr(main_mod, "ROOT", iso_root)
    monkeypatch.setattr(Path, "home", lambda: iso_root)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    return iso_root


@pytest.fixture
def fake_ample_resources(monkeypatch: pytest.MonkeyPatch):
    """Provide deterministic ample RAM/VRAM overrides so AI tests do not flake on low-RAM hosts.

    Intentionally NOT ``autouse`` so real resource-threshold tests continue to verify
    memory guardrails. Opt in explicitly for functional tests that submit AI separation
    jobs unrelated to host free RAM.
    """
    from types import SimpleNamespace

    import psutil

    from core.resource_manager import ResourceManager, SimulationOverrides

    overrides = SimulationOverrides(
        system_ram_total_mb=16384.0,
        system_ram_available_mb=12000.0,
        main_ram_mb=256.0,
        ai_worker_ram_mb=0.0,
        vram_total_mb=8192.0,
        vram_used_mb=1024.0,
        vram_free_mb=7168.0,
    )
    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            total=16 * 1024**3,
            available=12 * 1024**3,
            percent=25.0,
            used=4 * 1024**3,
        ),
    )
    orig_init = ResourceManager.__init__

    def _wrapped_init(rm_self: ResourceManager, *args, **kwargs) -> None:
        orig_init(rm_self, *args, **kwargs)
        rm_self.set_simulation_overrides(overrides)

    monkeypatch.setattr(ResourceManager, "__init__", _wrapped_init)
    return overrides


_LEAK_REPORT_FILE: IO[str] | None = None
_LEAK_REPORT_WRITER: Any = None
_LEAK_REPORT_INDEX: int = 0
_LEAK_START_TIMES: dict[str, float] = {}
_LEAK_OUTCOMES: dict[str, tuple[str, float]] = {}


def _leak_report_enabled() -> bool:
    """Return True when per-test Qt widget/GC profiling is enabled via env."""
    return os.environ.get("LISTENSCOPE_TEST_LEAK_REPORT") == "1"


def _leak_report_path() -> Path:
    """Resolve output CSV path for the opt-in Qt widget/GC profiler."""
    return Path(os.environ.get("LISTENSCOPE_TEST_LEAK_REPORT_PATH", "artifacts/test_leak_report.csv"))


def _qt_widget_counts() -> tuple[int, int]:
    """Return (allWidgets, topLevelWidgets) counts without importing PySide6 eagerly."""
    qtw = sys.modules.get("PySide6.QtWidgets")
    if qtw is None:
        return (0, 0)
    app = qtw.QApplication.instance()
    if app is None or not isinstance(app, qtw.QApplication):
        return (0, 0)
    try:
        return (len(app.allWidgets()), len(app.topLevelWidgets()))
    except RuntimeError:
        return (0, 0)


def pytest_sessionstart(session: pytest.Session) -> None:
    """Open the opt-in widget/GC CSV report file when LISTENSCOPE_TEST_LEAK_REPORT=1."""
    global _LEAK_REPORT_FILE, _LEAK_REPORT_WRITER, _LEAK_REPORT_INDEX
    if not _leak_report_enabled():
        return
    out_path = _leak_report_path()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _LEAK_REPORT_FILE = out_path.open("w", encoding="utf-8", newline="")
    _LEAK_REPORT_WRITER = csv.writer(_LEAK_REPORT_FILE)
    _LEAK_REPORT_INDEX = 0
    _LEAK_START_TIMES.clear()
    _LEAK_OUTCOMES.clear()
    _LEAK_REPORT_WRITER.writerow(
        [
            "index",
            "nodeid",
            "test_file",
            "outcome",
            "duration_sec",
            "all_widgets",
            "top_level_widgets",
            "gc_collected",
            "all_widgets_after_gc",
            "top_level_widgets_after_gc",
        ]
    )
    _LEAK_REPORT_FILE.flush()


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Record per-test start timestamp when the opt-in profiler is enabled."""
    if _leak_report_enabled():
        _LEAK_START_TIMES[item.nodeid] = time.perf_counter()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[Any]):
    """Record test outcome for the opt-in widget/GC CSV report."""
    outcome = yield
    if not _leak_report_enabled():
        return
    rep = outcome.get_result()
    if rep.when == "call" or (rep.when == "setup" and rep.outcome != "passed"):
        _LEAK_OUTCOMES[item.nodeid] = (str(rep.outcome), float(rep.duration))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None):
    """Sample Qt widget counts and GC collections after all fixture teardowns complete."""
    yield
    if not _leak_report_enabled() or _LEAK_REPORT_WRITER is None or _LEAK_REPORT_FILE is None:
        return
    start_ts = _LEAK_START_TIMES.pop(item.nodeid, None)
    total_dur = (time.perf_counter() - start_ts) if start_ts is not None else 0.0
    test_outcome, _call_dur = _LEAK_OUTCOMES.pop(item.nodeid, ("unknown", total_dur))
    all_w, top_w = _qt_widget_counts()
    gc_n = gc.collect()
    all_w_after, top_w_after = _qt_widget_counts()
    global _LEAK_REPORT_INDEX
    _LEAK_REPORT_INDEX += 1
    test_file = item.nodeid.split("::", 1)[0]
    _LEAK_REPORT_WRITER.writerow(
        [
            _LEAK_REPORT_INDEX,
            item.nodeid,
            test_file,
            test_outcome,
            f"{total_dur:.4f}",
            all_w,
            top_w,
            gc_n,
            all_w_after,
            top_w_after,
        ]
    )
    _LEAK_REPORT_FILE.flush()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Close the opt-in widget/GC CSV report file cleanly at session end."""
    global _LEAK_REPORT_FILE, _LEAK_REPORT_WRITER, _LEAK_REPORT_INDEX
    if _LEAK_REPORT_FILE is not None:
        try:
            _LEAK_REPORT_FILE.flush()
            _LEAK_REPORT_FILE.close()
        finally:
            _LEAK_REPORT_FILE = None
            _LEAK_REPORT_WRITER = None
    _LEAK_REPORT_INDEX = 0
    _LEAK_START_TIMES.clear()
    _LEAK_OUTCOMES.clear()
