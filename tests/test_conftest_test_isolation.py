"""Unit tests for Windows QT_QPA_FONTDIR and external .venv-ai discovery test isolation."""

from __future__ import annotations

import ast
import os
from pathlib import Path
import sys

import pytest

from tests.conftest import _ensure_windows_qt_fontdir


def test_ensure_windows_qt_fontdir_sets_only_when_win32_unset_and_dir_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fonts_dir = tmp_path / "Fonts"
    fonts_dir.mkdir()
    missing_dir = tmp_path / "MissingFonts"

    monkeypatch.delenv("QT_QPA_FONTDIR", raising=False)
    _ensure_windows_qt_fontdir(platform="linux", fonts_dir=str(fonts_dir))
    assert "QT_QPA_FONTDIR" not in os.environ

    _ensure_windows_qt_fontdir(platform="win32", fonts_dir=str(missing_dir))
    assert "QT_QPA_FONTDIR" not in os.environ

    _ensure_windows_qt_fontdir(platform="win32", fonts_dir=str(fonts_dir))
    assert os.environ["QT_QPA_FONTDIR"] == str(fonts_dir)

    # Must never overwrite an explicit setting
    monkeypatch.setenv("QT_QPA_FONTDIR", "/custom/fonts")
    _ensure_windows_qt_fontdir(platform="win32", fonts_dir=str(fonts_dir))
    assert os.environ["QT_QPA_FONTDIR"] == "/custom/fonts"


@pytest.fixture
def _sibling_ai_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Path:
    """Simulate a repo layout where Core Python sits next to a sibling `.venv-ai`."""
    import main as main_mod

    core_rel, ai_rel = request.param
    repo_sim = tmp_path / "repo_with_sibling_ai"
    core_py = repo_sim.joinpath(*core_rel)
    ai_py = repo_sim.joinpath(*ai_rel)
    core_py.parent.mkdir(parents=True, exist_ok=True)
    ai_py.parent.mkdir(parents=True, exist_ok=True)
    core_py.write_text("", encoding="utf-8")
    ai_py.write_text("", encoding="utf-8")

    empty_root = tmp_path / "empty_root"
    empty_root.mkdir()

    monkeypatch.delenv("LISTENSCOPE_AI_PYTHON", raising=False)
    monkeypatch.setattr(main_mod, "ROOT", empty_root)
    monkeypatch.setattr(Path, "home", lambda: empty_root)
    monkeypatch.setattr(sys, "executable", str(core_py))
    return ai_py


@pytest.mark.parametrize(
    "_sibling_ai_layout",
    [
        ((".venv-core", "Scripts", "python.exe"), (".venv-ai", "Scripts", "python.exe")),
        ((".venv-core", "bin", "python"), (".venv-ai", "bin", "python")),
    ],
    indirect=True,
)
def test_sibling_venv_leaks_via_sys_executable_without_isolation(_sibling_ai_layout: Path) -> None:
    """Redirecting ROOT and Path.home() alone still discovers sibling .venv-ai via sys.executable ancestors."""
    import main as main_mod

    assert main_mod._discover_ai_python_executable(allow_broad_scan=False) == str(_sibling_ai_layout)


@pytest.mark.parametrize(
    "_sibling_ai_layout",
    [
        ((".venv-core", "Scripts", "python.exe"), (".venv-ai", "Scripts", "python.exe")),
        ((".venv-core", "bin", "python"), (".venv-ai", "bin", "python")),
    ],
    indirect=True,
)
def test_isolate_ai_python_discovery_blocks_sibling_venv(
    _sibling_ai_layout: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    """Explicit isolate_ai_python_discovery keeps fast/broad AI & MIDI discovery strictly inside tmp_path."""
    import main as main_mod

    assert _sibling_ai_layout.exists()
    assert isolate_ai_python_discovery.is_dir()
    assert main_mod._discover_ai_python_executable(allow_broad_scan=False) is None
    assert main_mod._discover_midi_python_executable() is None


def test_fake_ample_resources_is_opt_in_and_overrides_low_host_ram(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    """Explicit fake_ample_resources shields AI tests under 800 MiB RAM without masking threshold tests."""
    from types import SimpleNamespace
    import psutil
    from core.config import ResourceLimits
    from core.resource_manager import ResourceManager

    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=16 * 1024**3, available=800 * 1024**2, percent=95.0, used=15 * 1024**3),
    )

    rm_real = ResourceManager(ResourceLimits())
    try:
        ok_low, reason_low = rm_real.can_start_ai_job("2stem", require_gpu=False)
        assert ok_low is False
        assert "3072" in (reason_low or "")
    finally:
        rm_real.close()

    request.getfixturevalue("fake_ample_resources")
    rm_iso = ResourceManager(ResourceLimits())
    try:
        ok_iso, _ = rm_iso.can_start_ai_job("2stem", require_gpu=False)
        assert ok_iso is True
    finally:
        rm_iso.close()


# --- Guard: every test that creates a real controller isolates AI Python discovery -------------

_TESTS_DIR = Path(__file__).resolve().parent
_ISOLATION_FIXTURE = "isolate_ai_python_discovery"
# Built from parts so this file never contains the "<name>(" text that the scanner looks for.
_CONTROLLER_CLASS = "ListenScope" + "Controller"

