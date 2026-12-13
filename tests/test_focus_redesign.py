"""Regression tests for redesigned hover QSS + keyboard-only focus ring."""

from __future__ import annotations

import json
from pathlib import Path
import re
import statistics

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


def _assert_interior_contrast(widget: QtWidgets.QWidget, rect: QtCore.QRect, label: str) -> None:
    """Assert rendered glyph/arrow inside `rect` shows visible contrast against its local background."""
    assert rect.isValid() and rect.width() >= 6 and rect.height() >= 6, f"{label}: invalid rect {rect}"
    img = widget.grab().toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    inset_x = max(2, rect.width() // 5)
    inset_y = max(2, rect.height() // 5)
    x0 = max(0, rect.left() + inset_x)
    x1 = min(img.width(), rect.right() + 1 - inset_x)
    y0 = max(0, rect.top() + inset_y)
    y1 = min(img.height(), rect.bottom() + 1 - inset_y)
    if x1 - x0 < 3:
        x0 = max(0, rect.left() + 1)
        x1 = min(img.width(), rect.right())
    if y1 - y0 < 3:
        y0 = max(0, rect.top() + 1)
        y1 = min(img.height(), rect.bottom())
    assert x1 > x0 and y1 > y0, f"{label}: empty sampled interior for {rect}"

    lumas: list[float] = []
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = img.pixelColor(x, y)
            lumas.append(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())

    bg_luma = statistics.median(lumas)
    contrast_pixels = sum(1 for lum in lumas if abs(lum - bg_luma) >= 40.0)
    span = max(lumas) - min(lumas)
    assert span >= 40.0 and contrast_pixels >= 4, (
        f"{label}: expected visible arrow/mark contrast (span={span:.1f}, contrast_pixels={contrast_pixels}, rect={rect})"
    )


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_classic_spinbox_and_combobox_arrows_have_visible_contrast(mode: str) -> None:
    app = _get_app()
    cfg = Appearance(preset="classic", theme_mode=mode)
    qss = appearance_stylesheet(DARK_STYLESHEET, cfg)
    accent = cfg.effective_colors()[2]
    set_help_theme(bg="#FFFFFF", fg="#14161A", accent=accent, border="#CBD5E1", is_dark=(mode == "dark"), is_acid=False)

    host = QtWidgets.QFrame()
    host.setObjectName("dialogShellFrame")
    layout = QtWidgets.QHBoxLayout(host)
    layout.setContentsMargins(12, 12, 12, 12)
    spin = QtWidgets.QSpinBox()
    spin.setRange(1024, 16384)
    spin.setValue(8192)
    dspin = QtWidgets.QDoubleSpinBox()
    dspin.setRange(0.25, 2.0)
    dspin.setValue(1.25)
    combo = QtWidgets.QComboBox()
    combo.addItems(["默认设备 (48 kHz)", "WASAPI Loopback"])
    chk = QtWidgets.QCheckBox("节拍灯")
    chk.setChecked(True)
    for w in (spin, dspin, combo, chk):
        layout.addWidget(w)

    host.setStyleSheet(qss)
    host.resize(560, 80)
    host.show()
    app.processEvents()
    try:
        for name, box in (("QSpinBox", spin), ("QDoubleSpinBox", dspin)):
            opt = QtWidgets.QStyleOptionSpinBox()
            box.initStyleOption(opt)
            up_rect = box.style().subControlRect(
                QtWidgets.QStyle.ComplexControl.CC_SpinBox,
                opt,
                QtWidgets.QStyle.SubControl.SC_SpinBoxUp,
                box,
            )
            down_rect = box.style().subControlRect(
                QtWidgets.QStyle.ComplexControl.CC_SpinBox,
                opt,
                QtWidgets.QStyle.SubControl.SC_SpinBoxDown,
                box,
            )
            _assert_interior_contrast(box, up_rect, f"{mode} {name} ::up-arrow")
            _assert_interior_contrast(box, down_rect, f"{mode} {name} ::down-arrow")

        c_opt = QtWidgets.QStyleOptionComboBox()
        combo.initStyleOption(c_opt)
        arrow_rect = combo.style().subControlRect(
            QtWidgets.QStyle.ComplexControl.CC_ComboBox,
            c_opt,
            QtWidgets.QStyle.SubControl.SC_ComboBoxArrow,
            combo,
        )
        _assert_interior_contrast(combo, arrow_rect, f"{mode} QComboBox ::down-arrow")

        chk_opt = QtWidgets.QStyleOptionButton()
        chk.initStyleOption(chk_opt)
        ind_rect = chk.style().subElementRect(
            QtWidgets.QStyle.SubElement.SE_CheckBoxIndicator,
            chk_opt,
            chk,
        )
        _assert_interior_contrast(chk, ind_rect, f"{mode} QCheckBox ::indicator:checked")

        repo_root = Path(__file__).resolve().parents[1]
        spec_txt = (repo_root / "packaging" / "listenscope_core.spec").read_text(encoding="utf-8")
        for svg_name in (
            "classic_chevron_up_light.svg",
            "classic_chevron_down_light.svg",
            "classic_chevron_up_dark.svg",
            "classic_chevron_down_dark.svg",
        ):
            assert (repo_root / "ui" / "assets" / svg_name).is_file()
            assert svg_name in spec_txt
    finally:
        host.close()
