import os
import subprocess
import sys
from pathlib import Path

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
