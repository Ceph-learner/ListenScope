"""ListenScope MainWindow: desktop UI uniting capture, real-time DSP, 120s A/B, AI separation, mixer, and Emergency Stop."""

from __future__ import annotations

import ctypes
from dataclasses import replace
import logging
from pathlib import Path
import sys
if sys.platform == "win32":
    import ctypes.wintypes
from typing import Any, Optional
import weakref

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

try:
    from PySide6 import QtSvg
except Exception:  # pragma: no cover
    QtSvg = None  # type: ignore[assignment]

try:
    import shiboken6
except Exception:  # pragma: no cover
    shiboken6 = None  # type: ignore[assignment]


def _is_qt_valid(obj: object) -> bool:
    if obj is None:
        return False
    if shiboken6 is not None:
        try:
            return bool(shiboken6.isValid(obj))
        except Exception:
            return False
    return True

from ai.models import MODEL_REGISTRY, list_models
from audio.playback import StemMixerEngine
from ui.ab_nudge_utils import nudge_step_seconds, snap_ago_to_grid
from core.appearance import Appearance
from core.config import AIConfig, ResourceLimits
from core.i18n import (
    bind_combo_item,
    bind_header,
    bind_tab,
    bind_tr,
    get_current_language,
    set_i18n_text,
    tr,
    tr_key,
    tr_key_lang,
    tr_telemetry,
    translate_text,
    translate_widget_tree,
)
from core.logging import PerformanceRecord
from core.models import (
    AIJobProgress,
    AIJobResult,
    AIJobState,
    AnalysisSnapshot,
    AudioProcessInfo,
    CaptureMode,
    CaptureStats,
    LiveSeparationMetrics,
    MidiTranscriptionResult,
    ResourceSnapshot,
    ResourceStatus,
    StemDeepAnalysisReport,
    SystemHardwareReport,
)
from core.paths import default_export_dir, get_bundle_root
from core.shortcut_bindings import (
    DEFAULT_SHORTCUT_BINDINGS,
    bindings_for_shortcut_install,
    effective_bindings,
    resolve_binding_overrides,
)

_F1_HELP_KEY = DEFAULT_SHORTCUT_BINDINGS.get("help_f1", "F1")  # phase2e contract

_QKEY_EVENT_CLS = QtGui.QKeyEvent
_SHORTCUT_OVERRIDE_EVENT_TYPE = QtCore.QEvent.Type.ShortcutOverride
_TEXT_INPUT_PASS_MODS = (
    QtCore.Qt.KeyboardModifier.ControlModifier | QtCore.Qt.KeyboardModifier.AltModifier
)
_TEXT_INPUT_WIDGET_TYPES = (
    QtWidgets.QLineEdit,
    QtWidgets.QAbstractSpinBox,
    QtWidgets.QPlainTextEdit,
)


class _TextInputGuard(QtCore.QObject):
    """Process-wide QApplication eventFilter suppressing bare shortcuts while editing text."""

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:  # type: ignore[override]
        if type(event) is not _QKEY_EVENT_CLS and not isinstance(event, _QKEY_EVENT_CLS):
            return False
        if event.type() is not _SHORTCUT_OVERRIDE_EVENT_TYPE:
            return False
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, _TEXT_INPUT_WIDGET_TYPES):
            kev = event  # type: ignore[assignment]
            if not (kev.modifiers() & _TEXT_INPUT_PASS_MODS):
                event.accept()
                return True
        return False


_TEXT_INPUT_GUARD_OWNERS: dict[int, weakref.ref[Any]] = {}
_TEXT_INPUT_GUARD_INSTANCE: _TextInputGuard | None = None
_TEXT_INPUT_GUARD_APP_REF: weakref.ref[QtCore.QCoreApplication] | None = None


def _prune_text_input_guard_owners() -> None:
    for owner_id, ref in list(_TEXT_INPUT_GUARD_OWNERS.items()):
        owner = ref()
        if owner is None or not _is_qt_valid(owner) or getattr(owner, "_tearing_down", False):
            _TEXT_INPUT_GUARD_OWNERS.pop(owner_id, None)

from .appearance import (
    AppearanceDialog,
    _blend,
    appearance_stylesheet,
    apply_plot_appearance,
    detect_system_is_dark,
    set_widget_tone,
)
from .chroma_widget import ChromaAndHarmonyWidget
from .first_run_coach import FirstRunCoachBanner
from .help_badge import (
    HelpBadge,
    install_focus_animations,
    install_tooltip_guard,
    set_focus_animations_enabled,
    set_help_language,
    set_help_mode_enabled,
    set_help_theme,
)
from .acid_style import (
    AcidBarcodeFooter,
    AcidTabBar,
    ChamferBadge,
    ElidedLabel,
    FlowLayout,
    HazardStripeBar,
    MarqueeComboBox,
    SignalLockDot,
    TelemetryHeader,
    TelemetryPulseStrip,
    TopbarElideLabel,
    WindowGlyphButton,
    WorkspaceRailHandle,
    acid_stylesheet,
    apply_acid_plot_theme,
    get_acid_palette,
    is_acid_eligible,
    load_lucide_icon,
    resolve_acid_variant,
)
from .mixer_widget import StemMixerWidget
from .resource_widget import ResourceMonitorBar, ResourceStatusPanel
from .settings_dialog import SettingsDialog
from .shortcut_cheatsheet import ShortcutCheatsheetDialog
from .snap_layout import HTMAXBUTTON, logical_rect_to_device, snap_hit_test
from .spectrum_widget import SpectrumAnalysisWidget

logger = logging.getLogger(__name__)


DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #14161A;
    color: #E6EAF0;
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-size: 12px;
}
QGroupBox {
    border: 1px solid #2C323C;
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 10px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #B4BECB;
}
QPushButton {
    background-color: #232830;
    border: 1px solid #38414E;
    border-radius: 5px;
    padding: 5px 10px;
}
QPushButton:hover {
    background-color: #2E3540;
}
QPushButton:checked {
    background-color: #1F6FEB;
    border-color: #4EA8DE;
}
QPushButton:disabled {
    color: #6B7480;
    background-color: #1B1E24;
}
QCheckBox { spacing: 8px; padding: 2px 8px 2px 2px; }
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid #B4BECB;
    border-radius: 3px;
    background: #1A1E24;
}
QCheckBox::indicator:checked {
    border: 1px solid #7EE2B8;
    background: #7EE2B8;
}
QCheckBox::indicator:disabled { border-color: #6B7480; }
QCheckBox::indicator:checked:disabled { background: #6B7480; }
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QTableWidget {
    background-color: #1A1E24;
    border: 1px solid #303742;
    border-radius: 4px;
    padding: 3px 6px;
}
QTabWidget::pane {
    border: 1px solid #2C323C;
}
QTabBar::tab {
    background: #1C2026;
    padding: 7px 14px;
    border: 1px solid #2C323C;
    border-bottom: none;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
}
QTabBar::tab:selected {
    background: #28303B;
    color: #7EE2B8;
    font-weight: 600;
}
"""


_CACHED_APP_ICONS: dict[bool, QtGui.QIcon] = {}


def _is_windows_taskbar_light() -> bool:
    """Read Windows HKCU SystemUsesLightTheme; fallback to False (white tray icon) when unreadable."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            return bool(int(val) == 1)
    except Exception:
        return False


def _load_tray_icon(*, taskbar_light: Optional[bool] = None) -> QtGui.QIcon:
    """Load monochrome tray icon matching Windows taskbar theme (tray_black on light, tray_white on dark)."""
    assets_dir = get_bundle_root() / "ui" / "assets"
    if not assets_dir.exists():
        assets_dir = Path(__file__).resolve().parent / "assets"
    is_light = _is_windows_taskbar_light() if taskbar_light is None else bool(taskbar_light)
    name = "listenscope_tray_black.svg" if is_light else "listenscope_tray_white.svg"
    svg_path = assets_dir / name
    icon = QtGui.QIcon()
    if svg_path.exists() and QtSvg is not None:
        renderer = QtSvg.QSvgRenderer(str(svg_path))
        if renderer.isValid():
            for px in (16, 20, 24, 32, 48):
                pm = QtGui.QPixmap(px, px)
                pm.fill(QtCore.Qt.GlobalColor.transparent)
                painter = QtGui.QPainter(pm)
                painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
                renderer.render(painter, QtCore.QRectF(0, 0, px, px))
                painter.end()
                if not pm.isNull():
                    icon.addPixmap(pm)
    return icon if not icon.isNull() else _load_app_icon()


def _load_app_icon(*, light: bool = False) -> QtGui.QIcon:
    """Load ListenScope master emblem (master_light for light theme, master_dark/ico for dark)."""
    cached = _CACHED_APP_ICONS.get(light)
    if cached is not None and not cached.isNull():
        return cached
    assets_dir = get_bundle_root() / "ui" / "assets"
    if not (assets_dir / "listenscope.svg").exists() and not (assets_dir / "listenscope.ico").exists():
        assets_dir = Path(__file__).resolve().parent / "assets"
    icon = QtGui.QIcon()
    svg_name = "listenscope_master_light.svg" if light else "listenscope.svg"
    svg_path = assets_dir / svg_name
    if not svg_path.exists():
        svg_path = assets_dir / "listenscope.svg"
    ico_path = assets_dir / "listenscope.ico"
    if svg_path.exists() and QtSvg is not None:
        try:
            renderer = QtSvg.QSvgRenderer(str(svg_path))
            if renderer.isValid():
                for px in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
                    pm = QtGui.QPixmap(px, px)
                    pm.fill(QtCore.Qt.GlobalColor.transparent)
                    painter = QtGui.QPainter(pm)
                    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
                    renderer.render(painter, QtCore.QRectF(0, 0, px, px))
                    painter.end()
                    if not pm.isNull():
                        icon.addPixmap(pm)
        except Exception:
            logger.debug("App icon SVG render failed", exc_info=True)
    if not light and ico_path.exists():
        icon.addFile(str(ico_path))
    if svg_path.exists() and icon.isNull():
        icon.addFile(str(svg_path))
    _CACHED_APP_ICONS[light] = icon
    return icon


def _set_label_cached(label: QtWidgets.QLabel, text: str) -> None:
    label.setProperty("_ls_orig_text", text)
    rendered = translate_text(text, get_current_language()) if text else text
    if label.text() != rendered:
        label.setText(rendered)


def _infer_banner_tone(text: str) -> str:
    low = text.lower()
    if text.startswith("❌") or text.startswith("[ERR]") or "failed" in low or "error" in low:
        return "error"
    if (
        text.startswith("⚠️")
        or text.startswith("[WARN]")
        or "e-stop" in low
        or "loopback" in low
        or "blocked" in low
    ):
        return "warn"
    if text.startswith("✅") or text.startswith("[OK]"):
        return "ok"
    return "info"


class _MainShellFrame(QtWidgets.QFrame):
    """Outer shell frame supporting rounded frameless clipping and optional custom background wallpaper (non-Acid only)."""

    def __init__(self, main_win: "ListenScopeMainWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._main_win = main_win
        self.setObjectName("mainShellFrame")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._wallpaper_path: str = ""
        self._wallpaper_pix: Optional[QtGui.QPixmap] = None

    def set_wallpaper_path(self, path: str) -> None:
        norm = str(path or "").strip()
        if norm == self._wallpaper_path:
            return
        self._wallpaper_path = norm
        self._wallpaper_pix = None
        if norm and Path(norm).is_file():
            pix = QtGui.QPixmap(norm)
            if not pix.isNull():
                self._wallpaper_pix = pix
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # type: ignore[override]
        if self._wallpaper_pix is not None and not self._wallpaper_pix.isNull():
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
            rect = QtCore.QRectF(self.rect())
            is_frameless_rounded = bool(self.property("frameless")) and not self._main_win.isMaximized()
            if is_frameless_rounded:
                clip = QtGui.QPainterPath()
                clip.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 10.0, 10.0)
                painter.setClipPath(clip)
            scaled = self._wallpaper_pix.scaled(
                self.size(),
                QtCore.Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - self.width()) // 2)
            sy = max(0, (scaled.height() - self.height()) // 2)
            painter.drawPixmap(0, 0, scaled, sx, sy, self.width(), self.height())
            appearance = getattr(self._main_win, "appearance", Appearance())
            bg_hex, _, _ = appearance.effective_colors(system_is_dark=self._main_win._system_is_dark)
            scrim = QtGui.QColor(bg_hex)
            scrim.setAlpha(182)
            painter.fillRect(self.rect(), scrim)
            painter.end()
        super().paintEvent(event)


class ExperimentalLiveWidget(QtWidgets.QWidget):
    """Phase 8 Experimental Near-Real-Time 2-Stem tab (default OFF)."""

    benchmark_requested = QtCore.Signal(str)
    start_requested = QtCore.Signal(str)
    stop_requested = QtCore.Signal()
    balance_changed = QtCore.Signal(float, float)

    def __init__(self, ai_config: AIConfig, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.ai_config = ai_config
        self._pending_start = False
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QtWidgets.QScrollArea(self)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        content = QtWidgets.QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        root = QtWidgets.QVBoxLayout(content)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(6)
        hdr_row = QtWidgets.QHBoxLayout()
        hdr_row.addWidget(TelemetryHeader("LIVE ENGINE // 2-STEM STREAMING", tr_key("main.experimental_near-realtime_vocal_instrumental_separa")), 1)
        hdr_row.addWidget(
            HelpBadge(title_key='main.38bca6', explanation_key='main.7254ff')
        )
        root.addLayout(hdr_row)

        banner = QtWidgets.QLabel("")
        bind_tr(banner, "main.experimental_near-realtime_2-stem_split_vocals_instr")
        banner.setWordWrap(True)
        banner.setObjectName("bannerNotice")
        set_widget_tone(banner, "warn")
        root.addWidget(banner)

        ctrl = QtWidgets.QHBoxLayout()
        self.model_combo = MarqueeComboBox()
        self.model_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for m in list_models(stem_mode="2stem", ai_config=ai_config, include_experimental=False):
            self.model_combo.addItem(f"{m.display_name} [{m.architecture}]", m.model_id)

        self.bench_btn = QtWidgets.QPushButton("")
        bind_tr(self.bench_btn, "main.run_rtf_speed_benchmark", setter="setText")
        self.bench_btn.clicked.connect(lambda: self.benchmark_requested.emit(self.selected_model_id()))
        self.toggle_btn = QtWidgets.QPushButton("")
        bind_tr(self.toggle_btn, "main.start_experimental_live_split", setter="setText")
        self.toggle_btn.setObjectName("acidPrimaryBtn")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.clicked.connect(self._on_toggle)

        ctrl.addWidget(QtWidgets.QLabel(tr_key("main.2-stem_model")))
        ctrl.addWidget(self.model_combo, 1)
        ctrl.addWidget(self.bench_btn)
        ctrl.addWidget(self.toggle_btn)
        root.addLayout(ctrl)

        self.bench_lbl = QtWidgets.QLabel("")
        bind_tr(self.bench_lbl, "main.benchmark_result_not_run_yet", setter="setText")
        self.bench_lbl.setObjectName("monoTelemetry")
        self.bench_lbl.setWordWrap(True)
        root.addWidget(self.bench_lbl)

        # Balance sliders
        bal_box = QtWidgets.QGroupBox(tr_key("main.mix_balance_live_vocal_instrumental_ratio"))
        bal_form = QtWidgets.QFormLayout(bal_box)
        bal_form.setContentsMargins(8, 5, 8, 5)
        bal_form.setVerticalSpacing(4)
        self.vocals_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.vocals_slider.setRange(0, 150)
        self.vocals_slider.setValue(100)
        self.inst_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.inst_slider.setRange(0, 150)
        self.inst_slider.setValue(100)
        self.vocals_slider.valueChanged.connect(self._emit_balance)
        self.inst_slider.valueChanged.connect(self._emit_balance)
        bal_form.addRow(tr_key("main.vocals"), self.vocals_slider)
        bal_form.addRow(tr_key("main.instrumental"), self.inst_slider)
        root.addWidget(bal_box)

        # Telemetry metrics
        met_box = QtWidgets.QGroupBox(tr_key("main.stream_telemetry_live_separation_metrics"))
        met_grid = QtWidgets.QGridLayout(met_box)
        met_grid.setContentsMargins(8, 5, 8, 5)
        met_grid.setVerticalSpacing(3)
        self.lbl_state = QtWidgets.QLabel("")
        bind_tr(self.lbl_state, "main.status_off_default", setter="setText")
        self.lbl_latency = QtWidgets.QLabel("")
        bind_tr(self.lbl_latency, "main.latency_0_0_ms", setter="setText")
        self.lbl_rtf = QtWidgets.QLabel("RTF: 0.000")
        self.lbl_mem = QtWidgets.QLabel("")
        bind_tr(self.lbl_mem, "main.ram_core_worker_-", setter="setText")
        self.lbl_vram = QtWidgets.QLabel("")
        bind_tr(self.lbl_vram, "main.free_vram_gpu_-", setter="setText")
        self.lbl_buf = QtWidgets.QLabel("")
        bind_tr(self.lbl_buf, "main.output_buffer_0_00_s", setter="setText")
        for lbl in (self.lbl_state, self.lbl_latency, self.lbl_rtf, self.lbl_mem, self.lbl_vram, self.lbl_buf):
            lbl.setObjectName("monoTelemetry")
        self.lbl_playback_health = QtWidgets.QLabel("")
        bind_tr(self.lbl_playback_health, "main.input_skips_0_output_drops_0_frames_rebuffers_0_audi", setter="setText")
        self.lbl_playback_health.setObjectName("mutedCaption")
        self.lbl_playback_health.setWordWrap(True)
        met_grid.addWidget(self.lbl_state, 0, 0, 1, 2)
        met_grid.addWidget(self.lbl_latency, 1, 0)
        met_grid.addWidget(self.lbl_rtf, 1, 1)
        met_grid.addWidget(self.lbl_mem, 2, 0)
        met_grid.addWidget(self.lbl_vram, 2, 1)
        met_grid.addWidget(self.lbl_buf, 3, 0, 1, 2)
        met_grid.addWidget(self.lbl_playback_health, 4, 0, 1, 2)
        root.addWidget(met_box)
        root.addStretch(1)

    def selected_model_id(self) -> str:
        return str(self.model_combo.currentData() or "mdx_low_vram_2stem")

    @property
    def pending_start(self) -> bool:
        return self._pending_start

    def set_pending_start(self, pending: bool) -> None:
        self._pending_start = bool(pending)
        self.toggle_btn.blockSignals(True)
        if pending:
            self.toggle_btn.setEnabled(False)
            self.toggle_btn.setChecked(True)
            self.toggle_btn.setText("")
            bind_tr(self.toggle_btn, "main.benchmark_starting", setter="setText")
        else:
            self.toggle_btn.setEnabled(True)
        self.toggle_btn.blockSignals(False)

    def _on_toggle(self, checked: bool) -> None:
        if checked:
            self.set_pending_start(True)
            self.start_requested.emit(self.selected_model_id())
        else:
            self.set_pending_start(False)
            self.stop_requested.emit()

    def _emit_balance(self) -> None:
        self.balance_changed.emit(self.vocals_slider.value() / 100.0, self.inst_slider.value() / 100.0)

    @QtCore.Slot(str)
    def set_benchmark_text(self, text: str) -> None:
        _set_label_cached(self.bench_lbl, text)

    def update_metrics(self, m: LiveSeparationMetrics) -> None:
        if m.active:
            self._pending_start = False
        self.toggle_btn.blockSignals(True)
        if self._pending_start and not m.active:
            if self.toggle_btn.isEnabled():
                self.toggle_btn.setEnabled(False)
            if not self.toggle_btn.isChecked():
                self.toggle_btn.setChecked(True)
            if self.toggle_btn.text() != tr_key("main.benchmark_starting"):
                self.toggle_btn.setText(tr_key("main.benchmark_starting"))
        else:
            if not self.toggle_btn.isEnabled():
                self.toggle_btn.setEnabled(True)
            if self.toggle_btn.isChecked() != m.active:
                self.toggle_btn.setChecked(m.active)
            target_btn_txt = tr_key("main.stop_live_separation") if m.active else tr_key("main.start_experimental_live_split")
            if self.toggle_btn.text() != target_btn_txt:
                self.toggle_btn.setText(target_btn_txt)
        self.toggle_btn.blockSignals(False)

        _set_label_cached(
            self.lbl_state,
            tr_key("main.a689a7", v0=translate_text(m.status_message, get_current_language())),
        )
        _set_label_cached(self.lbl_latency, tr_key("main.0b5126", v0=f"{m.latency_ms:.1f}"))
        rtf_extra = tr_key("main.realtime_ok_paren") if 0 < m.rtf < 1.0 else ""
        _set_label_cached(self.lbl_rtf, tr_key("main.aab250", v0=f"{m.rtf:.3f}", v1=rtf_extra))
        _set_label_cached(
            self.lbl_mem,
            tr_key("main.3ec46d", v0=f"{m.main_ram_mb:.1f}", v1=f"{m.worker_ram_mb:.1f}"),
        )
        vram_txt = f"{m.vram_free_mb:.0f} MB" if m.vram_free_mb is not None else "N/A"
        util_txt = f"{m.gpu_util_pct:.0f}%" if m.gpu_util_pct is not None else "N/A"
        _set_label_cached(self.lbl_vram, tr_key("main.246952", v0=vram_txt, v1=util_txt))
        _set_label_cached(
            self.lbl_buf,
            tr_key("main.e10a41", v0=f"{m.buffer_seconds:.2f}", v1=f"{m.max_buffer_seconds:.1f}"),
        )
        _set_label_cached(
            self.lbl_playback_health,
            tr_key(
                "main.585318",
                v0=m.dropped_chunks,
                v1=m.output_overwritten_frames,
                v2=m.playback_rebuffers,
                v3=m.device_underflows,
            ),
        )


class ListenScopeMainWindow(QtWidgets.QMainWindow):
    """Primary desktop interface for ListenScope."""

    capture_toggle_requested = QtCore.Signal(bool, object)  # (start_bool, source_descriptor_dict)
    refresh_sources_requested = QtCore.Signal()
    ab_select_recent_requested = QtCore.Signal(float)
    ab_set_range_sec_requested = QtCore.Signal(float, float)
    ab_nudge_requested = QtCore.Signal(str, float)
    ab_mark_playhead_requested = QtCore.Signal(str)
    ab_snap_requested = QtCore.Signal()
    ab_play_requested = QtCore.Signal()
    ab_stop_requested = QtCore.Signal()
    ab_loop_toggled = QtCore.Signal(bool)
    ab_speed_changed = QtCore.Signal(float)
    ab_export_wav_requested = QtCore.Signal(str)
    ai_separate_requested = QtCore.Signal(str, str, int, bool)  # (stem_mode, model_id, segment, use_gpu)
    emergency_stop_requested = QtCore.Signal()
    settings_applied = QtCore.Signal(object, object, str)
    appearance_applied = QtCore.Signal()
    history_view_changed = QtCore.Signal()
    import_audio_requested = QtCore.Signal(str)
    toggle_playback_requested = QtCore.Signal()
    ab_bookmark_save_requested = QtCore.Signal(str)
    ab_bookmark_select_requested = QtCore.Signal(int)
    ab_bookmark_delete_requested = QtCore.Signal(int)
    restart_requested = QtCore.Signal()
    close_behavior_changed = QtCore.Signal(str)
    shortcut_bindings_changed = QtCore.Signal()
    check_updates_requested = QtCore.Signal()
    first_run_coach_dismissed = QtCore.Signal()

    def __init__(
        self,
        *,
        hardware_report: SystemHardwareReport,
        resource_limits: ResourceLimits,
        ai_config: AIConfig,
        mixer_engine: StemMixerEngine,
        ai_python_executable: str = "",
        midi_python_executable: str = "",
        ffmpeg_executable: str = "",
        parent: QtWidgets.QWidget | None = None,
        appearance: Appearance = Appearance(),
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ListenScope — AUDIO TELEMETRY · A/B LOOP · SAFE AI SEPARATION")
        self.setMinimumSize(500, 520)
        self.setMouseTracking(True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover, True)
        app_icon = _load_app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
            app_inst_gui = QtWidgets.QApplication.instance()
            if isinstance(app_inst_gui, QtWidgets.QApplication) and app_inst_gui.windowIcon().isNull():
                app_inst_gui.setWindowIcon(app_icon)

        self._tearing_down = False
        self._hardware_report = hardware_report
        self._resource_limits = resource_limits
        self._ai_config = ai_config
        self._ai_python_executable = ai_python_executable
        self._midi_python_executable = midi_python_executable
        self._ffmpeg_executable = str(ffmpeg_executable or "").strip()
        self._last_verified_ai_probe: Optional[dict[str, Any]] = None
        self._closing_handler = None
        self._last_capture_banner: Optional[str] = None
        self._dismissed_capture_banner: Optional[str] = None
        self._syncing_ab_region = False
        self._ab_spins_dirty: bool = False
        self._dragging_ab_region: bool = False
        self._ab_region_drag_anchor: tuple[float, float] | None = None
        self._history_onset_ago_secs: list[float] | None = None
        self._snap_oldest_frame: int = 0
        self._snap_newest_frame: int = 0
        self._snap_sample_rate: int = 48000
        self._ab_nudge_handled_by_controller: bool = False
        self._has_manual_ab_selection: bool = False
        self._ab_selection_duration_sec: float = 0.0
        self._has_buffered_audio: bool = False
        self._system_is_dark = detect_system_is_dark()
        self._acid_variant: Optional[str] = None
        self._static_lock: bool = False
        self._freeze_screen: bool = False
        self._bottom_panel_collapsed: bool = False
        self._ab_more_user_override: Optional[bool] = None
        self._compact_window_mode: bool = False
        self._active_settings_dialog: Optional[SettingsDialog] = None
        self._style_hints_connected = False
        self._frameless_applied: Optional[bool] = None
        self._drag_offset: Optional[QtCore.QPoint] = None
        self._resize_edges = QtCore.Qt.Edge(0)
        self._resize_start_global: Optional[QtCore.QPoint] = None
        self._resize_start_geom: Optional[QtCore.QRect] = None
        self._win11_dwm_rounded: bool = False
        self._force_quit: bool = False
        self.close_behavior: str = "ask"
        self.auto_check_updates: bool = True
        self.include_prerelease_updates: bool = False
        self.update_mirror_prefix: str = ""
        self.skipped_update_version: str = ""
        self.last_update_check_ts: float = 0.0
        self._tray_icon: Optional[QtWidgets.QSystemTrayIcon] = None
        self._tray_notified: bool = False
        self._telemetry_phase: float = 0.0
        self._initial_centered = False

        self._last_capture_status_txt = tr_key("main.idle")
        self._last_coverage_txt = tr_key("main.9e37f5")
        self._last_ai_badge_txt = "AI: Idle"
        self._last_capture_stats: Optional[CaptureStats] = None
        self._capture_compact_mode: bool = False
        self._topbar_collapse_stage: int = 0
        self._is_sec_icon_only: bool = False
        self._is_estop_short_top: bool = False
        self._in_responsive_layout: bool = False
        self._initializing_geometry: bool = False
        self._has_explicit_layout: bool = False
        self._last_capture_hint_w: int = 0
        self._last_resource_hint_w: int = 0
        self._loopback_device_name: str = ""
        self._hist_x_key: Optional[tuple[int, float, float]] = None
        self._hist_x_buf: Optional[np.ndarray] = None
        self._last_hist_empty = False
        from collections import deque
        self._latency_samples: deque[float] = deque(maxlen=30)
        self._process_cpu_proc: Any = None
        self._last_cpu_poll_ts: float = 0.0
        self._last_cpu_pct: Optional[float] = None

        app_inst = QtGui.QGuiApplication.instance()
        if app_inst is not None:
            try:
                app_inst.styleHints().colorSchemeChanged.connect(self._on_system_color_scheme_changed)
                self._style_hints_connected = True
            except Exception:
                logger.debug("styleHints colorSchemeChanged connect failed", exc_info=True)

        self._shortcut_binding_overrides: dict[str, str] = {}
        self._managed_shortcuts: list[QtGui.QShortcut] = []
        self._pre_fullscreen_geometry: QtCore.QByteArray | None = None
        self._install_text_input_guard()

        self._shell_frame = _MainShellFrame(self)
        self._shell_frame.setMouseTracking(True)
        self._shell_frame.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover, True)
        self._shell_frame.installEventFilter(self)
        self.setCentralWidget(self._shell_frame)
        main_layout = QtWidgets.QVBoxLayout(self._shell_frame)
        self._workspace_layout = main_layout
        main_layout.setContentsMargins(8, 6, 8, 6)
        main_layout.setSpacing(5)

        # 1. SINGLE-ROW COMMAND HEADER (<=56px): Brand + Audio Input + Capture + Freeze | Resource + AI + Theme + Settings + E-STOP + Window Controls
        self._topbar_frame = self._top_bar = topbar_frame = QtWidgets.QFrame()
        topbar_frame.setObjectName("acidTopbar")
        topbar_frame.setMaximumHeight(54)
        topbar_frame.installEventFilter(self)
        self._topbar_v = topbar_v = QtWidgets.QVBoxLayout(topbar_frame)
        topbar_v.setContentsMargins(8, 4, 8, 4)
        topbar_v.setSpacing(0)

        self._topbar_cmd_row = row_cmd = QtWidgets.QHBoxLayout()
        row_cmd.setContentsMargins(0, 0, 0, 0)
        row_cmd.setSpacing(4)

        self._brand_badge = ChamferBadge("LS", size=QtCore.QSize(28, 28), chamfer=6)
        self._brand_badge.setToolTip("")
        bind_tr(self._brand_badge, "main.listenscope_realtime_audio_analysis_guitar_practice_", setter="setToolTip")
        self._brand_eye = ElidedLabel("LISTENSCOPE // AUDIO TELEMETRY")
        self._brand_eye.setObjectName("brandEyebrow")
        self._brand_eye.setVisible(False)
        self._brand_title = QtWidgets.QLabel("ListenScope")
        self._brand_title.setObjectName("telemetryTitle")
        self._brand_title.setVisible(False)
        self._header_pulse = TelemetryPulseStrip(bar_count=6)
        self._header_pulse.setVisible(False)
        self._acid_hero_echo_lbl = QtWidgets.QLabel("WORKBENCH")
        self._acid_hero_echo_lbl.setObjectName("acidEchoTitle")
        self._acid_hero_echo_lbl.setVisible(False)
        self._acid_hero_sub_lbl = QtWidgets.QLabel("")
        bind_tr(self._acid_hero_sub_lbl, "main.live_spectrum_120s_stem_terminal", setter="setText")
        self._acid_hero_sub_lbl.setObjectName("acidHeroSub")
        self._acid_hero_sub_lbl.setVisible(False)

        row_cmd.addWidget(self._brand_badge)

        self._src_pill = QtWidgets.QLabel("")
        bind_tr(self._src_pill, "main.audio_in_source", setter="setText")
        self._src_pill.setObjectName("telemetryPill")
        self._src_pill.setVisible(False)
        self._is_narrow_top: bool = False
        self.source_combo = MarqueeComboBox()
        src_fm = self.source_combo.fontMetrics()
        self.source_combo.setMinimumWidth(max(116, src_fm.horizontalAdvance("0123456789AB") + 32))
        self.source_combo.setPlaceholderText("")
        bind_tr(self.source_combo, "main.select_audio_source", setter="setPlaceholderText")
        self.source_combo.setToolTip("")
        bind_tr(self.source_combo, "main.audio_in_select_audio_process_or_system_loopback_to_", setter="setToolTip")
        self.source_combo.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.source_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.source_combo.currentIndexChanged.connect(self._sync_source_combo_tooltip)
        self.refresh_btn = QtWidgets.QPushButton("")
        bind_tr(self.refresh_btn, "main.refresh", setter="setText")
        self.refresh_btn.setObjectName("refreshBtn")
        self.refresh_btn.setToolTip("")
        bind_tr(self.refresh_btn, "main.refresh_audio_process_list", setter="setToolTip")
        self.refresh_btn.clicked.connect(self.refresh_sources_requested.emit)

        self.capture_btn = QtWidgets.QPushButton("")
        bind_tr(self.capture_btn, "btn_start_capture", setter="setText")
        self.capture_btn.setToolTip("")
        bind_tr(self.capture_btn, "main.capture_start_start_or_stop_live_audio_capture_space", setter="setToolTip")
        self.capture_btn.setObjectName("captureBtn")
        self.capture_btn.setCheckable(True)
        self.capture_btn.clicked.connect(self._on_capture_clicked)

        self._capture_dot = SignalLockDot()
        self.capture_status_lbl = TopbarElideLabel(tr_key("main.idle"))
        self.capture_status_lbl.setObjectName("captureStatus")
        self.capture_status_lbl.setToolTip("")
        bind_tr(self.capture_status_lbl, "main.idle", setter="setToolTip")
        set_widget_tone(self.capture_status_lbl, "info")

        self.freeze_screen_btn = QtWidgets.QPushButton("")
        bind_tr(self.freeze_screen_btn, "main.freeze", setter="setText")
        self.freeze_screen_btn.setObjectName("freezeBtn")
        self.freeze_screen_btn.setCheckable(True)
        self.freeze_screen_btn.setToolTip("")
        bind_tr(self.freeze_screen_btn, "main.freeze_resume_live_spectrum_chord_key_pitch_display_", setter="setToolTip")
        self.freeze_screen_btn.toggled.connect(self.set_freeze_screen)

        row_cmd.addWidget(self.source_combo, 1)
        row_cmd.addWidget(
            HelpBadge(title_key='main.4b681b', explanation_key='main.d07476')
        )
        row_cmd.addWidget(self.refresh_btn)
        row_cmd.addWidget(self.capture_btn)
        row_cmd.addWidget(self._capture_dot)
        row_cmd.addWidget(self.capture_status_lbl)
        row_cmd.addWidget(self.freeze_screen_btn)

        self._topbar_vdiv = QtWidgets.QFrame()
        self._topbar_vdiv.setObjectName("topbarVDivider")
        self._topbar_vdiv.setFrameShape(QtWidgets.QFrame.Shape.VLine)
        self._topbar_vdiv.setFixedHeight(24)
        row_cmd.addWidget(self._topbar_vdiv)

        self.resource_bar = ResourceMonitorBar()
        self.ai_status_badge = TopbarElideLabel("AI: Idle")
        self.ai_status_badge.setObjectName("aiStatusBadge")
        self.ai_status_badge.setToolTip("AI: Idle")
        set_widget_tone(self.ai_status_badge, "info")
        self.ai_status_badge.setVisible(False)

        self._skin_switcher = QtWidgets.QWidget()
        self._skin_switcher.setObjectName("acidModeGroup")
        skin_l = QtWidgets.QHBoxLayout(self._skin_switcher)
        skin_l.setContentsMargins(2, 2, 2, 2)
        skin_l.setSpacing(2)
        self._skin_group = QtWidgets.QButtonGroup(self)
        self._skin_group.setExclusive(True)
        self._pill_dark = QtWidgets.QPushButton("")
        bind_tr(self._pill_dark, "main.dark", setter="setText")
        self._pill_light = QtWidgets.QPushButton("")
        bind_tr(self._pill_light, "main.light", setter="setText")
        for btn, skin_key in ((self._pill_dark, "acid_dark"), (self._pill_light, "acid_light")):
            btn.setObjectName("acidPillBtn")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, k=skin_key: self.set_acid_skin(k))
            self._skin_group.addButton(btn)
            skin_l.addWidget(btn)
        self._theme_icon_btn = QtWidgets.QPushButton("")
        self._theme_icon_btn.setObjectName("acidPillBtn")
        self._theme_icon_btn.setToolTip("")
        bind_tr(self._theme_icon_btn, "main.toggle_light_dark_theme", setter="setToolTip")
        self._theme_icon_btn.clicked.connect(self._toggle_light_dark_theme)
        self._theme_icon_btn.setVisible(False)
        skin_l.addWidget(self._theme_icon_btn)
        self._pill_light.setChecked(True)

        self.settings_btn = QtWidgets.QPushButton("")
        bind_tr(self.settings_btn, "btn_settings", setter="setText")
        self.settings_btn.setObjectName("settingsBtn")
        self.settings_btn.setToolTip("")
        bind_tr(self.settings_btn, "main.config_settings_system_status", setter="setToolTip")
        self.settings_btn.clicked.connect(self.open_settings_dialog)

        self._hazard_bar = HazardStripeBar()
        self._hazard_bar.setVisible(False)

        self.emergency_stop_btn = QtWidgets.QPushButton("")
        bind_tr(self.emergency_stop_btn, "btn_estop", setter="setText")
        self.emergency_stop_btn.setToolTip("")
        bind_tr(self.emergency_stop_btn, "main.e-stop_emergency_stop_all_ai_jobs_free_vram_ctrl_shi", setter="setToolTip")
        self.emergency_stop_btn.setAccessibleName("")
        bind_tr(self.emergency_stop_btn, "btn_estop", setter="setAccessibleName")
        self.emergency_stop_btn.setObjectName("emergencyStopBtn")
        self.emergency_stop_btn.setProperty("ai_active", False)
        self.emergency_stop_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.emergency_stop_btn.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.emergency_stop_btn.clicked.connect(self.emergency_stop_requested.emit)

        self._shortcut_pill = QtWidgets.QLabel("")
        bind_tr(self._shortcut_pill, "main.space_shortcuts", setter="setText")
        self._shortcut_pill.setObjectName("telemetryPill")
        self._shortcut_pill.setVisible(False)
        self._skin_badge = QtWidgets.QLabel("ACID // CLINICAL_LIGHT")
        self._skin_badge.setObjectName("telemetryPill")
        self._skin_badge.setVisible(False)

        self._build_window_controls()
        row_cmd.addWidget(self.resource_bar)
        row_cmd.addWidget(self.ai_status_badge)
        row_cmd.addWidget(self._skin_switcher)
        row_cmd.addWidget(self.settings_btn)
        row_cmd.addWidget(self._hazard_bar)
        row_cmd.addWidget(self.emergency_stop_btn)
        row_cmd.addWidget(self._win_ctrl_box)
        topbar_v.addLayout(row_cmd)

        self._topbar_divider = QtWidgets.QFrame()
        self._topbar_divider.setObjectName("acidDivider")
        self._topbar_divider.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        self._topbar_divider.setVisible(False)

        main_layout.addWidget(topbar_frame)

        # Dismissible warning / notice banner
        self._notice_bar = QtWidgets.QFrame()
        self._notice_bar.setObjectName("bannerNoticeBox")
        self._notice_bar.setVisible(False)
        notice_l = QtWidgets.QHBoxLayout(self._notice_bar)
        notice_l.setContentsMargins(6, 2, 4, 2)
        notice_l.setSpacing(6)
        self.notice_banner = QtWidgets.QLabel("")
        self.notice_banner.setObjectName("bannerNotice")
        self.notice_banner.setProperty("inlineBanner", True)
        self.notice_banner.setWordWrap(True)
        self.notice_banner.setVisible(False)
        self.notice_dismiss_btn = QtWidgets.QPushButton("×")
        self.notice_dismiss_btn.setObjectName("noticeDismissBtn")
        self.notice_dismiss_btn.setAccessibleName("")
        bind_tr(self.notice_dismiss_btn, "main.dismiss_banner", setter="setAccessibleName")
        self.notice_dismiss_btn.setFixedSize(22, 22)
        self.notice_dismiss_btn.clicked.connect(self.dismiss_banner)
        notice_l.addWidget(self.notice_banner, 1)
        notice_l.addWidget(self.notice_dismiss_btn, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        set_widget_tone(self._notice_bar, "warn")
        set_widget_tone(self.notice_banner, "warn")
        main_layout.addWidget(self._notice_bar)

        self._first_run_coach = FirstRunCoachBanner(self._shell_frame)
        self._first_run_coach.setVisible(False)
        self._first_run_coach_desired = False
        self._first_run_coach.dismissed.connect(self._on_first_run_coach_dismissed)
        main_layout.addWidget(self._first_run_coach)

        # 2. CENTER TABS (Slash-indexed Telemetry navigation with animated signal-lock rail)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self._main_tab_bar = AcidTabBar(self.tabs)
        self.tabs.setTabBar(self._main_tab_bar)
        self.spectrum_widget = SpectrumAnalysisWidget()
        self.spectrum_widget.view_combo.activated.connect(self._on_analysis_layout_selected)
        self.chroma_widget = ChromaAndHarmonyWidget()
        self.chroma_widget.banner_message_requested.connect(self.show_banner_message)
        self.mixer_widget = StemMixerWidget(mixer_engine)
        self.mixer_widget.banner_message_requested.connect(self.show_banner_message)
        self.mixer_widget.quick_2stem_requested.connect(self._on_quick_2stem_from_mixer)
        self.mixer_widget.quick_recent_30_requested.connect(self._on_quick_recent_30_from_mixer)
        self.mixer_widget.start_capture_requested.connect(self._on_start_capture_from_mixer)
        self.resource_panel = ResourceStatusPanel()
        self.live_widget = ExperimentalLiveWidget(ai_config)

        self.tabs.addTab(self.spectrum_widget, "")
        bind_tab(self.tabs, self.tabs.count() - 1, "tab_spectrum")
        self.tabs.addTab(self.chroma_widget, "")
        bind_tab(self.tabs, self.tabs.count() - 1, "tab_chroma")
        self.tabs.addTab(self.mixer_widget, "")
        bind_tab(self.tabs, self.tabs.count() - 1, "tab_mixer")
        self.tabs.addTab(self.resource_panel, "")
        bind_tab(self.tabs, self.tabs.count() - 1, "tab_resources")
        self.tabs.addTab(self.live_widget, "")
        bind_tab(self.tabs, self.tabs.count() - 1, "tab_live")
        self._bottom_collapse_btn = QtWidgets.QPushButton("")
        bind_tr(self._bottom_collapse_btn, "main.collapse_a_b", setter="setText")
        self._bottom_collapse_btn.setCheckable(True)
        self._bottom_collapse_btn.setToolTip("")
        bind_tr(self._bottom_collapse_btn, "main.collapse_or_expand_the_120s_history_buffer_a_b_stem_", setter="setToolTip")
        self._bottom_collapse_btn.toggled.connect(self.set_bottom_panel_collapsed)
        self.tabs.setCornerWidget(self._bottom_collapse_btn, QtCore.Qt.Corner.TopRightCorner)

        self._main_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self._main_splitter.setChildrenCollapsible(False)
        self._main_splitter.setHandleWidth(4)
        self.tabs.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Ignored,
        )
        self.tabs.setMinimumHeight(110)
        self._main_splitter.addWidget(self.tabs)

        self._bottom_dock = QtWidgets.QWidget()
        bottom_dock_l = QtWidgets.QVBoxLayout(self._bottom_dock)
        bottom_dock_l.setContentsMargins(0, 0, 0, 0)
        bottom_dock_l.setSpacing(2)

        self._workspace_rail = WorkspaceRailHandle()
        self._workspace_rail.rail_dragged.connect(self._on_workspace_rail_dragged)
        self._workspace_rail.rail_reset_requested.connect(self._on_workspace_rail_reset)
        bottom_dock_l.addWidget(self._workspace_rail)

        # 3. BOTTOM 120s HISTORY TIMELINE + A/B LOOP + AI TRIGGER BAR
        self._history_box = bottom_box = QtWidgets.QGroupBox(tr_key("main.120s_history_buffer_a_b_loop_46mb"))
        self._bottom_l = bottom_l = QtWidgets.QVBoxLayout(bottom_box)
        bottom_l.setContentsMargins(6, 2, 6, 2)
        bottom_l.setSpacing(2)

        row_a = QtWidgets.QHBoxLayout()
        row_a.setContentsMargins(0, 0, 0, 0)
        row_a.setSpacing(5)
        self.history_coverage_lbl = QtWidgets.QLabel("")
        bind_tr(self.history_coverage_lbl, "main.9e37f5", setter="setText")
        self.history_coverage_lbl.setObjectName("monoTelemetry")

        recent_seg = QtWidgets.QFrame()
        recent_seg.setObjectName("acidModeGroup")
        recent_seg_l = QtWidgets.QHBoxLayout(recent_seg)
        recent_seg_l.setContentsMargins(1, 1, 1, 1)
        recent_seg_l.setSpacing(1)
        self.recent_10_btn = QtWidgets.QPushButton("10s")
        self.recent_30_btn = QtWidgets.QPushButton("30s")
        self.recent_60_btn = QtWidgets.QPushButton("60s")
        for rbtn, rsec in ((self.recent_10_btn, 10.0), (self.recent_30_btn, 30.0), (self.recent_60_btn, 60.0)):
            rbtn.setObjectName("acidPillBtn")
            rbtn.setToolTip(tr_key('main.6fe704', v0=int(rsec)))
            rbtn.clicked.connect(lambda _c=False, s=rsec: self._pick_recent(s))
            recent_seg_l.addWidget(rbtn)

        self.start_ago_spin = QtWidgets.QDoubleSpinBox()
        self.start_ago_spin.setRange(0.5, 120.0)
        self.start_ago_spin.setValue(30.0)
        self.start_ago_spin.setPrefix("")
        bind_tr(self.start_ago_spin, "main.from_-", setter="setPrefix")
        self.start_ago_spin.setSuffix(" s")

        self.end_ago_spin = QtWidgets.QDoubleSpinBox()
        self.end_ago_spin.setRange(0.0, 119.5)
        self.end_ago_spin.setValue(0.0)
        self.end_ago_spin.setPrefix("")
        bind_tr(self.end_ago_spin, "main.to_-", setter="setPrefix")
        self.end_ago_spin.setSuffix(" s")
        self.start_ago_spin.valueChanged.connect(lambda _v: setattr(self, "_ab_spins_dirty", True))
        self.end_ago_spin.valueChanged.connect(lambda _v: setattr(self, "_ab_spins_dirty", True))

        self.apply_ab_btn = QtWidgets.QPushButton("")
        bind_tr(self.apply_ab_btn, "main.set_a_b_range", setter="setText")
        self.apply_ab_btn.clicked.connect(self._on_apply_ab_clicked)

        self.ab_a_back_btn = QtWidgets.QPushButton("A−")
        self.ab_a_back_btn.setToolTip("")
        bind_tr(self.ab_a_back_btn, "main.ab_nudge_a_back_tip", setter="setToolTip")
        self.ab_a_back_btn.clicked.connect(lambda: self._nudge_ab_button("a", -1))
        self.ab_a_fwd_btn = QtWidgets.QPushButton("A+")
        self.ab_a_fwd_btn.setToolTip("")
        bind_tr(self.ab_a_fwd_btn, "main.ab_nudge_a_fwd_tip", setter="setToolTip")
        self.ab_a_fwd_btn.clicked.connect(lambda: self._nudge_ab_button("a", +1))
        self.ab_b_back_btn = QtWidgets.QPushButton("B−")
        self.ab_b_back_btn.setToolTip("")
        bind_tr(self.ab_b_back_btn, "main.ab_nudge_b_back_tip", setter="setToolTip")
        self.ab_b_back_btn.clicked.connect(lambda: self._nudge_ab_button("b", -1))
        self.ab_b_fwd_btn = QtWidgets.QPushButton("B+")
        self.ab_b_fwd_btn.setToolTip("")
        bind_tr(self.ab_b_fwd_btn, "main.ab_nudge_b_fwd_tip", setter="setToolTip")
        self.ab_b_fwd_btn.clicked.connect(lambda: self._nudge_ab_button("b", +1))

        self.ab_nudge_step_combo = QtWidgets.QComboBox()
        self.ab_nudge_step_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for lbl, key in (("±10 ms", "10ms"), ("±50 ms", "50ms")):
            self.ab_nudge_step_combo.addItem(lbl, key)
        self.ab_nudge_step_combo.addItem("", "1beat")
        bind_combo_item(self.ab_nudge_step_combo, 2, "main.ab_nudge_step_1beat")
        self.ab_nudge_step_combo.setCurrentIndex(1)
        self.ab_nudge_step_combo.setToolTip("")
        bind_tr(self.ab_nudge_step_combo, "main.ab_nudge_step_tip", setter="setToolTip")

        self.ab_play_btn = QtWidgets.QPushButton("")
        bind_tr(self.ab_play_btn, "main.a_b_play", setter="setText")
        self.ab_play_btn.setObjectName("acidPrimaryBtn")
        self.ab_stop_btn = QtWidgets.QPushButton("")
        bind_tr(self.ab_stop_btn, "main.stop", setter="setText")
        self.ab_loop_chk = QtWidgets.QCheckBox("")
        bind_tr(self.ab_loop_chk, "main.a_b_loop", setter="setText")
        self.ab_loop_chk.setChecked(True)
        self.ab_loop_chk.toggled.connect(self.ab_loop_toggled.emit)

        self.ab_speed_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.ab_speed_slider.setRange(250, 1500)
        self.ab_speed_slider.setValue(1000)
        self.ab_speed_slider.setFixedWidth(120)
        self.ab_speed_slider.setToolTip("")
        bind_tr(self.ab_speed_slider, "main.ab_speed_slider_tip", setter="setToolTip")
        self.ab_speed_slider.valueChanged.connect(self._on_ab_speed_slider_changed)
        self.ab_speed_value_lbl = QtWidgets.QLabel("1.00x")
        self.ab_speed_value_lbl.setMinimumWidth(44)
        self.ab_speed_value_lbl.setToolTip("")
        bind_tr(self.ab_speed_value_lbl, "main.ab_speed_value_tip", setter="setToolTip")
        self._speed_trainer_status_active = False
        self.speed_trainer_status_lbl = QtWidgets.QLabel("")
        self.speed_trainer_status_lbl.setMinimumWidth(72)
        bind_tr(self.speed_trainer_status_lbl, "main.speed_trainer_status_tip", setter="setToolTip")

        self.ab_export_wav_btn = QtWidgets.QPushButton("")
        bind_tr(self.ab_export_wav_btn, "main.export_a_b_wav", setter="setText")
        self.import_audio_btn = QtWidgets.QPushButton("")
        bind_tr(self.import_audio_btn, "main.import_audio_120s", setter="setText")
        self.ab_play_btn.clicked.connect(self.ab_play_requested.emit)
        self.ab_stop_btn.clicked.connect(self.ab_stop_requested.emit)
        self.ab_export_wav_btn.clicked.connect(self._on_ab_export_clicked)
        self.import_audio_btn.clicked.connect(self._on_import_audio_clicked)

        self.ab_more_btn = QtWidgets.QPushButton("")
        bind_tr(self.ab_more_btn, "main.more", setter="setText")
        self.ab_more_btn.setCheckable(True)
        self.ab_more_btn.setToolTip("")
        bind_tr(self.ab_more_btn, "main.expand_or_collapse_a_b_fine-tune_ai_split_export_zoo", setter="setToolTip")
        self.ab_more_btn.clicked.connect(self._on_ab_more_toggled)

        row_a.addWidget(self.history_coverage_lbl)
        row_a.addWidget(
            HelpBadge(title_key='main.9b3a5e', explanation_key='main.ce4c0a')
        )
        row_a.addWidget(recent_seg)
        row_a.addWidget(self.ab_play_btn)
        row_a.addWidget(self.ab_stop_btn)
        row_a.addWidget(self.ab_loop_chk)
        self._ab_speed_cap_lbl = QtWidgets.QLabel("")
        bind_tr(self._ab_speed_cap_lbl, "main.ab_speed_lbl", setter="setText")
        row_a.addWidget(self._ab_speed_cap_lbl)
        row_a.addWidget(self.ab_speed_slider)
        row_a.addWidget(self.ab_speed_value_lbl)
        row_a.addWidget(self.speed_trainer_status_lbl)
        row_a.addStretch(1)
        row_a.addWidget(self.ab_more_btn)
        bottom_l.addLayout(row_a)

        self._ab_more_panel = QtWidgets.QWidget()
        more_v = QtWidgets.QVBoxLayout(self._ab_more_panel)
        more_v.setContentsMargins(0, 0, 0, 0)
        more_v.setSpacing(3)
        more_flow = FlowLayout(margin=0, h_spacing=6, v_spacing=3)
        more_flow.addWidget(self.start_ago_spin)
        more_flow.addWidget(self.end_ago_spin)
        more_flow.addWidget(self.apply_ab_btn)
        nudge_a = QtWidgets.QFrame()
        nudge_a.setObjectName("acidModeGroup")
        na_l = QtWidgets.QHBoxLayout(nudge_a)
        na_l.setContentsMargins(1, 1, 1, 1)
        na_l.setSpacing(1)
        na_l.addWidget(self.ab_nudge_step_combo)
        na_l.addWidget(self.ab_a_back_btn)
        na_l.addWidget(self.ab_a_fwd_btn)
        nudge_b = QtWidgets.QFrame()
        nudge_b.setObjectName("acidModeGroup")
        nb_l = QtWidgets.QHBoxLayout(nudge_b)
        nb_l.setContentsMargins(1, 1, 1, 1)
        nb_l.setSpacing(1)
        nb_l.addWidget(self.ab_b_back_btn)
        nb_l.addWidget(self.ab_b_fwd_btn)
        more_flow.addWidget(nudge_a)
        more_flow.addWidget(nudge_b)
        self.ab_snap_btn = QtWidgets.QPushButton("")
        bind_tr(self.ab_snap_btn, "main.zero-cross", setter="setText")
        self.ab_snap_btn.clicked.connect(self.ab_snap_requested.emit)
        more_flow.addWidget(self.ab_snap_btn)
        self.speed_trainer_chk = QtWidgets.QCheckBox("")
        bind_tr(self.speed_trainer_chk, "main.speed_trainer_chk", setter="setText")
        bind_tr(self.speed_trainer_chk, "main.speed_trainer_chk_tip", setter="setToolTip")
        self.speed_trainer_start_spin = QtWidgets.QDoubleSpinBox()
        self.speed_trainer_start_spin.setRange(0.5, 1.25)
        self.speed_trainer_start_spin.setSingleStep(0.05)
        self.speed_trainer_start_spin.setDecimals(2)
        self.speed_trainer_start_spin.setValue(0.6)
        bind_tr(self.speed_trainer_start_spin, "main.speed_trainer.start_prefix", setter="setPrefix")
        self.speed_trainer_start_spin.setSuffix("x")
        self.speed_trainer_end_spin = QtWidgets.QDoubleSpinBox()
        self.speed_trainer_end_spin.setRange(0.5, 1.25)
        self.speed_trainer_end_spin.setSingleStep(0.05)
        self.speed_trainer_end_spin.setDecimals(2)
        self.speed_trainer_end_spin.setValue(1.0)
        bind_tr(self.speed_trainer_end_spin, "main.speed_trainer.end_prefix", setter="setPrefix")
        self.speed_trainer_end_spin.setSuffix("x")
        self.speed_trainer_steps_spin = QtWidgets.QSpinBox()
        self.speed_trainer_steps_spin.setRange(1, 32)
        self.speed_trainer_steps_spin.setValue(5)
        bind_tr(self.speed_trainer_steps_spin, "main.speed_trainer.steps_prefix", setter="setPrefix")
        self.speed_trainer_loops_spin = QtWidgets.QSpinBox()
        self.speed_trainer_loops_spin.setRange(1, 99)
        self.speed_trainer_loops_spin.setValue(3)
        bind_tr(self.speed_trainer_loops_spin, "main.speed_trainer.loops_prefix", setter="setPrefix")
        bind_tr(self.speed_trainer_loops_spin, "main.speed_trainer.loops_suffix", setter="setSuffix")
        more_flow.addWidget(self.speed_trainer_chk)
        more_flow.addWidget(self.speed_trainer_start_spin)
        more_flow.addWidget(self.speed_trainer_end_spin)
        more_flow.addWidget(self.speed_trainer_steps_spin)
        more_flow.addWidget(self.speed_trainer_loops_spin)
        more_flow.addWidget(
            HelpBadge(
                title_key="main.speed_trainer.help_title",
                explanation_key="main.speed_trainer.help_body",
            )
        )
        more_flow.addWidget(
            HelpBadge(title_key='main.1b776e', explanation_key='main.a2fafd')
        )
        more_flow.addWidget(self.ab_export_wav_btn)
        more_flow.addWidget(self.import_audio_btn)
        self.segment_spin = QtWidgets.QSpinBox()
        self.segment_spin.setRange(4, 10)
        self.segment_spin.setValue(max(4, min(10, int(ai_config.demucs_default_segment_sec))))
        self.segment_spin.setPrefix("Demucs seg=")
        self.segment_spin.setSuffix("s")
        more_flow.addWidget(self.segment_spin)
        more_v.addLayout(more_flow)
        bottom_l.addWidget(self._ab_more_panel)

        # Interactive 120s Waveform Overview + Draggable A/B Selector + Live Playhead
        self.history_overview_plot = pg.PlotWidget()
        try:
            self.history_overview_plot.hideButtons()
        except Exception:
            logger.debug("history overview hideButtons failed", exc_info=True)
        self.history_overview_plot.setMinimumHeight(40)
        self.history_overview_plot.setMaximumHeight(48)
        self.history_overview_plot.setBackground("#F8FAFC")
        history_view = self.history_overview_plot.getViewBox()
        history_view.setLimits(xMin=-120.0, xMax=0.0, minXRange=0.25, maxXRange=120.0)
        self.history_overview_plot.setXRange(-120.0, 0.0, padding=0)
        self.history_overview_plot.setYRange(-1.05, 1.05)
        self.history_overview_plot.hideAxis("left")
        self.history_overview_plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.history_overview_plot.setAccessibleName("")
        bind_tr(self.history_overview_plot, "main.history_waveform_timeline_sec", setter="setAccessibleName")
        self.history_overview_plot.setMouseEnabled(x=True, y=False)
        self.history_overview_plot.setMenuEnabled(False)
        self.history_overview_plot.hideButtons()
        self._history_view_timer = QtCore.QTimer(self)
        self._history_view_timer.setSingleShot(True)
        self._history_view_timer.setInterval(60)
        self._history_view_timer.timeout.connect(self.history_view_changed.emit)
        history_view.sigXRangeChanged.connect(lambda *_: self._history_view_timer.start())
        self._hist_max_curve = self.history_overview_plot.plot(pen=pg.mkPen("#0F766E", width=1.0))
        self._hist_min_curve = self.history_overview_plot.plot(pen=pg.mkPen("#0F766E", width=1.0))
        for hc in (self._hist_max_curve, self._hist_min_curve):
            hc.setClipToView(True)
            hc.setDownsampling(auto=True, method="peak")
        self.ab_region = pg.LinearRegionItem(
            values=(-30.0, 0.0),
            bounds=(-120.0, 0.0),
            brush=(0, 168, 120, 36),
            pen=pg.mkPen("#00A878", width=1.5),
        )
        self.ab_region.setZValue(10)
        self.history_overview_plot.addItem(self.ab_region)
        self._ab_playhead_line = pg.InfiniteLine(
            pos=0.0,
            angle=90,
            movable=False,
            pen=pg.mkPen("#0284C7", width=1.8),
        )
        self._ab_playhead_line.setVisible(False)
        self._ab_playhead_line.setZValue(15)
        self.history_overview_plot.addItem(self._ab_playhead_line)
        self.ab_region.sigRegionChanged.connect(self._on_ab_region_dragged)
        self.ab_region.sigRegionChangeFinished.connect(self._on_ab_region_finished)
        try:
            self.ab_region.sigRegionChangeStarted.connect(self._on_ab_region_drag_started)
        except AttributeError:
            pass
        bottom_l.addWidget(self.history_overview_plot)
        bookmark_row = FlowLayout(margin=0, h_spacing=6, v_spacing=3)
        for text, label, factor in (("−", tr_key("main.zoom_out_x"), 1.6), ("+", tr_key("main.zoom_in_x"), 0.625)):
            button = QtWidgets.QToolButton()
            button.setText(text)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(lambda _checked=False, factor=factor: self.zoom_history(factor))
            bookmark_row.addWidget(button)
        self.history_reset = QtWidgets.QPushButton("")
        bind_tr(self.history_reset, "main.full_120s", setter="setText")
        self.history_reset.clicked.connect(lambda: self.history_overview_plot.setXRange(-120, 0, padding=0))
        bookmark_row.addWidget(self.history_reset)

        bookmark_row.addWidget(QtWidgets.QLabel(tr_key("main.bookmarks_12")))
        self.bookmark_label_edit = QtWidgets.QLineEdit()
        self.bookmark_label_edit.setPlaceholderText("")
        bind_tr(self.bookmark_label_edit, "main.bookmark_label_e_g_chorus_solo_optional", setter="setPlaceholderText")
        self.bookmark_label_edit.setMaxLength(40)
        self.bookmark_label_edit.setMaximumWidth(210)
        self.bookmark_section_edit = QtWidgets.QLineEdit()
        self.bookmark_section_edit.setPlaceholderText("")
        bind_tr(self.bookmark_section_edit, "main.bookmark_section_placeholder", setter="setPlaceholderText")
        self.bookmark_section_edit.setMaxLength(40)
        self.bookmark_section_edit.setMaximumWidth(140)
        self.bookmark_color_edit = QtWidgets.QLineEdit()
        self.bookmark_color_edit.setPlaceholderText("#RRGGBB")
        self.bookmark_color_edit.setMaxLength(7)
        self.bookmark_color_edit.setMaximumWidth(90)
        bind_tr(self.bookmark_color_edit, "main.bookmark_color_tip", setter="setToolTip")
        self.bookmark_save_btn = QtWidgets.QPushButton("")
        bind_tr(self.bookmark_save_btn, "main.save_a_b", setter="setText")
        self.bookmark_save_btn.clicked.connect(self._on_bookmark_save_clicked)

        self.bookmark_combo = MarqueeComboBox()
        self.bookmark_combo.setMinimumWidth(160)
        self.bookmark_jump_btn = QtWidgets.QPushButton("")
        bind_tr(self.bookmark_jump_btn, "main.jump", setter="setText")
        self.bookmark_jump_btn.setEnabled(False)
        self.bookmark_jump_btn.clicked.connect(self._on_bookmark_jump_clicked)
        self.bookmark_del_btn = QtWidgets.QPushButton("")
        bind_tr(self.bookmark_del_btn, "main.delete", setter="setText")
        self.bookmark_del_btn.setEnabled(False)
        self.bookmark_del_btn.clicked.connect(self._on_bookmark_del_clicked)

        bookmark_row.addWidget(self.bookmark_label_edit)
        bookmark_row.addWidget(self.bookmark_section_edit)
        bookmark_row.addWidget(self.bookmark_color_edit)
        bookmark_row.addWidget(self.bookmark_save_btn)
        bookmark_row.addWidget(self.bookmark_combo)
        bookmark_row.addWidget(self.bookmark_jump_btn)
        bookmark_row.addWidget(self.bookmark_del_btn)
        bookmark_row.addWidget(
            HelpBadge(
                tr_key("main.ab7279"),
                tr_key("main.da2a2d"),
            )
        )
        more_v.addLayout(bookmark_row)

        row_b = FlowLayout(margin=0, h_spacing=6, v_spacing=3)
        self.ai_2stem_combo = MarqueeComboBox()
        self.ai_2stem_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.ai_2stem_combo.setMinimumContentsLength(18)
        self.ai_2stem_combo.setMaximumWidth(240)
        self._refresh_model_combos()
        self.ai_gpu_chk = QtWidgets.QCheckBox("")
        bind_tr(self.ai_gpu_chk, "main.prefer_gpu", setter="setText")
        self.update_hardware_report(hardware_report, auto_sync_gpu_chk=True)

        self.sep_2stem_btn = QtWidgets.QPushButton("")
        bind_tr(self.sep_2stem_btn, "main.ai_2-stem_split_vocals_inst", setter="setText")
        self.sep_2stem_btn.setObjectName("acidPrimaryBtn")
        self.sep_2stem_btn.clicked.connect(self._on_sep_2stem)
        self.sep_4stem_btn = QtWidgets.QPushButton("")
        bind_tr(self.sep_4stem_btn, "main.ai_4-stem_split_htdemucs", setter="setText")
        self.sep_4stem_btn.clicked.connect(self._on_sep_4stem)

        self._ai_model_lbl = QtWidgets.QLabel("")
        bind_tr(self._ai_model_lbl, "main.2-stem_model", setter="setText")
        row_b.addWidget(self._ai_model_lbl)
        row_b.addWidget(self.ai_2stem_combo)
        row_b.addWidget(self.ai_gpu_chk)
        row_b.addWidget(
            HelpBadge(title_key='main.daae66', explanation_key='main.99e71b')
        )
        row_b.addWidget(self.sep_2stem_btn)
        row_b.addWidget(self.sep_4stem_btn)
        more_v.addLayout(row_b)

        bottom_dock_l.addWidget(bottom_box)
        self._main_splitter.addWidget(self._bottom_dock)
        self._main_splitter.setStretchFactor(0, 1)
        self._main_splitter.setStretchFactor(1, 0)
        self._bottom_dock.setMaximumHeight(118)
        main_layout.addWidget(self._main_splitter, 1)

        self._acid_footer = AcidBarcodeFooter()
        self._acid_footer.setVisible(False)
        self._acid_footer.static_lock_toggled.connect(self._on_static_lock_toggled)
        main_layout.addWidget(self._acid_footer)

        from .frame_clock import FrameClock
        self._frame_clock = FrameClock(self, default_hz=60)
        self._frame_clock.tick.connect(self._on_frame_tick)

        self._topbar_relayout_timer = QtCore.QTimer(self)
        self._topbar_relayout_timer.setSingleShot(True)
        self._topbar_relayout_timer.setInterval(200)
        self._topbar_relayout_timer.timeout.connect(self._on_debounced_topbar_relayout)
        self.resource_bar.size_hint_widened.connect(self._on_capsule_hint_widened)

        self._initializing_geometry = True
        try:
            self.center_on_screen()
            self._init_system_tray()
            install_tooltip_guard(self)
            self.apply_appearance(appearance, force_theme=True)
        finally:
            self._initializing_geometry = False
            self._has_explicit_layout = False
        self.apply_shortcut_bindings(self._shortcut_binding_overrides)

    def center_on_screen(self) -> None:
        """Adapt initial window size to screen available geometry and center cleanly on the primary screen."""
        screen = self.screen() or QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(1360, 870)
            return
        avail = screen.availableGeometry()
        if avail.width() <= 0 or avail.height() <= 0:
            self.resize(1360, 870)
            return
        target_w = max(1120, min(1420, int(avail.width() * 0.90)))
        target_h = max(740, min(900, int(avail.height() * 0.88)))
        target_w = min(target_w, avail.width())
        target_h = min(target_h, avail.height())
        x = avail.x() + max(0, (avail.width() - target_w) // 2)
        y = avail.y() + max(0, (avail.height() - target_h) // 2)
        self.setGeometry(x, y, target_w, target_h)
        self._initial_centered = True

    def _on_frame_tick(self, dt: float) -> None:
        if getattr(self, "_tearing_down", False) or not self.isVisible() or self.isMinimized():
            self._frame_clock.set_active(False)
            return
        cur = self.tabs.currentWidget() if hasattr(self, "tabs") else None
        if cur is getattr(self, "chroma_widget", None) and hasattr(self.chroma_widget, "advance_frame"):
            self.chroma_widget.advance_frame(dt)
        elif cur is getattr(self, "spectrum_widget", None) and hasattr(self.spectrum_widget, "advance_frame"):
            self.spectrum_widget.advance_frame(dt)

    def _sync_frame_clock(self) -> None:
        if not hasattr(self, "_frame_clock"):
            return
        active = (not getattr(self, "_tearing_down", False)) and self.isVisible() and (not self.isMinimized())
        self._frame_clock.set_active(active)

    def showEvent(self, event: QtGui.QShowEvent) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not self._initial_centered:
            self.center_on_screen()
        self._apply_windows_taskbar_and_rounding()
        self._sync_frame_clock()
        self._has_explicit_layout = True
        self._apply_responsive_layout()

    def hideEvent(self, event: QtGui.QHideEvent) -> None:  # type: ignore[override]
        if hasattr(self, "_frame_clock"):
            self._frame_clock.set_active(False)
        super().hideEvent(event)

    def _init_system_tray(self) -> None:
        if self._tray_icon is not None:
            return
        try:
            if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
                return
        except Exception:
            return
        tray = QtWidgets.QSystemTrayIcon(_load_tray_icon(), self)
        tray.setToolTip("ListenScope")
        menu = QtWidgets.QMenu(self)
        act_show = menu.addAction(tr_key("main.show_listenscope"))
        act_show.triggered.connect(self.show_from_tray)
        act_settings = menu.addAction(tr_key("main.open_settings"))
        act_settings.triggered.connect(self._open_settings_from_tray)
        menu.addSeparator()
        act_quit = menu.addAction(tr_key("main.quit_listenscope"))
        act_quit.triggered.connect(self.force_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray_icon = tray

    def _on_tray_activated(self, reason: QtWidgets.QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QtWidgets.QSystemTrayIcon.ActivationReason.Trigger,
            QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_from_tray()

    def show_from_tray(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _open_settings_from_tray(self) -> None:
        self.show_from_tray()
        self.open_settings_dialog()

    def force_quit(self) -> None:
        self._force_quit = True
        if getattr(self, "_tray_icon", None) is not None:
            try:
                self._tray_icon.hide()
            except Exception:
                pass  # intentional cleanup: hide tray icon on force quit
        app = QtWidgets.QApplication.instance()
        if isinstance(app, QtWidgets.QApplication):
            app.setQuitOnLastWindowClosed(True)
        self.close()
        if isinstance(app, QtWidgets.QApplication):
            app.quit()

    def _apply_windows_taskbar_and_rounding(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
        except Exception:
            return
        if not hwnd:
            return
        # Re-apply explicit Win32 WM_SETICON so frameless windows still render the taskbar emblem crisp & non-generic
        try:
            user32 = ctypes.windll.user32
            hicons = getattr(self, "_win32_hicons", None)
            if not hicons:
                assets_dir = get_bundle_root() / "ui" / "assets"
                ico_path = assets_dir / "listenscope.ico"
                if not ico_path.exists():
                    ico_path = Path(__file__).resolve().parent / "assets" / "listenscope.ico"
                if ico_path.exists():
                    lr_loadfromfile = 0x0010
                    image_icon = 1
                    h_big = user32.LoadImageW(None, str(ico_path), image_icon, 48, 48, lr_loadfromfile)
                    h_small = user32.LoadImageW(None, str(ico_path), image_icon, 16, 16, lr_loadfromfile)
                    hicons = (h_big, h_small)
                    self._win32_hicons = hicons
            if hicons:
                h_big, h_small = hicons
                if h_big:
                    user32.SendMessageW(hwnd, 0x0080, 1, h_big)
                if h_small:
                    user32.SendMessageW(hwnd, 0x0080, 0, h_small)
        except Exception:
            logger.debug("Win32 taskbar icon apply failed", exc_info=True)
        # Enable native Windows 11 DWM rounded corners (DWMWCP_ROUND=2) when available
        try:
            win_ver = sys.getwindowsversion()
            if getattr(win_ver, "build", 0) >= 22000 and getattr(self, "_frameless_applied", False):
                dwmapi = ctypes.windll.dwmapi
                pref = ctypes.c_int(2)
                hr = dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
                if hr == 0:
                    self._win11_dwm_rounded = True
                    self.clearMask()
        except Exception:
            logger.debug("Win32 DWM rounded corners failed", exc_info=True)

    def _show_focused_widget_help(self) -> None:
        w = QtWidgets.QApplication.focusWidget()
        cur = w
        while cur is not None:
            if isinstance(cur, HelpBadge):
                cur.click()
                return
            tip = cur.toolTip().strip() if hasattr(cur, "toolTip") else ""
            if tip:
                pos = cur.mapToGlobal(QtCore.QPoint(cur.width() // 2, cur.height()))
                QtWidgets.QToolTip.showText(pos, tip, cur)
                return
            cur = cur.parentWidget()

    def _build_window_controls(self) -> None:
        # Frameless Window Control Buttons (Minimize / Maximize-Restore / Close)
        self._win_ctrl_box = QtWidgets.QWidget()
        win_ctrl_l = QtWidgets.QHBoxLayout(self._win_ctrl_box)
        win_ctrl_l.setContentsMargins(0, 0, 0, 0)
        win_ctrl_l.setSpacing(1)
        self.win_min_btn = WindowGlyphButton("min", "")
        self.win_min_btn.setObjectName("windowCtrlBtn")
        self.win_min_btn.setAccessibleName("")
        bind_tr(self.win_min_btn, "main.minimize_window", setter="setAccessibleName")
        self.win_min_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.win_min_btn.clicked.connect(self.showMinimized)

        self.win_max_btn = WindowGlyphButton("max", "")
        self.win_max_btn.setObjectName("windowCtrlBtn")
        self.win_max_btn.setAccessibleName("")
        bind_tr(self.win_max_btn, "main.maximize_restore_window", setter="setAccessibleName")
        self.win_max_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.win_max_btn.clicked.connect(self._toggle_maximize_restore)

        self.win_close_btn = WindowGlyphButton("close", "")
        self.win_close_btn.setObjectName("windowCloseBtn")
        self.win_close_btn.setAccessibleName("")
        bind_tr(self.win_close_btn, "main.close_listenscope", setter="setAccessibleName")
        self.win_close_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.win_close_btn.clicked.connect(self.close)

        win_ctrl_l.addWidget(self.win_min_btn)
        win_ctrl_l.addWidget(self.win_max_btn)
        win_ctrl_l.addWidget(self.win_close_btn)

    def _toggle_maximize_restore(self) -> None:
        if self.isMaximized():
            self.showNormal()
            self.win_max_btn.set_maximized(False)
        else:
            self.showMaximized()
            self.win_max_btn.set_maximized(True)
        self._update_rounded_mask()

    def _win_snap_max_button_rect_device(self) -> tuple[int, int, int, int]:
        if not hasattr(self, "win_max_btn") or not self.win_max_btn.isVisible():
            return (0, 0, 0, 0)
        tl = self.win_max_btn.mapTo(self, QtCore.QPoint(0, 0))
        logical = QtCore.QRect(tl, self.win_max_btn.size())
        dpr = float(self.devicePixelRatio())
        return logical_rect_to_device(logical, dpr)

    def nativeEvent(self, eventType, message):  # type: ignore[no-untyped-def, override]
        if sys.platform != "win32":
            return super().nativeEvent(eventType, message)
        if not getattr(self, "_frameless_applied", False):
            return super().nativeEvent(eventType, message)
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
        except (AttributeError, TypeError, ValueError, OverflowError):
            return super().nativeEvent(eventType, message)

        wm_nchittest = 0x0084
        wm_nclbuttondown = 0x00A1
        wm_nclbuttonup = 0x00A2

        if msg.message == wm_nchittest:
            x_screen = ctypes.c_short(msg.lParam & 0xFFFF).value
            y_screen = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
            local = self.mapFromGlobal(QtCore.QPoint(x_screen, y_screen))
            dpr = float(self.devicePixelRatio())
            x_px = int(round(local.x() * dpr))
            y_px = int(round(local.y() * dpr))
            w_px = int(round(self.width() * dpr))
            h_px = int(round(self.height() * dpr))
            max_rect = self._win_snap_max_button_rect_device()
            code = snap_hit_test(x_px, y_px, w_px, h_px, max_rect)
            if code == HTMAXBUTTON:
                return True, HTMAXBUTTON
            return super().nativeEvent(eventType, message)

        if msg.message == wm_nclbuttondown and int(msg.wParam) == HTMAXBUTTON:
            self._toggle_maximize_restore()
            return True, 0

        if msg.message == wm_nclbuttonup and int(msg.wParam) == HTMAXBUTTON:
            return True, 0

        return super().nativeEvent(eventType, message)

    def _apply_frameless_mode(self, frameless: bool) -> None:
        want_frameless = bool(frameless)
        self._shell_frame.setProperty("frameless", want_frameless)
        self._win_ctrl_box.setVisible(want_frameless)
        if self._frameless_applied == want_frameless:
            self._update_rounded_mask()
            return
        was_visible = self.isVisible()
        saved_geom = self.geometry() if was_visible else None
        self._frameless_applied = want_frameless
        self._win11_dwm_rounded = False
        flags = (
            QtCore.Qt.WindowType.Window
            | QtCore.Qt.WindowType.WindowSystemMenuHint
            | QtCore.Qt.WindowType.WindowMinimizeButtonHint
            | QtCore.Qt.WindowType.WindowMaximizeButtonHint
            | QtCore.Qt.WindowType.WindowCloseButtonHint
        )
        if want_frameless:
            flags |= QtCore.Qt.WindowType.FramelessWindowHint
        self.setWindowFlags(flags)
        icon = _load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        if was_visible:
            self.show()
            if saved_geom is not None and saved_geom.isValid():
                self.setGeometry(saved_geom)
        self._apply_windows_taskbar_and_rounding()
        self._update_rounded_mask()

    def _update_rounded_mask(self) -> None:
        """Use native Win11 DWM rounding when available; avoid jagged QRegion polygon masks elsewhere."""
        self.clearMask()

    def _hit_test_resize_edges(self, local_pos: QtCore.QPoint) -> QtCore.Qt.Edge:
        """Return Qt.Edge flags if `local_pos` (in MainWindow coordinates) lies inside the 8px resize rim."""
        if not getattr(self, "_frameless_applied", False) or self.isMaximized():
            return QtCore.Qt.Edge(0)
        m = 8
        w, h = self.width(), self.height()
        if w <= m * 2 or h <= m * 2:
            return QtCore.Qt.Edge(0)
        x, y = local_pos.x(), local_pos.y()
        edges = QtCore.Qt.Edge(0)
        if 0 <= x < m:
            edges |= QtCore.Qt.Edge.LeftEdge
        elif w - m <= x <= w:
            edges |= QtCore.Qt.Edge.RightEdge
        if 0 <= y < m:
            edges |= QtCore.Qt.Edge.TopEdge
        elif h - m <= y <= h:
            edges |= QtCore.Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for_edges(edges: QtCore.Qt.Edge) -> Optional[QtCore.Qt.CursorShape]:
        left = bool(edges & QtCore.Qt.Edge.LeftEdge)
        right = bool(edges & QtCore.Qt.Edge.RightEdge)
        top = bool(edges & QtCore.Qt.Edge.TopEdge)
        bottom = bool(edges & QtCore.Qt.Edge.BottomEdge)
        if (left and top) or (right and bottom):
            return QtCore.Qt.CursorShape.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return QtCore.Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return QtCore.Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return QtCore.Qt.CursorShape.SizeVerCursor
        return None

    def _apply_software_resize(self, global_pos: QtCore.QPoint) -> None:
        if not self._resize_edges or self._resize_start_global is None or self._resize_start_geom is None:
            return
        delta = global_pos - self._resize_start_global
        geom = QtCore.QRect(self._resize_start_geom)
        min_w = max(640, self.minimumWidth())
        min_h = max(480, self.minimumHeight())
        if self._resize_edges & QtCore.Qt.Edge.LeftEdge:
            new_left = min(geom.right() - min_w + 1, geom.left() + delta.x())
            geom.setLeft(new_left)
        if self._resize_edges & QtCore.Qt.Edge.RightEdge:
            new_right = max(geom.left() + min_w - 1, geom.right() + delta.x())
            geom.setRight(new_right)
        if self._resize_edges & QtCore.Qt.Edge.TopEdge:
            new_top = min(geom.bottom() - min_h + 1, geom.top() + delta.y())
            geom.setTop(new_top)
        if self._resize_edges & QtCore.Qt.Edge.BottomEdge:
            new_bottom = max(geom.top() + min_h - 1, geom.bottom() + delta.y())
            geom.setBottom(new_bottom)
        self.setGeometry(geom)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if not getattr(self, "_initializing_geometry", False):
            self._has_explicit_layout = True
        self._apply_responsive_layout()
        self._update_rounded_mask()

    def _on_ab_more_toggled(self, checked: bool) -> None:
        self._ab_more_user_override = bool(checked)
        self._ab_more_panel.setVisible(bool(checked))
        set_i18n_text(self.ab_more_btn, tr_key("main.less") if checked else tr_key("main.more"))
        self._apply_ab_more_splitter_fit()

    def _apply_ab_more_splitter_fit(self) -> None:
        expanded = self._ab_more_panel.isVisible()
        avail_h = max(240, self._main_splitter.height() or (self.height() - 72))
        if not expanded:
            self._bottom_dock.setMaximumHeight(118)
            dock_h = min(118, max(72, self._bottom_dock.sizeHint().height()))
            self._main_splitter.setSizes([max(110, avail_h - dock_h), dock_h])
            return
        dock_h = min(max(130, self._bottom_dock.sizeHint().height()), max(150, avail_h - 110))
        self._bottom_dock.setMaximumHeight(dock_h)
        self._main_splitter.setSizes([max(110, avail_h - dock_h), dock_h])

    def set_bottom_panel_collapsed(self, collapsed: bool) -> None:
        collapsed = bool(collapsed)
        self._bottom_panel_collapsed = collapsed
        self._bottom_dock.setVisible(not collapsed)
        self._bottom_collapse_btn.blockSignals(True)
        self._bottom_collapse_btn.setChecked(collapsed)
        set_i18n_text(self._bottom_collapse_btn, tr_key("main.expand_a_b") if collapsed else tr_key("main.collapse_a_b"))
        self._bottom_collapse_btn.blockSignals(False)
        if not collapsed:
            self._apply_responsive_layout()

    def toggle_bottom_panel(self, collapsed: Optional[bool] = None) -> None:
        target = (not self._bottom_panel_collapsed) if collapsed is None else bool(collapsed)
        self.set_bottom_panel_collapsed(target)

    def sync_mixer_empty_context(self) -> None:
        if hasattr(self, "mixer_widget") and hasattr(self.mixer_widget, "set_empty_state_context"):
            self.mixer_widget.set_empty_state_context(
                has_audio=self._has_buffered_audio,
                has_selection=self._has_manual_ab_selection,
                selection_sec=self._ab_selection_duration_sec,
            )

    def set_ab_selection_state(
        self,
        *,
        has_selection: bool,
        duration_sec: float = 0.0,
        has_audio: Optional[bool] = None,
    ) -> None:
        self._has_manual_ab_selection = bool(has_selection)
        self._ab_selection_duration_sec = max(0.0, float(duration_sec)) if self._has_manual_ab_selection else 0.0
        if has_audio is not None:
            self._has_buffered_audio = bool(has_audio)
        self.sync_mixer_empty_context()

    def _on_quick_2stem_from_mixer(self) -> None:
        if self._has_manual_ab_selection and self._ab_selection_duration_sec >= 0.5:
            self._on_sep_2stem()
            return
        if hasattr(self, "recent_30_btn"):
            self.recent_30_btn.click()
        self._on_sep_2stem()

    def _on_quick_recent_30_from_mixer(self) -> None:
        if hasattr(self, "recent_30_btn"):
            self.recent_30_btn.click()
        self._on_sep_2stem()

    def _on_start_capture_from_mixer(self) -> None:
        if hasattr(self, "capture_btn") and not self.capture_btn.isChecked():
            self.capture_btn.click()

    def _schedule_topbar_relayout(self) -> None:
        if getattr(self, "_in_responsive_layout", False) or getattr(self, "_tearing_down", False):
            return
        timer = getattr(self, "_topbar_relayout_timer", None)
        if timer is not None and _is_qt_valid(timer):
            timer.start()

    def _on_capsule_hint_widened(self, new_w: int) -> None:
        if new_w > getattr(self, "_last_resource_hint_w", 0):
            self._last_resource_hint_w = int(new_w)
            self._schedule_topbar_relayout()

    def _on_debounced_topbar_relayout(self) -> None:
        if getattr(self, "_tearing_down", False):
            return
        self._apply_responsive_layout()

    def _estimate_button_width(self, btn: QtWidgets.QPushButton, text: str) -> int:
        opt = QtWidgets.QStyleOptionButton()
        btn.initStyleOption(opt)
        opt.text = text
        fm = btn.fontMetrics()
        icon_w = btn.iconSize().width() if not btn.icon().isNull() else 0
        icon_h = btn.iconSize().height() if icon_w > 0 else 0
        txt_sz = fm.size(QtCore.Qt.TextFlag.TextShowMnemonic, text) if text else QtCore.QSize(0, fm.height())
        cw = txt_sz.width() + (icon_w + (4 if (text and icon_w > 0) else 0))
        ch = max(txt_sz.height(), icon_h)
        styled = btn.style().sizeFromContents(
            QtWidgets.QStyle.ContentsType.CT_PushButton,
            opt,
            QtCore.QSize(cw, ch),
            btn,
        )
        return max(cw + 12, styled.width())

    def _estimate_capture_status_width(self, compact: bool, lang: str) -> int:
        # Active capture warnings use font-weight: 700 + left 4px accent border; measure bold width with fixed chrome
        bold_font = QtGui.QFont(self.capture_status_lbl.font())
        bold_font.setBold(True)
        fm = QtGui.QFontMetrics(bold_font)
        chrome = 22
        if compact:
            samples = (
                "⚠ -120 dB",
                translate_text(tr_key("main.silent"), lang),
                translate_text(tr_key("main.idle"), lang),
            )
        else:
            samples = (
                translate_text(tr_key("main.f7d22f"), lang),
                translate_text(tr_key("main.391900"), lang),
            )
        est = max(fm.horizontalAdvance(s) for s in samples) + chrome
        if bool(compact) == getattr(self, "_capture_compact_mode", False):
            est = max(est, self.capture_status_lbl.sizeHint().width())
        return est

    def _render_capture_status_label(self) -> None:
        stats = getattr(self, "_last_capture_stats", None)
        lang = get_current_language()
        if stats is None or not stats.is_running:
            tone = "info"
            full_raw = tr_key("main.idle")
            disp_raw = tr_key("main.idle")
        else:
            silence = tr_key("status.silent") if stats.is_silent else tr_key("main.signal")
            if stats.mode == CaptureMode.SYSTEM_LOOPBACK:
                tone = "warn"
                prefix = tr_key("main.loopback_warn")
            elif not stats.is_silent:
                tone = "ok"
                prefix = ""
            else:
                tone = "info"
                prefix = ""
            full_raw = f"{prefix}{silence} · {stats.rms_dbfs:.1f} dBFS"
            compact_active = bool(
                getattr(self, "_capture_compact_mode", False)
                and (self.isVisible() or getattr(self, "_has_explicit_layout", False))
            )
            if compact_active:
                db_int = int(round(stats.rms_dbfs))
                if stats.mode == CaptureMode.SYSTEM_LOOPBACK:
                    disp_raw = tr_key("main.silent") if stats.is_silent else f"⚠ {db_int} dB"
                else:
                    disp_raw = tr_key("status.silent") if stats.is_silent else f"{db_int} dB"
            else:
                disp_raw = full_raw

        set_widget_tone(self.capture_status_lbl, tone)
        full_txt = translate_text(full_raw, lang)
        status_txt = translate_text(disp_raw, lang)
        self.capture_status_lbl.setToolTip(full_txt)
        cur_full = (
            self.capture_status_lbl.full_text()
            if hasattr(self.capture_status_lbl, "full_text")
            else self.capture_status_lbl.text()
        )
        if status_txt != cur_full or self._last_capture_status_txt != status_txt:
            self.capture_status_lbl.setProperty("_ls_orig_text", disp_raw)
            self.capture_status_lbl.setMinimumWidth(0)
            self.capture_status_lbl.setText(status_txt)
            self._last_capture_status_txt = status_txt
            new_hint = self.capture_status_lbl.sizeHint().width()
            if new_hint > getattr(self, "_last_capture_hint_w", 0) and not getattr(self, "_in_responsive_layout", False):
                self._schedule_topbar_relayout()
            self._last_capture_hint_w = new_hint

    def _apply_responsive_layout(self) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        compact_h = h < 760
        compact_w = w <= 500
        self._compact_window_mode = compact_h or compact_w

        timer = getattr(self, "_topbar_relayout_timer", None)
        if timer is not None and _is_qt_valid(timer):
            timer.stop()

        self._in_responsive_layout = True
        try:
            # Tighten shell and topbar padding on short/narrow screens
            self._workspace_layout.setContentsMargins(
                4 if compact_h else 8, 2 if compact_h else 6, 4 if compact_h else 8, 2 if compact_h else 6
            )
            self._workspace_layout.setSpacing(2 if compact_h else 5)
            self._topbar_v.setContentsMargins(6, 3 if compact_h else 4, 6, 3 if compact_h else 4)
            self._topbar_v.setSpacing(0)
            self._brand_eye.setVisible(False)
            self._topbar_divider.setVisible(False)
            self._shortcut_pill.setVisible(False)
            self._skin_badge.setVisible(False)
            lang = get_current_language()
            ws_m = self._workspace_layout.contentsMargins()
            top_m = self._topbar_v.contentsMargins()
            cmd_m = self._topbar_cmd_row.contentsMargins()
            avail_w = max(1, w - ws_m.left() - ws_m.right() - 2)
            src_min = max(116, self.source_combo.fontMetrics().horizontalAdvance("0123456789AB") + 32)
            self.source_combo.setMinimumWidth(src_min)

            btn_worst_texts = {
                self.refresh_btn: (translate_text(tr_key("main.refresh"), lang),),
                self.settings_btn: (tr("btn_settings", lang),),
                self.freeze_screen_btn: (
                    translate_text(tr_key("main.freeze_view"), lang),
                    translate_text(tr_key("main.resume_view"), lang),
                ),
            }
            cap_worst_texts = (tr("btn_start_capture", lang), tr("btn_stop_capture", lang))
            dark_lbl = translate_text(tr_key("main.dark"), lang)
            light_lbl = translate_text(tr_key("main.light"), lang)
            estop_full_lbl = tr("btn_estop", lang)
            estop_short_lbl = tr("btn_estop_short", lang)

            def _compute_stage_req(
                cap_compact: bool,
                res_compact: bool,
                theme_merged: bool,
                sec_icon_only: bool,
                cap_icon_only: bool,
                estop_short: bool,
            ) -> int:
                req = top_m.left() + top_m.right() + cmd_m.left() + cmd_m.right() + 2
                vis_items = 0
                for i in range(self._topbar_cmd_row.count()):
                    wdg = self._topbar_cmd_row.itemAt(i).widget()
                    if wdg is None:
                        continue
                    if wdg in (self.ai_status_badge, self._hazard_bar) and not wdg.isVisible():
                        continue
                    vis_items += 1
                    if wdg is self.source_combo:
                        req += src_min
                    elif wdg is self.capture_status_lbl:
                        req += self._estimate_capture_status_width(cap_compact, lang)
                    elif wdg is self.resource_bar:
                        req += self.resource_bar.estimate_worst_case_width(res_compact, lang)
                    elif wdg is self._skin_switcher:
                        sm = self._skin_switcher.layout().contentsMargins()
                        sp = max(0, self._skin_switcher.layout().spacing())
                        if theme_merged:
                            req += sm.left() + sm.right() + self._estimate_button_width(self._theme_icon_btn, "")
                        else:
                            d_w = self._estimate_button_width(self._pill_dark, dark_lbl)
                            l_w = self._estimate_button_width(self._pill_light, light_lbl)
                            req += sm.left() + sm.right() + sp + d_w + l_w
                    elif wdg in btn_worst_texts:
                        if sec_icon_only:
                            req += self._estimate_button_width(wdg, "")
                        else:
                            req += max(self._estimate_button_width(wdg, t) for t in btn_worst_texts[wdg])
                    elif wdg is self.capture_btn:
                        if cap_icon_only:
                            req += self._estimate_button_width(self.capture_btn, "")
                        else:
                            req += max(self._estimate_button_width(self.capture_btn, t) for t in cap_worst_texts)
                    elif wdg is self.emergency_stop_btn:
                        req += self._estimate_button_width(
                            self.emergency_stop_btn, estop_short_lbl if estop_short else estop_full_lbl
                        )
                    else:
                        req += max(wdg.minimumWidth(), wdg.sizeHint().width())
                req += max(0, self._topbar_cmd_row.spacing()) * max(0, vis_items - 1)
                return req

            # 4-stage progressive collapse:
            # 0: all wide
            # 1: capture status short ("⚠ -28 dB")
            # 2: + resource capsule compact
            # 3: + theme pills merged into single toggle button
            # 4: + secondary buttons icon-only (capture_btn & E-STOP full text preserved)
            # 5/6: ultra-narrow safety (shorten E-STOP label, then icon-only capture_btn)
            stages = (
                (0, False, False, False, False, False, False),
                (1, True, False, False, False, False, False),
                (2, True, True, False, False, False, False),
                (3, True, True, True, False, False, False),
                (4, True, True, True, True, False, False),
                (5, True, True, True, True, False, True),
                (6, True, True, True, True, True, True),
            )
            chosen = stages[-1]
            for st in stages:
                if avail_w >= _compute_stage_req(st[1], st[2], st[3], st[4], st[5], st[6]):
                    chosen = st
                    break

            stage_id, cap_compact, res_compact, theme_merged, sec_icon_only, cap_icon_only, estop_short = chosen
            self._topbar_collapse_stage = stage_id
            self._capture_compact_mode = cap_compact
            self._is_sec_icon_only = sec_icon_only
            self._is_narrow_top = cap_icon_only
            self._is_estop_short_top = estop_short

            if hasattr(self, "resource_bar"):
                self.resource_bar.set_compact_mode(res_compact, lang=lang)
                if self.resource_bar.layout() is not None:
                    self.resource_bar.layout().activate()
                self.resource_bar.updateGeometry()
            if hasattr(self, "capture_status_lbl"):
                self.capture_status_lbl.setMinimumWidth(0)
                self._render_capture_status_label()
            if hasattr(self, "_pill_dark") and hasattr(self, "_pill_light") and hasattr(self, "_theme_icon_btn"):
                self._pill_dark.setVisible(not theme_merged)
                self._pill_light.setVisible(not theme_merged)
                self._theme_icon_btn.setVisible(theme_merged)
                self._theme_icon_btn.setMinimumWidth(self._theme_icon_btn.sizeHint().width() if theme_merged else 0)
            if hasattr(self, "refresh_btn"):
                self.refresh_btn.setText("" if sec_icon_only else translate_text(tr_key("main.refresh"), lang))
                self.refresh_btn.setMinimumWidth(self.refresh_btn.sizeHint().width())
            if hasattr(self, "settings_btn"):
                self.settings_btn.setText("" if sec_icon_only else tr("btn_settings", lang))
                self.settings_btn.setMinimumWidth(self.settings_btn.sizeHint().width())
            if hasattr(self, "freeze_screen_btn"):
                freeze_full = translate_text(tr_key("main.resume_view") if getattr(self, "_freeze_screen", False) else tr_key("main.freeze_view"), lang)
                self.freeze_screen_btn.setText("" if sec_icon_only else freeze_full)
                self.freeze_screen_btn.setMinimumWidth(self.freeze_screen_btn.sizeHint().width())
            if hasattr(self, "capture_btn"):
                cap_full = tr("btn_stop_capture", lang) if self.capture_btn.isChecked() else tr("btn_start_capture", lang)
                self.capture_btn.setText("" if cap_icon_only else cap_full)
                self.capture_btn.setMinimumWidth(self.capture_btn.sizeHint().width())
            if hasattr(self, "emergency_stop_btn"):
                estop_txt = estop_short_lbl if estop_short else estop_full_lbl
                self.emergency_stop_btn.setAccessibleName(estop_full_lbl)
                self.emergency_stop_btn.setText(estop_txt)
                self.emergency_stop_btn.setMinimumWidth(self.emergency_stop_btn.sizeHint().width())
                self.emergency_stop_btn.adjustSize()

            self._topbar_cmd_row.activate()
            if hasattr(self, "capture_status_lbl"):
                self._last_capture_hint_w = self.capture_status_lbl.sizeHint().width()
            if hasattr(self, "resource_bar"):
                self._last_resource_hint_w = self.resource_bar.sizeHint().width()
        finally:
            self._in_responsive_layout = False

        # Default A/B panel to compact single-row mode; user can expand via '⋯ 更多'
        if self._ab_more_user_override is None:
            show_more = False
            self._ab_more_panel.setVisible(show_more)
            self._bottom_dock.setMaximumHeight(118)
            self.ab_more_btn.blockSignals(True)
            self.ab_more_btn.setChecked(show_more)
            set_i18n_text(
                self.ab_more_btn,
                tr_key_lang("main.less", "zh") if show_more else tr_key_lang("main.more", "zh"),
            )
            self.ab_more_btn.blockSignals(False)

        if not self._bottom_panel_collapsed:
            practice = getattr(self.appearance, "layout", "split") == "practice"
            narrow_compact = self.isVisible() and compact_h and w < 1150 and not practice
            self.recent_60_btn.setVisible(True)
            self._ai_model_lbl.setVisible(not narrow_compact)
            self.ai_2stem_combo.setMaximumWidth(170 if narrow_compact else 240)
            self.ai_gpu_chk.setMaximumWidth(175 if narrow_compact else 360)
            orig_gpu = self.ai_gpu_chk.property("_ls_orig_text")
            if isinstance(orig_gpu, str) and orig_gpu:
                translated_gpu = translate_text(orig_gpu, get_current_language())
                self.ai_gpu_chk.setToolTip(translated_gpu)
                if narrow_compact:
                    self.ai_gpu_chk.setText(
                        self.ai_gpu_chk.fontMetrics().elidedText(
                            translated_gpu, QtCore.Qt.TextElideMode.ElideRight, 147
                        )
                    )
                else:
                    self.ai_gpu_chk.setText(translated_gpu)
            self._bottom_dock.setMinimumHeight(0)
            if compact_h and not practice:
                self.history_overview_plot.setMinimumHeight(34)
                self.history_overview_plot.setMaximumHeight(44)
                self._bottom_l.setContentsMargins(6, 2, 6, 2)
                self._bottom_l.setSpacing(2)
            else:
                self.history_overview_plot.setMinimumHeight(112 if practice else 56)
                self.history_overview_plot.setMaximumHeight(140 if practice else 70)
                self._bottom_l.setContentsMargins(8, 4, 8, 4)
                self._bottom_l.setSpacing(3)

        if hasattr(self, "spectrum_widget"):
            sw_h = self.spectrum_widget.height()
            compact_tabs = compact_h or (self.isVisible() and sw_h < 360)
            cards_compact = compact_tabs or (self.isVisible() and sw_h < 460)
            self.spectrum_widget.set_compact_mode(compact_tabs, compact_cards=cards_compact)
        if hasattr(self, "chroma_widget"):
            avail_chroma_h = max(0, self.tabs.height() - 28) if self.isVisible() and self.tabs.height() > 0 else h - 180
            self.chroma_widget.set_compact_mode(
                avail_chroma_h < self.chroma_widget.full_mode_min_height() or w < 1050
            )
        if self._ab_more_panel.isVisible():
            self._apply_ab_more_splitter_fit()

        self._sync_first_run_coach_visibility()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # type: ignore[override]
        if (
            not getattr(self, "_tearing_down", False)
            and getattr(self, "_frameless_applied", False)
            and event.button() == QtCore.Qt.MouseButton.LeftButton
        ):
            local = self.mapFromGlobal(event.globalPosition().toPoint())
            edges = self._hit_test_resize_edges(local)
            if edges:
                win_handle = self.windowHandle()
                if win_handle is not None and hasattr(win_handle, "startSystemResize"):
                    try:
                        if win_handle.startSystemResize(edges):
                            event.accept()
                            return
                    except Exception:
                        logger.debug("native system resize start failed", exc_info=True)
                self._resize_edges = edges
                self._resize_start_global = event.globalPosition().toPoint()
                self._resize_start_geom = QtCore.QRect(self.geometry())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # type: ignore[override]
        if not getattr(self, "_tearing_down", False) and getattr(self, "_frameless_applied", False):
            if self._resize_edges and (event.buttons() & QtCore.Qt.MouseButton.LeftButton):
                self._apply_software_resize(event.globalPosition().toPoint())
                event.accept()
                return
            if not (event.buttons() & QtCore.Qt.MouseButton.LeftButton):
                local = self.mapFromGlobal(event.globalPosition().toPoint())
                cur = self._cursor_for_edges(self._hit_test_resize_edges(local))
                if cur is not None:
                    self.setCursor(cur)
                else:
                    self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # type: ignore[override]
        self._resize_edges = QtCore.Qt.Edge(0)
        self._resize_start_global = None
        self._resize_start_geom = None
        if not getattr(self, "_tearing_down", False):
            self.unsetCursor()
        super().mouseReleaseEvent(event)

    def changeEvent(self, event: QtCore.QEvent) -> None:  # type: ignore[override]
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.WindowStateChange:
            m = self.isMaximized()
            if hasattr(self, "win_max_btn"):
                self.win_max_btn.set_maximized(m)
            if hasattr(self, "_update_rounded_mask"):
                self._update_rounded_mask()
            if hasattr(self, "_sync_frame_clock"):
                self._sync_frame_clock()
            if self.isVisible() and not self.isMinimized():
                if hasattr(self, "_apply_windows_taskbar_and_rounding"):
                    self._apply_windows_taskbar_and_rounding()
                if hasattr(self, "_apply_responsive_layout"):
                    self._apply_responsive_layout()

    def restore_saved_geometry(self, b64_geometry: str) -> None:
        raw = (b64_geometry or "").strip()
        if not raw:
            return
        try:
            ba = QtCore.QByteArray.fromBase64(raw.encode("ascii"))
            if not ba.isEmpty() and self.restoreGeometry(ba):
                fg = self.frameGeometry()
                if any(s.availableGeometry().intersects(fg) for s in QtWidgets.QApplication.screens()):
                    return
        except Exception:
            logger.debug("restore saved geometry failed", exc_info=True)
        self.center_on_screen()

    def _ab_speed_value(self) -> float:
        if not hasattr(self, "ab_speed_slider"):
            return 1.0
        return max(0.25, min(1.5, float(self.ab_speed_slider.value()) / 1000.0))

    def _set_ab_speed_value(self, speed: float, *, emit: bool = True) -> None:
        if not hasattr(self, "ab_speed_slider"):
            return
        clamped = max(0.25, min(1.5, float(speed)))
        milli = int(round(clamped * 1000.0))
        self.ab_speed_slider.blockSignals(True)
        self.ab_speed_slider.setValue(milli)
        self.ab_speed_slider.blockSignals(False)
        set_i18n_text(self.ab_speed_value_lbl, f"{clamped:.2f}x")
        if emit:
            self.ab_speed_changed.emit(clamped)

    def _bump_ab_speed(self, factor: float) -> None:
        self._set_ab_speed_value(self._ab_speed_value() * float(factor))

    def _reset_ab_speed(self) -> None:
        self._set_ab_speed_value(1.0)

    def _current_metronome_bpm(self) -> float:
        try:
            bpm = float(self.chroma_widget.metronome_bpm_spin.value())
            if bpm > 0 and np.isfinite(bpm):
                return bpm
        except Exception:
            logger.debug("read metronome bpm failed", exc_info=True)
        return 120.0

    def _current_ab_nudge_step_sec(self) -> float:
        key = "50ms"
        if hasattr(self, "ab_nudge_step_combo"):
            key = str(self.ab_nudge_step_combo.currentData() or "50ms")
        return nudge_step_seconds(key, self._current_metronome_bpm())

    def _nudge_ab_button(self, which: str, direction: int) -> None:
        delta = float(direction) * self._current_ab_nudge_step_sec()
        self._nudge_ab(which, delta)

    def _nudge_ab_alt_arrow(self, which: str, direction: int) -> None:
        delta = float(direction) * self._current_ab_nudge_step_sec()
        self._nudge_ab(which, delta)

    def set_history_onset_ago_secs(self, onsets: list[float] | None) -> None:
        self._history_onset_ago_secs = list(onsets) if onsets else None

    def set_ab_snap_frame_context(self, oldest_frame: int, newest_frame: int, sample_rate: int) -> None:
        self._snap_oldest_frame = int(oldest_frame)
        self._snap_newest_frame = int(newest_frame)
        self._snap_sample_rate = max(1, int(sample_rate))

    def _install_text_input_guard(self) -> None:
        global _TEXT_INPUT_GUARD_INSTANCE, _TEXT_INPUT_GUARD_APP_REF
        app = QtWidgets.QApplication.instance()
        if app is None or not _is_qt_valid(app):
            self._text_input_guard = None
            return
        _prune_text_input_guard_owners()
        _TEXT_INPUT_GUARD_OWNERS[id(self)] = weakref.ref(self)
        cur_app = _TEXT_INPUT_GUARD_APP_REF() if _TEXT_INPUT_GUARD_APP_REF is not None else None
        if (
            _TEXT_INPUT_GUARD_INSTANCE is None
            or not _is_qt_valid(_TEXT_INPUT_GUARD_INSTANCE)
            or cur_app is not app
        ):
            if _is_qt_valid(_TEXT_INPUT_GUARD_INSTANCE) and _is_qt_valid(cur_app):
                try:
                    cur_app.removeEventFilter(_TEXT_INPUT_GUARD_INSTANCE)
                except RuntimeError:
                    pass
                try:
                    _TEXT_INPUT_GUARD_INSTANCE.deleteLater()
                except RuntimeError:
                    pass
            _TEXT_INPUT_GUARD_INSTANCE = _TextInputGuard(app)
            _TEXT_INPUT_GUARD_APP_REF = weakref.ref(app)
            app.installEventFilter(_TEXT_INPUT_GUARD_INSTANCE)
        self._text_input_guard = _TEXT_INPUT_GUARD_INSTANCE

    def _uninstall_text_input_guard(self) -> None:
        global _TEXT_INPUT_GUARD_INSTANCE, _TEXT_INPUT_GUARD_APP_REF
        _TEXT_INPUT_GUARD_OWNERS.pop(id(self), None)
        self._text_input_guard = None
        _prune_text_input_guard_owners()
        if _TEXT_INPUT_GUARD_OWNERS:
            return
        guard = _TEXT_INPUT_GUARD_INSTANCE
        app = _TEXT_INPUT_GUARD_APP_REF() if _TEXT_INPUT_GUARD_APP_REF is not None else QtWidgets.QApplication.instance()
        _TEXT_INPUT_GUARD_INSTANCE = None
        _TEXT_INPUT_GUARD_APP_REF = None
        if _is_qt_valid(guard):
            if _is_qt_valid(app):
                try:
                    app.removeEventFilter(guard)
                except RuntimeError:
                    pass
            try:
                guard.deleteLater()
            except RuntimeError:
                pass

    def set_shortcut_binding_overrides(self, overrides: dict[str, str] | None) -> None:
        self._shortcut_binding_overrides = dict(overrides or {})

    def effective_shortcut_bindings(self) -> dict[str, str]:
        return effective_bindings(self._shortcut_binding_overrides)

    @property
    def _practice_shortcuts(self) -> list[QtGui.QShortcut]:
        """Backward-compatible alias for tests and diagnostics."""
        return self._managed_shortcuts

    def apply_shortcut_bindings(self, overrides: dict[str, str] | None) -> None:
        self._shortcut_binding_overrides = resolve_binding_overrides(overrides or {})
        eff = self.effective_shortcut_bindings()
        install_map = bindings_for_shortcut_install(eff)
        for sc in self._managed_shortcuts:
            try:
                sc.setEnabled(False)
                sc.deleteLater()
            except Exception:  # intentional cleanup
                pass
        self._managed_shortcuts.clear()
        for action_id, seq_text in install_map.items():
            slot = self._shortcut_handler_for_action(action_id)
            if slot is None:
                continue
            sc = QtGui.QShortcut(QtGui.QKeySequence(seq_text), self)
            sc.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(slot)
            self._managed_shortcuts.append(sc)

    def _shortcut_handler_for_action(self, action_id: str):
        if action_id == "play_ctrl_space" or action_id == "play_space":
            return self.toggle_playback_requested.emit
        if action_id == "estop":
            return self.emergency_stop_requested.emit
        if action_id == "help_f1":
            return self._show_focused_widget_help
        if action_id == "cheatsheet":
            return self._show_shortcut_cheatsheet
        if action_id == "fullscreen":
            return self._toggle_fullscreen_window
        if action_id == "loop":
            return lambda: self.ab_loop_chk.toggle() if hasattr(self, "ab_loop_chk") else None
        if action_id == "ab_mark_a":
            return lambda: self.ab_mark_playhead_requested.emit("a")
        if action_id == "ab_mark_b":
            return lambda: self.ab_mark_playhead_requested.emit("b")
        if action_id == "nudge_a_minus":
            return lambda: self._nudge_ab_alt_arrow("a", -1) if hasattr(self, "start_ago_spin") else None
        if action_id == "nudge_a_plus":
            return lambda: self._nudge_ab_alt_arrow("a", +1) if hasattr(self, "start_ago_spin") else None
        if action_id == "nudge_b_minus":
            return lambda: self._nudge_ab_alt_arrow("b", -1) if hasattr(self, "end_ago_spin") else None
        if action_id == "nudge_b_plus":
            return lambda: self._nudge_ab_alt_arrow("b", +1) if hasattr(self, "end_ago_spin") else None
        if action_id == "speed_down":
            return lambda: self._bump_ab_speed(0.95)
        if action_id == "speed_up":
            return lambda: self._bump_ab_speed(1.05)
        if action_id == "speed_down_fine":
            return lambda: self._bump_ab_speed(0.99)
        if action_id == "speed_up_fine":
            return lambda: self._bump_ab_speed(1.01)
        if action_id == "speed_reset":
            return lambda: self._reset_ab_speed()
        if action_id == "tap_bpm":
            return lambda: self.chroma_widget.tap_tempo_btn.click() if hasattr(self, "chroma_widget") and hasattr(self.chroma_widget, "tap_tempo_btn") else None
        if action_id == "metronome":
            return lambda: self.chroma_widget.metronome_standalone_btn.click() if hasattr(self, "chroma_widget") and hasattr(self.chroma_widget, "metronome_standalone_btn") else None
        if action_id == "freeze":
            return lambda: self.freeze_screen_btn.toggle() if hasattr(self, "freeze_screen_btn") else self.toggle_freeze_screen()
        if action_id == "bookmark_save":
            return lambda: self.ab_bookmark_save_requested.emit(self.bookmark_label_edit.text().strip()) if hasattr(self, "bookmark_label_edit") else None
        if action_id.startswith("bookmark_jump_"):
            try:
                slot_n = int(action_id.rsplit("_", 1)[-1])
            except ValueError:
                return None
            return lambda n=slot_n: self._jump_ab_bookmark_slot(n)
        return None

    def _jump_ab_bookmark_slot(self, one_based: int) -> None:
        if not hasattr(self, "bookmark_combo"):
            return
        idx = one_based - 1
        if idx < 0 or idx >= self.bookmark_combo.count():
            return
        if self.bookmark_combo.itemData(idx) is None:
            return
        self.bookmark_combo.setCurrentIndex(idx)
        bid = self.bookmark_combo.itemData(idx)
        if bid is not None:
            self.ab_bookmark_select_requested.emit(int(bid))

    def _show_shortcut_cheatsheet(self) -> None:
        lang = get_current_language()
        dlg = ShortcutCheatsheetDialog(self._shortcut_binding_overrides, language=lang, parent=self)
        dlg.exec()

    def _toggle_fullscreen_window(self) -> None:
        if self.isFullScreen():
            self.showNormal()
            if self._pre_fullscreen_geometry is not None and not self._pre_fullscreen_geometry.isEmpty():
                self.restoreGeometry(self._pre_fullscreen_geometry)
            self._pre_fullscreen_geometry = None
        else:
            self._pre_fullscreen_geometry = self.saveGeometry()
            self.showFullScreen()

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:  # type: ignore[override]
        if getattr(self, "_tearing_down", False) or not _is_qt_valid(self) or not _is_qt_valid(watched):
            return False
        etype = event.type()
        if etype == QtCore.QEvent.Type.Destroy:
            return False
        is_frameless = bool(getattr(self, "_frameless_applied", False))
        shell = getattr(self, "_shell_frame", None)
        if is_frameless and shell is not None and _is_qt_valid(shell) and watched is shell:
            if etype == QtCore.QEvent.Type.HoverMove and not self._resize_edges:
                hev = event  # type: ignore[assignment]
                if hasattr(hev, "globalPosition"):
                    local = self.mapFromGlobal(hev.globalPosition().toPoint())
                else:
                    local = hev.position().toPoint()
                edges = self._hit_test_resize_edges(local)
                cur = self._cursor_for_edges(edges)
                if cur is not None:
                    self.setCursor(cur)
                else:
                    self.unsetCursor()
            elif etype == QtCore.QEvent.Type.MouseButtonPress:
                mouse_ev = event  # type: ignore[assignment]
                if isinstance(mouse_ev, QtGui.QMouseEvent) and mouse_ev.button() == QtCore.Qt.MouseButton.LeftButton:
                    local = self.mapFromGlobal(mouse_ev.globalPosition().toPoint())
                    edges = self._hit_test_resize_edges(local)
                    if edges:
                        win_handle = self.windowHandle()
                        if win_handle is not None and hasattr(win_handle, "startSystemResize"):
                            try:
                                if win_handle.startSystemResize(edges):
                                    return True
                            except Exception:
                                logger.debug("frame resize via window handle failed", exc_info=True)
                        self._resize_edges = edges
                        self._resize_start_global = mouse_ev.globalPosition().toPoint()
                        self._resize_start_geom = QtCore.QRect(self.geometry())
                        return True
            elif etype == QtCore.QEvent.Type.MouseMove:
                mouse_ev = event  # type: ignore[assignment]
                if isinstance(mouse_ev, QtGui.QMouseEvent):
                    if self._resize_edges and (mouse_ev.buttons() & QtCore.Qt.MouseButton.LeftButton):
                        self._apply_software_resize(mouse_ev.globalPosition().toPoint())
                        return True
                    if not (mouse_ev.buttons() & QtCore.Qt.MouseButton.LeftButton):
                        local = self.mapFromGlobal(mouse_ev.globalPosition().toPoint())
                        cur = self._cursor_for_edges(self._hit_test_resize_edges(local))
                        if cur is not None:
                            self.setCursor(cur)
                        else:
                            self.unsetCursor()
            elif etype == QtCore.QEvent.Type.MouseButtonRelease:
                self._resize_edges = QtCore.Qt.Edge(0)
                self._resize_start_global = None
                self._resize_start_geom = None
                self.unsetCursor()

        topbar = getattr(self, "_topbar_frame", None)
        if topbar is not None and _is_qt_valid(topbar) and watched is topbar and is_frameless:
            if etype == QtCore.QEvent.Type.MouseButtonDblClick:
                mouse_ev = event  # type: ignore[assignment]
                if isinstance(mouse_ev, QtGui.QMouseEvent) and mouse_ev.button() == QtCore.Qt.MouseButton.LeftButton:
                    self._toggle_maximize_restore()
                    return True
            elif etype == QtCore.QEvent.Type.MouseButtonPress:
                mouse_ev = event  # type: ignore[assignment]
                if isinstance(mouse_ev, QtGui.QMouseEvent) and mouse_ev.button() == QtCore.Qt.MouseButton.LeftButton:
                    local_win = self.mapFromGlobal(mouse_ev.globalPosition().toPoint())
                    edges = self._hit_test_resize_edges(local_win)
                    if edges:
                        self._resize_edges = edges
                        self._resize_start_global = mouse_ev.globalPosition().toPoint()
                        self._resize_start_geom = QtCore.QRect(self.geometry())
                        return True
                    child = self._topbar_frame.childAt(mouse_ev.position().toPoint())
                    if not isinstance(child, (QtWidgets.QAbstractButton, QtWidgets.QComboBox)):
                        win_handle = self.windowHandle()
                        if win_handle is not None and hasattr(win_handle, "startSystemMove"):
                            try:
                                if win_handle.startSystemMove():
                                    return True
                            except Exception:
                                logger.debug("frame move via window handle failed", exc_info=True)
                        if not self.isMaximized():
                            self._drag_offset = mouse_ev.globalPosition().toPoint() - self.frameGeometry().topLeft()
                            return True
            elif etype == QtCore.QEvent.Type.MouseMove:
                mouse_ev = event  # type: ignore[assignment]
                if isinstance(mouse_ev, QtGui.QMouseEvent):
                    if self._resize_edges and (mouse_ev.buttons() & QtCore.Qt.MouseButton.LeftButton):
                        self._apply_software_resize(mouse_ev.globalPosition().toPoint())
                        return True
                    if (
                        self._drag_offset is not None
                        and (mouse_ev.buttons() & QtCore.Qt.MouseButton.LeftButton)
                        and not self.isMaximized()
                    ):
                        self.move(mouse_ev.globalPosition().toPoint() - self._drag_offset)
                        return True
            elif etype == QtCore.QEvent.Type.MouseButtonRelease:
                self._drag_offset = None
                self._resize_edges = QtCore.Qt.Edge(0)
                self._resize_start_global = None
                self._resize_start_geom = None
        return super().eventFilter(watched, event)

    def _on_static_lock_toggled(self, locked: bool) -> None:
        self._static_lock = bool(locked)
        self.update_music_telemetry(0.0, 0.0)

    def update_music_telemetry(self, energy: float = 0.0, climax: float = 0.0) -> None:
        """Drive header/card telemetry micro-animations scaled by user intensity & music dynamics."""
        app = getattr(self, "appearance", Appearance())
        strength = max(0.0, min(1.0, float(getattr(app, "telemetry_animation_strength", 70)) / 100.0))
        reactive = bool(getattr(app, "music_reactive_animations", True))
        locked = bool(getattr(self, "_static_lock", False))
        if not locked and strength > 0.02:
            step = 0.22 + (0.28 * energy + 0.35 * climax if reactive else 0.08) * strength
            self._telemetry_phase = (self._telemetry_phase + step) % 628.0
        phase = self._telemetry_phase
        self._header_pulse.set_telemetry(
            energy=energy,
            climax=climax,
            strength=strength,
            reactive=reactive,
            locked=locked,
            phase=phase,
        )
        self._capture_dot.set_pulse(
            phase=phase,
            energy=energy if reactive else 0.35,
            strength=strength,
            locked=locked,
        )
        self.spectrum_widget.update_telemetry(
            energy=energy,
            climax=climax,
            strength=strength,
            reactive=reactive,
            locked=locked,
            phase=phase,
        )
        self.chroma_widget.update_telemetry_pulse(
            energy=energy,
            climax=climax,
            strength=strength,
            reactive=reactive,
            locked=locked,
            phase=phase,
        )
        self.mixer_widget.update_telemetry(
            energy=energy,
            climax=climax,
            strength=strength,
            reactive=reactive,
            locked=locked,
            phase=phase,
        )

    def _toggle_light_dark_theme(self) -> None:
        base = getattr(self, "appearance", Appearance())
        cur_mode = base.resolve_theme_mode(system_is_dark=getattr(self, "_system_is_dark", None))
        self.set_acid_skin("acid_light" if cur_mode == "dark" else "acid_dark")

    def set_acid_skin(self, skin: str) -> None:
        skin_map = {
            "acid_light": "light",
            "light": "light",
            "acid_dark": "dark",
            "dark": "dark",
        }
        target_mode = skin_map.get(skin)
        if target_mode is None:
            return
        base = getattr(self, "appearance", Appearance())
        updated = replace(
            base,
            preset="acid_telemetry",
            background="",
            text="",
            accent="",
            theme_mode=target_mode,
        )
        self.apply_appearance(updated, force_theme=True)
        self.appearance_applied.emit()

    @QtCore.Slot(object)
    def _on_system_color_scheme_changed(self, _scheme: Any = None) -> None:
        new_dark = detect_system_is_dark()
        if new_dark == self._system_is_dark:
            return
        self._system_is_dark = new_dark
        if getattr(self, "appearance", None) is not None and self.appearance.theme_mode == "system":
            self.apply_appearance(self.appearance, force_theme=True)

    def _apply_history_plot_theme(
        self,
        appearance: Appearance,
        *,
        acid_variant: Optional[str] = None,
    ) -> None:
        if acid_variant in ("light", "dark"):
            p = get_acid_palette(acid_variant)
            apply_acid_plot_theme(self.history_overview_plot, appearance, acid_variant, is_history=True)
            wave_color = p.hist_plot_wave
            reg_brush = p.plot_region_rgba
            reg_pen = p.plot_region_pen
            playhead_pen = p.plot_playhead
        else:
            mode = appearance.resolve_theme_mode(system_is_dark=self._system_is_dark)
            bg, fg, accent = appearance.effective_colors(system_is_dark=self._system_is_dark)
            if mode == "light":
                wave_color = _blend(fg, accent, 0.45)
                reg_brush = (22, 163, 74, 42)
                reg_pen = "#15803D"
                playhead_pen = "#D97706"
            else:
                wave_color = _blend("#4EA8DE", accent, 0.35)
                reg_brush = (46, 194, 126, 48)
                reg_pen = "#2EC27E"
                playhead_pen = "#FFD166"
        pen = pg.mkPen(wave_color, width=1.0)
        self._hist_max_curve.setPen(pen)
        self._hist_min_curve.setPen(pen)
        self.ab_region.setBrush(reg_brush)
        self.ab_region.setHoverBrush(reg_brush)
        for line in self.ab_region.lines:
            line.setPen(pg.mkPen(reg_pen, width=1.5))
        self._ab_playhead_line.setPen(pg.mkPen(playhead_pen, width=1.8))

    def _sync_acid_chrome(self, is_acid: bool, variant: Optional[str]) -> None:
        is_active = bool(is_acid and variant in ("light", "dark"))
        lang = getattr(getattr(self, "appearance", Appearance()), "language", "zh")
        if is_active:
            eye_txt = {
                "zh": tr_key("main.listenscope_live_spectrum"),
                "en": "LISTENSCOPE · SPECTRUM",
                "ko": "LISTENSCOPE · 실시간 스펙트럼",
                "ja": "LISTENSCOPE · スペクトル",
            }.get(lang, tr_key("main.listenscope_live_spectrum"))
            self._brand_eye.setText(eye_txt)
            self._brand_title.setText("SIGNAL_GRID")
            self._brand_title.setObjectName("acidHeroTitle")
            self._acid_hero_echo_lbl.setVisible(False)
            self._acid_hero_sub_lbl.setVisible(False)
            self._src_pill.setText(tr_telemetry("AUDIO_IN", lang, zh="音源", ko="오디오 입력", ja="音声入力"))
            self._shortcut_pill.setText(tr_telemetry("SPACE", lang, zh="快捷键", ko="단축키", ja="ショートカット"))
            self._pill_dark.setText(tr(tr_key("main.dark"), "Dark", "다크", "ダーク", lang=lang))
            self._pill_light.setText(tr(tr_key("main.light"), "Light", "라이트", "ライト", lang=lang))
            self.settings_btn.setText(tr("btn_settings", lang))
            self.source_combo.setPlaceholderText(translate_text(tr_key("main.select_audio_source"), lang))
            self.emergency_stop_btn.setAccessibleName(tr("btn_estop", lang))
            self.emergency_stop_btn.setText(
                tr("btn_estop_short", lang) if getattr(self, "_is_estop_short_top", False) else tr("btn_estop", lang)
            )
            self._history_box.setTitle(
                tr_telemetry(
                    "RING BUFFER // 120S HISTORY · A/B LOOP + AI DISPATCH (~46MB)",
                    lang,
                    zh="120秒历史缓冲与 A/B 片段 + AI 分轨",
                    ko="120초 히스토리 버퍼 · A/B 구간 + AI 분리",
                    ja="120秒履歴バッファ · A/B ループ + AI 分離",
                )
            )
            self._history_box.setObjectName("historyPaperDock")
            self._skin_badge.setObjectName("acidMicroTag")
            tab_titles = (
                tr("tab_spectrum", lang),
                tr("tab_chroma", lang),
                tr("tab_mixer", lang),
                tr("tab_resources", lang),
                tr("tab_live", lang),
            )
        else:
            self._static_lock = False
            self._acid_footer.set_locked(False)
            self._brand_eye.setText("LISTENSCOPE // AUDIO TELEMETRY")
            self._brand_title.setText(
                tr("title_workbench", lang)
            )
            self._brand_title.setObjectName("telemetryTitle")
            self._acid_hero_echo_lbl.setVisible(False)
            self._acid_hero_sub_lbl.setVisible(False)
            self._src_pill.setText(tr_telemetry("AUDIO INPUT", lang, zh="音源", ko="오디오 입력", ja="音声入力"))
            self._shortcut_pill.setText(tr_telemetry("SPACE", lang, zh="快捷键", ko="단축키", ja="ショートカット"))
            self.settings_btn.setText(tr("btn_settings", lang))
            self.source_combo.setPlaceholderText(translate_text(tr_key("main.select_audio_source"), lang))
            self.emergency_stop_btn.setAccessibleName(tr("btn_estop", lang))
            self.emergency_stop_btn.setText(
                tr("btn_estop_short", lang) if getattr(self, "_is_estop_short_top", False) else tr("btn_estop", lang)
            )
            self._history_box.setTitle(
                tr_telemetry(
                    "120S HISTORY BUFFER · A/B LOOP (~46MB) + AI SEPARATION",
                    lang,
                    zh="120秒历史缓冲与 A/B 片段 (零溢出固定上限 ~46MB) + AI 离线分轨",
                    ko="120초 히스토리 버퍼 · A/B 구간 (~46MB) + AI 분리",
                    ja="120秒履歴バッファ · A/B 区間 (~46MB) + AI 分離",
                )
            )
            self._history_box.setObjectName("")
            self._skin_badge.setObjectName("telemetryPill")
            tab_titles = (
                tr("tab_spectrum", lang),
                tr("tab_chroma", lang),
                tr("tab_mixer", lang),
                tr("tab_resources", lang),
                tr("tab_live", lang),
            )
        for idx, title in enumerate(tab_titles):
            if idx < self.tabs.count():
                self.tabs.setTabText(idx, title)
        ai_active = bool(self.emergency_stop_btn.property("ai_active"))
        self._hazard_bar.setVisible(is_active and ai_active)
        self._acid_footer.setVisible(True)
        if is_active:
            p = get_acid_palette(variant or "light")
            self._hazard_bar.set_color(p.danger)
            self._acid_footer.set_colors(p.micro_tag_bg, "#090D10", p.border)
        else:
            mode = self.appearance.resolve_theme_mode(system_is_dark=detect_system_is_dark())
            bg, fg, _ac = self.appearance.effective_colors(system_is_dark=detect_system_is_dark())
            is_l = mode == "light"
            self._acid_footer.set_colors(
                _blend(bg, fg, 0.045 if is_l else 0.055),
                _blend(bg, fg, 0.78 if is_l else 0.82),
                _blend(bg, fg, 0.22 if is_l else 0.18),
            )
        icon_fg = p.text_primary if is_active else self.appearance.effective_colors(system_is_dark=detect_system_is_dark())[1]
        cur_mode = self.appearance.resolve_theme_mode(system_is_dark=getattr(self, "_system_is_dark", None))
        self.refresh_btn.setIcon(load_lucide_icon("refresh-cw", icon_fg, 14))
        self.settings_btn.setIcon(load_lucide_icon("settings", icon_fg, 14))
        self._pill_dark.setIcon(load_lucide_icon("moon", icon_fg, 13))
        self._pill_light.setIcon(load_lucide_icon("sun", icon_fg, 13))
        if hasattr(self, "_theme_icon_btn"):
            self._theme_icon_btn.setIcon(load_lucide_icon("sun" if cur_mode == "dark" else "moon", icon_fg, 14))
        self.freeze_screen_btn.setIcon(load_lucide_icon("pause", icon_fg, 14))
        self.capture_btn.setIcon(load_lucide_icon("square" if self.capture_btn.isChecked() else "play", icon_fg, 14))
        self.emergency_stop_btn.setIcon(load_lucide_icon("octagon-alert", "#FFFFFF" if ai_active else icon_fg, 14))
        if not getattr(self, "_is_narrow_top", False):
            self.capture_btn.setText(
                tr("btn_stop_capture", lang) if self.capture_btn.isChecked() else tr("btn_start_capture", lang)
            )
        else:
            self.capture_btn.setText("")
        for widget in (self._brand_title, self._history_box, self._skin_badge, self._shell_frame):
            style = widget.style()
            if style is not None:
                style.unpolish(widget)
                style.polish(widget)
            widget.update()

    def apply_appearance(self, appearance: Appearance, *, force_theme: bool = False) -> None:
        old = getattr(self, "appearance", None)
        if appearance == old and not force_theme:
            return
        was_visible = self.isVisible()
        saved_geom = self.geometry() if was_visible else None
        self.appearance = appearance
        self.mixer_widget.plot_appearance = appearance
        set_help_mode_enabled(appearance.help_mode)
        from ui.help_badge import system_animations_enabled
        set_focus_animations_enabled(bool(appearance.focus_animations) and system_animations_enabled())
        set_help_language(appearance.language)
        self._apply_frameless_mode(appearance.frameless)
        eff_mode = appearance.resolve_theme_mode(system_is_dark=detect_system_is_dark())
        app_icon = _load_app_icon(light=(eff_mode == "light"))
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self._shell_frame.set_wallpaper_path(appearance.effective_background_image())
        if old is None or appearance.layout != old.layout:
            self._apply_workspace_layout(appearance.layout)
        analysis_view = self.spectrum_widget.view_combo
        analysis_view.setCurrentIndex(analysis_view.findData(appearance.analysis_layout))
        if (
            old is not None
            and not force_theme
            and replace(
                appearance,
                layout=old.layout,
                analysis_layout=old.analysis_layout,
                help_mode=old.help_mode,
                focus_animations=old.focus_animations,
                focus_style=old.focus_style,
                telemetry_animation_strength=old.telemetry_animation_strength,
                music_reactive_animations=old.music_reactive_animations,
                close_to_tray=old.close_to_tray,
            )
            == old
        ):
            self.update_music_telemetry(0.0, 0.0)
            if was_visible and saved_geom is not None and saved_geom.isValid() and not self.isMaximized():
                if self.geometry() != saved_geom:
                    self.setGeometry(saved_geom)
            self._sync_active_settings_dialog()
            return

        eligible = is_acid_eligible(appearance)
        variant = resolve_acid_variant(appearance, system_is_dark=self._system_is_dark)
        self._acid_variant = variant
        self._skin_switcher.setVisible(eligible)
        for btn, checked in (
            (self._pill_light, variant == "light"),
            (self._pill_dark, variant == "dark"),
        ):
            btn.blockSignals(True)
            btn.setChecked(checked)
            btn.blockSignals(False)

        if variant in ("light", "dark"):
            p = get_acid_palette(variant)
            self._header_pulse.set_theme_color(p.accent)
            self._capture_dot.set_colors(p.accent, p.text_muted)
            self._main_tab_bar.set_rail_colors(
                p.accent if variant == "light" else p.ribbon_bg,
                p.accent_secondary,
            )
            self._workspace_rail.set_grip_colors(
                grip=p.text_muted,
                accent=p.accent,
                line=p.border,
            )
            self.win_min_btn.set_glyph_colors(p.text_secondary, p.text_inverse)
            self.win_max_btn.set_glyph_colors(p.text_secondary, p.text_inverse)
            self.win_close_btn.set_glyph_colors(p.text_secondary, "#FFFFFF")
            set_help_theme(
                bg=p.bg_panel,
                fg=p.text_primary,
                accent=p.accent,
                border=p.border,
                muted=p.text_muted,
                is_dark=(variant == "dark"),
                is_acid=True,
            )
            self._skin_badge.setText(
                "ACID // CLINICAL_LIGHT" if variant == "light" else "ACID // VOID_V2"
            )
            self._brand_badge.set_palette_colors(
                fill=p.accent,
                border=p.accent_strong if variant == "light" else p.accent,
                fg=p.text_inverse,
                secondary="#77DCE4" if variant == "dark" else "#38BDF8",
                peak="#CEFF18",
                chassis="#0B0D0F",
            )
            self._sync_acid_chrome(True, variant)
            self.setStyleSheet(acid_stylesheet(appearance, variant))
            for plot in self.findChildren(pg.PlotWidget):
                if plot is self.history_overview_plot:
                    continue
                apply_acid_plot_theme(plot, appearance, variant)
            self._apply_history_plot_theme(appearance, acid_variant=variant)
            self.spectrum_widget.apply_theme(
                appearance, system_is_dark=self._system_is_dark, acid_variant=variant
            )
            self.chroma_widget.apply_theme(
                appearance, system_is_dark=self._system_is_dark, acid_variant=variant
            )
            self.mixer_widget.apply_theme(
                appearance, system_is_dark=self._system_is_dark, acid_variant=variant
            )
        else:
            self._sync_acid_chrome(False, None)
            bg, fg, accent = appearance.effective_colors(system_is_dark=self._system_is_dark)
            self._header_pulse.set_theme_color(accent)
            mode = appearance.resolve_theme_mode(system_is_dark=self._system_is_dark)
            muted_col = "#94A3B8" if mode == "dark" else "#475569"
            border_col = "#3A4254" if mode == "dark" else "#CBD5E1"
            self._capture_dot.set_colors(accent, muted_col)
            self._main_tab_bar.set_rail_colors(accent, muted_col)
            self._workspace_rail.set_grip_colors(grip=muted_col, accent=accent, line=border_col)
            self.win_min_btn.set_glyph_colors(fg, fg)
            self.win_max_btn.set_glyph_colors(fg, fg)
            self.win_close_btn.set_glyph_colors(fg, "#FFFFFF")
            set_help_theme(
                bg=bg,
                fg=fg,
                accent=accent,
                border=border_col,
                muted=muted_col,
                is_dark=(mode == "dark"),
                is_acid=False,
            )
            has_custom = bool(appearance.background or appearance.text or appearance.accent)
            badge_prefix = "CUSTOM" if has_custom else "THEME"
            self._skin_badge.setText(f"{badge_prefix} // {appearance.preset.upper()}")
            acc_c = QtGui.QColor(accent)
            luma = (0.299 * acc_c.red() + 0.587 * acc_c.green() + 0.114 * acc_c.blue()) / 255.0
            badge_fg = "#FFFFFF" if luma < 0.55 else "#14161A"
            self._brand_badge.set_palette_colors(
                fill=accent,
                border=accent,
                fg=badge_fg,
                secondary=acc_c.lighter(135).name(),
                peak="#FFFFFF",
                chassis="#14181F" if mode == "dark" else "#1E293B",
            )
            self.setStyleSheet(
                appearance_stylesheet(DARK_STYLESHEET, appearance, system_is_dark=self._system_is_dark)
            )
            for plot in self.findChildren(pg.PlotWidget):
                apply_plot_appearance(plot, appearance, system_is_dark=self._system_is_dark)
            self._apply_history_plot_theme(appearance, acid_variant=None)
            self.spectrum_widget.apply_theme(
                appearance, system_is_dark=self._system_is_dark, acid_variant=None
            )
            self.chroma_widget.apply_theme(
                appearance, system_is_dark=self._system_is_dark, acid_variant=None
            )
            self.mixer_widget.apply_theme(
                appearance, system_is_dark=self._system_is_dark, acid_variant=None
            )
        install_focus_animations(self)
        translate_widget_tree(self, appearance.language)
        if self._tray_icon is not None:
            if self._tray_icon.contextMenu() is not None:
                translate_widget_tree(self._tray_icon.contextMenu(), appearance.language)
            tray_light = _is_windows_taskbar_light() if sys.platform == "win32" else (not bool(self._system_is_dark))
            self._tray_icon.setIcon(_load_tray_icon(taskbar_light=tray_light))
        # Re-apply Acid telemetry tab/header labels so fixed English + single localized caption stays crisp
        self._sync_acid_chrome(variant in ("light", "dark"), variant)
        self._refresh_loopback_source_combo_i18n(appearance.language)
        self._apply_responsive_layout()
        if was_visible and saved_geom is not None and saved_geom.isValid() and not self.isMaximized():
            if self.geometry() != saved_geom:
                self.setGeometry(saved_geom)
        self._sync_active_settings_dialog()

    def _sync_active_settings_dialog(self) -> None:
        dlg = getattr(self, "_active_settings_dialog", None)
        if dlg is None:
            return
        try:
            dlg.update_appearance_summary(self.appearance)
            dlg.apply_skin(self.appearance, acid_variant=self._acid_variant or "")
        except RuntimeError:
            self._active_settings_dialog = None

    def _on_analysis_layout_selected(self) -> None:
        layout = self.spectrum_widget.view_combo.currentData()
        if layout != self.appearance.analysis_layout:
            self.apply_appearance(replace(self.appearance, analysis_layout=layout))
            self.appearance_applied.emit()

    def _on_workspace_rail_dragged(self, dy: int) -> None:
        practice = getattr(self.appearance, "layout", "split") == "practice"
        cur_h = max(48, self.history_overview_plot.height())
        target_h = max(48, min(220, cur_h + (dy if practice else -dy)))
        self.history_overview_plot.setMinimumHeight(target_h)
        self.history_overview_plot.setMaximumHeight(max(target_h, target_h + 12))

    def _on_workspace_rail_reset(self) -> None:
        practice = getattr(self.appearance, "layout", "split") == "practice"
        self.history_overview_plot.setMinimumHeight(112 if practice else 56)
        self.history_overview_plot.setMaximumHeight(140 if practice else 70)

    def _apply_workspace_layout(self, layout: str) -> None:
        was_visible = self.isVisible()
        saved_geom = self.geometry() if was_visible else None
        practice = layout == "practice"
        splitter = self._main_splitter
        if practice:
            if splitter.indexOf(self._bottom_dock) != 0:
                splitter.insertWidget(0, self._bottom_dock)
        else:
            if splitter.indexOf(self.tabs) != 0:
                splitter.insertWidget(0, self.tabs)
        self._apply_responsive_layout()
        self.mixer_widget.apply_workspace_layout(layout)
        if was_visible and saved_geom is not None and saved_geom.isValid() and not self.isMaximized():
            if self.geometry() != saved_geom:
                self.setGeometry(saved_geom)

    def open_appearance_dialog(self, parent: QtWidgets.QWidget | None = None) -> None:
        initial = self.appearance
        dialog = AppearanceDialog(
            initial,
            DARK_STYLESHEET,
            parent or self,
            on_preview=self.apply_appearance,
            system_is_dark=self._system_is_dark,
        )
        try:
            if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                appearance = dialog.values()
                self.apply_appearance(appearance)
                if appearance != initial:
                    self.appearance_applied.emit()
        finally:
            dialog.setParent(None)
            dialog.deleteLater()

    @property
    def last_verified_ai_probe(self) -> Optional[dict[str, Any]]:
        return self._last_verified_ai_probe

    def set_closing_handler(self, fn) -> None:
        self._closing_handler = fn

    def prepare_for_shutdown(self) -> None:
        """Stop child timers/animations, detach event filters, clear plots, and hide tray before C++ destruction."""
        if getattr(self, "_tearing_down", False):
            return
        self._tearing_down = True
        if hasattr(self, "_frame_clock"):
            self._frame_clock.stop()
        relayout_timer = getattr(self, "_topbar_relayout_timer", None)
        if _is_qt_valid(relayout_timer):
            try:
                relayout_timer.stop()
            except RuntimeError:
                pass

        for w_name in ("_shell_frame", "_topbar_frame"):
            w = getattr(self, w_name, None)
            if _is_qt_valid(w):
                try:
                    w.removeEventFilter(self)
                except RuntimeError:
                    pass

        self._uninstall_text_input_guard()

        if hasattr(self, "chroma_widget") and _is_qt_valid(self.chroma_widget):
            self.chroma_widget.configure_chord_practice(preview_player=None, before_play=None)
            self.chroma_widget.connect_piano_preview(None)
        if hasattr(self, "spectrum_widget") and _is_qt_valid(self.spectrum_widget):
            self.spectrum_widget.connect_piano_preview(None)

        for anim in list(getattr(self, "__dict__", {}).values()):
            if hasattr(anim, "teardown") and callable(getattr(anim, "teardown")):
                try:
                    anim.teardown()
                except Exception:
                    pass  # intentional cleanup: animation teardown during shutdown

        for child in self.findChildren(QtWidgets.QDialog):
            if _is_qt_valid(child):
                for helper_attr in ("_focus_ring_animator", "_chrome"):
                    helper = getattr(child, helper_attr, None)
                    if helper is not None and hasattr(helper, "teardown"):
                        try:
                            helper.teardown()
                        except Exception:
                            pass  # intentional cleanup: dialog helper teardown during shutdown
                try:
                    if hasattr(child, "stop_preview"):
                        child.stop_preview()
                    child.close()
                except Exception:
                    pass  # intentional cleanup: close child dialog during shutdown

        for timer in self.findChildren(QtCore.QTimer):
            if _is_qt_valid(timer):
                try:
                    timer.stop()
                except RuntimeError:
                    pass
        for anim in self.findChildren(QtCore.QAbstractAnimation):
            if _is_qt_valid(anim):
                try:
                    anim.stop()
                except RuntimeError:
                    pass

        if self._tray_icon is not None:
            menu = None
            if hasattr(self._tray_icon, "contextMenu"):
                try:
                    menu = self._tray_icon.contextMenu()
                except Exception:
                    menu = None  # intentional cleanup: inspect tray menu during shutdown
            if hasattr(self._tray_icon, "setContextMenu"):
                try:
                    self._tray_icon.setContextMenu(None)
                except Exception:
                    pass  # intentional cleanup: clear tray context menu during shutdown
            if hasattr(self._tray_icon, "activated"):
                try:
                    self._tray_icon.activated.disconnect(self._on_tray_activated)
                except (RuntimeError, TypeError):
                    pass
            try:
                self._tray_icon.hide()
            except Exception:
                pass  # intentional cleanup: hide tray icon during shutdown
            if menu is not None:
                try:
                    menu.deleteLater()
                except Exception:
                    pass  # intentional cleanup: release tray menu during shutdown

        if self._style_hints_connected:
            app_inst = QtGui.QGuiApplication.instance()
            if app_inst is not None:
                try:
                    app_inst.styleHints().colorSchemeChanged.disconnect(self._on_system_color_scheme_changed)
                except Exception:
                    pass  # intentional cleanup: disconnect color scheme listener during shutdown
            self._style_hints_connected = False

        try:
            self.history_overview_plot.getViewBox().sigXRangeChanged.disconnect()
        except Exception:
            pass  # intentional cleanup: disconnect history plot range signal during shutdown

        plot_widgets = (
            self.history_overview_plot,
            self.spectrum_widget.wave_plot,
            self.spectrum_widget.fft_plot,
            self.spectrum_widget.log_plot,
            self.spectrum_widget.spec_plot,
            self.chroma_widget.chroma_bar_plot,
            self.chroma_widget.chroma_hist_plot,
            self.mixer_widget.piano_roll_plot,
        )
        for pw in plot_widgets:
            if _is_qt_valid(pw):
                try:
                    pw.clear()
                except Exception:
                    pass  # intentional cleanup: clear plot widget during shutdown

    def closeEvent(self, event) -> None:  # type: ignore[override]
        tray_ok = (
            not self._force_quit
            and self._tray_icon is not None
            and self._tray_icon.isVisible()
        )
        if tray_ok:
            try:
                tray_ok = bool(QtWidgets.QSystemTrayIcon.isSystemTrayAvailable())
            except Exception:
                tray_ok = False

        behavior = str(getattr(self, "close_behavior", "ask") or "ask").strip().lower()
        want_tray = False
        if tray_ok:
            if behavior == "tray" or (behavior == "ask" and not bool(getattr(self.appearance, "close_to_tray", True)) is False and QtWidgets.QApplication.platformName() == "offscreen"):
                want_tray = bool(getattr(self.appearance, "close_to_tray", True))
            elif behavior == "ask" and QtWidgets.QApplication.platformName() != "offscreen" and self.isVisible():
                box = QtWidgets.QMessageBox(self)
                box.setWindowTitle(translate_text(tr_key("main.close_listenscope"), get_current_language()))
                box.setText(translate_text(tr_key("main.what_should_happen_when_you_click_the_close_button"), get_current_language()))
                btn_tray = box.addButton(
                    translate_text(tr_key("main.minimize_to_tray"), get_current_language()),
                    QtWidgets.QMessageBox.ButtonRole.AcceptRole,
                )
                btn_quit = box.addButton(
                    translate_text(tr_key("main.quit_application"), get_current_language()),
                    QtWidgets.QMessageBox.ButtonRole.DestructiveRole,
                )
                box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
                remember_chk = QtWidgets.QCheckBox(translate_text(tr_key("main.remember_my_choice"), get_current_language()))
                box.setCheckBox(remember_chk)
                box.exec()
                clicked = box.clickedButton()
                if clicked is btn_tray:
                    want_tray = True
                    if remember_chk.isChecked():
                        self.close_behavior = "tray"
                        self.close_behavior_changed.emit(self.close_behavior)
                elif clicked is btn_quit:
                    want_tray = False
                    if remember_chk.isChecked():
                        self.close_behavior = "quit"
                        self.close_behavior_changed.emit(self.close_behavior)
                else:
                    event.ignore()
                    return
            elif behavior == "quit":
                want_tray = False

        if want_tray:
            app_q = QtWidgets.QApplication.instance()
            if isinstance(app_q, QtWidgets.QApplication):
                app_q.setQuitOnLastWindowClosed(False)
            event.ignore()
            self.hide()
            if not self._tray_notified and self._tray_icon is not None:
                self._tray_notified = True
                try:
                    self._tray_icon.showMessage(
                        "ListenScope",
                        translate_text(
                            tr_key("main.minimized_to_system_tray_double-click_the_icon_to_re"),
                            get_current_language(),
                        ),
                        QtWidgets.QSystemTrayIcon.MessageIcon.Information,
                        2500,
                    )
                except Exception:
                    logger.debug("tray minimize notification failed", exc_info=True)
            return

        app_q = QtWidgets.QApplication.instance()
        if isinstance(app_q, QtWidgets.QApplication):
            app_q.setQuitOnLastWindowClosed(True)
        self.prepare_for_shutdown()
        hicons = getattr(self, "_win32_hicons", None)
        if hicons and sys.platform == "win32":
            try:
                user32 = ctypes.windll.user32
                for h in hicons:
                    if h:
                        user32.DestroyIcon(h)
            except Exception:
                pass  # intentional cleanup: destroy Win32 icon handles
            self._win32_hicons = None
        if self._closing_handler is not None:
            try:
                self._closing_handler()
            except Exception:
                logger.debug("closing handler raised during closeEvent", exc_info=True)
        super().closeEvent(event)

    def _refresh_model_combos(self) -> None:
        from core.i18n import get_current_language, translate_text

        lang = get_current_language()
        self.ai_2stem_combo.clear()
        for idx, m in enumerate(list_models(stem_mode="2stem", ai_config=self._ai_config)):
            self.ai_2stem_combo.setProperty(f"_ls_orig_item_{idx}", m.display_name)
            self.ai_2stem_combo.addItem(translate_text(m.display_name, lang), m.model_id)

    def update_hardware_report(
        self,
        report: SystemHardwareReport,
        *,
        auto_sync_gpu_chk: bool = False,
    ) -> None:
        self._hardware_report = report
        gpus = getattr(report, "gpus", None) or []
        if gpus:
            gpu = gpus[0]
            vram_gb = gpu.total_vram_mb / 1024.0
            gpu_key = "main.caa785"
            gpu_fmt = {"v0": gpu.name, "v1": vram_gb}
        else:
            gpu_key = "main.prefer_gpu_no_nvidia_gpu_detected"
            gpu_fmt = {}
        # Keep the Chinese sentence as the source. The short bind_tr label must not
        # replace this longer status on the next language switch.
        self.ai_gpu_chk.setProperty("_ls_tr_text", "")
        chk_text = tr_key_lang(gpu_key, "zh", **gpu_fmt)
        self.ai_gpu_chk.setProperty("_ls_orig_text", chk_text)
        translated = translate_text(chk_text, get_current_language())
        self.ai_gpu_chk.setToolTip(translated)
        if self.ai_gpu_chk.width() > 36:
            avail = max(1, self.ai_gpu_chk.width() - 28)
            disp = self.ai_gpu_chk.fontMetrics().elidedText(translated, QtCore.Qt.TextElideMode.ElideRight, avail)
        else:
            disp = translated
        self.ai_gpu_chk.setText(disp)
        if auto_sync_gpu_chk:
            self.ai_gpu_chk.setChecked(bool(report.gpu_ai_ready))

    def _set_ab_region_from_ago(self, start_ago: float, end_ago: float) -> None:
        s_ago = max(0.5, min(120.0, float(start_ago)))
        e_ago = max(0.0, min(s_ago - 0.5, float(end_ago)))
        self._show_ab_region(s_ago, e_ago)

    def sync_ab_display_from_ago(
        self,
        start_ago: float,
        end_ago: float,
        *,
        clear_dirty: bool = False,
    ) -> None:
        s_ago = max(0.5, min(120.0, float(start_ago)))
        e_ago = max(0.0, min(s_ago - 0.5, float(end_ago)))
        if clear_dirty:
            self._ab_spins_dirty = False
        if clear_dirty or (
            not self._ab_spins_dirty
            and not self._dragging_ab_region
            and not self.start_ago_spin.hasFocus()
            and not self.end_ago_spin.hasFocus()
        ):
            self.start_ago_spin.blockSignals(True)
            self.end_ago_spin.blockSignals(True)
            self.start_ago_spin.setValue(round(s_ago, 2))
            self.end_ago_spin.setValue(round(e_ago, 2))
            self.start_ago_spin.blockSignals(False)
            self.end_ago_spin.blockSignals(False)
        if not self._dragging_ab_region or clear_dirty:
            self._show_ab_region(s_ago, e_ago)
        if hasattr(self, "spectrum_widget"):
            self.spectrum_widget.sync_spec_region_from_ago(s_ago, e_ago)

    def show_snapped_ab(self, start_ago: float, end_ago: float) -> None:
        self.sync_ab_display_from_ago(start_ago, end_ago, clear_dirty=True)

    def _show_ab_region(self, start_ago: float, end_ago: float) -> None:
        self._syncing_ab_region = True
        try:
            self.ab_region.setRegion((-start_ago, -end_ago))
        finally:
            self._syncing_ab_region = False

    def _on_ab_region_drag_started(self) -> None:
        self._ab_region_drag_anchor = tuple(self.ab_region.getRegion())

    def _maybe_snap_ab_region(self, lo: float, hi: float) -> tuple[float, float]:
        mods = QtWidgets.QApplication.keyboardModifiers()
        if not (mods & QtCore.Qt.KeyboardModifier.ShiftModifier):
            return lo, hi
        anchor = self._ab_region_drag_anchor
        if anchor is None:
            return lo, hi
        bpm = self._current_metronome_bpm()
        onsets = self._history_onset_ago_secs
        sr = max(1, int(self._snap_sample_rate))
        newest_frame_guess = max(sr, int(self._snap_newest_frame))
        oldest_guess = max(0, int(self._snap_oldest_frame))
        if abs(lo - anchor[0]) > 1e-5:
            start_ago = max(0.5, min(120.0, -float(lo)))
            snapped_ago = snap_ago_to_grid(
                start_ago,
                oldest_frame=oldest_guess,
                newest_frame=newest_frame_guess,
                sample_rate=sr,
                bpm=bpm,
                onset_ago_secs=onsets,
            )
            lo = -snapped_ago
        elif abs(hi - anchor[1]) > 1e-5:
            s_ago = max(0.5, min(120.0, -float(lo)))
            end_ago_raw = max(0.0, min(s_ago - 0.5, -float(hi)))
            snapped_end = snap_ago_to_grid(
                end_ago_raw,
                oldest_frame=oldest_guess,
                newest_frame=newest_frame_guess,
                sample_rate=sr,
                bpm=bpm,
                onset_ago_secs=onsets,
            )
            hi = -snapped_end
        return lo, hi

    def _on_ab_region_dragged(self) -> None:
        if self._syncing_ab_region:
            return
        self._dragging_ab_region = True
        lo, hi = self.ab_region.getRegion()
        lo, hi = self._maybe_snap_ab_region(lo, hi)
        if (lo, hi) != self.ab_region.getRegion():
            self._syncing_ab_region = True
            try:
                self.ab_region.setRegion((lo, hi))
            finally:
                self._syncing_ab_region = False
        start_ago = max(0.5, min(120.0, -float(lo)))
        end_ago = max(0.0, min(start_ago - 0.5, -float(hi)))
        self._syncing_ab_region = True
        self.start_ago_spin.blockSignals(True)
        self.end_ago_spin.blockSignals(True)
        try:
            self.start_ago_spin.setValue(round(start_ago, 2))
            self.end_ago_spin.setValue(round(end_ago, 2))
        finally:
            self.start_ago_spin.blockSignals(False)
            self.end_ago_spin.blockSignals(False)
            self._syncing_ab_region = False

    def _on_ab_region_finished(self) -> None:
        if self._syncing_ab_region:
            return
        self._on_ab_region_dragged()
        self._dragging_ab_region = False
        self._ab_region_drag_anchor = None
        self._ab_spins_dirty = False
        start_ago = float(self.start_ago_spin.value())
        end_ago = float(self.end_ago_spin.value())
        if start_ago - end_ago < 0.5:
            start_ago = min(120.0, end_ago + 0.5)
            end_ago = max(0.0, start_ago - 0.5)
            self._set_ab_region_from_ago(start_ago, end_ago)
        self.set_ab_selection_state(has_selection=True, duration_sec=max(0.0, start_ago - end_ago))
        self.ab_set_range_sec_requested.emit(start_ago, end_ago)

    def _on_apply_ab_clicked(self) -> None:
        raw_a = max(0.0, min(120.0, float(self.start_ago_spin.value())))
        raw_b = max(0.0, min(120.0, float(self.end_ago_spin.value())))
        start_ago = max(0.5, max(raw_a, raw_b))
        end_ago = max(0.0, min(start_ago - 0.5, min(raw_a, raw_b)))
        self._ab_spins_dirty = False
        self.start_ago_spin.blockSignals(True)
        self.end_ago_spin.blockSignals(True)
        self.start_ago_spin.setValue(round(start_ago, 2))
        self.end_ago_spin.setValue(round(end_ago, 2))
        self.start_ago_spin.blockSignals(False)
        self.end_ago_spin.blockSignals(False)
        self._set_ab_region_from_ago(start_ago, end_ago)
        self.set_ab_selection_state(has_selection=True, duration_sec=max(0.0, start_ago - end_ago))
        self.ab_set_range_sec_requested.emit(start_ago, end_ago)

    def _nudge_ab(self, which: str, delta_song_sec: float) -> None:
        if self._ab_nudge_handled_by_controller:
            self.ab_nudge_requested.emit(str(which), float(delta_song_sec))
            return
        start_ago = max(0.5, min(120.0, float(self.start_ago_spin.value())))
        end_ago = max(0.0, min(start_ago - 0.5, float(self.end_ago_spin.value())))
        if which == "a":
            start_ago = max(end_ago + 0.5, min(120.0, start_ago - float(delta_song_sec)))
        else:
            end_ago = max(0.0, min(start_ago - 0.5, end_ago - float(delta_song_sec)))
        self._ab_spins_dirty = False
        self.start_ago_spin.blockSignals(True)
        self.end_ago_spin.blockSignals(True)
        self.start_ago_spin.setValue(round(start_ago, 2))
        self.end_ago_spin.setValue(round(end_ago, 2))
        self.start_ago_spin.blockSignals(False)
        self.end_ago_spin.blockSignals(False)
        self._set_ab_region_from_ago(start_ago, end_ago)
        self.set_ab_selection_state(has_selection=True, duration_sec=max(0.0, start_ago - end_ago))
        self.ab_set_range_sec_requested.emit(start_ago, end_ago)

    def _pick_recent(self, sec: float) -> None:
        self.sync_ab_display_from_ago(sec, 0.0, clear_dirty=True)
        self.set_ab_selection_state(has_selection=True, duration_sec=float(sec))
        self.ab_select_recent_requested.emit(sec)

    @property
    def history_ago_range(self) -> tuple[float, float]:
        start, end = self.history_overview_plot.viewRange()[0]
        return -start, -end

    def zoom_history(self, factor: float) -> None:
        start, end = self.history_overview_plot.viewRange()[0]
        center = (start + end) / 2
        span = max(0.25, min(120.0, (end - start) * factor))
        left = min(-span, max(-120.0, center - span / 2))
        self.history_overview_plot.setXRange(left, left + span, padding=0)

    def update_history_overview(
        self, mins: np.ndarray, maxs: np.ndarray, avail_sec: float, *, end_ago: float = 0,
    ) -> None:
        if avail_sec <= 0.0 or mins.size == 0 or maxs.size == 0:
            if not self._last_hist_empty:
                self._hist_max_curve.setData([], [])
                self._hist_min_curve.setData([], [])
                self._last_hist_empty = True
            return
        self._last_hist_empty = False
        n = int(mins.shape[0])
        key = (n, round(float(avail_sec), 4), round(float(end_ago), 4))
        if self._hist_x_buf is None or self._hist_x_key != key:
            self._hist_x_buf = np.linspace(-end_ago - avail_sec, -end_ago, n, dtype=np.float32)
            self._hist_x_key = key
        self._hist_max_curve.setData(self._hist_x_buf, np.asarray(maxs, dtype=np.float32))
        self._hist_min_curve.setData(self._hist_x_buf, np.asarray(mins, dtype=np.float32))

    def _on_ab_speed_slider_changed(self) -> None:
        self._set_ab_speed_value(float(self.ab_speed_slider.value()) / 1000.0)
        if hasattr(self, "speed_trainer_status_lbl") and not getattr(self, "_speed_trainer_status_active", False):
            self.speed_trainer_status_lbl.setText("")

    def speed_trainer_config_snapshot(self) -> dict[str, object]:
        return {
            "enabled": self.speed_trainer_chk.isChecked(),
            "start_speed": self.speed_trainer_start_spin.value(),
            "end_speed": self.speed_trainer_end_spin.value(),
            "step_count": self.speed_trainer_steps_spin.value(),
            "loops_per_step": self.speed_trainer_loops_spin.value(),
        }

    def apply_speed_trainer_persisted(
        self,
        *,
        enabled: bool,
        start_speed: float,
        end_speed: float,
        step_count: int,
        loops_per_step: int,
    ) -> None:
        self.speed_trainer_chk.setChecked(bool(enabled))
        self.speed_trainer_start_spin.setValue(float(start_speed))
        self.speed_trainer_end_spin.setValue(float(end_speed))
        self.speed_trainer_steps_spin.setValue(int(step_count))
        self.speed_trainer_loops_spin.setValue(int(loops_per_step))

    def set_ab_playback_speed(self, speed: float) -> None:
        spd = round(max(0.25, min(1.5, float(speed))), 4)
        self._set_ab_speed_value(spd, emit=True)
        self._speed_trainer_status_active = True
        self.speed_trainer_status_lbl.setText(tr_key("main.speed_trainer.step_speed", v0=spd))

    def refresh_speed_trainer_status(self, *, speed: float, step_index: int, loops_in_step: int) -> None:
        self._speed_trainer_status_active = True
        self.speed_trainer_status_lbl.setText(
            tr_key(
                "main.speed_trainer.status",
                v0=float(speed),
                v1=int(step_index) + 1,
                v2=int(loops_in_step),
            )
        )

    def clear_speed_trainer_status(self) -> None:
        self._speed_trainer_status_active = False
        self.speed_trainer_status_lbl.setText("")

    def update_ab_playhead(self, *, active: bool, ago_sec: float = 0.0) -> None:
        if not active:
            if self._ab_playhead_line.isVisible():
                self._ab_playhead_line.setVisible(False)
            return
        x = max(-120.0, min(0.0, -float(ago_sec)))
        self._ab_playhead_line.setValue(x)
        if not self._ab_playhead_line.isVisible():
            self._ab_playhead_line.setVisible(True)

    def _on_bookmark_save_clicked(self) -> None:
        label = self.bookmark_label_edit.text().strip()
        self.ab_bookmark_save_requested.emit(label)

    def _on_bookmark_jump_clicked(self) -> None:
        bid = self.bookmark_combo.currentData()
        if bid is not None:
            self.ab_bookmark_select_requested.emit(int(bid))

    def _on_bookmark_del_clicked(self) -> None:
        bid = self.bookmark_combo.currentData()
        if bid is not None:
            self.ab_bookmark_delete_requested.emit(int(bid))

    def update_ab_bookmarks(self, items: list[dict[str, Any]]) -> None:
        if self.bookmark_combo.view().isVisible():
            return
        formatted: list[tuple[int, str, str]] = []
        for it in items:
            sec = str(it.get("section_name") or "").strip()
            prefix = f"[{sec}] " if sec else ""
            color = str(it.get("color") or "").strip()
            color_pfx = f"{color} " if color else ""
            txt = tr_key(
                "main.bookmark_item_full",
                v0=prefix,
                v1=it["label"],
                v2=color_pfx,
                v3=it["start_ago_sec"],
                v4=it["end_ago_sec"],
                v5=it["duration_sec"],
            )
            formatted.append((int(it["bookmark_id"]), txt, color))
        existing_ids = [
            int(self.bookmark_combo.itemData(i))
            for i in range(self.bookmark_combo.count())
            if self.bookmark_combo.itemData(i) is not None
        ]
        new_ids = [bid for bid, _txt, _c in formatted]
        if existing_ids == new_ids:
            for idx, (_bid, txt, color) in enumerate(formatted):
                if self.bookmark_combo.itemText(idx) != txt:
                    self.bookmark_combo.setItemText(idx, txt)
                self._apply_bookmark_combo_color(idx, color)
        else:
            prev_bid = self.bookmark_combo.currentData()
            self.bookmark_combo.blockSignals(True)
            self.bookmark_combo.clear()
            for bid, txt, color in formatted:
                self.bookmark_combo.addItem(txt, bid)
                self._apply_bookmark_combo_color(self.bookmark_combo.count() - 1, color)
            if prev_bid is not None:
                idx = self.bookmark_combo.findData(prev_bid)
                if idx >= 0:
                    self.bookmark_combo.setCurrentIndex(idx)
            self.bookmark_combo.blockSignals(False)
        has_items = len(formatted) > 0
        self.bookmark_jump_btn.setEnabled(has_items)
        self.bookmark_del_btn.setEnabled(has_items)

    def _apply_bookmark_combo_color(self, index: int, color: str) -> None:
        raw = str(color or "").strip()
        if not raw.startswith("#") or len(raw) != 7:
            return
        try:
            brush = QtGui.QBrush(QtGui.QColor(raw))
        except Exception:
            logger.debug("apply bookmark combo color failed", exc_info=True)
            return
        model = self.bookmark_combo.model()
        if model is None or index < 0 or index >= model.rowCount():
            return
        model.setData(model.index(index, 0), brush, QtCore.Qt.ItemDataRole.ForegroundRole)

    def _on_sep_2stem(self) -> None:
        model_id = str(self.ai_2stem_combo.currentData() or "mdx_low_vram_2stem")
        spec = MODEL_REGISTRY.get(model_id)
        segment = spec.default_segment_sec if spec is not None else 256
        self.ai_separate_requested.emit("2stem", model_id, segment, self.ai_gpu_chk.isChecked())

    def _on_sep_4stem(self) -> None:
        self.ai_separate_requested.emit("4stem", "htdemucs_4stem", self.segment_spin.value(), self.ai_gpu_chk.isChecked())

    def _on_capture_clicked(self, checked: bool) -> None:
        desc = self.source_combo.currentData() or {"kind": "synthetic", "pattern": "switching"}
        self.capture_toggle_requested.emit(checked, desc)

    def _on_ab_export_clicked(self) -> None:
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            tr_key("main.export_a_b_excerpt_wav"),
            str(default_export_dir() / "ab_excerpt.wav"),
            "WAV Audio (*.wav)",
        )
        if file_path:
            self.ab_export_wav_requested.emit(file_path)

    def _on_import_audio_clicked(self) -> None:
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            tr_key("main.stream-load_local_audio_excerpt_first_120s_max"),
            "",
            "Audio Files (*.wav *.flac *.ogg *.aiff);;All Files (*)",
        )
        if file_path:
            self.import_audio_requested.emit(file_path)

    def _sync_source_combo_tooltip(self, *_args: object) -> None:
        if not hasattr(self, "source_combo"):
            return
        lang = get_current_language()
        self.source_combo.setProperty("_ls_custom_tip", True)
        self.source_combo.setProperty("_ls_dynamic_tip", True)
        data = self.source_combo.currentData()
        cur = self.source_combo.currentText().strip()
        if isinstance(data, dict) and data.get("kind") == "system_loopback":
            generic = translate_text(
                tr_key("main.fallback_system_wasapi_loopback_may_capture_other_ap"),
                lang,
            )
            dev_name = str(getattr(self, "_loopback_device_name", "") or "").strip()
            if dev_name:
                tip = f"{dev_name}\n{generic}"
            elif cur:
                tip = cur
            else:
                tip = generic
        elif cur:
            tip = cur
        else:
            tip = translate_text(tr_key("main.audio_in_select_audio_process_or_system_loopback_to_"), lang)
        if self.source_combo.toolTip() != tip:
            self.source_combo.setToolTip(tip)

    def _refresh_loopback_source_combo_i18n(self, lang: str) -> None:
        dev_name = str(getattr(self, "_loopback_device_name", "") or "").strip()
        if not dev_name or not hasattr(self, "source_combo"):
            return
        generic_loop = translate_text(
            tr_key("main.fallback_system_wasapi_loopback_may_capture_other_ap"),
            lang,
        )
        item_tip = f"{dev_name}\n{generic_loop}"
        disp_loop = translate_text(tr_key('main.a8578f', v0=dev_name), lang)
        for idx in range(self.source_combo.count()):
            data = self.source_combo.itemData(idx)
            if isinstance(data, dict) and data.get("kind") == "system_loopback":
                if self.source_combo.itemText(idx) != disp_loop:
                    self.source_combo.setItemText(idx, disp_loop)
                if self.source_combo.itemData(idx, QtCore.Qt.ItemDataRole.ToolTipRole) != item_tip:
                    self.source_combo.setItemData(idx, item_tip, QtCore.Qt.ItemDataRole.ToolTipRole)
                break
        self._sync_source_combo_tooltip()

    def populate_audio_sources(self, processes: list[AudioProcessInfo], *, include_synthetic: bool = True) -> None:
        prev = self.source_combo.currentData()
        lang = get_current_language()
        self.source_combo.clear()
        for p in processes:
            label = tr_key('main.359f84', v0=p.name, v1=p.pid, v2=p.rss_mb)
            self.source_combo.addItem(
                label,
                {"kind": "process", "pid": p.pid, "name": p.name},
            )
            self.source_combo.setItemData(self.source_combo.count() - 1, label, QtCore.Qt.ItemDataRole.ToolTipRole)
        dev_name = str(getattr(self, "_loopback_device_name", "") or "").strip()
        if dev_name:
            loop_label = translate_text(tr_key('main.a8578f', v0=dev_name), lang)
            loop_tip = f"{dev_name}\n{translate_text(tr_key('main.fallback_system_wasapi_loopback_may_capture_other_ap'), lang)}"
        else:
            loop_label = tr_key("main.c4fe0d")
            loop_tip = translate_text(loop_label, lang)
        self.source_combo.addItem(
            loop_label,
            {"kind": "system_loopback"},
        )
        self.source_combo.setItemData(self.source_combo.count() - 1, loop_tip, QtCore.Qt.ItemDataRole.ToolTipRole)
        if include_synthetic:
            syn_label = tr_key("main.65a010")
            self.source_combo.addItem(
                syn_label,
                {"kind": "synthetic", "pattern": "switching"},
            )
            self.source_combo.setItemData(self.source_combo.count() - 1, syn_label, QtCore.Qt.ItemDataRole.ToolTipRole)
        if prev is not None:
            for idx in range(self.source_combo.count()):
                if self.source_combo.itemData(idx) == prev:
                    self.source_combo.setCurrentIndex(idx)
                    break
        self._sync_source_combo_tooltip()

    def set_capture_active_ui(self, active: bool) -> None:
        lang = get_current_language()
        self.capture_btn.blockSignals(True)
        self.capture_btn.setChecked(active)
        self._capture_dot.set_active(active)
        self.capture_btn.setText(
            "" if getattr(self, "_is_narrow_top", False) else (tr("btn_stop_capture", lang) if active else tr("btn_start_capture", lang))
        )
        self.capture_btn.setMinimumWidth(self.capture_btn.sizeHint().width())
        self.capture_btn.blockSignals(False)
        if not active:
            self._last_capture_banner = None
            self._dismissed_capture_banner = None
            self._last_capture_stats = None
            self._render_capture_status_label()

    def configure_first_run_coach(self, *, visible: bool) -> None:
        self._first_run_coach_desired = bool(visible)
        self._sync_first_run_coach_visibility()

    def _should_show_first_run_coach(self) -> bool:
        if not getattr(self, "_first_run_coach_desired", False):
            return False
        h = max(1, self.height())
        if h <= 640 or getattr(self, "_compact_window_mode", False):
            return False
        return True

    def _sync_first_run_coach_visibility(self) -> None:
        show = self._should_show_first_run_coach()
        self._first_run_coach.setVisible(show)
        if show:
            self._first_run_coach.refresh_i18n()

    def _on_first_run_coach_dismissed(self) -> None:
        self._first_run_coach_desired = False
        self.first_run_coach_dismissed.emit()

    def dismiss_banner(self) -> None:
        if hasattr(self, "_banner_auto_timer"):
            self._banner_auto_timer.stop()
        if self._last_capture_banner is not None:
            self._dismissed_capture_banner = self._last_capture_banner
        if self._notice_bar.isVisible():
            self._notice_bar.setVisible(False)
        if self.notice_banner.isVisible():
            self.notice_banner.setVisible(False)
        _set_label_cached(self.notice_banner, "")

    def show_banner_message(self, text: str, *, tone: Optional[str] = None) -> None:
        if not text:
            if hasattr(self, "_banner_auto_timer"):
                self._banner_auto_timer.stop()
            if self._notice_bar.isVisible():
                self._notice_bar.setVisible(False)
            if self.notice_banner.isVisible():
                self.notice_banner.setVisible(False)
            _set_label_cached(self.notice_banner, "")
        else:
            raw_text = str(text)
            resolved_tone = tone if tone is not None else _infer_banner_tone(raw_text)
            set_widget_tone(self._notice_bar, resolved_tone)
            set_widget_tone(self.notice_banner, resolved_tone)
            _set_label_cached(self.notice_banner, raw_text)
            if not self.notice_banner.isVisible():
                self.notice_banner.setVisible(True)
            if not self._notice_bar.isVisible():
                self._notice_bar.setVisible(True)
            timer = getattr(self, "_banner_auto_timer", None)
            if timer is None:
                timer = QtCore.QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self.dismiss_banner)
                self._banner_auto_timer = timer
            if resolved_tone in ("ok", "info"):
                timer.start(6000)
            else:
                timer.stop()

    def update_capture_stats(self, stats: CaptureStats, ring_available_sec: float) -> None:
        if self.capture_btn.isChecked() != stats.is_running:
            self.set_capture_active_ui(stats.is_running)
        self._last_capture_stats = stats
        self._render_capture_status_label()
        lang = get_current_language()
        raw_cov = tr_key('main.a64a95', v0=ring_available_sec)
        cov_txt = translate_text(raw_cov, lang)
        if cov_txt != self._last_coverage_txt:
            self.history_coverage_lbl.setProperty("_ls_orig_text", raw_cov)
            self.history_coverage_lbl.setText(cov_txt)
            self._last_coverage_txt = cov_txt
        self._has_buffered_audio = bool(ring_available_sec >= 0.5)
        self.sync_mixer_empty_context()

        switch_msg = getattr(stats, "device_switch_message", None)
        banner_msg: Optional[str] = None
        banner_tone: Optional[str] = None
        if stats.last_error:
            banner_msg = stats.last_error
        elif switch_msg:
            banner_msg = switch_msg
            banner_tone = "info"
        elif stats.mode == CaptureMode.SYSTEM_LOOPBACK and stats.warning_message:
            banner_msg = stats.warning_message

        if stats.mode == CaptureMode.SYNTHETIC_SIMULATION:
            src_txt = "Simulated"
        elif stats.mode == CaptureMode.SYSTEM_LOOPBACK:
            proc_name = str(getattr(stats, "process_name", "") or "").strip()
            if proc_name:
                src_txt = proc_name
                self._loopback_device_name = proc_name
                self._refresh_loopback_source_combo_i18n(lang)
            elif getattr(self, "_loopback_device_name", ""):
                src_txt = str(self._loopback_device_name).strip()
            else:
                src_txt = self.source_combo.currentText().strip() or "--"
        else:
            src_txt = self.source_combo.currentText().strip() or "--"
        if hasattr(self, "_acid_footer"):
            self._acid_footer.set_telemetry(
                source_name=src_txt,
                sample_rate_hz=int(getattr(stats, "sample_rate", 48000) or 48000),
                buffer_sec=ring_available_sec,
            )

        if not banner_msg:
            self._last_capture_banner = None
            self._dismissed_capture_banner = None
        elif banner_msg != self._last_capture_banner and banner_msg != self._dismissed_capture_banner:
            self._last_capture_banner = banner_msg
            self._dismissed_capture_banner = None
            self.show_banner_message(banner_msg, tone=banner_tone)

    def update_resource_snapshot(
        self,
        snap: ResourceSnapshot,
        perf_records: list[PerformanceRecord],
        logs: list[str],
    ) -> None:
        self.resource_bar.update_snapshot(
            snap,
            critical_ram_mb=self._resource_limits.critical_ram_mb,
            critical_vram_free_mb=self._resource_limits.critical_vram_free_mb,
        )
        self.resource_panel.update_snapshot(snap)
        self.resource_panel.update_performance_records(perf_records)
        self.resource_panel.update_logs(logs)
        if hasattr(self, "_acid_footer"):
            cpu_val = getattr(snap, "cpu_percent", None)
            if cpu_val is None:
                import os
                import time as _time

                now_ts = _time.monotonic()
                if self._process_cpu_proc is None:
                    try:
                        import psutil

                        self._process_cpu_proc = psutil.Process()
                        self._process_cpu_proc.cpu_percent(interval=None)
                        self._last_cpu_poll_ts = now_ts
                        self._last_cpu_pct = 0.0
                    except Exception:
                        self._process_cpu_proc = None
                elif now_ts - self._last_cpu_poll_ts >= 1.0:
                    try:
                        n_cores = max(1, os.cpu_count() or 1)
                        raw_pct = float(self._process_cpu_proc.cpu_percent(interval=None))
                        self._last_cpu_pct = max(0.0, min(100.0, raw_pct / float(n_cores)))
                        self._last_cpu_poll_ts = now_ts
                    except Exception:
                        logger.debug("process CPU percent sample failed", exc_info=True)
                cpu_val = self._last_cpu_pct
            self._acid_footer.set_telemetry(cpu_pct=cpu_val)

    def set_freeze_screen(self, frozen: bool) -> None:
        self._freeze_screen = bool(frozen)
        if hasattr(self, "freeze_screen_btn"):
            self.freeze_screen_btn.blockSignals(True)
            self.freeze_screen_btn.setChecked(self._freeze_screen)
            orig_txt = tr_key("main.resume_view") if self._freeze_screen else tr_key("main.freeze_view")
            set_i18n_text(self.freeze_screen_btn, orig_txt)
            if getattr(self, "_is_sec_icon_only", False):
                self.freeze_screen_btn.setText("")
            self.freeze_screen_btn.setMinimumWidth(self.freeze_screen_btn.sizeHint().width())
            self.freeze_screen_btn.blockSignals(False)

    def toggle_freeze_screen(self) -> None:
        self.set_freeze_screen(not self._freeze_screen)

    def update_analysis_snapshot(self, snap: AnalysisSnapshot, spectrogram: Optional[np.ndarray], chroma_history: Optional[np.ndarray]) -> None:
        if self._freeze_screen:
            return
        self.spectrum_widget.update_analysis(snap, spectrogram=spectrogram)
        self.chroma_widget.update_analysis(snap, chroma_history=chroma_history)
        if hasattr(self, "_acid_footer"):
            p50 = getattr(snap, "latency_ms", None)
            if p50 is not None:
                self._latency_samples.append(float(p50))
                med_ms = float(np.median(self._latency_samples))
                self._acid_footer.set_telemetry(p50_ms=med_ms)

    def _set_ai_active_ui(self, active: bool) -> None:
        was_vis = self.ai_status_badge.isVisible()
        self.emergency_stop_btn.setProperty("ai_active", active)
        style = self.emergency_stop_btn.style()
        if style is not None:
            style.unpolish(self.emergency_stop_btn)
            style.polish(self.emergency_stop_btn)
        self.ai_status_badge.setVisible(active)
        is_acid = self._acid_variant in ("light", "dark")
        self._hazard_bar.setVisible(is_acid and active)
        if active and not was_vis:
            self._schedule_topbar_relayout()

    def update_ai_progress(self, prog: AIJobProgress) -> None:
        txt = f"AI: {prog.state.value} ({int(round(prog.progress * 100))}%)"
        self.ai_status_badge.setToolTip(txt)
        if txt != self._last_ai_badge_txt:
            self.ai_status_badge.setText(txt)
            self._last_ai_badge_txt = txt
            self._schedule_topbar_relayout()
        set_widget_tone(self.ai_status_badge, "info")
        is_running = prog.state in (
            AIJobState.PREPARING,
            AIJobState.LOADING_MODEL,
            AIJobState.INFERRING,
            AIJobState.WRITING,
        )
        self._set_ai_active_ui(is_running)
        self.mixer_widget.update_ai_progress(prog)

    def handle_ai_result(self, res: AIJobResult) -> None:
        txt = f"AI: {res.state.value}"
        self.ai_status_badge.setToolTip(txt)
        if txt != self._last_ai_badge_txt:
            self.ai_status_badge.setText(txt)
            self._last_ai_badge_txt = txt
        if res.state == AIJobState.COMPLETED:
            tone = "ok"
        elif res.state in (AIJobState.FAILED, AIJobState.OOM_ERROR):
            tone = "error"
        elif res.state in (AIJobState.CANCELLED, AIJobState.EMERGENCY_STOPPED):
            tone = "warn"
        else:
            tone = "info"
        set_widget_tone(self.ai_status_badge, tone)
        self._set_ai_active_ui(False)
        self.mixer_widget.handle_ai_result(res)
        if res.state == AIJobState.EMERGENCY_STOPPED and getattr(res, "stop_reason", None) in ("ram_guard", "vram_guard"):
            err_msg = res.error or ""
            self.show_banner_message(
                tr_key('main.b44e6a', v0=err_msg),
                tone="warn",
            )
        if not self.isVisible() or self.isMinimized():
            try:
                QtWidgets.QApplication.alert(self, 0)
            except Exception:
                logger.debug("QApplication alert failed", exc_info=True)
            if getattr(self, "_tray_icon", None) is not None:
                try:
                    self._tray_icon.showMessage(
                        tr_key("main.listenscope_ai_stems"),
                        tr_key('main.e6f642', v0=res.state.value),
                        QtWidgets.QSystemTrayIcon.MessageIcon.Information,
                        4000,
                    )
                except Exception:
                    logger.debug("tray AI result notification failed", exc_info=True)

    def update_live_metrics(self, metrics: LiveSeparationMetrics) -> None:
        self.live_widget.update_metrics(metrics)

    def display_midi_result(self, result: MidiTranscriptionResult) -> None:
        self.mixer_widget.display_midi_result(result)

    def display_deep_analysis(self, report: StemDeepAnalysisReport) -> None:
        self.mixer_widget.display_deep_analysis(report)

    def sync_mixer_position(self) -> None:
        self.mixer_widget.sync_playback_position()

    def open_settings_dialog(self, *, focus_midi: bool = False) -> None:
        initial_appearance = self.appearance
        dlg = SettingsDialog(
            self._hardware_report,
            self._resource_limits,
            self._ai_config,
            ai_python_executable=self._ai_python_executable,
            midi_python_executable=self._midi_python_executable,
            ffmpeg_executable=self._ffmpeg_executable,
            appearance=self.appearance,
            close_behavior=self.close_behavior,
            auto_check_updates=self.auto_check_updates,
            include_prerelease_updates=self.include_prerelease_updates,
            update_mirror_prefix=self.update_mirror_prefix,
            shortcut_bindings=self._shortcut_binding_overrides,
            acid_variant=self._acid_variant or "",
            parent=self,
        )

        def edit_appearance(parent: QtWidgets.QWidget) -> None:
            self.open_appearance_dialog(parent)
            dlg.update_appearance_summary(self.appearance)
            dlg.apply_skin(self.appearance, acid_variant=self._acid_variant or "")

        def on_quick_appearance(updated_app: Appearance) -> None:
            self.apply_appearance(updated_app)
            self.appearance_applied.emit()

        def on_bootstrap_runtimes_ready(ai_py: str, midi_py: str) -> None:
            if ai_py:
                self._ai_python_executable = ai_py
            if midi_py:
                self._midi_python_executable = midi_py

        dlg.appearance_requested.connect(edit_appearance)
        dlg.appearance_changed.connect(on_quick_appearance)
        dlg.restart_requested.connect(self.restart_requested.emit)
        dlg.bootstrap_runtimes_ready.connect(on_bootstrap_runtimes_ready)
        dlg.check_updates_requested.connect(self.check_updates_requested.emit)
        if focus_midi:
            QtCore.QTimer.singleShot(0, dlg.focus_midi)
        self._active_settings_dialog = dlg
        try:
            accepted = dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted
            if accepted:
                shortcuts_changed = dlg.updated_shortcut_bindings != self._shortcut_binding_overrides
                if shortcuts_changed:
                    self.apply_shortcut_bindings(dlg.updated_shortcut_bindings)
                    self.shortcut_bindings_changed.emit()
                close_behavior_changed = dlg.updated_close_behavior != self.close_behavior
                if close_behavior_changed:
                    self.close_behavior = dlg.updated_close_behavior
                update_prefs_changed = (
                    dlg.updated_auto_check_updates != self.auto_check_updates
                    or dlg.updated_include_prerelease_updates != self.include_prerelease_updates
                    or dlg.updated_update_mirror_prefix != self.update_mirror_prefix
                )
                self.auto_check_updates = dlg.updated_auto_check_updates
                self.include_prerelease_updates = dlg.updated_include_prerelease_updates
                self.update_mirror_prefix = dlg.updated_update_mirror_prefix
                if dlg.updated_appearance != self.appearance:
                    self.apply_appearance(dlg.updated_appearance)
                    self.appearance_applied.emit()
                if dlg.updated_limits is not None and dlg.updated_ai_config is not None:
                    self._resource_limits = dlg.updated_limits
                    self._ai_config = dlg.updated_ai_config
                    self._ai_python_executable = dlg.updated_ai_python
                    self._midi_python_executable = dlg.updated_midi_python
                    self._ffmpeg_executable = dlg.updated_ffmpeg_executable
                    self._last_verified_ai_probe = dlg.verified_ai_probe
                    if dlg.verified_ai_probe is not None:
                        self.update_hardware_report(dlg.verified_report, auto_sync_gpu_chk=True)
                    self.segment_spin.setValue(max(4, min(10, int(self._ai_config.demucs_default_segment_sec))))
                    self._refresh_model_combos()
                    self.settings_applied.emit(self._resource_limits, self._ai_config, self._ai_python_executable)
                elif close_behavior_changed or update_prefs_changed:
                    self.close_behavior_changed.emit(self.close_behavior)
            else:
                if self.appearance != initial_appearance:
                    self.apply_appearance(initial_appearance)
                    self.appearance_applied.emit()
        finally:
            self._active_settings_dialog = None
            dlg.setParent(None)
            dlg.deleteLater()

