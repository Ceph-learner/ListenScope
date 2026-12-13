# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for ListenScope Core Desktop Application (Windows).

Architecture (Section 21):
- Bundles ONLY Core GUI (PySide6 + pyqtgraph), WASAPI audio capture (proctap + pycaw + PyAudioWPatch),
  and CPU real-time DSP (numpy + scipy + librosa).
- Explicitly excludes heavy CUDA / PyTorch / ONNX Runtime / Demucs / Basic Pitch packages so the
  packaged Core folder stays lightweight (<1GB RAM) and launches instantly.
- AI separation runs out-of-process in the user's isolated `.venv-ai` interpreter configured via
  Settings -> `ai_python_executable` or `--ai-python`.
"""

from pathlib import Path
import logging

logger = logging.getLogger(__name__)

try:
    from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs
except Exception:
    collect_all = None
    collect_dynamic_libs = None

block_cipher = None
project_root = Path(SPECPATH).resolve().parent

extra_binaries = []
extra_datas = []
extra_hiddenimports = []
if collect_dynamic_libs is not None:
    for pkg_name in ("proctap", "soundfile", "_soundfile_data", "pyaudiowpatch"):
        try:
            extra_binaries.extend(collect_dynamic_libs(pkg_name))
        except Exception:
            logger.debug("PyInstaller collect_dynamic_libs failed for %s", pkg_name, exc_info=True)
if collect_all is not None:
    seen_bins = set()
    seen_datas = set()
    for winrt_pkg in (
        "winrt",
        "winrt.system",
        "winrt.windows.foundation",
        "winrt.windows.foundation.collections",
        "winrt.windows.media.control",
    ):
        try:
            w_datas, w_bins, w_hidden = collect_all(winrt_pkg)
            for item in w_datas:
                if item not in seen_datas:
                    seen_datas.add(item)
                    extra_datas.append(item)
            for item in w_bins:
                if item not in seen_bins:
                    seen_bins.add(item)
                    extra_binaries.append(item)
            for mod in w_hidden:
                if mod not in extra_hiddenimports:
                    extra_hiddenimports.append(mod)
        except Exception:
            logger.debug("PyInstaller collect_all failed for %s", winrt_pkg, exc_info=True)

if (project_root / "core" / "_build_info.py").exists():
    extra_hiddenimports.append("core._build_info")

a = Analysis(
    [str(project_root / "main.py")],
    pathex=[str(project_root)],
    binaries=extra_binaries,
    datas=[
        (str(project_root / "README.md"), "."),
        (str(project_root / "LICENSE"), "."),
        (str(project_root / "THIRD_PARTY_NOTICES.md"), "."),
        (str(project_root / "ACKNOWLEDGMENTS.md"), "."),
        (str(project_root / "licenses"), "licenses"),
        (str(project_root / "requirements-ai.txt"), "."),
        (str(project_root / "constraints-ai-cu128.txt"), "."),
        (str(project_root / "requirements-midi.txt"), "."),
        (str(project_root / "ai"), "ai"),
        (str(project_root / "separation"), "separation"),
        (str(project_root / "streaming"), "streaming"),
        (str(project_root / "audio"), "audio"),
        (str(project_root / "core"), "core"),
        (str(project_root / "analysis"), "analysis"),
        (str(project_root / "scripts"), "scripts"),
        (str(project_root / "ui" / "assets" / "listenscope.ico"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "listenscope.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "listenscope_master_light.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "listenscope_tray_white.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "listenscope_tray_black.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "icons"), "ui/assets/icons"),
        (str(project_root / "ui" / "assets" / "acid_check_dark.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "acid_check_light.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "acid_chevron_down_light.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "acid_chevron_down_dark.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "acid_chevron_up_light.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "acid_chevron_up_dark.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "classic_chevron_down_light.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "classic_chevron_down_dark.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "classic_chevron_up_light.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "classic_chevron_up_dark.svg"), "ui/assets"),
        (str(project_root / "ui" / "assets" / "settings"), "ui/assets/settings"),
        *extra_datas,
    ],
    hiddenimports=[
        "proctap",
        "pycaw",
        "comtypes",
        "pyaudiowpatch",
        "pynvml",
        "sounddevice",
        "soundfile",
        "mido",
        "pyqtgraph",
        "winrt",
        "winrt.system",
        "winrt.windows.foundation",
        "winrt.windows.foundation.collections",
        "winrt.windows.media.control",
        *extra_hiddenimports,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch",
        "torchaudio",
        "torchvision",
        "triton",
        "onnxruntime",
        "audio_separator",
        "demucs",
        "basic_pitch",
        "tensorflow",
        "jax",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ListenScope",
    icon=str(project_root / "ui" / "assets" / "listenscope.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ListenScopeCore",
)
