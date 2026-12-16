"""Settings dialog: Appearance/storage summary, guardrails, turnkey environment bootstrap, and System Status."""

from __future__ import annotations

import inspect
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Optional

from dataclasses import replace

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from core.appearance import (
    Appearance,
    LAYOUTS,
    PRESETS,
    THEME_MODES,
    UI_SURFACE_STYLES,
)
from core.bootstrap_manager import (
    clean_bootstrap_line,
    decode_bootstrap_bytes,
    discover_installed_runtime_pythons,
    get_bootstrap_manager,
)
from core.config import AIConfig, ResourceLimits, TargetHardwareSpec
from core.i18n import (
    LANGUAGES,
    bind_combo_item,
    bind_header,
    bind_tab,
    bind_tr,
    set_i18n_text,
    tr_key,
    tr_key_lang,
    translate_text,
    translate_widget_tree,
)
from core.logging import active_log_dir
from core.models import SystemHardwareReport
from core.shortcut_bindings import (
    DEFAULT_SHORTCUT_BINDINGS,
    SHORTCUT_ACTION_LABELS,
    find_binding_conflicts,
    effective_bindings,
    iter_actions_for_ui,
    normalize_key_sequence_string,
    overrides_for_persist,
)
from core.paths import (
    default_export_dir,
    default_work_dir,
    find_ffmpeg_executable,
    get_app_root,
    get_bundle_root,
    launch_detached,
    subprocess_no_window_kwargs,
)
from core.system_probe import (
    MIDI_ENV_SETUP_GUIDE,
    PYTORCH_CU128_INDEX_URL,
    PYTORCH_DOWNLOAD_GUIDE,
    PYTORCH_INSTALL_COMMAND,
    PYTORCH_OFFICIAL_URL,
    PYTHON_WINDOWS_DOWNLOAD_URL,
    apply_external_ai_probe_to_report,
    probe_external_ai_environment,
    probe_external_midi_environment,
    scan_local_pytorch_installations,
)
from ui.appearance import detect_system_is_dark, set_widget_tone
from ui.help_badge import HelpBadge, install_focus_animations, wrap_with_help
from ui.acid_style import (
    FramelessDialogChrome,
    SegmentedBatteryProgressBar,
    TelemetryHeader,
    acid_stylesheet,
    get_acid_palette,
    resolve_acid_variant,
)

GITHUB_REPO_URL = "https://github.com/Ceph-learner/ListenScope"
GITHUB_ISSUES_URL = "https://github.com/Ceph-learner/ListenScope/issues"

# Re-exported cleanly for tests & diagnostics backward compatibility
_decode_bootstrap_bytes = decode_bootstrap_bytes
_clean_bootstrap_line = clean_bootstrap_line
_discover_installed_runtime_pythons = discover_installed_runtime_pythons

SETTINGS_CATEGORIES = {
    "appearance": (
        "settings.appearance_layout",
        "settings.configure_theme_mode_workspace_layout_language_help_",
    ),
    "shortcuts": (
        "settings.shortcuts_title",
        "settings.shortcuts_desc",
    ),
    "resources": (
        "settings.resource_guardrails",
        "settings.configure_ram_vram_guardrails_and_stem_separation_pa",
    ),
    "midi": (
        "settings.ai_midi_runtimes",
        "settings.scan_local_pytorch_or_auto-configure_isolated_python",
    ),
    "status": (
        "settings.system_diagnostics",
        "settings.view_hardware_capture_capabilities_and_runtime_paths",
    ),
}

SETTINGS_EYEBROWS = {
    "appearance": "CONFIG // 01 · APPEARANCE, STORAGE & COMMUNITY",
    "shortcuts": "CONFIG // 02 · KEYBOARD BINDINGS",
    "resources": "CONFIG // 03 · GUARDRAILS & CHUNKING",
    "midi": "CONFIG // 04 · PYTORCH SCANNER & RUNTIMES",
    "status": "CONFIG // 05 · HARDWARE DIAGNOSTICS",
}


def _category_icon(name: str, color: str = "#7EE2B8") -> QtGui.QPixmap:
    path = get_bundle_root() / "ui" / "assets" / "settings" / f"{name}.svg"
    try:
        svg = path.read_bytes().replace(b"currentColor", color.encode("ascii"))
    except OSError:
        return QtGui.QPixmap()
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg))
    pixmap = QtGui.QPixmap(44, 44)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return pixmap


def _open_directory(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))


def _open_web_url(url: str) -> None:
    QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))


