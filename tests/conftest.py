import csv
import gc
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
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


def _qt_cpp_ptr(widget: Any) -> int:
    """Return the underlying C++ pointer address for a Qt widget without eager imports."""
    shiboken6 = sys.modules.get("shiboken6")
    if shiboken6 is not None:
        try:
            return int(shiboken6.getCppPointer(widget)[0])
        except (RuntimeError, TypeError):
            return id(widget)
    return id(widget)


_LAST_TEARDOWN_GC_COLLECTED: int = 0


def _teardown_widgets(
    app: Any,
    qtc: Any,
    before_ptrs: set[int],
    predicate: Callable[[Any], bool],
    *,
    always_flush: bool = False,
) -> int:
    """Close, deleteLater, and flush DeferredDelete + GC for matching top-level widgets."""
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        targets = [w for w in app.topLevelWidgets() if _qt_cpp_ptr(w) not in before_ptrs and predicate(w)]
    except RuntimeError:
        targets = []
    finally:
        if gc_was_enabled:
            gc.enable()

    if not targets and not always_flush:
        return 0

    for w in targets:
        try:
            prep = getattr(w, "prepare_for_shutdown", None)
            if callable(prep):
                prep()
        except RuntimeError:
            pass
        for helper_attr in ("_focus_ring_animator", "_chrome"):
            try:
                helper = getattr(w, helper_attr, None)
                teardown_fn = getattr(helper, "teardown", None)
                if callable(teardown_fn):
                    teardown_fn()
            except RuntimeError:
                pass
        try:
            if hasattr(w, "_force_quit"):
                w._force_quit = True
        except RuntimeError:
            pass
        try:
            w.close()
        except RuntimeError:
            pass
        try:
            w.deleteLater()
        except RuntimeError:
            pass
    del targets

    collected = 0
    try:
        qtc.QCoreApplication.sendPostedEvents(None, qtc.QEvent.Type.DeferredDelete)
        app.processEvents()
        collected = gc.collect()
        qtc.QCoreApplication.sendPostedEvents(None, qtc.QEvent.Type.DeferredDelete)
        app.processEvents()
    except RuntimeError:
        pass
    return collected


@pytest.fixture(autouse=True)
def _cleanup_qt_top_level_widgets() -> Iterator[None]:
    """Close and delete newly created Qt top-level widgets after each test returns."""
    global _LAST_TEARDOWN_GC_COLLECTED
    _LAST_TEARDOWN_GC_COLLECTED = 0
    before_ptrs: set[int] = set()
    qtw = sys.modules.get("PySide6.QtWidgets")
    if qtw is not None:
        app = qtw.QApplication.instance()
        if app is not None and isinstance(app, qtw.QApplication):
            gc_was_enabled = gc.isenabled()
            gc.disable()
            try:
                before_ptrs = {_qt_cpp_ptr(w) for w in app.topLevelWidgets()}
            except RuntimeError:
                before_ptrs = set()
            finally:
                if gc_was_enabled:
                    gc.enable()
    yield
    qtw = sys.modules.get("PySide6.QtWidgets")
    qtc = sys.modules.get("PySide6.QtCore")
    if qtw is None or qtc is None:
        return
    app = qtw.QApplication.instance()
    if app is None or not isinstance(app, qtw.QApplication):
        return
    # Pass 1: Tear down QMainWindow / QDialog containers first so embedded
    # QGraphicsScene / PlotWidget trees release cleanly before standalone widgets.
    gc_n1 = _teardown_widgets(
        app,
        qtc,
        before_ptrs,
        lambda w: w.parent() is None and isinstance(w, (qtw.QMainWindow, qtw.QDialog)),
        always_flush=True,
    )
    # Pass 2: Tear down standalone QGraphicsView / PlotWidget containers before
    # leaf QWidgets that their QGraphicsScene may reference.
    gc_n2 = _teardown_widgets(
        app,
        qtc,
        before_ptrs,
        lambda w: (
            w.parent() is None
            and (isinstance(w, qtw.QGraphicsView) or bool(w.findChildren(qtw.QGraphicsView)))
        ),
        always_flush=False,
    )
    # Pass 3: Clean up any remaining parentless standalone leaf widgets (excluding
    # QGraphicsProxyWidget-owned items and QMenu wrappers).
    gc_n3 = _teardown_widgets(
        app,
        qtc,
        before_ptrs,
        lambda w: (
            w.parent() is None
            and w.graphicsProxyWidget() is None
            and not isinstance(w, qtw.QMenu)
        ),
        always_flush=False,
    )
    _LAST_TEARDOWN_GC_COLLECTED = gc_n1 + gc_n2 + gc_n3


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
_LEAK_GC_STARTS: dict[str, int] = {}


