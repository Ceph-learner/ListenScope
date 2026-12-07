"""Issue #158: isolated .venv-ai / .venv-midi imports must not require PySide6 or core-GUI deps."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from core.shortcut_bindings import normalize_key_sequence_string

ROOT = Path(__file__).resolve().parent.parent

_AI_AND_STREAMING_MODULES = (
    "core.config",
    "core.settings_store",
    "core.pcm_transport",
    "ai.backend",
    "ai.worker",
    "ai.job_manager",
    "ai.resource_guard",
    "separation.mdx_backend",
    "separation.demucs_backend",
    "streaming.live_separator",
    "streaming.benchmark",
    "streaming.overlap_add",
    "analysis.midi_common",
    "analysis.midi_transcription",
    "scripts.check_env",
)


def _run_without_gui_deps(script_body: str) -> subprocess.CompletedProcess[str]:
    prologue = (
        "import importlib, sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "for k in list(sys.modules):\n"
        "    if k.split('.', 1)[0] in ('PySide6', 'shiboken6', 'pyqtgraph', 'sounddevice', 'librosa'):\n"
        "        sys.modules.pop(k, None)\n"
        "class _BlockCoreOnly:\n"
        "    BLOCKED = ('PySide6', 'shiboken6', 'pyqtgraph', 'sounddevice', 'librosa')\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        top = fullname.split('.', 1)[0]\n"
        "        if top in self.BLOCKED:\n"
        "            raise ModuleNotFoundError(f'No module named {top!r}', name=top)\n"
        "        return None\n"
        "sys.meta_path.insert(0, _BlockCoreOnly())\n"
    )
    return subprocess.run(
        [sys.executable, "-c", prologue + script_body],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_ai_and_streaming_modules_import_without_pyside6() -> None:
    modules_repr = repr(_AI_AND_STREAMING_MODULES)
    proc = _run_without_gui_deps(
        f"for name in {modules_repr}:\n"
        "    importlib.import_module(name)\n"
        "from core.config import AIConfig\n"
        "cfg = AIConfig()\n"
        "assert cfg.mdx_overlap >= 0.0\n"
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_settings_store_roundtrip_works_without_pyside6(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    proc = _run_without_gui_deps(
        "from pathlib import Path\n"
        "from core.settings_store import load_settings, save_settings\n"
        f"target = Path({str(cfg_path)!r})\n"
        "settings = load_settings(target)\n"
        "settings.shortcut_bindings = {'loop': 'K'}\n"
        "save_settings(settings, target)\n"
        "loaded = load_settings(target)\n"
        "assert loaded.shortcut_bindings.get('loop') == 'K'\n"
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_no_top_level_qt_imports_in_ai_worker_reachable_modules() -> None:
    gui_only_core = {"bootstrap_manager.py", "i18n.py"}
    forbidden_roots = {"PySide6", "PyQt5", "PyQt6", "pyqtgraph", "shiboken6"}
    scan_dirs = ("ai", "separation", "streaming", "analysis", "audio", "core")
    offenders: list[str] = []

    for pkg in scan_dirs:
        for py_file in sorted((ROOT / pkg).glob("*.py")):
            if pkg == "core" and py_file.name in gui_only_core:
                continue
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".", 1)[0] in forbidden_roots:
                            offenders.append(f"{pkg}/{py_file.name}:{node.lineno} import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.module.split(".", 1)[0] in forbidden_roots:
                        offenders.append(f"{pkg}/{py_file.name}:{node.lineno} from {node.module}")

    assert not offenders, "Top-level Qt/GUI imports found outside ui/: " + ", ".join(offenders)


def test_shortcut_normalization_still_uses_qkeysequence_when_pyside6_present() -> None:
    assert normalize_key_sequence_string("ctrl+space") == "Ctrl+Space"
    assert normalize_key_sequence_string("not-a-valid-key-xyz") == ""