class SettingsDialog(QtWidgets.QDialog):
    """Shows SystemHardwareReport, local PyTorch scanner, turnkey environment setup, and ResourceLimits/AIConfig."""

    _probe_finished = QtCore.Signal(object)
    _midi_probe_finished = QtCore.Signal(object)
    _pytorch_scan_finished = QtCore.Signal(object)
    appearance_requested = QtCore.Signal(object)
    appearance_changed = QtCore.Signal(object)
    restart_requested = QtCore.Signal()
    bootstrap_runtimes_ready = QtCore.Signal(str, str)
    check_updates_requested = QtCore.Signal()

    def __init__(
        self,
        hardware_report: SystemHardwareReport,
        resource_limits: ResourceLimits,
        ai_config: AIConfig,
        *,
        ai_python_executable: str = "",
        midi_python_executable: str = "",
        ffmpeg_executable: str = "",
        appearance: Appearance = Appearance(),
        close_behavior: str = "ask",
        auto_check_updates: bool = True,
        include_prerelease_updates: bool = False,
        update_mirror_prefix: str = "",
        shortcut_bindings: Optional[dict[str, str]] = None,
        acid_variant: Optional[str] = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("")
        bind_tr(self, "settings.listenscope_settings", setter="setWindowTitle")
        self.resize(920, 750)

        if acid_variant is not None:
            resolved_variant: Optional[str] = acid_variant or None
        elif parent is not None and hasattr(parent, "_acid_variant"):
            resolved_variant = getattr(parent, "_acid_variant")
        else:
            resolved_variant = resolve_acid_variant(
                appearance,
                system_is_dark=detect_system_is_dark(),
            )

        self._appearance = appearance
        self._acid_variant: Optional[str] = resolved_variant
        self._report = hardware_report
        self._updated_limits: Optional[ResourceLimits] = None
        self._updated_ai_config: Optional[AIConfig] = None
        self._updated_ai_python: str = ai_python_executable
        self._updated_midi_python: str = midi_python_executable
        self._updated_ffmpeg_executable: str = str(ffmpeg_executable or "").strip()
        self._updated_appearance: Appearance = appearance
        self._updated_close_behavior: str = str(close_behavior or "ask").strip().lower()
        if self._updated_close_behavior not in ("ask", "tray", "quit"):
            self._updated_close_behavior = "ask"
        self._updated_auto_check_updates: bool = bool(auto_check_updates)
        self._updated_include_prerelease_updates: bool = bool(include_prerelease_updates)
        self._updated_update_mirror_prefix: str = str(update_mirror_prefix or "").strip()
        self._shortcut_binding_overrides: dict[str, str] = dict(shortcut_bindings or {})
        self._updated_shortcut_bindings: dict[str, str] = dict(self._shortcut_binding_overrides)
        self._shortcut_key_edits: dict[str, QtWidgets.QKeySequenceEdit] = {}
        self._shortcut_default_labels: dict[str, QtWidgets.QLabel] = {}
        self._shortcut_row_reset_btns: dict[str, QtWidgets.QPushButton] = {}
        self._verified_ai_probe: Optional[dict[str, Any]] = None
        self._dialog_closed = False
        self._bootstrap_mgr = get_bootstrap_manager()
        self._bootstrap_running = bool(self._bootstrap_mgr.snapshot().get("running", False))
        self._probe_finished.connect(self._on_ai_probe_finished, QtCore.Qt.ConnectionType.QueuedConnection)
        self._midi_probe_finished.connect(self._on_midi_probe_finished, QtCore.Qt.ConnectionType.QueuedConnection)
        self._pytorch_scan_finished.connect(self._on_pytorch_scan_finished, QtCore.Qt.ConnectionType.QueuedConnection)
        self._bootstrap_mgr.state_changed.connect(self._on_bootstrap_state_changed)
        self._bootstrap_mgr.completed.connect(self._on_bootstrap_finished)
        self._bootstrap_signals_connected = True

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._shell_frame = QtWidgets.QFrame(self)
        outer.addWidget(self._shell_frame)

        root = QtWidgets.QVBoxLayout(self._shell_frame)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(12)

        self._header = TelemetryHeader(
            "SYSTEM PREFERENCES // TELEMETRY CONFIG",
            tr_key("settings.system_settings_runtime_management"),
            badge_text="PORTABLE // LOCAL",
        )
        self._drag_header = self._header
        self._chrome = FramelessDialogChrome(self, self._shell_frame, self._header, resizable=True)
        self._header.add_right_widget(
            HelpBadge(title_key='settings.f932af', explanation_key='settings.5efe56')
        )
        self._header.add_right_widget(self._chrome.close_btn)
        root.addWidget(self._header)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(16)
        navigation = QtWidgets.QWidget()
        navigation.setObjectName("settingsNavigation")
        navigation.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground)
        navigation.setFixedWidth(176)
        nav_layout = QtWidgets.QVBoxLayout(navigation)
        nav_layout.setContentsMargins(8, 8, 8, 8)
        nav_layout.setSpacing(5)
        self._nav_group = QtWidgets.QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._category_buttons = {}
        for key, (label_key, description_key) in SETTINGS_CATEGORIES.items():
            button = QtWidgets.QPushButton("")
            bind_tr(button, label_key)
            button.setObjectName("settingsNavButton")
            button.setAccessibleDescription(tr_key(description_key))
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setMinimumHeight(39)
            button.setIconSize(QtCore.QSize(18, 18))
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, key=key: self.open_category(key))
            self._nav_group.addButton(button)
            self._category_buttons[key] = button
            nav_layout.addWidget(button)
        nav_layout.addStretch(1)
        body.addWidget(navigation)

        details = QtWidgets.QVBoxLayout()
        details.setSpacing(6)
        self._page_eyebrow = QtWidgets.QLabel()
        self._page_eyebrow.setObjectName("telemetryEyebrow")
        self._page_eyebrow.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self._title = QtWidgets.QLabel()
        self._title.setObjectName("settingsPageHeading")
        self._title.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Maximum,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self._shortcuts_help_holder = QtWidgets.QWidget()
        sh_layout = QtWidgets.QHBoxLayout(self._shortcuts_help_holder)
        sh_layout.setContentsMargins(0, 0, 0, 0)
        sh_layout.setSpacing(0)
        self._shortcuts_help_badge = HelpBadge(
            title_key="settings.shortcuts_help_title",
            explanation_key="settings.shortcuts_help_body",
            parent=self._shortcuts_help_holder,
        )
        sh_layout.addWidget(self._shortcuts_help_badge, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self._shortcuts_help_holder.setVisible(False)
        title_row = QtWidgets.QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title_row.addWidget(self._title)
        title_row.addWidget(self._shortcuts_help_holder, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)

        self._subtitle = QtWidgets.QLabel()
        self._subtitle.setObjectName("settingsSubtitle")
        self._subtitle.setWordWrap(True)
        self._subtitle.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        details.addWidget(self._page_eyebrow)
        details.addLayout(title_row)
        details.addWidget(self._subtitle)
        self._pages = QtWidgets.QStackedWidget()
        details.addWidget(self._pages, 1)
        self._page_map = {}
        self._active_category = ""
        body.addLayout(details, 1)
        root.addLayout(body, 1)

        # Page 1: Appearance, Portable Storage & Open-Source Feedback
        appearance_page = QtWidgets.QWidget()
        appearance_layout = QtWidgets.QVBoxLayout(appearance_page)
        appearance_layout.setContentsMargins(0, 4, 6, 0)
        appearance_layout.setSpacing(12)

        appearance_box = QtWidgets.QGroupBox(tr_key("settings.appearance_theme_language_window_shell"))
        appearance_form = QtWidgets.QFormLayout(appearance_box)
        appearance_form.setHorizontalSpacing(14)
        appearance_form.setVerticalSpacing(11)
        self._theme_summary = QtWidgets.QLabel()
        self._layout_summary = QtWidgets.QLabel()
        self._font_summary = QtWidgets.QLabel()
        appearance_form.addRow(tr_key("settings.theme_mode"), self._theme_summary)
        appearance_form.addRow(tr_key("settings.workspace"), self._layout_summary)
        appearance_form.addRow(tr_key("settings.font_size"), self._font_summary)

        quick_lang_row = QtWidgets.QHBoxLayout()
        quick_lang_row.setSpacing(10)
        self.language_combo = QtWidgets.QComboBox()
        self.language_combo.setProperty("lsKeepItems", True)
        self.language_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for lang_code, lang_label in LANGUAGES.items():
            self.language_combo.addItem(lang_label, lang_code)
        lang_idx = self.language_combo.findData(appearance.language)
        self.language_combo.setCurrentIndex(max(0, lang_idx))
        self.language_combo.currentIndexChanged.connect(self._on_quick_appearance_changed)

        self.frameless_chk = QtWidgets.QCheckBox("")
        bind_tr(self.frameless_chk, "settings.frameless_rounded_window", setter="setText")
        self.frameless_chk.setChecked(bool(appearance.frameless))
        self.frameless_chk.toggled.connect(self._on_quick_appearance_changed)

        quick_lang_row.addWidget(self.language_combo, 1)
        quick_lang_row.addWidget(self.frameless_chk)
        quick_lang_row.addWidget(
            HelpBadge(title_key='settings.21d33f', explanation_key='settings.87536f')
        )
        appearance_form.addRow(tr_key("settings.language_frame"), quick_lang_row)

        assist_row = QtWidgets.QHBoxLayout()
        assist_row.setSpacing(10)
        self.help_mode_chk = QtWidgets.QCheckBox("")
        bind_tr(self.help_mode_chk, "settings.help_mode_show_hover_tips", setter="setText")
        self.help_mode_chk.setChecked(bool(appearance.help_mode))
        self.help_mode_chk.toggled.connect(self._on_quick_appearance_changed)
        self.focus_anim_chk = QtWidgets.QCheckBox("")
        bind_tr(self.focus_anim_chk, "settings.focus_hover_animations", setter="setText")
        self.focus_anim_chk.setChecked(bool(appearance.focus_animations))
        self.focus_anim_chk.toggled.connect(self._on_quick_appearance_changed)
        assist_row.addWidget(self.help_mode_chk)
        assist_row.addWidget(self.focus_anim_chk)
        assist_row.addStretch(1)
        assist_row.addWidget(
            HelpBadge(title_key='settings.d05bdc', explanation_key='settings.cf1d01')
        )
        appearance_form.addRow(tr_key("settings.interaction_focus"), assist_row)

        surface_row = QtWidgets.QHBoxLayout()
        surface_row.setSpacing(10)
        self.surface_style_combo = QtWidgets.QComboBox()
        for skey, slabel in UI_SURFACE_STYLES.items():
            self.surface_style_combo.addItem(slabel, skey)
        self.surface_style_combo.setCurrentIndex(max(0, self.surface_style_combo.findData(appearance.ui_surface_style)))
        self.surface_style_combo.currentIndexChanged.connect(self._on_quick_appearance_changed)
        self.close_to_tray_chk = QtWidgets.QCheckBox("")
        bind_tr(self.close_to_tray_chk, "settings.minimize_to_tray_on_close", setter="setText")
        self.close_to_tray_chk.setChecked(bool(appearance.close_to_tray))
        self.close_to_tray_chk.toggled.connect(self._on_quick_appearance_changed)
        surface_row.addWidget(self.surface_style_combo)
        surface_row.addWidget(self.close_to_tray_chk, 1)
        appearance_form.addRow(tr_key("settings.finish_tray"), surface_row)

        self.close_behavior_combo = QtWidgets.QComboBox()
        self.close_behavior_combo.addItem("", "ask")
        bind_combo_item(self.close_behavior_combo, self.close_behavior_combo.count() - 1, "settings.ask_every_time")
        self.close_behavior_combo.addItem("", "tray")
        bind_combo_item(self.close_behavior_combo, self.close_behavior_combo.count() - 1, "main.minimize_to_tray")
        self.close_behavior_combo.addItem("", "quit")
        bind_combo_item(self.close_behavior_combo, self.close_behavior_combo.count() - 1, "main.quit_application")
        cb_idx = self.close_behavior_combo.findData(self._updated_close_behavior)
        self.close_behavior_combo.setCurrentIndex(max(0, cb_idx))
        appearance_form.addRow(tr_key("settings.close_button"), self.close_behavior_combo)

        upd_box = QtWidgets.QVBoxLayout()
        upd_box.setContentsMargins(0, 0, 0, 0)
        upd_box.setSpacing(6)
        upd_row = QtWidgets.QHBoxLayout()
        upd_row.setSpacing(8)
        self.auto_check_updates_chk = QtWidgets.QCheckBox("")
        bind_tr(self.auto_check_updates_chk, "settings.check_for_updates_automatically_at_most_once_every_2", setter="setText")
        self.auto_check_updates_chk.setChecked(self._updated_auto_check_updates)
        self.include_prerelease_chk = QtWidgets.QCheckBox("")
        bind_tr(self.include_prerelease_chk, "settings.include_prerelease_versions", setter="setText")
        self.include_prerelease_chk.setChecked(self._updated_include_prerelease_updates)
        self.check_updates_now_btn = QtWidgets.QPushButton("")
        bind_tr(self.check_updates_now_btn, "settings.check_now", setter="setText")
        self.check_updates_now_btn.clicked.connect(self._on_check_updates_now_clicked)
        upd_row.addWidget(self.auto_check_updates_chk)
        upd_row.addWidget(self.include_prerelease_chk)
        upd_row.addStretch(1)
        upd_row.addWidget(self.check_updates_now_btn)
        upd_box.addLayout(upd_row)

        self.update_check_status_lbl = QtWidgets.QLabel("")
        self.update_check_status_lbl.setObjectName("bannerNotice")
        self.update_check_status_lbl.setProperty("inlineBanner", True)
        self.update_check_status_lbl.setWordWrap(True)
        self.update_check_status_lbl.setVisible(False)
        upd_box.addWidget(self.update_check_status_lbl)
        appearance_form.addRow(tr_key("settings.online_updates"), upd_box)

        self.update_mirror_edit = QtWidgets.QLineEdit(self._updated_update_mirror_prefix)
        self.update_mirror_edit.setPlaceholderText("")
        bind_tr(self.update_mirror_edit, "settings.optional_mirror_prefix_used_if_github_download_fails", setter="setPlaceholderText")
        appearance_form.addRow(tr_key("settings.update_mirror"), self.update_mirror_edit)

        telem_row = QtWidgets.QHBoxLayout()
        telem_row.setSpacing(10)
        self.telemetry_strength_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.telemetry_strength_slider.setRange(0, 100)
        self.telemetry_strength_slider.setValue(int(appearance.telemetry_animation_strength))
        self.telemetry_strength_slider.valueChanged.connect(self._on_quick_appearance_changed)
        self.telemetry_strength_lbl = QtWidgets.QLabel(f"{int(appearance.telemetry_animation_strength)}%")
        self.telemetry_strength_lbl.setMinimumWidth(36)
        self.music_reactive_chk = QtWidgets.QCheckBox("")
        bind_tr(self.music_reactive_chk, "settings.react_to_music_dynamics_climax", setter="setText")
        self.music_reactive_chk.setChecked(bool(appearance.music_reactive_animations))
        self.music_reactive_chk.setEnabled(int(appearance.telemetry_animation_strength) > 0)
        self.music_reactive_chk.toggled.connect(self._on_quick_appearance_changed)
        telem_row.addWidget(self.telemetry_strength_slider, 1)
        telem_row.addWidget(self.telemetry_strength_lbl)
        telem_row.addWidget(self.music_reactive_chk)
        telem_row.addWidget(
            HelpBadge(
                tr_key("settings.c4d33d"),
                tr_key("settings.78df01"),
            )
        )
        appearance_form.addRow(tr_key("settings.telemetry_animations"), telem_row)

        edit_appearance = QtWidgets.QPushButton(tr_key("settings.customize_appearance_fonts"))
        edit_appearance.setObjectName("appearanceEntry")
        edit_appearance.setAutoDefault(False)
        edit_appearance.clicked.connect(lambda: self.appearance_requested.emit(self))
        appearance_form.addRow(
            wrap_with_help(
                edit_appearance,
                tr_key("settings.custom_appearance_live_preview"),
                tr_key("settings.uses_acid_telemetry_light_by_default_locked_industri"),
            )[0]
        )
        appearance_layout.addWidget(appearance_box)

        storage_box = QtWidgets.QGroupBox(tr_key("settings.portable_storage_app-adjacent_paths_no_c_drive_clutt"))
        storage_form = QtWidgets.QFormLayout(storage_box)
        storage_form.setVerticalSpacing(6)
        app_root = get_app_root()
        work_dir = default_work_dir()
        export_dir = default_export_dir()
        self._app_root_lbl = QtWidgets.QLabel(str(app_root))
        self._app_root_lbl.setWordWrap(True)
        self._app_root_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self._work_dir_lbl = QtWidgets.QLabel(str(work_dir))
        self._work_dir_lbl.setWordWrap(True)
        self._work_dir_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self._export_dir_lbl = QtWidgets.QLabel(str(export_dir))
        self._export_dir_lbl.setWordWrap(True)
        self._export_dir_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        storage_form.addRow(tr_key("settings.app_directory"), self._app_root_lbl)
        storage_form.addRow(tr_key("settings.cache_settings"), self._work_dir_lbl)
        storage_form.addRow(
            tr_key("settings.default_export_dir"),
            wrap_with_help(
                self._export_dir_lbl,
                tr_key("settings.portable_beside-app_storage"),
                tr_key("settings.when_the_app_folder_is_writable_settings_json_temp_d"),
            )[0],
        )
        dir_btns = QtWidgets.QHBoxLayout()
        open_app_btn = QtWidgets.QPushButton(tr_key("settings.open_app_folder"))
        open_app_btn.setAutoDefault(False)
        open_app_btn.clicked.connect(lambda: _open_directory(app_root))
        open_export_btn = QtWidgets.QPushButton(tr_key("settings.open_export_folder"))
        open_export_btn.setAutoDefault(False)
        open_export_btn.clicked.connect(lambda: _open_directory(export_dir))
        self.open_logs_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_logs_btn, "resource.open_logs_folder", setter="setText")
        self.open_logs_btn.setAutoDefault(False)
        self.open_logs_btn.clicked.connect(lambda: _open_directory(active_log_dir()))
        dir_btns.addWidget(open_app_btn)
        dir_btns.addWidget(open_export_btn)
        dir_btns.addWidget(self.open_logs_btn)
        dir_btns.addStretch(1)
        storage_form.addRow(dir_btns)
        appearance_layout.addWidget(storage_box)

        # Open-Source Project Links, Star & Feedback Card
        community_box = QtWidgets.QGroupBox(tr_key("settings.open_source_feedback_repository_issues"))
        community_layout = QtWidgets.QVBoxLayout(community_box)
        community_layout.setSpacing(6)
        self.community_intro_lbl = QtWidgets.QLabel(
            tr_key('settings.38a1d4', v0=GITHUB_REPO_URL, v1=GITHUB_ISSUES_URL)
        )
        self.community_intro_lbl.setWordWrap(True)
        self.community_intro_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        community_layout.addWidget(self.community_intro_lbl)

        community_btns = QtWidgets.QHBoxLayout()
        self.open_repo_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_repo_btn, "settings.star_on_github", setter="setText")
        self.open_repo_btn.setObjectName("analysisAction")
        self.open_repo_btn.setAutoDefault(False)
        self.open_repo_btn.clicked.connect(lambda: _open_web_url(GITHUB_REPO_URL))

        self.open_issues_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_issues_btn, "settings.report_issue_github_issues", setter="setText")
        self.open_issues_btn.setAutoDefault(False)
        self.open_issues_btn.clicked.connect(lambda: _open_web_url(GITHUB_ISSUES_URL))

        self.copy_repo_url_btn = QtWidgets.QPushButton("")
        bind_tr(self.copy_repo_url_btn, "settings.copy_repo_url", setter="setText")
        self.copy_repo_url_btn.setAutoDefault(False)
        self.copy_repo_url_btn.clicked.connect(self._copy_github_url)

        community_btns.addWidget(self.open_repo_btn)
        community_btns.addWidget(self.open_issues_btn)
        community_btns.addWidget(self.copy_repo_url_btn)
        community_btns.addStretch(1)
        community_layout.addLayout(community_btns)
        appearance_layout.addWidget(community_box)

        appearance_layout.addStretch(1)
        self._add_page("appearance", appearance_page, scroll=True)
        self.update_appearance_summary(appearance, _translate=False)

        # Page 2: System Status
        status_tab = QtWidgets.QWidget()
        st_layout = QtWidgets.QVBoxLayout(status_tab)

        target = TargetHardwareSpec()
        target_row = QtWidgets.QHBoxLayout()
        target_lbl = QtWidgets.QLabel(
            tr_key('settings.e9b506', v0=target.min_windows_build_for_process_loopback, v1=target.gpu_name, v2=target.vram_gb, v3=target.ram_gb)
        )
        target_lbl.setWordWrap(True)
        target_lbl.setObjectName("bannerNotice")
        set_widget_tone(target_lbl, "info")
        target_row.addWidget(target_lbl, 1)
        target_row.addWidget(
            HelpBadge(title_key='settings.00f53a', explanation_key='settings.98894d')
        )
        st_layout.addLayout(target_row)

        self.status_table = QtWidgets.QTableWidget(0, 2)
        self.status_table.setHorizontalHeaderLabels([tr_key("settings.check_item"), tr_key("settings.detected_status")])
        self.status_table.horizontalHeader().setStretchLastSection(True)
        self.status_table.setColumnWidth(0, 250)
        self.status_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._populate_status_table(hardware_report)
        st_layout.addWidget(self.status_table, 1)

        self.status_alert_lbl = QtWidgets.QLabel("")
        self.status_alert_lbl.setWordWrap(True)
        self.status_alert_lbl.setObjectName("bannerNotice")
        set_widget_tone(self.status_alert_lbl, "warn")
        st_layout.addWidget(self.status_alert_lbl)

        self._status_diag_actions = QtWidgets.QHBoxLayout()
        self.status_goto_env_btn = QtWidgets.QPushButton("")
        bind_tr(self.status_goto_env_btn, "settings.go_to_ai_midi_setup", setter="setText")
        self.status_goto_env_btn.setObjectName("analysisAction")
        self.status_goto_env_btn.setAutoDefault(False)
        self.status_goto_env_btn.clicked.connect(lambda: self.open_category("midi"))
        self.status_open_logs_btn = QtWidgets.QPushButton("")
        bind_tr(self.status_open_logs_btn, "resource.open_logs_folder", setter="setText")
        self.status_open_logs_btn.setAutoDefault(False)
        self.status_open_logs_btn.clicked.connect(lambda: _open_directory(active_log_dir()))
        self._status_diag_actions.addWidget(self.status_goto_env_btn)
        self._status_diag_actions.addWidget(self.status_open_logs_btn)
        self._status_diag_actions.addStretch(1)
        st_layout.addLayout(self._status_diag_actions)

        self._refresh_status_alert(hardware_report)

        self._add_page("status", status_tab)

        # Page 3: ResourceLimits & AIConfig
        cfg_tab = QtWidgets.QWidget()
        cfg_outer = QtWidgets.QVBoxLayout(cfg_tab)
        cfg_outer.setContentsMargins(0, 4, 0, 0)
        cfg_outer.setSpacing(12)

        guard_box = QtWidgets.QGroupBox(tr_key("settings.guardrails_8gb_vram_16gb_ram_safety_thresholds"))
        form = QtWidgets.QFormLayout(guard_box)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(11)

        self.min_ram_spin = QtWidgets.QDoubleSpinBox()
        self.min_ram_spin.setRange(2560, 32768)
        self.min_ram_spin.setSuffix(" MB")
        self.min_ram_spin.setValue(resource_limits.min_ram_before_ai_mb)

        self.pause_ram_spin = QtWidgets.QDoubleSpinBox()
        self.pause_ram_spin.setRange(1536, 16384)
        self.pause_ram_spin.setSuffix(" MB")
        self.pause_ram_spin.setValue(resource_limits.pause_ram_before_ai_mb)

        self.crit_ram_spin = QtWidgets.QDoubleSpinBox()
        self.crit_ram_spin.setRange(512, 8192)
        self.crit_ram_spin.setSuffix(" MB")
        self.crit_ram_spin.setValue(resource_limits.critical_ram_mb)

        self.vram_2s_spin = QtWidgets.QDoubleSpinBox()
        self.vram_2s_spin.setRange(1024, 7800)
        self.vram_2s_spin.setSuffix(" MB")
        self.vram_2s_spin.setValue(resource_limits.min_vram_2stem_mb)

        self.vram_4s_spin = QtWidgets.QDoubleSpinBox()
        self.vram_4s_spin.setRange(2048, 7800)
        self.vram_4s_spin.setSuffix(" MB")
        self.vram_4s_spin.setValue(resource_limits.min_vram_4stem_mb)

        self.crit_vram_spin = QtWidgets.QDoubleSpinBox()
        self.crit_vram_spin.setRange(256, 4096)
        self.crit_vram_spin.setSuffix(" MB")
        self.crit_vram_spin.setValue(resource_limits.critical_vram_free_mb)

        self.chunk_sec_spin = QtWidgets.QDoubleSpinBox()
        self.chunk_sec_spin.setRange(2.0, 45.0)
        self.chunk_sec_spin.setSuffix(" s")
        self.chunk_sec_spin.setValue(ai_config.long_audio_chunk_seconds)

        self.demucs_seg_spin = QtWidgets.QSpinBox()
        self.demucs_seg_spin.setRange(4, max(int(s) for s in ai_config.demucs_segment_ladder))
        self.demucs_seg_spin.setSuffix(" s")
        self.demucs_seg_spin.setValue(ai_config.demucs_default_segment_sec)

        self.roformer_chk = QtWidgets.QCheckBox("")
        bind_tr(self.roformer_chk, "settings.allow_experimental_bs-roformer_enable_only_after_ver", setter="setText")
        self.roformer_chk.setChecked(ai_config.allow_experimental_roformer)

        form.addRow(
            tr_key("settings.pre-split_ram_warning"),
            wrap_with_help(
                self.min_ram_spin,
                tr_key("settings.pre-split_ram_warn"),
                tr_key("settings.shows_a_yellow_warning_when_available_ram_falls_belo"),
            )[0],
        )
        form.addRow(
            tr_key("settings.refuse_new_split_ram_floor"),
            wrap_with_help(
                self.pause_ram_spin,
                tr_key("settings.reject_new_ai_ram_floor"),
                tr_key("settings.blocks_new_ai_jobs_when_available_ram_falls_below_th"),
            )[0],
        )
        form.addRow(
            tr_key("settings.e-stop_critical_ram_floor"),
            wrap_with_help(
                self.crit_ram_spin,
                tr_key("settings.e-stop_ram_floor"),
                tr_key("settings.if_available_ram_drops_below_this_floor_default_2048"),
            )[0],
        )
        form.addRow(
            tr_key("settings.gpu_2-stem_min_free_vram"),
            wrap_with_help(
                self.vram_2s_spin,
                tr_key("settings.2-stem_quick_split_vram_gate"),
                tr_key("settings.minimum_free_vram_required_before_starting_2-stem_md"),
            )[0],
        )
        form.addRow(
            tr_key("settings.gpu_4-stem_min_free_vram"),
            wrap_with_help(
                self.vram_4s_spin,
                tr_key("settings.4-stem_hq_split_vram_gate"),
                tr_key("settings.minimum_free_vram_required_before_starting_4-stem_ht"),
            )[0],
        )
        form.addRow(
            tr_key("settings.reserved_desktop_player_vram"),
            wrap_with_help(
                self.crit_vram_spin,
                tr_key("settings.dwm_player_vram_cushion"),
                tr_key("settings.vram_headroom_always_reserved_for_windows_dwm_music_"),
            )[0],
        )
        cfg_outer.addWidget(guard_box)

        chunk_box = QtWidgets.QGroupBox(tr_key("settings.chunking_models_streaming_chunks_experimental_models"))
        chunk_form = QtWidgets.QFormLayout(chunk_box)
        chunk_form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        chunk_form.setHorizontalSpacing(18)
        chunk_form.setVerticalSpacing(11)
        chunk_form.addRow(
            tr_key("settings.streaming_chunk_length"),
            wrap_with_help(
                self.chunk_sec_spin,
                tr_key("settings.streaming_chunking_8gb_vram_guard"),
                tr_key("settings.splits_long_audio_into_overlapping_fixed-second_chun"),
            )[0],
        )
        chunk_form.addRow(
            tr_key("settings.htdemucs_4-stem_segment"),
            wrap_with_help(
                self.demucs_seg_spin,
                tr_key("settings.htdemucs_internal_segment"),
                tr_key("settings.controls_4-stem_htdemucs_segment_window_4-10s_defaul"),
            )[0],
        )
        chunk_form.addRow(
            tr_key("settings.high-vram_model_unlock"),
            wrap_with_help(
                self.roformer_chk,
                tr_key("settings.experimental_bs-roformer_toggle"),
                tr_key("settings.bs-roformer_offers_finer_quality_at_much_higher_vram"),
            )[0],
        )
        cfg_outer.addWidget(chunk_box)

        # Hybrid iGPU + dGPU heterogeneous acceleration (Plan A & Plan B)
        hybrid_box = QtWidgets.QGroupBox(tr_key("settings.hybrid_gpu_offload_igpu_dgpu_heterogeneous_accelerat"))
        hybrid_form = QtWidgets.QFormLayout(hybrid_box)
        hybrid_form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        hybrid_form.setHorizontalSpacing(18)
        hybrid_form.setVerticalSpacing(10)

        plan_a_col = QtWidgets.QVBoxLayout()
        plan_a_col.setContentsMargins(0, 0, 0, 0)
        plan_a_col.setSpacing(6)
        self.igpu_dml_chk = QtWidgets.QCheckBox("")
        bind_tr(self.igpu_dml_chk, "settings.enable_plan_a_directml_igpu_for_lightweight_2-stem_o", setter="setText")
        self.igpu_dml_chk.setChecked(bool(ai_config.igpu_directml_2stem))
        self.igpu_dml_id_spin = QtWidgets.QSpinBox()
        self.igpu_dml_id_spin.setRange(0, 7)
        self.igpu_dml_id_spin.setPrefix("Device ID: ")
        self.igpu_dml_id_spin.setValue(int(ai_config.igpu_directml_device_id))
        self.igpu_dml_id_spin.setEnabled(bool(ai_config.igpu_directml_2stem))
        self.igpu_dml_chk.toggled.connect(self.igpu_dml_id_spin.setEnabled)
        plan_a_sub = QtWidgets.QHBoxLayout()
        plan_a_sub.setSpacing(10)
        plan_a_sub.addWidget(self.igpu_dml_id_spin)
        plan_a_sub.addWidget(
            HelpBadge(title_key='settings.d65a43', explanation_key='settings.fa3896')
        )
        plan_a_sub.addStretch(1)
        plan_a_col.addWidget(self.igpu_dml_chk)
        plan_a_col.addLayout(plan_a_sub)
        hybrid_form.addRow(tr_key("settings.plan_a_heterogeneous"), plan_a_col)

        plan_b_col = QtWidgets.QVBoxLayout()
        plan_b_col.setContentsMargins(0, 0, 0, 0)
        plan_b_col.setSpacing(6)
        self.gui_offload_chk = QtWidgets.QCheckBox("")
        bind_tr(self.gui_offload_chk, "settings.enable_plan_b_offload_gui_to_igpu_pin_ai_worker_to_d", setter="setText")
        self.gui_offload_chk.setChecked(bool(ai_config.offload_gui_to_igpu))
        self.open_win_graphics_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_win_graphics_btn, "settings.windows_graphics_settings", setter="setText")
        self.open_win_graphics_btn.setAutoDefault(False)
        self.open_win_graphics_btn.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl("ms-settings:display-advancedgraphics"))
        )
        plan_b_sub = QtWidgets.QHBoxLayout()
        plan_b_sub.setSpacing(10)
        plan_b_sub.addWidget(self.open_win_graphics_btn)
        plan_b_sub.addWidget(
            HelpBadge(title_key='settings.09c978', explanation_key='settings.a2c8e7')
        )
        plan_b_sub.addStretch(1)
        plan_b_col.addWidget(self.gui_offload_chk)
        plan_b_col.addLayout(plan_b_sub)
        hybrid_form.addRow(tr_key("settings.plan_b_render_isolation"), plan_b_col)
        cfg_outer.addWidget(hybrid_box)

        cfg_outer.addStretch(1)
        self._add_page("resources", cfg_tab, scroll=True)

        # Page 4: Turnkey AI & MIDI Environment + Auto-Bootstrap + Local PyTorch Scanner
        env_tab = QtWidgets.QWidget()
        env_layout = QtWidgets.QVBoxLayout(env_tab)
        env_layout.setContentsMargins(0, 4, 0, 0)
        env_layout.setSpacing(14)

        self._build_ai_environment_section(
            env_layout,
            ai_python_executable=ai_python_executable,
            midi_python_executable=midi_python_executable,
            ffmpeg_executable=self._updated_ffmpeg_executable,
        )
        env_layout.addStretch(1)

        self._add_page("midi", env_tab, scroll=True)

        self._build_shortcuts_settings_page()

        btns = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        save = btns.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        save.setText("")
        bind_tr(save, "settings.save_settings", setter="setText")
        save.setObjectName("settingsSave")
        save.setAutoDefault(False)
        save.setDefault(False)
        btns.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("")
        bind_tr(btns.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel), "settings.cancel", setter="setText")
        root.addWidget(btns)

        self._orig_limits = resource_limits
        self._orig_ai_cfg = ai_config
        install_focus_animations(self)
        self.apply_skin(appearance, acid_variant=self._acid_variant or "", _translate=False)
        self._sync_bootstrap_ui(self._bootstrap_mgr.snapshot())
        self.open_category("appearance")

    @staticmethod
    def _icon_color(appearance: Appearance, acid_variant: Optional[str]) -> str:
        if acid_variant == "light":
            return get_acid_palette("light").accent_strong
        if acid_variant == "dark":
            return get_acid_palette("dark").accent
        _, _, accent = appearance.effective_colors(system_is_dark=detect_system_is_dark())
        return accent

    def apply_skin(
        self,
        appearance: Appearance,
        *,
        acid_variant: Optional[str] = None,
        _translate: bool = True,
    ) -> None:
        self._appearance = appearance
        self._updated_appearance = appearance
        if acid_variant is not None:
            self._acid_variant = acid_variant or None
        else:
            self._acid_variant = resolve_acid_variant(
                appearance,
                system_is_dark=detect_system_is_dark(),
            )
        icon_color = self._icon_color(appearance, self._acid_variant)
        for key, btn in self._category_buttons.items():
            btn.setIcon(QtGui.QIcon(_category_icon(key, color=icon_color)))
        if hasattr(self, "bootstrap_progress"):
            if self._acid_variant in ("light", "dark"):
                p = get_acid_palette(self._acid_variant)
                self.bootstrap_progress.set_theme_colors(
                    accent=p.accent,
                    accent_hi=p.accent_secondary,
                    shell_bg=p.bg_code,
                    shell_border=p.border_strong,
                    empty_cell=p.bg_elevated,
                    text_fg=p.text_primary,
                    is_acid=True,
                )
            else:
                mode = appearance.resolve_theme_mode(system_is_dark=detect_system_is_dark())
                bg, fg, accent = appearance.effective_colors(system_is_dark=detect_system_is_dark())
                is_l = mode == "light"
                self.bootstrap_progress.set_theme_colors(
                    accent=accent,
                    accent_hi=QtGui.QColor(accent).lighter(135).name(),
                    shell_bg=bg,
                    shell_border="#CBD5E1" if is_l else "#475569",
                    empty_cell="#E2E8F0" if is_l else "#1E293B",
                    text_fg=fg,
                    is_acid=False,
                )
        if hasattr(self, "_chrome"):
            if self._acid_variant in ("light", "dark"):
                p = get_acid_palette(self._acid_variant)
                self._chrome.sync_colors(p.text_secondary, "#FFFFFF")
            else:
                _, fg, _ = appearance.effective_colors(system_is_dark=detect_system_is_dark())
                self._chrome.sync_colors(fg, "#FFFFFF")
            self._chrome.apply_frameless(bool(appearance.frameless))
        if self.parent() is None:
            if self._acid_variant in ("light", "dark"):
                self.setStyleSheet(acid_stylesheet(appearance, self._acid_variant))
            else:
                self.setStyleSheet("")
        if hasattr(self, "_theme_summary"):
            self.update_appearance_summary(appearance, _translate=_translate)
        if _translate:
            translate_widget_tree(self, appearance.language)
        if hasattr(self, "_shortcut_default_labels") and self._shortcut_default_labels:
            self._refresh_all_shortcut_row_states()

    def _build_shortcuts_settings_page(self) -> None:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 6, 0)
        layout.setSpacing(10)

        group = QtWidgets.QGroupBox("")
        bind_tr(group, "settings.keyboard_shortcut_bindings", setter="setTitle")
        form = QtWidgets.QFormLayout(group)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)

        eff = effective_bindings(self._shortcut_binding_overrides)
        self._shortcut_key_edits.clear()
        self._shortcut_default_labels.clear()
        self._shortcut_row_reset_btns.clear()
        for action_id, label, default_seq in iter_actions_for_ui():
            row_box = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(row_box)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)

            editor = QtWidgets.QKeySequenceEdit(QtGui.QKeySequence(eff.get(action_id, default_seq)))
            editor.setClearButtonEnabled(True)
            editor.keySequenceChanged.connect(
                lambda _seq, aid=action_id: self._on_shortcut_editor_changed(aid)
            )

            default_lbl = QtWidgets.QLabel()
            default_lbl.setObjectName("mutedCaption")
            default_lbl.setVisible(False)

            row_reset_btn = QtWidgets.QPushButton("")
            row_reset_btn.setObjectName("shortcutRowResetBtn")
            row_reset_btn.setAutoDefault(False)
            bind_tr(row_reset_btn, "settings.shortcut_row_reset", setter="setText")
            row_reset_btn.setVisible(False)
            row_reset_btn.clicked.connect(
                lambda _checked=False, aid=action_id: self._reset_single_shortcut_to_default(aid)
            )

            row_layout.addWidget(editor, 1)
            row_layout.addWidget(default_lbl, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
            row_layout.addWidget(row_reset_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

            self._shortcut_key_edits[action_id] = editor
            self._shortcut_default_labels[action_id] = default_lbl
            self._shortcut_row_reset_btns[action_id] = row_reset_btn
            form.addRow(QtWidgets.QLabel(label), row_box)

        self._shortcut_conflict_lbl = QtWidgets.QLabel()
        self._shortcut_conflict_lbl.setObjectName("shortcutConflictWarning")
        self._shortcut_conflict_lbl.setWordWrap(True)
        self._shortcut_conflict_lbl.setVisible(False)
        set_widget_tone(self._shortcut_conflict_lbl, "warn")

        reset_btn = QtWidgets.QPushButton("")
        bind_tr(reset_btn, "settings.restore_default_shortcuts", setter="setText")
        reset_btn.clicked.connect(self._reset_shortcut_bindings_to_defaults)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(reset_btn)
        row.addStretch(1)

        layout.addWidget(group)
        layout.addWidget(self._shortcut_conflict_lbl)
        layout.addLayout(row)
        layout.addStretch(1)
        self._add_page("shortcuts", page, scroll=True)
        self._refresh_all_shortcut_row_states()
        self._refresh_shortcut_conflict_warning()

    def _on_shortcut_editor_changed(self, action_id: str) -> None:
        self._refresh_shortcut_row_state(action_id)
        self._refresh_shortcut_conflict_warning()

    def _refresh_shortcut_row_state(self, action_id: str) -> None:
        editor = self._shortcut_key_edits.get(action_id)
        default_lbl = self._shortcut_default_labels.get(action_id)
        row_reset_btn = self._shortcut_row_reset_btns.get(action_id)
        if editor is None or default_lbl is None or row_reset_btn is None:
            return
        current_norm = normalize_key_sequence_string(
            editor.keySequence().toString(QtGui.QKeySequence.SequenceFormat.PortableText)
        )
        default_norm = normalize_key_sequence_string(DEFAULT_SHORTCUT_BINDINGS.get(action_id, ""))
        modified = current_norm != default_norm
        lang = str(self._appearance.language or "zh")
        if default_norm:
            bind_tr(default_lbl, "settings.shortcut_default_inline_fmt", default=default_norm)
            hint_text = tr_key_lang("settings.shortcut_default_inline_fmt", lang, default=default_norm)
        else:
            bind_tr(default_lbl, "settings.shortcut_default_none")
            hint_text = tr_key_lang("settings.shortcut_default_none", lang)
        default_lbl.setText(hint_text)
        default_lbl.setVisible(modified)
        row_reset_btn.setVisible(modified)

    def _refresh_all_shortcut_row_states(self) -> None:
        for action_id in list(self._shortcut_key_edits):
            self._refresh_shortcut_row_state(action_id)

    def _reset_single_shortcut_to_default(self, action_id: str) -> None:
        editor = self._shortcut_key_edits.get(action_id)
        if editor is None:
            return
        editor.setKeySequence(QtGui.QKeySequence(DEFAULT_SHORTCUT_BINDINGS.get(action_id, "")))
        self._refresh_shortcut_row_state(action_id)
        self._refresh_shortcut_conflict_warning()

    def _reset_shortcut_bindings_to_defaults(self) -> None:
        for action_id, editor in self._shortcut_key_edits.items():
            editor.setKeySequence(QtGui.QKeySequence(DEFAULT_SHORTCUT_BINDINGS[action_id]))
        self._refresh_all_shortcut_row_states()
        self._refresh_shortcut_conflict_warning()

    def _current_shortcut_draft_bindings(self) -> dict[str, str]:
        draft: dict[str, str] = {}
        for action_id, editor in self._shortcut_key_edits.items():
            portable = normalize_key_sequence_string(editor.keySequence().toString(QtGui.QKeySequence.SequenceFormat.PortableText))
            if portable:
                draft[action_id] = portable
        return effective_bindings(draft)

    def _refresh_shortcut_conflict_warning(self) -> None:
        eff = self._current_shortcut_draft_bindings()
        conflicts = find_binding_conflicts(eff)
        if not conflicts:
            self._shortcut_conflict_lbl.setVisible(False)
            self._shortcut_conflict_lbl.setText("")
            return
        lang = str(self._appearance.language or "zh")
        prefix = tr_key_lang("settings.shortcut_conflict_prefix", lang)
        parts = []
        for a, b, key in conflicts:
            la = translate_text(SHORTCUT_ACTION_LABELS.get(a, a), lang)
            lb = translate_text(SHORTCUT_ACTION_LABELS.get(b, b), lang)
            parts.append(tr_key_lang("settings.shortcut_conflict_item", lang, a=la, b=lb, seq=key))
        sep = "；" if lang == "zh" else "; "
        self._shortcut_conflict_lbl.setText(prefix + sep.join(parts))
        self._shortcut_conflict_lbl.setVisible(True)

    def _collect_shortcut_bindings_for_save(self) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
        draft: dict[str, str] = {}
        for action_id, editor in self._shortcut_key_edits.items():
            portable = normalize_key_sequence_string(editor.keySequence().toString(QtGui.QKeySequence.SequenceFormat.PortableText))
            default_norm = normalize_key_sequence_string(DEFAULT_SHORTCUT_BINDINGS[action_id])
            if portable and portable != default_norm:
                draft[action_id] = portable
        eff = effective_bindings(draft)
        return overrides_for_persist(draft), find_binding_conflicts(eff)

    def focus_shortcuts(self) -> None:
        self.open_category("shortcuts")

    def _add_page(self, key: str, widget: QtWidgets.QWidget, *, scroll: bool = False) -> None:
        if scroll:
            widget.setObjectName("settingsScrollPage")
            area = QtWidgets.QScrollArea()
            area.setObjectName("settingsScrollArea")
            area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            area.setWidgetResizable(True)
            area.viewport().setAutoFillBackground(False)
            area.setWidget(widget)
            widget.setAutoFillBackground(False)
            widget = area
        self._page_map[key] = widget
        self._pages.addWidget(widget)

    def _build_ai_environment_section(
        self,
        env_layout: QtWidgets.QVBoxLayout,
        *,
        ai_python_executable: str,
        midi_python_executable: str,
        ffmpeg_executable: str = "",
    ) -> None:
        bootstrap_group = QtWidgets.QGroupBox(tr_key("settings.turnkey_bootstrap_local_pytorch_scanner_one-click_se"))
        bootstrap_layout = QtWidgets.QVBoxLayout(bootstrap_group)
        bootstrap_layout.setSpacing(6)
        ff_path = find_ffmpeg_executable(ffmpeg_executable)
        ff_note = tr_key("settings.ffmpeg_ready") if ff_path else tr_key("settings.ffmpeg_not_found_wav_still_supported")
        bootstrap_intro = QtWidgets.QLabel(
            tr_key('settings.6de803', v0=ff_note)
        )
        self._bootstrap_intro_lbl = bootstrap_intro
        bootstrap_intro.setObjectName("mutedCaption")
        bootstrap_intro.setWordWrap(True)
        bootstrap_layout.addWidget(bootstrap_intro)

        wheel_row = QtWidgets.QHBoxLayout()
        self.setup_wheel_dir_edit = QtWidgets.QLineEdit()
        self.setup_wheel_dir_edit.setPlaceholderText("")
        bind_tr(self.setup_wheel_dir_edit, "settings.optional_local_cu128_wheel_folder_leave_blank_to_dow", setter="setPlaceholderText")
        self.setup_wheel_browse_btn = QtWidgets.QPushButton("")
        bind_tr(self.setup_wheel_browse_btn, "settings.local_wheels", setter="setText")
        self.setup_wheel_browse_btn.setAutoDefault(False)
        self.setup_wheel_browse_btn.clicked.connect(self._browse_wheel_dir)
        wheel_row.addWidget(self.setup_wheel_dir_edit, 1)
        wheel_row.addWidget(self.setup_wheel_browse_btn)
        wheel_row.addWidget(
            HelpBadge(title_key='settings.30df2c', explanation_key='settings.27d8ca')
        )
        bootstrap_layout.addLayout(wheel_row)

        boot_btns1 = QtWidgets.QHBoxLayout()
        self.scan_pytorch_btn = QtWidgets.QPushButton("")
        bind_tr(self.scan_pytorch_btn, "settings.scan_local_pytorch", setter="setText")
        self.scan_pytorch_btn.setObjectName("analysisAction")
        self.scan_pytorch_btn.setAutoDefault(False)
        self.scan_pytorch_btn.clicked.connect(self._scan_local_pytorch)

        self.setup_all_btn = QtWidgets.QPushButton("")
        bind_tr(self.setup_all_btn, "settings.one-click_setup_ai_midi", setter="setText")
        self.setup_all_btn.setObjectName("analysisAction")
        self.setup_all_btn.setAutoDefault(False)
        self.setup_all_btn.clicked.connect(lambda: self._run_turnkey_bootstrap(skip_ai=False))

        self.setup_midi_only_btn = QtWidgets.QPushButton("")
        bind_tr(self.setup_midi_only_btn, "settings.setup_cpu_midi_only", setter="setText")
        self.setup_midi_only_btn.setAutoDefault(False)
        self.setup_midi_only_btn.clicked.connect(lambda: self._run_turnkey_bootstrap(skip_ai=True))

        self.cancel_bootstrap_btn = QtWidgets.QPushButton("")
        bind_tr(self.cancel_bootstrap_btn, "settings.cancel_setup", setter="setText")
        self.cancel_bootstrap_btn.setAutoDefault(False)
        self.cancel_bootstrap_btn.setEnabled(False)
        self.cancel_bootstrap_btn.clicked.connect(self._cancel_bootstrap)

        boot_btns1.addWidget(self.scan_pytorch_btn)
        boot_btns1.addWidget(self.setup_all_btn)
        boot_btns1.addWidget(self.setup_midi_only_btn)
        boot_btns1.addWidget(self.cancel_bootstrap_btn)
        boot_btns1.addStretch(1)
        bootstrap_layout.addLayout(boot_btns1)

        boot_btns2 = QtWidgets.QHBoxLayout()
        self.open_pytorch_url_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_pytorch_url_btn, "settings.pytorch_download_pytorch_org", setter="setText")
        self.open_pytorch_url_btn.setAutoDefault(False)
        self.open_pytorch_url_btn.clicked.connect(lambda: _open_web_url(PYTORCH_OFFICIAL_URL))

        self.open_cu128_url_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_cu128_url_btn, "settings.cuda_12_8_wheel_index", setter="setText")
        self.open_cu128_url_btn.setAutoDefault(False)
        self.open_cu128_url_btn.clicked.connect(lambda: _open_web_url(PYTORCH_CU128_INDEX_URL))

        self.open_python_url_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_python_url_btn, "settings.download_python_3_12", setter="setText")
        self.open_python_url_btn.setAutoDefault(False)
        self.open_python_url_btn.clicked.connect(lambda: _open_web_url(PYTHON_WINDOWS_DOWNLOAD_URL))

        boot_btns2.addWidget(self.open_pytorch_url_btn)
        boot_btns2.addWidget(self.open_cu128_url_btn)
        boot_btns2.addWidget(self.open_python_url_btn)
        boot_btns2.addStretch(1)
        bootstrap_layout.addLayout(boot_btns2)

        chk_restart_row = QtWidgets.QHBoxLayout()
        self.auto_install_py_chk = QtWidgets.QCheckBox("")
        bind_tr(self.auto_install_py_chk, "settings.auto-install_missing_python_3_12_3_11_via_winget", setter="setText")
        self.auto_install_py_chk.setChecked(True)
        self.restart_app_btn = QtWidgets.QPushButton("")
        bind_tr(self.restart_app_btn, "settings.restart_listenscope_now", setter="setText")
        self.restart_app_btn.setObjectName("acidPrimaryBtn")
        self.restart_app_btn.setAutoDefault(False)
        self.restart_app_btn.setVisible(False)
        self.restart_app_btn.clicked.connect(self._on_restart_clicked)
        chk_restart_row.addWidget(self.auto_install_py_chk)
        chk_restart_row.addStretch(1)
        chk_restart_row.addWidget(self.restart_app_btn)
        bootstrap_layout.addLayout(chk_restart_row)

        prog_row = QtWidgets.QHBoxLayout()
        prog_row.setSpacing(8)
        self.bootstrap_progress = SegmentedBatteryProgressBar(cells=18)
        self.bootstrap_progress.setRange(0, 100)
        self.bootstrap_progress.setValue(0)
        self.bootstrap_progress.setFixedHeight(22)
        self.bootstrap_progress.setMinimumWidth(220)
        self.bootstrap_meta_lbl = QtWidgets.QLabel("")
        bind_tr(self.bootstrap_meta_lbl, "settings.standby_multi-mirror_download_enabled_with_automatic", setter="setText")
        self.bootstrap_meta_lbl.setObjectName("mutedCaption")
        self.bootstrap_meta_lbl.setWordWrap(True)
        prog_row.addWidget(self.bootstrap_progress)
        prog_row.addWidget(self.bootstrap_meta_lbl, 1)
        bootstrap_layout.addLayout(prog_row)

        self.bootstrap_status_lbl = QtWidgets.QLabel(
            tr_key("settings.ready_scan_local_pytorch_installations_or_click_one-")
        )
        self.bootstrap_status_lbl.setWordWrap(True)
        self.bootstrap_status_lbl.setObjectName("bannerNotice")
        self.bootstrap_status_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        set_widget_tone(self.bootstrap_status_lbl, "info")
        bootstrap_layout.addWidget(self.bootstrap_status_lbl)

        self.bootstrap_log_view = QtWidgets.QPlainTextEdit()
        self.bootstrap_log_view.setObjectName("diagnosticLogStream")
        self.bootstrap_log_view.setReadOnly(True)
        self.bootstrap_log_view.setMaximumBlockCount(150)
        self.bootstrap_log_view.setFixedHeight(104)
        self.bootstrap_log_view.setPlaceholderText("")
        bind_tr(self.bootstrap_log_view, "settings.turnkey_setup_progress_and_mirror-switch_logs_will_a", setter="setPlaceholderText")
        bootstrap_layout.addWidget(self.bootstrap_log_view)
        env_layout.addWidget(bootstrap_group)

        py_row = QtWidgets.QVBoxLayout()
        self.ai_python_edit = QtWidgets.QLineEdit(ai_python_executable)
        self.ai_python_edit.setAccessibleName("AI Worker Python")
        self.ai_python_edit.setPlaceholderText("")
        bind_tr(self.ai_python_edit, "settings.auto-detects_runtime_ai_or_venv-ai_scripts_python_ex", setter="setPlaceholderText")
        self.browse_ai_py_btn = QtWidgets.QPushButton("")
        bind_tr(self.browse_ai_py_btn, "settings.browse", setter="setText")
        self.browse_ai_py_btn.clicked.connect(self._browse_ai_python)
        self.verify_ai_env_btn = QtWidgets.QPushButton("")
        bind_tr(self.verify_ai_env_btn, "settings.verify_ai_env", setter="setText")
        self.verify_ai_env_btn.clicked.connect(self._verify_ai_environment)
        py_row.addWidget(self.ai_python_edit)
        py_row.addLayout(self._environment_actions(self.browse_ai_py_btn, self.verify_ai_env_btn))

        self.ai_probe_result_lbl = QtWidgets.QLabel(
            tr_key('settings.3fa4ed', v0=PYTORCH_OFFICIAL_URL)
        )
        self.ai_probe_result_lbl.setWordWrap(True)
        self.ai_probe_result_lbl.setObjectName("bannerNotice")
        self.ai_probe_result_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        set_widget_tone(self.ai_probe_result_lbl, "info")

        midi_py_row = QtWidgets.QVBoxLayout()
        self.midi_python_edit = QtWidgets.QLineEdit(midi_python_executable)
        self.midi_python_edit.setAccessibleName("MIDI Python 3.11")
        self.midi_python_edit.setPlaceholderText("")
        bind_tr(
            self.midi_python_edit,
            "settings.auto-detects_adjacent_m_runtime_midi_venv-midi_scrip",
            setter="setPlaceholderText",
        )
        self.browse_midi_py_btn = QtWidgets.QPushButton("")
        bind_tr(self.browse_midi_py_btn, "settings.browse", setter="setText")
        self.browse_midi_py_btn.clicked.connect(self._browse_midi_python)
        self.verify_midi_env_btn = QtWidgets.QPushButton("")
        bind_tr(self.verify_midi_env_btn, "settings.verify_midi_env", setter="setText")
        self.verify_midi_env_btn.clicked.connect(self._verify_midi_environment)
        midi_py_row.addWidget(self.midi_python_edit)
        midi_py_row.addLayout(self._environment_actions(self.browse_midi_py_btn, self.verify_midi_env_btn))

        self.midi_probe_result_lbl = QtWidgets.QLabel(
            tr_key("settings.basic_pitch_runs_in_an_isolated_python_3_11_cpu_envi")
        )
        self.midi_probe_result_lbl.setWordWrap(True)
        self.midi_probe_result_lbl.setObjectName("bannerNotice")
        self.midi_probe_result_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        set_widget_tone(self.midi_probe_result_lbl, "info")

        for gtitle, glabel, htitle, hbody, controls, feedback in (
            (
                tr_key("settings.ai_worker_separation_runtime_pytorch_cuda_onnx"),
                "AI Worker Python",
                tr_key("settings.isolated_ai_environment"),
                tr_key("settings.why_isolate_keeping_multi-gb_pytorch_cuda_in_an_exte"),
                py_row,
                self.ai_probe_result_lbl,
            ),
            (
                tr_key("settings.midi_worker_transcription_runtime_python_3_11_basic_"),
                "MIDI Python 3.11",
                tr_key("settings.isolated_cpu_midi_environment"),
                tr_key("settings.spotify_basic_pitch_requires_tensorflow_2_15_python_"),
                midi_py_row,
                self.midi_probe_result_lbl,
            ),
        ):
            group = QtWidgets.QGroupBox(gtitle)
            section = QtWidgets.QFormLayout(group)
            section.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
            section.setHorizontalSpacing(14)
            section.setVerticalSpacing(10)
            section.addRow(wrap_with_help(QtWidgets.QLabel(glabel), htitle, hbody)[0])
            section.addRow(controls)
            section.addRow(feedback)
            env_layout.addWidget(group)

        ff_group = QtWidgets.QGroupBox("")
        bind_tr(ff_group, "settings.ffmpeg_runtime_group", setter="setTitle")
        ff_section = QtWidgets.QFormLayout(ff_group)
        ff_section.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        ff_section.setHorizontalSpacing(14)
        ff_section.setVerticalSpacing(10)
        ff_label = QtWidgets.QLabel("")
        bind_tr(ff_label, "settings.ffmpeg_path_label", setter="setText")
        ff_row = QtWidgets.QVBoxLayout()
        self.ffmpeg_path_edit = QtWidgets.QLineEdit(ffmpeg_executable)
        self.ffmpeg_path_edit.setAccessibleName("FFmpeg")
        self.ffmpeg_path_edit.setPlaceholderText("")
        bind_tr(self.ffmpeg_path_edit, "settings.ffmpeg_path_placeholder", setter="setPlaceholderText")
        self.ffmpeg_path_edit.textChanged.connect(lambda *_: self._refresh_ffmpeg_status_label())
        self.browse_ffmpeg_btn = QtWidgets.QPushButton("")
        bind_tr(self.browse_ffmpeg_btn, "settings.browse", setter="setText")
        self.browse_ffmpeg_btn.setAutoDefault(False)
        self.browse_ffmpeg_btn.clicked.connect(self._browse_ffmpeg_executable)
        ff_btn_row = QtWidgets.QHBoxLayout()
        ff_btn_row.addStretch(1)
        ff_btn_row.addWidget(self.browse_ffmpeg_btn)
        ff_row.addWidget(self.ffmpeg_path_edit)
        ff_row.addLayout(ff_btn_row)
        self.ffmpeg_status_lbl = QtWidgets.QLabel("")
        self.ffmpeg_status_lbl.setWordWrap(True)
        self.ffmpeg_status_lbl.setObjectName("bannerNotice")
        self.ffmpeg_status_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self._refresh_ffmpeg_status_label()
        ff_section.addRow(ff_label)
        ff_section.addRow(ff_row)
        ff_section.addRow(self.ffmpeg_status_lbl)
        env_layout.addWidget(ff_group)

    def _refresh_ffmpeg_status_label(self) -> None:
        if not hasattr(self, "ffmpeg_status_lbl"):
            return
        entered = self.ffmpeg_path_edit.text().strip() if hasattr(self, "ffmpeg_path_edit") else ""
        ff_path = find_ffmpeg_executable(entered)
        if ff_path:
            set_widget_tone(self.ffmpeg_status_lbl, "ok")
            bind_tr(self.ffmpeg_status_lbl, "settings.ffmpeg_status_ready_path", v0=ff_path)
            ff_note = tr_key("settings.ffmpeg_ready")
        else:
            set_widget_tone(self.ffmpeg_status_lbl, "warn")
            bind_tr(self.ffmpeg_status_lbl, "settings.ffmpeg_not_found_wav_still_supported")
            ff_note = tr_key("settings.ffmpeg_not_found_wav_still_supported")
        if hasattr(self, "_bootstrap_intro_lbl"):
            self._bootstrap_intro_lbl.setText(tr_key("settings.6de803", v0=ff_note))

    @staticmethod
    def _environment_actions(browse: QtWidgets.QPushButton, verify: QtWidgets.QPushButton) -> QtWidgets.QHBoxLayout:
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        row.addWidget(browse)
        row.addWidget(verify)
        return row

    def update_appearance_summary(self, appearance: Appearance, *, _translate: bool = True) -> None:
        self._appearance = appearance
        self._updated_appearance = appearance
        mode_lbl = THEME_MODES.get(appearance.theme_mode, tr_key("main.light"))
        lang_lbl = LANGUAGES.get(appearance.language, tr_key("settings.d688a3"))
        self._theme_summary.setText(f"{PRESETS[appearance.preset][0]} · {mode_lbl} · {lang_lbl}")
        self._layout_summary.setText(LAYOUTS[appearance.layout][0])
        font_label = tr_key("settings.industrial_standard_font_locked") if appearance.is_acid_locked() else (appearance.font_family or tr_key("settings.system_default"))
        self._font_summary.setText(f"{font_label} · {appearance.font_size} px")
        sync_widgets = [
            getattr(self, name, None)
            for name in (
                "language_combo",
                "frameless_chk",
                "help_mode_chk",
                "focus_anim_chk",
                "surface_style_combo",
                "close_to_tray_chk",
                "telemetry_strength_slider",
                "music_reactive_chk",
            )
        ]
        blockers = [QtCore.QSignalBlocker(w) for w in sync_widgets if w is not None]
        if hasattr(self, "language_combo"):
            idx = self.language_combo.findData(appearance.language)
            if idx >= 0:
                self.language_combo.setCurrentIndex(idx)
        if hasattr(self, "frameless_chk"):
            self.frameless_chk.setChecked(bool(appearance.frameless))
        if hasattr(self, "help_mode_chk"):
            self.help_mode_chk.setChecked(bool(appearance.help_mode))
        if hasattr(self, "focus_anim_chk"):
            self.focus_anim_chk.setChecked(bool(appearance.focus_animations))
        if hasattr(self, "surface_style_combo"):
            sidx = self.surface_style_combo.findData(appearance.ui_surface_style)
            if sidx >= 0:
                self.surface_style_combo.setCurrentIndex(sidx)
        if hasattr(self, "close_to_tray_chk"):
            self.close_to_tray_chk.setChecked(bool(appearance.close_to_tray))
        if hasattr(self, "telemetry_strength_slider"):
            self.telemetry_strength_slider.setValue(int(appearance.telemetry_animation_strength))
        if hasattr(self, "telemetry_strength_lbl"):
            self.telemetry_strength_lbl.setText(f"{int(appearance.telemetry_animation_strength)}%")
        if hasattr(self, "music_reactive_chk"):
            self.music_reactive_chk.setChecked(bool(appearance.music_reactive_animations))
            self.music_reactive_chk.setEnabled(int(appearance.telemetry_animation_strength) > 0)
        del blockers
        if _translate:
            translate_widget_tree(self, appearance.language)
        if hasattr(self, "_shortcut_default_labels") and self._shortcut_default_labels:
            self._refresh_all_shortcut_row_states()

    def _on_quick_appearance_changed(self, *_args) -> None:
        lang = str(self.language_combo.currentData() or "zh")
        frameless = bool(self.frameless_chk.isChecked())
        help_mode = bool(self.help_mode_chk.isChecked()) if hasattr(self, "help_mode_chk") else True
        focus_anim = bool(self.focus_anim_chk.isChecked()) if hasattr(self, "focus_anim_chk") else True
        focus_style = self._appearance.focus_style
        surface_style = (
            str(self.surface_style_combo.currentData() or "tactile")
            if hasattr(self, "surface_style_combo")
            else self._appearance.ui_surface_style
        )
        close_to_tray = (
            bool(self.close_to_tray_chk.isChecked())
            if hasattr(self, "close_to_tray_chk")
            else self._appearance.close_to_tray
        )
        telem_strength = (
            int(self.telemetry_strength_slider.value())
            if hasattr(self, "telemetry_strength_slider")
            else self._appearance.telemetry_animation_strength
        )
        music_reactive = (
            bool(self.music_reactive_chk.isChecked())
            if hasattr(self, "music_reactive_chk")
            else self._appearance.music_reactive_animations
        )
        updated = replace(
            self._appearance,
            language=lang,
            frameless=frameless,
            help_mode=help_mode,
            focus_animations=focus_anim,
            focus_style=focus_style,
            ui_surface_style=surface_style,
            close_to_tray=close_to_tray,
            telemetry_animation_strength=telem_strength,
            music_reactive_animations=music_reactive,
        )
        self.update_appearance_summary(updated)
        if hasattr(self, "_chrome"):
            self._chrome.apply_frameless(frameless)
        self.appearance_changed.emit(updated)

    def _copy_github_url(self) -> None:
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(GITHUB_REPO_URL)
        self.copy_repo_url_btn.setText("")
        bind_tr(self.copy_repo_url_btn, "settings.repo_url_copied", setter="setText")

    def open_category(self, key: str) -> None:
        self._active_category = key
        self._category_buttons[key].setChecked(True)
        self._pages.setCurrentWidget(self._page_map[key])
        title_key, subtitle_key = SETTINGS_CATEGORIES[key]
        self._page_eyebrow.setText(SETTINGS_EYEBROWS.get(key, "CONFIG // TELEMETRY"))
        title_txt = tr_key(title_key)
        subtitle_txt = tr_key(subtitle_key)
        self._title.setProperty("_ls_orig_text", title_txt)
        self._title.setText(title_txt)
        self._subtitle.setProperty("_ls_orig_text", subtitle_txt)
        self._subtitle.setText(subtitle_txt)
        if hasattr(self, "_shortcuts_help_holder"):
            self._shortcuts_help_holder.setVisible(key == "shortcuts")
        translate_widget_tree(self, self._appearance.language)
        if key == "shortcuts":
            self._refresh_all_shortcut_row_states()

    def focus_midi(self) -> None:
        self.open_category("midi")
        self._page_map["midi"].ensureWidgetVisible(self.midi_python_edit)
        self.midi_python_edit.setFocus()

    def _disconnect_bootstrap_signals(self) -> None:
        if not getattr(self, "_bootstrap_signals_connected", False):
            return
        self._bootstrap_signals_connected = False
        mgr = getattr(self, "_bootstrap_mgr", None)
        if mgr is None:
            return
        for sig, slot in (
            (mgr.state_changed, self._on_bootstrap_state_changed),
            (mgr.completed, self._on_bootstrap_finished),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._dialog_closed = True
        self._disconnect_bootstrap_signals()
        if hasattr(self, "_chrome"):
            self._chrome.teardown()
        super().closeEvent(event)

    def done(self, result: int) -> None:  # type: ignore[override]
        self._dialog_closed = True
        self._disconnect_bootstrap_signals()
        if hasattr(self, "_chrome"):
            self._chrome.teardown()
        super().done(result)

    def _refresh_status_alert(self, r: SystemHardwareReport) -> None:
        if not r.gpu_ai_ready or not r.is_windows:
            parts: list[str] = []
            if not r.is_windows:
                parts.append(
                    tr_key('settings.48e0c4', v0=r.os_system)
                )
            if not r.gpu_ai_ready:
                reason = r.gpu_ai_block_reason or tr_key("settings.faeb2e")
                parts.append(
                    tr_key('settings.96ce24', v0=reason)
                )
            self.status_alert_lbl.setText("\n".join(parts))
            set_widget_tone(self.status_alert_lbl, "warn")
            self.status_alert_lbl.setVisible(True)
        else:
            self.status_alert_lbl.setVisible(False)
            self.status_alert_lbl.setText("")
        if hasattr(self, "status_goto_env_btn"):
            self.status_goto_env_btn.setVisible(not r.gpu_ai_ready)

    def _scan_local_pytorch(self) -> None:
        self.scan_pytorch_btn.setEnabled(False)
        set_widget_tone(self.bootstrap_status_lbl, "info")
        self.bootstrap_status_lbl.setText("")
        bind_tr(self.bootstrap_status_lbl, "settings.busy_scanning_local_python_conda_venvs_for_pytorch_i", setter="setText")

        def _worker() -> None:
            found = scan_local_pytorch_installations((get_app_root(), get_bundle_root()))
            if not self._dialog_closed:
                try:
                    self._pytorch_scan_finished.emit(found)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, name="ListenScope-ScanPyTorch", daemon=True).start()

    @QtCore.Slot(object)
    def _on_pytorch_scan_finished(self, results: Any) -> None:
        if self._dialog_closed:
            return
        self.scan_pytorch_btn.setEnabled(True)
        found_list = results if isinstance(results, list) else []
        if not found_list:
            set_widget_tone(self.bootstrap_status_lbl, "warn")
            self.bootstrap_status_lbl.setText(f"[WARN] {PYTORCH_DOWNLOAD_GUIDE}")
            set_widget_tone(self.ai_probe_result_lbl, "warn")
            self.ai_probe_result_lbl.setText(f"[WARN] {PYTORCH_DOWNLOAD_GUIDE}")
            return

        best = found_list[0]
        best_exe = str(best.get("python_executable", "")).strip()
        if best_exe:
            self.ai_python_edit.setText(best_exe)
        summary_lines = [tr_key('settings.07a239', v0=len(found_list))]
        for item in found_list[:4]:
            ver = item.get("torch_version", "unknown")
            cuda_ok = tr_key("settings.cuda_ready") if item.get("cuda_available") else tr_key("settings.cpu_only")
            sm120 = tr_key("settings.sm_120_supported") if item.get("supports_sm_120") else ""
            summary_lines.append(f"• {item.get('python_executable')} -> PyTorch {ver} ({cuda_ok}{sm120})")
        if not best.get("cuda_available"):
            summary_lines.append(
                tr_key('settings.c5f042', v0=PYTORCH_OFFICIAL_URL, v1=PYTORCH_CU128_INDEX_URL)
            )
        set_widget_tone(self.bootstrap_status_lbl, "ok" if best.get("cuda_available") else "warn")
        self.bootstrap_status_lbl.setText("\n".join(summary_lines))
        if best_exe:
            self._verify_ai_environment()

    def _browse_wheel_dir(self) -> None:
        chosen = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            tr_key("settings.select_local_cuda_cu128_wheel_directory"),
            self.setup_wheel_dir_edit.text().strip() or str(get_app_root()),
        )
        if chosen:
            self.setup_wheel_dir_edit.setText(chosen)

    def _run_turnkey_bootstrap(self, *, skip_ai: bool) -> None:
        if self._bootstrap_running:
            return
        if sys.platform != "win32":
            set_widget_tone(self.bootstrap_status_lbl, "warn")
            self.bootstrap_status_lbl.setText(tr_key("settings.warn_non-windows_os_cannot_run_scripts_setup_windows"))
            return

        script_path = get_bundle_root() / "scripts" / "setup_windows.ps1"
        if not script_path.exists():
            script_path = get_app_root() / "scripts" / "setup_windows.ps1"
        if not script_path.exists():
            set_widget_tone(self.bootstrap_status_lbl, "error")
            self.bootstrap_status_lbl.setText(tr_key('settings.1dcd02', v0=script_path))
            return

        pwsh_exe = shutil.which("pwsh") or shutil.which("powershell")
        if not pwsh_exe:
            set_widget_tone(self.bootstrap_status_lbl, "error")
            self.bootstrap_status_lbl.setText("")
            bind_tr(self.bootstrap_status_lbl, "settings.err_powershell_pwsh_powershell_not_found", setter="setText")
            return

        app_root = get_app_root()
        target_root = app_root if os.access(app_root, os.W_OK) else default_work_dir().parent
        target_root.mkdir(parents=True, exist_ok=True)
        self._bootstrap_target_root: Optional[Path] = target_root
        ai_venv = target_root / ("runtime\\ai" if getattr(sys, "frozen", False) else ".venv-ai")
        midi_venv = target_root / ("m" if getattr(sys, "frozen", False) else ".venv-midi")
        wheel_dir = self.setup_wheel_dir_edit.text().strip()

        cmd = [
            pwsh_exe,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-SkipCore",
            "-AiVenvPath",
            str(ai_venv),
            "-MidiVenvPath",
            str(midi_venv),
        ]
        if skip_ai:
            cmd.append("-SkipAI")
        if hasattr(self, "auto_install_py_chk") and self.auto_install_py_chk.isChecked():
            cmd.append("-AutoInstallPython")
        if wheel_dir:
            cmd.extend(["-CudaWheelDir", wheel_dir])

        proc_env = os.environ.copy()
        proc_env["PYTHONUTF8"] = "1"
        proc_env["PYTHONIOENCODING"] = "utf-8"
        proc_env["NO_COLOR"] = "1"
        proc_env["TERM"] = "dumb"
        proc_env["DOTNET_SYSTEM_CONSOLE_ALLOW_ANSI_COLOR_REDIRECTION"] = "0"

        self._bootstrap_mgr.start(
            cmd=cmd,
            cwd=str(get_bundle_root()),
            env=proc_env,
            target_root=target_root,
            popen_factory=lambda *args, **kwargs: launch_detached(*args, **kwargs),
        )

    def _cancel_bootstrap(self) -> None:
        self._bootstrap_mgr.cancel()
        if hasattr(self, "cancel_bootstrap_btn"):
            self.cancel_bootstrap_btn.setEnabled(False)

    def _on_restart_clicked(self) -> None:
        self.restart_requested.emit()
        self.accept()

    def _sync_bootstrap_ui(self, snap: dict[str, Any]) -> None:
        if self._dialog_closed:
            return
        running = bool(snap.get("running", False))
        self._bootstrap_running = running
        self.setup_all_btn.setEnabled(not running)
        self.setup_midi_only_btn.setEnabled(not running)
        if hasattr(self, "auto_install_py_chk"):
            self.auto_install_py_chk.setEnabled(not running)
        if hasattr(self, "cancel_bootstrap_btn"):
            self.cancel_bootstrap_btn.setEnabled(running)
        if hasattr(self, "bootstrap_progress"):
            self.bootstrap_progress.set_active(running)
            self.bootstrap_progress.setValue(int(snap.get("progress_pct", 0)))
        if hasattr(self, "bootstrap_meta_lbl"):
            stage = str(snap.get("stage", "") or "").strip()
            speed = str(snap.get("speed", "") or "").strip()
            mirror = str(snap.get("mirror", "") or "").strip()
            parts = [p for p in (stage, speed, tr_key('settings.2b2d63', v0=mirror) if mirror else "") if p]
            if parts:
                # Live speed text must not be replaced by the standby key on the next language pass.
                self.bootstrap_meta_lbl.setProperty("_ls_tr_text", "")
                set_i18n_text(self.bootstrap_meta_lbl, " | ".join(parts))
            else:
                bind_tr(
                    self.bootstrap_meta_lbl,
                    "settings.standby_multi-mirror_download_enabled_with_automatic",
                )
        tone = str(snap.get("tone", "info") or "info")
        set_widget_tone(self.bootstrap_status_lbl, tone)
        status_text = str(snap.get("status_text", "") or "")
        if status_text:
            set_i18n_text(self.bootstrap_status_lbl, status_text)
        if hasattr(self, "bootstrap_log_view"):
            logs = snap.get("log_lines") or []
            joined = "\n".join(str(x) for x in logs[-120:])
            if joined != self.bootstrap_log_view.toPlainText():
                self.bootstrap_log_view.setPlainText(joined)
                bar = self.bootstrap_log_view.verticalScrollBar()
                if bar is not None:
                    bar.setValue(bar.maximum())
        if hasattr(self, "restart_app_btn"):
            self.restart_app_btn.setVisible(bool(snap.get("needs_restart_hint", False)) and not running)

    @QtCore.Slot(object)
    def _on_bootstrap_state_changed(self, snap: object) -> None:
        if self._dialog_closed or not isinstance(snap, dict):
            return
        self._sync_bootstrap_ui(snap)

    @QtCore.Slot(bool, str, str, str)
    def _on_bootstrap_finished(self, ok: bool, message: str, ai_py: str, midi_py: str) -> None:
        if self._dialog_closed:
            return
        self._sync_bootstrap_ui(self._bootstrap_mgr.snapshot())
        set_widget_tone(self.bootstrap_status_lbl, "ok" if ok else "error")
        self.bootstrap_status_lbl.setText(message)
        if ok:
            if not ai_py and not midi_py:
                disc_ai, disc_midi = _discover_installed_runtime_pythons(get_app_root())
                fallback_root = getattr(self, "_bootstrap_target_root", None)
                if fallback_root is not None and fallback_root != get_app_root():
                    fb_ai, fb_midi = _discover_installed_runtime_pythons(fallback_root)
                    disc_ai = disc_ai or fb_ai
                    disc_midi = disc_midi or fb_midi
                ai_py = ai_py or disc_ai
                midi_py = midi_py or disc_midi
            cur_ai = self.ai_python_edit.text().strip()
            if ai_py and (not cur_ai or not Path(cur_ai).exists()):
                self.ai_python_edit.setText(ai_py)
                cur_ai = ai_py
            cur_midi = self.midi_python_edit.text().strip()
            if midi_py and (not cur_midi or not Path(cur_midi).exists() or midi_py != cur_midi):
                self.midi_python_edit.setText(midi_py)
                cur_midi = midi_py
            if cur_ai or cur_midi:
                self.bootstrap_runtimes_ready.emit(cur_ai, cur_midi)
            if cur_ai:
                self._verify_ai_environment()
            if cur_midi:
                self._verify_midi_environment()

    def _browse_ai_python(self) -> None:
        start_dir = (
            str(Path(self.ai_python_edit.text().strip()).parent)
            if self.ai_python_edit.text().strip()
            else str(get_app_root())
        )
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            tr_key("settings.select_isolated_ai_worker_python_interpreter"),
            start_dir,
            "Python Executable (python.exe python python3*);;All Files (*)",
        )
        if selected:
            self.ai_python_edit.setText(selected)

    def _browse_midi_python(self) -> None:
        start_dir = (
            str(Path(self.midi_python_edit.text().strip()).parent)
            if self.midi_python_edit.text().strip()
            else str(get_app_root())
        )
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            tr_key("settings.select_isolated_cpu_midi_python_interpreter_python_3"),
            start_dir,
            "Python Executable (python.exe python python3*);;All Files (*)",
        )
        if selected:
            self.midi_python_edit.setText(selected)

    def _browse_ffmpeg_executable(self) -> None:
        cur = self.ffmpeg_path_edit.text().strip()
        start_dir = str(Path(cur).parent) if cur else str(get_app_root())
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            tr_key("settings.ffmpeg_browse_title"),
            start_dir,
            "FFmpeg (ffmpeg.exe ffmpeg);;All Files (*)",
        )
        if selected:
            self.ffmpeg_path_edit.setText(selected)

    def _verify_ai_environment(self) -> None:
        target_py = self.ai_python_edit.text().strip()
        target_ff = self.ffmpeg_path_edit.text().strip() if hasattr(self, "ffmpeg_path_edit") else ""
        self.verify_ai_env_btn.setEnabled(False)
        set_widget_tone(self.ai_probe_result_lbl, "info")
        self.ai_probe_result_lbl.setText("")
        bind_tr(self.ai_probe_result_lbl, "settings.busy_probing_ai_python_environment_cuda_sm_120_onnx_", setter="setText")

        def _worker() -> None:
            try:
                params = inspect.signature(probe_external_ai_environment).parameters
            except (TypeError, ValueError):
                params = {}
            if "ffmpeg_executable" in params:
                res = probe_external_ai_environment(target_py, ffmpeg_executable=target_ff)
            else:
                res = probe_external_ai_environment(target_py)
            if not self._dialog_closed:
                try:
                    self._probe_finished.emit(res)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, name="ListenScope-VerifyAIEnv", daemon=True).start()

    def _verify_midi_environment(self) -> None:
        target_py = self.midi_python_edit.text().strip()
        self.verify_midi_env_btn.setEnabled(False)
        set_widget_tone(self.midi_probe_result_lbl, "info")
        self.midi_probe_result_lbl.setText(
            tr_key("settings.busy_probing_cpu_midi_environment_basic_pitch_tensor")
        )

        def _worker() -> None:
            res = probe_external_midi_environment(target_py)
            if not self._dialog_closed:
                try:
                    self._midi_probe_finished.emit(res)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, name="ListenScope-VerifyMidiEnv", daemon=True).start()

    @QtCore.Slot(object)
    def _on_ai_probe_finished(self, result: Any) -> None:
        if self._dialog_closed:
            return
        self.verify_ai_env_btn.setEnabled(True)
        if not isinstance(result, dict) or not result.get("ok"):
            self._verified_ai_probe = None
            err = result.get("error", tr_key("settings.unknown_error")) if isinstance(result, dict) else str(result)
            self.ai_probe_result_lbl.setText(tr_key('settings.645adc', v0=err, v1=PYTORCH_DOWNLOAD_GUIDE))
            set_widget_tone(self.ai_probe_result_lbl, "error")
            return

        self._verified_ai_probe = dict(result)
        self._report = apply_external_ai_probe_to_report(self._report, result)
        self._populate_status_table(self._report)
        self._refresh_status_alert(self._report)

        pt = result.get("pytorch") or {}
        ort = result.get("onnxruntime") or {}
        pkgs = result.get("ai_packages") or {}
        tools = result.get("tools") or {}
        ff_info = tools.get("ffmpeg") or {}
        gpu_ready = bool(self._report.gpu_ai_ready)
        block_reason = self._report.gpu_ai_block_reason or ""

        def _fmt_pkg(name: str, info: Any) -> str:
            d = info or {}
            if d.get("installed"):
                return f"{name}=OK"
            if d.get("optional"):
                return tr_key('settings.18bbfe', v0=name)
            return f"{name}=MISS"

        pkg_summary = ", ".join(_fmt_pkg(k, v) for k, v in pkgs.items())
        ff_txt = f"OK ({ff_info.get('path')})" if ff_info.get("installed") else tr_key("settings.miss_wav_only")
        summary = (
            tr_key('settings.f63452', v0=result.get('python_executable'), v1=pt.get('version') or tr_key('settings.not_installed'), v2=pt.get('cuda_available'), v3=pt.get('supports_sm_120'), v4=ort.get('cuda_provider_available'), v5=pkg_summary, v6=ff_txt, v7='READY' if gpu_ready else f'BLOCKED ({block_reason})')
        )
        if not pt.get("installed"):
            summary += f"\n\n{PYTORCH_DOWNLOAD_GUIDE}"
        self.ai_probe_result_lbl.setText(summary)
        set_widget_tone(self.ai_probe_result_lbl, "ok" if gpu_ready else "warn")
        if hasattr(self, "bootstrap_status_lbl") and tr_key("settings.refreshing_verifying_environments") in self.bootstrap_status_lbl.text():
            if gpu_ready:
                set_widget_tone(self.bootstrap_status_lbl, "ok")
                self.bootstrap_status_lbl.setText(
                    tr_key("settings.ok_environment_setup_and_verification_succeeded_gpu_")
                )
            elif hasattr(self, "restart_app_btn"):
                self.restart_app_btn.setVisible(True)

    @QtCore.Slot(object)
    def _on_midi_probe_finished(self, result: Any) -> None:
        if self._dialog_closed:
            return
        self.verify_midi_env_btn.setEnabled(True)
        if not isinstance(result, dict) or not result.get("ok"):
            err = result.get("error", tr_key("settings.unknown_error")) if isinstance(result, dict) else str(result)
            guide = result.get("setup_guide", MIDI_ENV_SETUP_GUIDE) if isinstance(result, dict) else MIDI_ENV_SETUP_GUIDE
            msg = err if guide in err else f"{err}\n{guide}"
            self.midi_probe_result_lbl.setText(tr_key('settings.7d3e5d', v0=msg))
            set_widget_tone(self.midi_probe_result_lbl, "error")
            return

        pkgs = result.get("midi_packages") or {}
        pkg_summary = ", ".join(
            f"{k}={'OK' if (v or {}).get('installed') else 'MISS'}"
            for k, v in pkgs.items()
        )
        midi_ready = bool(result.get("midi_ready"))
        block_reason = str(result.get("midi_block_reason") or "")
        summary = (
            tr_key('settings.1c9c74', v0=result.get('python_executable'), v1=result.get('python_version') or 'N/A', v2=pkg_summary, v3='READY' if midi_ready else f'BLOCKED ({block_reason})')
        )
        self.midi_probe_result_lbl.setText(summary)
        set_widget_tone(self.midi_probe_result_lbl, "ok" if midi_ready else "warn")

    def _populate_status_table(self, r: SystemHardwareReport) -> None:
        gpu0 = r.gpus[0] if r.gpus else None
        rows = [
            (tr_key("settings.operating_system"), f"{r.os_system} {r.os_release} ({r.architecture})"),
            (
                tr_key("settings.windows_build_wasapi_process_loopback"),
                f"{r.windows_build or 'N/A'} / {tr_key('settings.wasapi.supported') if r.wasapi_process_loopback_supported else tr_key('settings.wasapi.unverified')}",
            ),
            (
                tr_key("settings.system_ram_total_free"),
                f"{r.ram_total_mb / 1024.0:.2f} GB ({r.ram_total_mb:.0f} MB) / {r.ram_available_mb:.0f} MB",
            ),
            (tr_key("settings.gpu_model"), gpu0.name if gpu0 else tr_key("settings.67ad4b")),
            (
                tr_key("settings.vram_total_free"),
                f"{gpu0.total_vram_mb:.0f} MB / {gpu0.free_vram_mb:.0f} MB"
                if gpu0
                else tr_key("settings.51d291"),
            ),
            (
                "NVIDIA Driver / NVML",
                f"{r.nvidia_driver_version or tr_key('settings.not_detected_short')} / {tr_key('settings.available') if r.nvml_available else tr_key('settings.unavailable')}",
            ),
            (
                "PyTorch",
                f"{r.pytorch.version} (CUDA build={r.pytorch.cuda_build})"
                if r.pytorch.installed
                else tr_key('settings.a1f70b', v0=PYTORCH_OFFICIAL_URL),
            ),
            (
                "torch.cuda.is_available() / Compute Cap",
                f"{tr_key('settings.available') if r.pytorch.cuda_available else tr_key('settings.unavailable')} / {r.pytorch.compute_capability or 'N/A'}",
            ),
            (
                tr_key("settings.rtx_5060_ti_sm_120_support_kernel_test"),
                f"{r.pytorch.supports_sm_120} / {r.pytorch.kernel_smoke_test_passed}",
            ),
            (
                "ONNX Runtime / CUDAExecutionProvider",
                f"{r.onnxruntime.version or tr_key('settings.not_installed')} / {tr_key('settings.present') if r.onnxruntime.cuda_provider_available else tr_key('settings.absent')} ({r.onnxruntime.providers})",
            ),
            (
                tr_key("settings.gpu_ai_readiness_gpu_ai_ready"),
                f"{'READY' if r.gpu_ai_ready else 'BLOCKED'} {f'({r.gpu_ai_block_reason})' if r.gpu_ai_block_reason else ''}",
            ),
        ]
        self.status_table.setRowCount(len(rows))
        for i, (k, v) in enumerate(rows):
            self.status_table.setItem(i, 0, QtWidgets.QTableWidgetItem(k))
            self.status_table.setItem(i, 1, QtWidgets.QTableWidgetItem(v))

    def _on_accept(self) -> None:
        try:
            self._updated_limits = ResourceLimits(
                max_main_process_ram_mb=self._orig_limits.max_main_process_ram_mb,
                warn_main_process_ram_mb=self._orig_limits.warn_main_process_ram_mb,
                min_ram_before_ai_mb=float(self.min_ram_spin.value()),
                pause_ram_before_ai_mb=float(self.pause_ram_spin.value()),
                critical_ram_mb=float(self.crit_ram_spin.value()),
                min_vram_2stem_mb=float(self.vram_2s_spin.value()),
                min_vram_4stem_mb=float(self.vram_4s_spin.value()),
                critical_vram_free_mb=float(self.crit_vram_spin.value()),
                max_concurrent_ai_jobs=1,
                max_loaded_models=1,
                monitor_history_maxlen=self._orig_limits.monitor_history_maxlen,
            )
            self._updated_ai_config = AIConfig(
                default_max_history_ai_seconds=self._orig_ai_cfg.default_max_history_ai_seconds,
                long_audio_chunk_seconds=float(self.chunk_sec_spin.value()),
                long_audio_overlap_seconds=self._orig_ai_cfg.long_audio_overlap_seconds,
                demucs_jobs=1,
                demucs_shifts=1,
                demucs_overlap=self._orig_ai_cfg.demucs_overlap,
                demucs_default_segment_sec=int(self.demucs_seg_spin.value()),
                demucs_segment_ladder=self._orig_ai_cfg.demucs_segment_ladder,
                mdx_batch_size=self._orig_ai_cfg.mdx_batch_size,
                mdx_segment_size=self._orig_ai_cfg.mdx_segment_size,
                mdx_overlap=self._orig_ai_cfg.mdx_overlap,
                worker_graceful_cancel_timeout_sec=self._orig_ai_cfg.worker_graceful_cancel_timeout_sec,
                max_oom_retries=self._orig_ai_cfg.max_oom_retries,
                allow_experimental_roformer=bool(self.roformer_chk.isChecked()),
                live_chunk_seconds=self._orig_ai_cfg.live_chunk_seconds,
                live_overlap_seconds=self._orig_ai_cfg.live_overlap_seconds,
                live_max_buffer_seconds=self._orig_ai_cfg.live_max_buffer_seconds,
                igpu_directml_2stem=bool(self.igpu_dml_chk.isChecked()),
                igpu_directml_device_id=int(self.igpu_dml_id_spin.value()),
                offload_gui_to_igpu=bool(self.gui_offload_chk.isChecked()),
            )
            entered_py = self.ai_python_edit.text().strip()
            self._updated_ai_python = entered_py
            self._updated_midi_python = self.midi_python_edit.text().strip()
            self._updated_ffmpeg_executable = self.ffmpeg_path_edit.text().strip() if hasattr(self, "ffmpeg_path_edit") else ""
            self._updated_appearance = replace(
                self._appearance,
                language=str(self.language_combo.currentData() or "zh"),
                frameless=bool(self.frameless_chk.isChecked()),
                help_mode=bool(self.help_mode_chk.isChecked()),
                focus_animations=bool(self.focus_anim_chk.isChecked()),
                focus_style=self._appearance.focus_style,
                ui_surface_style=(
                    str(self.surface_style_combo.currentData() or "tactile")
                    if hasattr(self, "surface_style_combo")
                    else self._appearance.ui_surface_style
                ),
                close_to_tray=(
                    bool(self.close_to_tray_chk.isChecked())
                    if hasattr(self, "close_to_tray_chk")
                    else self._appearance.close_to_tray
                ),
                telemetry_animation_strength=(
                    int(self.telemetry_strength_slider.value())
                    if hasattr(self, "telemetry_strength_slider")
                    else self._appearance.telemetry_animation_strength
                ),
                music_reactive_animations=(
                    bool(self.music_reactive_chk.isChecked())
                    if hasattr(self, "music_reactive_chk")
                    else self._appearance.music_reactive_animations
                ),
            )
            if hasattr(self, "close_behavior_combo"):
                cb_val = str(self.close_behavior_combo.currentData() or "ask").strip().lower()
                self._updated_close_behavior = cb_val if cb_val in ("ask", "tray", "quit") else "ask"
            if hasattr(self, "auto_check_updates_chk"):
                self._updated_auto_check_updates = bool(self.auto_check_updates_chk.isChecked())
            if hasattr(self, "include_prerelease_chk"):
                self._updated_include_prerelease_updates = bool(self.include_prerelease_chk.isChecked())
            if hasattr(self, "update_mirror_edit"):
                self._updated_update_mirror_prefix = str(self.update_mirror_edit.text() or "").strip()
            if self._shortcut_key_edits:
                binding_overrides, conflicts = self._collect_shortcut_bindings_for_save()
                if conflicts:
                    lang = str(self._appearance.language or "zh")
                    QtWidgets.QMessageBox.warning(
                        self,
                        tr_key_lang("settings.shortcut_conflict_title", lang),
                        tr_key_lang("settings.shortcut_conflict_save_blocked", lang),
                    )
                    return
                self._updated_shortcut_bindings = binding_overrides
            if self._verified_ai_probe is not None and str(self._verified_ai_probe.get("python_executable", "")) != entered_py:
                self._verified_ai_probe = None
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, tr_key("settings.450263"), str(exc))
            return
        self.accept()

    @property
    def updated_limits(self) -> Optional[ResourceLimits]:
        return self._updated_limits

    @property
    def updated_ai_config(self) -> Optional[AIConfig]:
        return self._updated_ai_config

    @property
    def updated_ai_python(self) -> str:
        return self._updated_ai_python

    @property
    def updated_midi_python(self) -> str:
        return self._updated_midi_python

    @property
    def updated_ffmpeg_executable(self) -> str:
        return self._updated_ffmpeg_executable

    @property
    def updated_appearance(self) -> Appearance:
        return self._updated_appearance

    @property
    def updated_close_behavior(self) -> str:
        return self._updated_close_behavior

    @property
    def updated_auto_check_updates(self) -> bool:
        return self._updated_auto_check_updates

    @property
    def updated_include_prerelease_updates(self) -> bool:
        return self._updated_include_prerelease_updates

    @property
    def updated_update_mirror_prefix(self) -> str:
        return self._updated_update_mirror_prefix

    @property
    def updated_shortcut_bindings(self) -> dict[str, str]:
        return dict(self._updated_shortcut_bindings)

    @property
    def verified_ai_probe(self) -> Optional[dict[str, Any]]:
        return self._verified_ai_probe

    def _on_check_updates_now_clicked(self) -> None:
        self.set_update_check_busy(True)
        self.check_updates_requested.emit()

    def set_update_check_busy(self, busy: bool) -> None:
        """Toggle busy state and inline status label for manual update checks."""
        if hasattr(self, "check_updates_now_btn"):
            self.check_updates_now_btn.setEnabled(not busy)
        if busy and hasattr(self, "update_check_status_lbl"):
            set_widget_tone(self.update_check_status_lbl, "info")
            self.update_check_status_lbl.setProperty("_ls_orig_text", None)
            bind_tr(self.update_check_status_lbl, "settings.checking_updates")
            self.update_check_status_lbl.setVisible(True)

    def set_update_check_feedback(
        self,
        text: str,
        *,
        tone: str = "info",
        key: str = "",
        **fmt: object,
    ) -> None:
        """Display the final outcome of a manual update check inline in SettingsDialog."""
        if hasattr(self, "check_updates_now_btn"):
            self.check_updates_now_btn.setEnabled(True)
        if hasattr(self, "update_check_status_lbl"):
            set_widget_tone(self.update_check_status_lbl, tone)
            if key:
                self.update_check_status_lbl.setProperty("_ls_orig_text", None)
                bind_tr(self.update_check_status_lbl, key, **fmt)
            else:
                self.update_check_status_lbl.setProperty("_ls_tr_text", None)
                self.update_check_status_lbl.setProperty("_ls_tr_text_kwargs", None)
                self.update_check_status_lbl.setProperty("_ls_orig_text", None)
                self.update_check_status_lbl.setText(str(text))
            self.update_check_status_lbl.setVisible(bool(text))

    @property
    def verified_report(self) -> SystemHardwareReport:
        return self._report

