"""Unit tests for Windows QT_QPA_FONTDIR and external .venv-ai discovery test isolation."""

from __future__ import annotations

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
