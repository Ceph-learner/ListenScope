"""Regression tests for Shortcuts settings page cleanup, inline reset, and ⊗ clear button alignment."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from PySide6 import QtGui, QtWidgets
import pytest

from core.appearance import Appearance
from core.config import AIConfig, ResourceLimits
from core.i18n import tr_key_lang, translate_widget_tree
import core.shortcut_bindings as shortcut_bindings_mod
from core.system_probe import probe_system
from ui.acid_style import acid_stylesheet
from ui.appearance import appearance_stylesheet
from ui.help_badge import HelpBadge
from ui.main_window import DARK_STYLESHEET
from ui.settings_dialog import SettingsDialog


REPO_ROOT = Path(__file__).resolve().parents[1]


def _get_app() -> QtWidgets.QApplication:
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_shortcuts_page_removes_per_row_help_badges_and_keeps_header_badge() -> None:
    app = _get_app()
    dlg = SettingsDialog(probe_system(), ResourceLimits(), AIConfig(), shortcut_bindings={})
    try:
        shortcuts_page = dlg._page_map["shortcuts"]
        assert shortcuts_page.findChildren(HelpBadge) == []

        dlg.resize(940, 720)
        dlg.show()
        dlg.open_category("appearance")
        app.processEvents()
        assert dlg._shortcuts_help_holder.isVisible() is False

        dlg.open_category("shortcuts")
        app.processEvents()
        assert dlg._shortcuts_help_holder.isVisible() is True
        assert isinstance(dlg._shortcuts_help_badge, HelpBadge)

        for lang in ("zh", "en", "ko", "ja"):
            title = tr_key_lang("settings.shortcuts_help_title", lang)
            body = tr_key_lang("settings.shortcuts_help_body", lang)
            assert title.strip()
            assert body.strip()
            assert "\n" in body and len(body) > 40
    finally:
        dlg.close()


def test_shortcut_row_default_hint_and_inline_reset_with_conflict_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _get_app()
    dlg = SettingsDialog(probe_system(), ResourceLimits(), AIConfig(), shortcut_bindings={})
    try:
        dlg.open_category("shortcuts")
        dlg.resize(940, 720)
        dlg.show()
        app.processEvents()

        # Unmodified state: all inline default hints and row reset buttons stay hidden
        for aid in dlg._shortcut_key_edits:
            assert dlg._shortcut_default_labels[aid].isVisible() is False
            assert dlg._shortcut_row_reset_btns[aid].isVisible() is False

        # Modify loop (L -> K): only loop shows "默认 L" and its inline reset button
        dlg._shortcut_key_edits["loop"].setKeySequence(QtGui.QKeySequence("K"))
        app.processEvents()
        assert dlg._shortcut_default_labels["loop"].isVisible() is True
        assert dlg._shortcut_default_labels["loop"].text() == "默认 L"
        assert dlg._shortcut_row_reset_btns["loop"].isVisible() is True
        assert dlg._shortcut_default_labels["play_space"].isVisible() is False
        assert dlg._shortcut_row_reset_btns["play_space"].isVisible() is False

        # Language switch via translate_widget_tree updates bound default hints without CJK leaks
        translate_widget_tree(dlg, "en")
        assert dlg._shortcut_default_labels["loop"].text() == "Default L"
        translate_widget_tree(dlg, "ko")
        assert dlg._shortcut_default_labels["loop"].text() == "기본 L"
        translate_widget_tree(dlg, "ja")
        assert dlg._shortcut_default_labels["loop"].text() == "既定 L"
        translate_widget_tree(dlg, "zh")
        assert dlg._shortcut_default_labels["loop"].text() == "默认 L"

        # Click inline restore on loop: reverts to "L" and hides both hint and button
        dlg._shortcut_row_reset_btns["loop"].click()
        app.processEvents()
        assert dlg._shortcut_key_edits["loop"].keySequence().toString(QtGui.QKeySequence.SequenceFormat.PortableText) == "L"
        assert dlg._shortcut_default_labels["loop"].isVisible() is False
        assert dlg._shortcut_row_reset_btns["loop"].isVisible() is False
        assert dlg._shortcut_conflict_lbl.isVisible() is False

        # Restoring a row when its default is used elsewhere triggers conflict banner as usual
        dlg._shortcut_key_edits["loop"].setKeySequence(QtGui.QKeySequence("K"))
        dlg._shortcut_key_edits["freeze"].setKeySequence(QtGui.QKeySequence("L"))
        app.processEvents()
        assert dlg._shortcut_conflict_lbl.isVisible() is False

        dlg._shortcut_row_reset_btns["loop"].click()
        app.processEvents()
        assert dlg._shortcut_key_edits["loop"].keySequence().toString(QtGui.QKeySequence.SequenceFormat.PortableText) == "L"
        assert dlg._shortcut_default_labels["loop"].isVisible() is False
        assert dlg._shortcut_row_reset_btns["loop"].isVisible() is False
        assert dlg._shortcut_conflict_lbl.isVisible() is True
        assert "快捷键冲突" in dlg._shortcut_conflict_lbl.text()

        # Reset freeze so conflict clears cleanly
        dlg._shortcut_row_reset_btns["freeze"].click()
        app.processEvents()
        assert dlg._shortcut_conflict_lbl.isVisible() is False

        # Empty default binding shows "默认：无" across languages when modified
        monkeypatch.setitem(shortcut_bindings_mod.DEFAULT_SHORTCUT_BINDINGS, "loop", "")
        dlg._shortcut_key_edits["loop"].setKeySequence(QtGui.QKeySequence("K"))
        app.processEvents()
        assert dlg._shortcut_default_labels["loop"].isVisible() is True
        assert dlg._shortcut_default_labels["loop"].text() == "默认：无"
        translate_widget_tree(dlg, "en")
        assert dlg._shortcut_default_labels["loop"].text() == "Default: None"
        translate_widget_tree(dlg, "ko")
        assert dlg._shortcut_default_labels["loop"].text() == "기본: 없음"
        translate_widget_tree(dlg, "ja")
        assert dlg._shortcut_default_labels["loop"].text() == "既定: なし"
    finally:
        translate_widget_tree(dlg, "zh")
        dlg.close()


def _assert_clear_buttons_centered(preset: str, theme_mode: str, acid_variant: str | None) -> None:
    app = _get_app()
    cfg = Appearance(preset=preset, theme_mode=theme_mode, frameless=False)
    dlg = SettingsDialog(probe_system(), ResourceLimits(), AIConfig(), appearance=cfg, acid_variant=acid_variant)
    if acid_variant in ("light", "dark"):
        dlg.setStyleSheet(acid_stylesheet(cfg, acid_variant))
    else:
        dlg.setStyleSheet(appearance_stylesheet(DARK_STYLESHEET, cfg))
    try:
        dlg.open_category("shortcuts")
        dlg.resize(940, 720)
        dlg.show()
        for _ in range(4):
            app.processEvents()

        checked = 0
        for aid in ("play_ctrl_space", "play_space", "loop"):
            editor = dlg._shortcut_key_edits[aid]
            le = editor.findChild(QtWidgets.QLineEdit)
            tb = editor.findChild(QtWidgets.QToolButton)
            assert le is not None and tb is not None, f"Missing QLineEdit/QToolButton on {aid}"
            le_h = le.rect().height()
            tb_geom = tb.geometry()
            assert le_h > 0 and tb_geom.height() > 0
            assert 0 <= tb_geom.top(), f"{preset}/{theme_mode} {aid} clear button clipped top: {tb_geom}"
            assert tb_geom.bottom() <= le.rect().bottom(), (
                f"{preset}/{theme_mode} {aid} clear button hits bottom: tb={tb_geom} vs le={le.rect()}"
            )
            le_cy = le_h / 2.0
            tb_cy = tb_geom.y() + tb_geom.height() / 2.0
            assert abs(tb_cy - le_cy) <= 1.5, (
                f"{preset}/{theme_mode} {aid} clear button off-center: tb_cy={tb_cy}, le_cy={le_cy}"
            )
            checked += 1
        assert checked == 3
    finally:
        dlg.close()


@pytest.mark.parametrize(
    ("preset", "theme_mode", "acid_variant"),
    [
        ("classic", "light", None),
        ("classic", "dark", None),
        ("acid_telemetry", "light", "light"),
        ("acid_telemetry", "dark", "dark"),
    ],
)
def test_shortcut_clear_button_vertically_centered_themes(
    preset: str, theme_mode: str, acid_variant: str | None
) -> None:
    _assert_clear_buttons_centered(preset, theme_mode, acid_variant)


def test_shortcut_clear_button_vertically_centered_at_125_scale() -> None:
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_SCALE_FACTOR"] = "1.25"
    code = (
        "from PySide6 import QtWidgets;"
        "from tests.test_shortcuts_settings_cleanup import _assert_clear_buttons_centered;"
        "_app = QtWidgets.QApplication([]);"
        "_assert_clear_buttons_centered('classic', 'light', None);"
        "_assert_clear_buttons_centered('acid_telemetry', 'light', 'light');"
        "_assert_clear_buttons_centered('acid_telemetry', 'dark', 'dark');"
        "print('OK_125')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert proc.returncode == 0, f"125% DPI subprocess failed:\n{proc.stdout}\n{proc.stderr}"
    assert "OK_125" in proc.stdout