# Tests that create a real controller WITHOUT the isolate_ai_python_discovery fixture.
# Key: "<test file>::<test function>". Each entry needs a one-line reason above it.
_ISOLATION_WHITELIST = frozenset(
    {
        # Passes ai_python_executable=sys.executable explicitly, so AI auto-discovery never runs; needs the real interpreter.
        "test_audit4_regressions.py::test_live_separator_survives_ring_clear_and_controller_stops_on_reset",
        # Passes ai/midi executables explicitly, so no auto-discovery; the stub MIDI worker is launched through the real sys.executable.
        "test_media_session_and_single_stem_midi.py::test_single_stem_wav_direct_midi_export_and_guards",
        # Passes ai/midi executables as "" (no auto-discovery); the AI worker subprocess falls back to the real sys.executable.
        "test_p3_5_mixer_empty_selection_ux.py::test_p3_5_idle_hides_zero_progress_and_separates_selected_vs_recent30_and_4lang_i18n",
        # Controller lives in an embedded subprocess script that isolates ROOT/Path.home/LISTENSCOPE_*_PYTHON itself; sys.executable must stay real.
        "test_p3_5_mixer_empty_selection_ux.py::test_p3_5_narrow_1093x566_at_125_scale_both_flows_visible_and_actionable",
        # Dedicated MIDI probe/discovery test: explicit executables and probes the real sys.executable on purpose.
        "test_windows_defaults_and_midi_routing.py::test_p1_midi_probe_discovery_settings_and_standalone_routing",
    }
)


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _creates_controller_directly(func: ast.AST) -> bool:
    """True when the function body calls the controller class or embeds it in a script string."""
    needle = _CONTROLLER_CLASS + "("
    for node in ast.walk(func):
        if isinstance(node, ast.Call) and _call_name(node) == _CONTROLLER_CLASS:
            return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and needle in node.value:
            return True
    return False


def _find_unisolated_controller_tests(source: str) -> list[str]:
    """Names of test functions that create a controller without isolate_ai_python_discovery.

    Same-module helpers/fixtures that create a controller count for the tests that call or request them.
    """
    tree = ast.parse(source)
    functions: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for top in tree.body:
        if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append((top.name, top))
        elif isinstance(top, ast.ClassDef):
            for item in top.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    functions.append((f"{top.name}.{item.name}", item))

    creators = {func.name for _, func in functions if _creates_controller_directly(func)}
    changed = True
    while changed:
        changed = False
        for _, func in functions:
            if func.name in creators:
                continue
            called = {_call_name(n) for n in ast.walk(func) if isinstance(n, ast.Call)}
            requested = {a.arg for a in func.args.args + func.args.kwonlyargs}
            if called & creators or requested & creators:
                creators.add(func.name)
                changed = True

    offenders: list[str] = []
    for qualname, func in functions:
        if not func.name.startswith("test") or func.name not in creators:
            continue
        requested = {a.arg for a in func.args.args + func.args.kwonlyargs}
        marked = any(_ISOLATION_FIXTURE in ast.unparse(d) for d in func.decorator_list)
        if _ISOLATION_FIXTURE in requested or marked:
            continue
        offenders.append(qualname)
    return offenders


def _scan_test_tree() -> list[str]:
    found: list[str] = []
    for path in sorted(_TESTS_DIR.rglob("test_*.py")):
        rel = path.relative_to(_TESTS_DIR).as_posix()
        for qualname in _find_unisolated_controller_tests(path.read_text(encoding="utf-8")):
            found.append(f"{rel}::{qualname}")
    return found


def test_guard_scanner_flags_unisolated_controller_tests_only() -> None:
    ctrl = _CONTROLLER_CLASS
    source = f"""
import main as main_mod

def test_bare():
    c = main_mod.{ctrl}(use_mock_ai_for_demo=True)

def test_isolated(tmp_path, {_ISOLATION_FIXTURE}):
    c = {ctrl}()

@pytest.mark.usefixtures("{_ISOLATION_FIXTURE}")
def test_marked():
    c = {ctrl}()

def test_embedded_script():
    script = "c = {ctrl}(use_mock_ai_for_demo=True)"

def _make():
    return {ctrl}()

def test_via_helper():
    _make()

def test_via_helper_isolated({_ISOLATION_FIXTURE}):
    _make()

def test_no_controller():
    assert True

class TestGroup:
    def test_in_class(self):
        {ctrl}()
"""
    assert _find_unisolated_controller_tests(source) == [
        "test_bare",
        "test_embedded_script",
        "test_via_helper",
        "TestGroup.test_in_class",
    ]


def test_every_controller_test_isolates_ai_python_discovery_or_is_whitelisted() -> None:
    offenders = [name for name in _scan_test_tree() if name not in _ISOLATION_WHITELIST]
    assert not offenders, (
        f"These tests create a real controller without the {_ISOLATION_FIXTURE} fixture, so a sibling "
        "'.venv-ai' on the dev machine can start the external AI probe. Add the fixture "
        "(and `del` it) or add a commented entry to _ISOLATION_WHITELIST:\n  " + "\n  ".join(offenders)
    )


def test_isolation_whitelist_has_no_stale_entries() -> None:
    present = set(_scan_test_tree())
    stale = sorted(_ISOLATION_WHITELIST - present)
    assert not stale, (
        "Whitelisted tests no longer create a controller without the fixture "
        "(renamed, removed or now isolated). Drop them from _ISOLATION_WHITELIST:\n  " + "\n  ".join(stale)
    )
