"""Regression tests for redesigned hover QSS + keyboard-only focus ring."""

from __future__ import annotations

import json
from pathlib import Path
import re

from PySide6 import QtCore, QtGui, QtWidgets
import pytest

from core.appearance import Appearance
from core.config import AIConfig, ResourceLimits
from core.settings_store import PersistedSettings, load_settings, save_settings
from core.system_probe import probe_system
from ui.acid_style import acid_stylesheet, get_acid_palette
from ui.appearance import AppearanceDialog, appearance_stylesheet
import ui.help_badge as help_badge_mod
from ui.help_badge import (
    install_focus_animations,
    set_focus_animations_enabled,
    set_focus_ring_style,
    set_help_theme,
)
from ui.main_window import DARK_STYLESHEET
from ui.settings_dialog import SettingsDialog


def _get_app() -> QtWidgets.QApplication:
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _build_host(qss: str, *, is_acid: bool, accent: str) -> tuple[QtWidgets.QFrame, dict[str, QtWidgets.QWidget], object]:
    app = _get_app()
    set_help_theme(bg="#FFFFFF", fg="#14161A", accent=accent, border="#CBD5E1", is_dark=False, is_acid=is_acid)
    host = QtWidgets.QFrame()
    host.setObjectName("dialogShellFrame")
    layout = QtWidgets.QHBoxLayout(host)
    btn1 = QtWidgets.QPushButton("按钮一")
    btn2 = QtWidgets.QPushButton("按钮二")
    combo = QtWidgets.QComboBox()
    combo.addItems(["选项 A", "选项 B"])
    spin = QtWidgets.QSpinBox()
    chk = QtWidgets.QCheckBox("节拍灯")
    for w in (btn1, btn2, combo, spin, chk):
        layout.addWidget(w)
    host.setStyleSheet(qss)
    animator = install_focus_animations(host)
    host.resize(620, 120)
    host.show()
    app.processEvents()
    return host, {"btn1": btn1, "btn2": btn2, "combo": combo, "spin": spin, "chk": chk}, animator


def test_mouse_hover_never_shows_focus_overlay() -> None:
    app = _get_app()
    set_focus_animations_enabled(True)
    qss = appearance_stylesheet(DARK_STYLESHEET, Appearance(preset="classic", theme_mode="light"))
    host, widgets, animator = _build_host(qss, is_acid=False, accent="#0F766E")
    try:
        for w in widgets.values():
            center = QtCore.QPointF(w.rect().center())
            gcenter = QtCore.QPointF(w.mapToGlobal(w.rect().center()))
            QtWidgets.QApplication.sendEvent(w, QtGui.QEnterEvent(center, center, gcenter))
            QtWidgets.QApplication.sendEvent(w, QtCore.QEvent(QtCore.QEvent.Type.Enter))
            app.processEvents()
            assert animator._overlay.isVisible() is False
            assert animator._current_target is None
            QtWidgets.QApplication.sendEvent(w, QtCore.QEvent(QtCore.QEvent.Type.Leave))
            app.processEvents()
            assert animator._overlay.isVisible() is False
    finally:
        animator.teardown()
        host.close()


def test_tab_focus_shows_ring_without_position_interpolation_and_within_80ms_fade() -> None:
    app = _get_app()
    set_focus_animations_enabled(True)
    qss = appearance_stylesheet(DARK_STYLESHEET, Appearance(preset="classic", theme_mode="dark"))
    host, widgets, animator = _build_host(qss, is_acid=False, accent="#7EE2B8")
    try:
        assert not hasattr(animator, "_anim")
        assert animator._fade_anim.duration() <= 80

        btn1 = widgets["btn1"]
        btn2 = widgets["btn2"]
        combo = widgets["combo"]

        QtWidgets.QApplication.sendEvent(
            btn1,
            QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.TabFocusReason),
        )
        assert animator._current_target is btn1
        assert animator._overlay.isVisible() is True
        assert animator._overlay._rect == animator._widget_rect_in_root(btn1)

        # Switching directly to another control snaps geometry immediately with zero sliding
        QtWidgets.QApplication.sendEvent(
            btn2,
            QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.TabFocusReason),
        )
        assert animator._current_target is btn2
        assert animator._overlay._rect == animator._widget_rect_in_root(btn2)

        # Backtab works identically
        QtWidgets.QApplication.sendEvent(
            combo,
            QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.BacktabFocusReason),
        )
        assert animator._current_target is combo
        assert animator._overlay._rect == animator._widget_rect_in_root(combo)

        # MouseFocusReason does not show the keyboard focus overlay
        QtWidgets.QApplication.sendEvent(
            combo,
            QtGui.QFocusEvent(QtCore.QEvent.Type.FocusOut, QtCore.Qt.FocusReason.MouseFocusReason),
        )
        animator._reset_focus_state()
        QtWidgets.QApplication.sendEvent(
            btn1,
            QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.MouseFocusReason),
        )
        assert animator._current_target is None
        assert animator._overlay.isVisible() is False
    finally:
        animator.teardown()
        host.close()


