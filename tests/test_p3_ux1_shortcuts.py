"""P3-UX-1: customizable keyboard shortcuts (Linux/offscreen)."""

from __future__ import annotations

import gc
import json
from pathlib import Path

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from core.appearance import Appearance
from core.config import AIConfig, ResourceLimits
from core.settings_store import PersistedSettings, load_settings, save_settings
from core.shortcut_bindings import (
    DEFAULT_SHORTCUT_BINDINGS,
    defaults_are_conflict_free,
    effective_bindings,
    find_binding_conflicts,
    overrides_for_persist,
    resolve_binding_overrides,
)
from core.system_probe import probe_system


@pytest.fixture(scope="module")
def qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _shortcut_keys(mw) -> set[str]:
    return {sc.key().toString() for sc in mw._managed_shortcuts}


def _luminance_rgb(r: int, g: int, b: int) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _regenerate_shortcut_settings_screenshots(qapp: QtWidgets.QApplication) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    from ui.settings_dialog import SettingsDialog

    out_dir = Path("docs/review/screens")
    out_dir.mkdir(parents=True, exist_ok=True)
    samples: dict[str, tuple[int, int, int]] = {}
    for theme_mode, variant, fname in (
        ("light", "light", "p3_ux1_shortcuts_light.png"),
        ("dark", "dark", "p3_ux1_shortcuts_dark.png"),
    ):
        app_cfg = Appearance(theme_mode=theme_mode)
        dlg = SettingsDialog(
            probe_system(),
            ResourceLimits(),
            AIConfig(),
            appearance=app_cfg,
            acid_variant=variant,
        )
        dlg.apply_skin(app_cfg, acid_variant=variant)
        dlg.focus_shortcuts()
        dlg.resize(920, 700)
        dlg.show()
        for _ in range(8):
            qapp.processEvents()
        pm = dlg.grab()
        if pm.width() > 960:
            pm = pm.scaledToWidth(920, QtGui.Qt.TransformationMode.SmoothTransformation)
        path = out_dir / fname
        pm.save(str(path), "PNG")
        img = QtGui.QImage(str(path))
        samples[fname] = (img.pixelColor(200, 300).red(), img.pixelColor(200, 300).green(), img.pixelColor(200, 300).blue())
        dlg.close()
        dlg.deleteLater()
    light_rgb = samples["p3_ux1_shortcuts_light.png"]
    dark_rgb = samples["p3_ux1_shortcuts_dark.png"]
    assert _luminance_rgb(*light_rgb) > 180, f"light screenshot too dark: {light_rgb}"
    assert _luminance_rgb(*dark_rgb) < 80, f"dark screenshot not dark: {dark_rgb}"
    return light_rgb, dark_rgb


def test_shortcut_settings_screenshots_light_and_dark(qapp: QtWidgets.QApplication) -> None:
    _regenerate_shortcut_settings_screenshots(qapp)


def test_default_bindings_include_p3_base_keys(qapp: QtWidgets.QApplication) -> None:
    from audio.playback import StemMixerEngine
    from ui.main_window import ListenScopeMainWindow

    mw = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=StemMixerEngine(),
    )
    try:
        eff = mw.effective_shortcut_bindings()
        for key in (
            "help_f1",
            "cheatsheet",
            "fullscreen",
            "bookmark_jump_1",
            "bookmark_jump_9",
        ):
            assert eff[key] == DEFAULT_SHORTCUT_BINDINGS[key]
        keys = _shortcut_keys(mw)
        assert "1" in keys
        assert "F1" in keys
        assert "F11" in keys
        assert defaults_are_conflict_free()
    finally:
        mw.close()
        mw.deleteLater()