def _leak_report_enabled() -> bool:
    """Return True when per-test Qt widget/GC profiling is enabled via env."""
    return os.environ.get("LISTENSCOPE_TEST_LEAK_REPORT") == "1"


def _leak_report_force_gc() -> bool:
    """Return True when the opt-in profiler should force gc.collect() after teardown."""
    return os.environ.get("LISTENSCOPE_TEST_LEAK_REPORT_FORCE_GC", "1") != "0"


def _leak_report_path() -> Path:
    """Resolve output CSV path for the opt-in Qt widget/GC profiler."""
    return Path(os.environ.get("LISTENSCOPE_TEST_LEAK_REPORT_PATH", "artifacts/test_leak_report.csv"))


def _qt_widget_counts() -> tuple[int, int]:
    """Return (allWidgets, topLevelWidgets) counts without importing PySide6 eagerly.

    Temporarily disables cyclic GC while PySide6 converts QList<QWidget*> snapshots
    to Python lists so allocating wrapper objects mid-iteration cannot trigger GC
    destruction of cyclic Qt widgets still referenced by the raw C++ list.
    """
    qtw = sys.modules.get("PySide6.QtWidgets")
    if qtw is None:
        return (0, 0)
    app = qtw.QApplication.instance()
    if app is None or not isinstance(app, qtw.QApplication):
        return (0, 0)
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        all_widgets = app.allWidgets()
        top_widgets = app.topLevelWidgets()
        counts = (len(all_widgets), len(top_widgets))
        del all_widgets, top_widgets
        return counts
    except RuntimeError:
        return (0, 0)
    finally:
        if gc_was_enabled:
            gc.enable()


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
    _LEAK_GC_STARTS.clear()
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
        _LEAK_GC_STARTS[item.nodeid] = sum(int(s.get("collected", 0)) for s in gc.get_stats())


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
    global _LEAK_REPORT_INDEX, _LAST_TEARDOWN_GC_COLLECTED
    all_w, top_w = _qt_widget_counts()
    start_gc = _LEAK_GC_STARTS.pop(item.nodeid, 0)
    if _leak_report_force_gc():
        gc_n = _LAST_TEARDOWN_GC_COLLECTED + gc.collect()
        _LAST_TEARDOWN_GC_COLLECTED = 0
        all_w_after, top_w_after = _qt_widget_counts()
    else:
        gc_n = max(0, sum(int(s.get("collected", 0)) for s in gc.get_stats()) - start_gc)
        _LAST_TEARDOWN_GC_COLLECTED = 0
        all_w_after, top_w_after = all_w, top_w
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
    global _LEAK_REPORT_FILE, _LEAK_REPORT_WRITER, _LEAK_REPORT_INDEX, _LAST_TEARDOWN_GC_COLLECTED
    if _LEAK_REPORT_FILE is not None:
        try:
            _LEAK_REPORT_FILE.flush()
            _LEAK_REPORT_FILE.close()
        finally:
            _LEAK_REPORT_FILE = None
            _LEAK_REPORT_WRITER = None
    _LEAK_REPORT_INDEX = 0
    _LAST_TEARDOWN_GC_COLLECTED = 0
    _LEAK_START_TIMES.clear()
    _LEAK_OUTCOMES.clear()
    _LEAK_GC_STARTS.clear()