@pytest.mark.parametrize(
    ("preset", "mode", "expected_acid", "expected_radii"),
    [
        ("acid_telemetry", "light", True, {"btn1": 0.0, "combo": 0.0, "spin": 0.0, "chk": 0.0}),
        ("acid_telemetry", "dark", True, {"btn1": 0.0, "combo": 0.0, "spin": 0.0, "chk": 0.0}),
        ("classic", "light", False, {"btn1": 5.0, "combo": 4.0, "spin": 4.0, "chk": 3.0}),
        ("classic", "dark", False, {"btn1": 5.0, "combo": 4.0, "spin": 4.0, "chk": 3.0}),
    ],
)
def test_tab_focus_radius_matches_widget_stylesheet_across_themes(
    preset: str, mode: str, expected_acid: bool, expected_radii: dict[str, float]
) -> None:
    _get_app()
    set_focus_animations_enabled(False)
    cfg = Appearance(preset=preset, theme_mode=mode)
    if expected_acid:
        pal = get_acid_palette(mode)
        qss = acid_stylesheet(cfg, mode)
        accent = pal.accent
    else:
        qss = appearance_stylesheet(DARK_STYLESHEET, cfg)
        accent = cfg.effective_colors()[2]
    host, widgets, animator = _build_host(qss, is_acid=expected_acid, accent=accent)
    try:
        for name, want_radius in expected_radii.items():
            QtWidgets.QApplication.sendEvent(
                widgets[name],
                QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.TabFocusReason),
            )
            assert animator._overlay.isVisible() is True
            assert animator._overlay._radius == pytest.approx(want_radius)
    finally:
        set_focus_animations_enabled(True)
        animator.teardown()
        host.close()


def test_tab_focus_shows_immediately_without_fade_when_animations_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _get_app()
    qss = appearance_stylesheet(DARK_STYLESHEET, Appearance(preset="classic", theme_mode="light"))
    host, widgets, animator = _build_host(qss, is_acid=False, accent="#0F766E")
    try:
        btn1 = widgets["btn1"]
        btn2 = widgets["btn2"]

        set_focus_animations_enabled(False)
        QtWidgets.QApplication.sendEvent(
            btn1,
            QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.TabFocusReason),
        )
        assert animator._overlay.isVisible() is True
        assert animator._alpha == pytest.approx(1.0)
        assert animator._fade_anim.state() != QtCore.QAbstractAnimation.State.Running

        set_focus_animations_enabled(True)
        monkeypatch.setattr(help_badge_mod, "system_animations_enabled", lambda: False)
        QtWidgets.QApplication.sendEvent(
            btn2,
            QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.TabFocusReason),
        )
        assert animator._overlay.isVisible() is True
        assert animator._alpha == pytest.approx(1.0)
        assert animator._fade_anim.state() != QtCore.QAbstractAnimation.State.Running
    finally:
        set_focus_animations_enabled(True)
        animator.teardown()
        host.close()


@pytest.mark.parametrize(
    "raw_focus_style",
    ["sleek", "brackets", "underline", "deprecated_unknown", 123, None],
)
def test_legacy_focus_style_values_load_cleanly(tmp_path: Path, raw_focus_style: object) -> None:
    settings_path = tmp_path / "settings.json"
    save_settings(
        PersistedSettings(resource_limits=ResourceLimits(), ai_config=AIConfig(), appearance=Appearance()),
        settings_path,
    )
    payload = json.loads(settings_path.read_text(encoding="utf-8"))
    payload["appearance"]["focus_style"] = raw_focus_style
    settings_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    loaded = load_settings(settings_path)
    assert loaded.schema_version == 2
    assert isinstance(loaded.appearance.focus_style, str)


def test_focus_style_combobox_removed_while_preserving_focus_style_field(
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    _get_app()
    initial = Appearance(preset="classic", theme_mode="light", focus_animations=True, focus_style="brackets")

    app_dlg = AppearanceDialog(initial, DARK_STYLESHEET)
    settings_dlg = SettingsDialog(
        probe_system(),
        ResourceLimits(),
        AIConfig(),
        appearance=initial,
    )
    try:
        assert not hasattr(app_dlg, "_focus_style_combo")
        assert hasattr(app_dlg, "_focus_anim_chk")
        assert app_dlg.values().focus_style == "brackets"

        assert not hasattr(settings_dlg, "focus_style_combo")
        assert hasattr(settings_dlg, "focus_anim_chk")
        assert settings_dlg._appearance.focus_style == "brackets"

        # Deprecated compatibility shim remains safe to call without altering _FocusOverlay rendering
        set_focus_ring_style("underline")
    finally:
        set_focus_ring_style("sleek")
        app_dlg.close()
        settings_dlg.close()


def test_stylesheets_define_hover_without_acid_full_inversion() -> None:
    for mode in ("light", "dark"):
        for surf in ("tactile", "beveled", "flat"):
            qss = appearance_stylesheet(
                DARK_STYLESHEET, Appearance(preset="classic", theme_mode=mode, ui_surface_style=surf)
            )
            assert "QPushButton:hover:enabled" in qss
            assert "QComboBox:hover:enabled" in qss
            assert "QSpinBox:hover:enabled" in qss
            assert "QDoubleSpinBox:hover:enabled" in qss
            assert "QCheckBox::indicator:unchecked:hover" in qss

    for variant in ("light", "dark"):
        pal = get_acid_palette(variant)
        qss = acid_stylesheet(Appearance(preset="acid_telemetry", theme_mode=variant), variant)
        match = re.search(r"QPushButton:hover:enabled\s*\{(.*?)\}", qss, re.DOTALL)
        assert match is not None
        block = match.group(1)
        assert f"background-color: {pal.text_primary}" not in block
        assert f"color: {pal.bg_base}" not in block
        assert f"color: {pal.text_primary}" in block