def test_schema_version_2_roundtrip_shortcut_override(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    base = PersistedSettings(resource_limits=ResourceLimits(), ai_config=AIConfig())
    assert base.schema_version == 2
    base.shortcut_bindings = {"play_space": "P"}
    save_settings(base, path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 2
    assert payload.get("shortcut_bindings") == {"play_space": "P"}
    loaded = load_settings(path)
    assert loaded.schema_version == 2
    assert loaded.shortcut_bindings == {"play_space": "P"}
    assert effective_bindings(loaded.shortcut_bindings)["play_space"] == "P"


def test_missing_shortcut_field_loads_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    payload = {
        "schema_version": 2,
        "resource_limits": {},
        "ai_config": {},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.shortcut_bindings == {}
    assert effective_bindings(loaded.shortcut_bindings) == effective_bindings(None)


def test_conflict_persist_keeps_non_conflicting_only(tmp_path: Path) -> None:
    overrides = {"play_space": "P", "loop": "P"}
    assert find_binding_conflicts(effective_bindings(overrides))
    stored = overrides_for_persist(overrides)
    assert stored == {"play_space": "P"}
    assert not find_binding_conflicts(effective_bindings(stored))

    path = tmp_path / "settings.json"
    settings = PersistedSettings(
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        shortcut_bindings=overrides,
    )
    save_settings(settings, path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw.get("shortcut_bindings") == {"play_space": "P"}
    loaded = load_settings(path)
    assert loaded.shortcut_bindings == {"play_space": "P"}


def test_resolve_binding_overrides_swap_vacated_steal_and_collider() -> None:
    swap = resolve_binding_overrides({"play_space": "L", "loop": "K"})
    assert swap == {"play_space": "L", "loop": "K"}

    vacated = resolve_binding_overrides({"play_space": "P", "loop": "Space"})
    assert vacated == {"play_space": "P", "loop": "Space"}

    steal = resolve_binding_overrides({"play_space": "L"})
    assert steal == {}

    collider = resolve_binding_overrides({"play_space": "P", "loop": "P", "freeze": "Q"})
    assert collider == {"play_space": "P", "freeze": "Q"}


def test_settings_dialog_conflict_warning(qapp: QtWidgets.QApplication) -> None:
    from ui.settings_dialog import SettingsDialog

    dlg = SettingsDialog(probe_system(), ResourceLimits(), AIConfig(), shortcut_bindings={})
    try:
        dlg.focus_shortcuts()
        edits = dlg._shortcut_key_edits
        edits["play_space"].setKeySequence(QtGui.QKeySequence("P"))
        edits["loop"].setKeySequence(QtGui.QKeySequence("P"))
        dlg._refresh_shortcut_conflict_warning()
        assert "快捷键冲突" in dlg._shortcut_conflict_lbl.text()
        overrides, conflicts = dlg._collect_shortcut_bindings_for_save()
        assert conflicts
    finally:
        dlg.close()
        dlg.deleteLater()


def test_settings_dialog_on_accept_rejects_conflict(qapp: QtWidgets.QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    from ui.settings_dialog import SettingsDialog

    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: None)

    dlg = SettingsDialog(
        probe_system(),
        ResourceLimits(),
        AIConfig(),
        shortcut_bindings={"play_space": "P"},
    )
    try:
        dlg.focus_shortcuts()
        before = dict(dlg.updated_shortcut_bindings)
        dlg._shortcut_key_edits["play_space"].setKeySequence(QtGui.QKeySequence("P"))
        dlg._shortcut_key_edits["loop"].setKeySequence(QtGui.QKeySequence("P"))
        accepted: list[int] = []
        orig_accept = dlg.accept
        dlg.accept = lambda: accepted.append(1) or orig_accept()  # type: ignore[method-assign]
        dlg._on_accept()
        assert not accepted
        assert dlg.updated_shortcut_bindings == before
        assert dlg.result() != QtWidgets.QDialog.DialogCode.Accepted
    finally:
        dlg.close()
        dlg.deleteLater()


def test_text_input_focus_blocks_bookmark_digit_shortcut(qapp: QtWidgets.QApplication) -> None:
    from audio.playback import StemMixerEngine
    from ui.main_window import ListenScopeMainWindow

    mw = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=StemMixerEngine(),
    )
    try:
        mw.show()
        qapp.processEvents()
        mw.bookmark_label_edit.setFocus()
        qapp.processEvents()
        ev = QtGui.QKeyEvent(
            QtCore.QEvent.Type.ShortcutOverride,
            QtCore.Qt.Key.Key_1,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        assert qapp.sendEvent(mw, ev)
        assert ev.isAccepted()
    finally:
        mw.close()
        mw.deleteLater()


def test_bookmark_key_1_selects_first_combo_entry(qapp: QtWidgets.QApplication) -> None:
    from audio.playback import StemMixerEngine
    from ui.main_window import ListenScopeMainWindow

    mw = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=StemMixerEngine(),
    )
    try:
        selected: list[int] = []
        mw.ab_bookmark_select_requested.connect(lambda bid: selected.append(bid))
        mw.bookmark_combo.clear()
        mw.bookmark_combo.addItem("Intro", 101)
        mw.bookmark_combo.addItem("Chorus", 202)
        mw._jump_ab_bookmark_slot(1)
        assert mw.bookmark_combo.currentIndex() == 0
        assert selected == [101]
        mw.update_ab_bookmarks([])
        mw._jump_ab_bookmark_slot(1)
        assert selected == [101]
    finally:
        mw.close()
        mw.deleteLater()


def test_apply_shortcut_bindings_live_update(qapp: QtWidgets.QApplication) -> None:
    from audio.playback import StemMixerEngine
    from ui.main_window import ListenScopeMainWindow

    mw = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=StemMixerEngine(),
    )
    try:
        mw.apply_shortcut_bindings({"loop": "K"})
        keys = _shortcut_keys(mw)
        assert "K" in keys
        assert "L" not in keys
    finally:
        mw.close()
        mw.deleteLater()


def test_apply_shortcut_bindings_drops_later_conflict(qapp: QtWidgets.QApplication) -> None:
    from audio.playback import StemMixerEngine
    from ui.main_window import ListenScopeMainWindow

    mw = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=StemMixerEngine(),
    )
    try:
        mw.apply_shortcut_bindings({"play_space": "P", "loop": "P"})
        assert mw._shortcut_binding_overrides == {"play_space": "P"}
        assert mw.effective_shortcut_bindings()["loop"] == "L"
        assert "P" in _shortcut_keys(mw)
        assert "L" in _shortcut_keys(mw)
    finally:
        mw.close()
        mw.deleteLater()


def test_multiple_main_windows_share_single_text_input_guard_and_cleanup_on_close(
    qapp: QtWidgets.QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from audio.playback import StemMixerEngine
    from ui.main_window import ListenScopeMainWindow

    for w in list(qapp.topLevelWidgets()):
        if isinstance(w, ListenScopeMainWindow):
            w.prepare_for_shutdown()
            w.close()
            w.deleteLater()
    qapp.processEvents()
    gc.collect()
    qapp.processEvents()

    orig_install = qapp.installEventFilter
    orig_remove = qapp.removeEventFilter
    install_calls: list[QtCore.QObject] = []
    remove_calls: list[QtCore.QObject] = []
    active_filters: list[QtCore.QObject] = []

    def spy_install(obj: QtCore.QObject) -> None:
        if type(obj).__name__ == "_TextInputGuard":
            install_calls.append(obj)
            active_filters.append(obj)
        orig_install(obj)

    def spy_remove(obj: QtCore.QObject) -> None:
        if type(obj).__name__ == "_TextInputGuard":
            remove_calls.append(obj)
            while obj in active_filters:
                active_filters.remove(obj)
        orig_remove(obj)

    monkeypatch.setattr(qapp, "installEventFilter", spy_install)
    monkeypatch.setattr(qapp, "removeEventFilter", spy_remove)

    windows: list[ListenScopeMainWindow] = []
    try:
        for _ in range(3):
            mw = ListenScopeMainWindow(
                hardware_report=probe_system(),
                resource_limits=ResourceLimits(),
                ai_config=AIConfig(),
                mixer_engine=StemMixerEngine(),
            )
            windows.append(mw)
            mw.show()
        qapp.processEvents()

        assert len(install_calls) == 1
        assert len(active_filters) == 1
        assert windows[0]._text_input_guard is windows[1]._text_input_guard is windows[2]._text_input_guard

        windows[0].activateWindow()
        qapp.processEvents()
        windows[0].bookmark_label_edit.setFocus()
        qapp.processEvents()
        ev1 = QtGui.QKeyEvent(
            QtCore.QEvent.Type.ShortcutOverride,
            QtCore.Qt.Key.Key_1,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        ev1.setAccepted(False)
        assert qapp.sendEvent(windows[0], ev1)
        assert ev1.isAccepted()

        for mw in windows[:2]:
            mw.close()
            mw.deleteLater()
        qapp.processEvents()
        assert len(active_filters) == 1
        assert len(remove_calls) == 0

        windows[2].activateWindow()
        qapp.processEvents()
        windows[2].bookmark_label_edit.setFocus()
        qapp.processEvents()
        ev2 = QtGui.QKeyEvent(
            QtCore.QEvent.Type.ShortcutOverride,
            QtCore.Qt.Key.Key_1,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        ev2.setAccepted(False)
        assert qapp.sendEvent(windows[2], ev2)
        assert ev2.isAccepted()

        windows[2].close()
        windows[2].deleteLater()
        qapp.processEvents()
        assert len(remove_calls) == 1
        assert len(active_filters) == 0
    finally:
        for mw in windows:
            mw.prepare_for_shutdown()
            mw.close()
            mw.deleteLater()
        qapp.processEvents()
        gc.collect()
        qapp.processEvents()
