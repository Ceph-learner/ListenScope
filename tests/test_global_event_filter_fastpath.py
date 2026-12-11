"""Regression tests for global QApplication eventFilter fast paths and autouse Qt teardown."""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

import ui.help_badge as help_badge_mod
from ui.help_badge import HelpBadge, _get_popover, install_tooltip_guard
from ui.main_window import _TextInputGuard


def _get_app() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if isinstance(app, QtWidgets.QApplication):
        return app
    return QtWidgets.QApplication([])


class _SpyDynamicPropertyEvent(QtCore.QDynamicPropertyChangeEvent):
    """Dynamic property change event that records calls to .type()."""

    def __init__(self, name: bytes) -> None:
        super().__init__(QtCore.QByteArray(name))
        self.type_calls = 0

    def type(self) -> QtCore.QEvent.Type:  # type: ignore[override]
        self.type_calls += 1
        return super().type()


def test_text_input_guard_fast_path_skips_non_key_and_non_shortcut_events(monkeypatch) -> None:
    """Non-QKeyEvent events skip event.type() and QApplication.focusWidget() on _TextInputGuard."""
    app = _get_app()
    guard = _TextInputGuard()
    watched = QtWidgets.QWidget()
    line_edit = QtWidgets.QLineEdit(watched)

    focus_calls = 0

    def _spy_focus() -> QtWidgets.QWidget:
        nonlocal focus_calls
        focus_calls += 1
        return line_edit

    monkeypatch.setattr(QtWidgets.QApplication, "focusWidget", _spy_focus)

    spy_prop = _SpyDynamicPropertyEvent(b"acidTone")
    paint_ev = QtGui.QPaintEvent(QtCore.QRect(0, 0, 10, 10))
    timer_ev = QtCore.QTimerEvent(1)

    assert guard.eventFilter(watched, spy_prop) is False
    assert guard.eventFilter(watched, paint_ev) is False
    assert guard.eventFilter(watched, timer_ev) is False
    assert spy_prop.type_calls == 0
    assert focus_calls == 0

    # KeyPress is a QKeyEvent but not ShortcutOverride -> skips focusWidget()
    key_press = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress,
        QtCore.Qt.Key.Key_A,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    assert guard.eventFilter(watched, key_press) is False
    assert focus_calls == 0

    # Bare ShortcutOverride while QLineEdit is focused -> accepted and handled
    override_bare = QtGui.QKeyEvent(
        QtCore.QEvent.Type.ShortcutOverride,
        QtCore.Qt.Key.Key_1,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    override_bare.setAccepted(False)
    assert guard.eventFilter(watched, override_bare) is True
    assert override_bare.isAccepted() is True
    assert focus_calls == 1

    # Ctrl+1 passes through even while QLineEdit is focused
    override_ctrl = QtGui.QKeyEvent(
        QtCore.QEvent.Type.ShortcutOverride,
        QtCore.Qt.Key.Key_1,
        QtCore.Qt.KeyboardModifier.ControlModifier,
    )
    override_ctrl.setAccepted(False)
    assert guard.eventFilter(watched, override_ctrl) is False
    assert override_ctrl.isAccepted() is False
    assert focus_calls == 2

    app.processEvents()


def test_tooltip_guard_fast_path_skips_unrelated_events_and_preserves_behavior(monkeypatch) -> None:
    """_TooltipOnlyOnHelpBadgeFilter skips unrelated event classes before .type() or _is_qt_valid()."""
    app = _get_app()
    help_badge_mod.set_help_mode_enabled(True)
    host = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(host)
    badge = HelpBadge("Help", "Body", host)
    other_btn = QtWidgets.QPushButton("OK", host)
    layout.addWidget(badge)
    layout.addWidget(other_btn)
    host.show()
    host.activateWindow()
    app.processEvents()
    guard = install_tooltip_guard(host)

    pop = _get_popover()
    pop.hide()

    valid_calls = 0
    orig_is_valid = help_badge_mod._is_qt_valid

    def _spy_is_valid(obj: object) -> bool:
        nonlocal valid_calls
        valid_calls += 1
        return orig_is_valid(obj)

    monkeypatch.setattr(help_badge_mod, "_is_qt_valid", _spy_is_valid)

    # Non-tooltip/mouse/deactivate subclasses (QDynamicPropertyChangeEvent, QPaintEvent, QKeyEvent)
    # must return False at the class check without calling event.type() or _is_qt_valid().
    spy_prop = _SpyDynamicPropertyEvent(b"lsSuppressTip")
    paint_ev = QtGui.QPaintEvent(QtCore.QRect(0, 0, 12, 12))
    key_ev = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress,
        QtCore.Qt.Key.Key_Space,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    assert guard.eventFilter(other_btn, spy_prop) is False
    assert guard.eventFilter(other_btn, paint_ev) is False
    assert guard.eventFilter(other_btn, key_ev) is False
    assert spy_prop.type_calls == 0
    assert valid_calls == 0

    # Plain QEvent instances with unrelated event types return before _is_qt_valid().
    assert guard.eventFilter(other_btn, QtCore.QEvent(QtCore.QEvent.Type.LayoutRequest)) is False
    assert guard.eventFilter(other_btn, QtCore.QEvent(QtCore.QEvent.Type.UpdateRequest)) is False
    assert valid_calls == 0

    # ToolTip without lsSuppressTip passes through without touching _SHARED_POPOVER.
    help_ev = QtGui.QHelpEvent(
        QtCore.QEvent.Type.ToolTip,
        QtCore.QPoint(2, 2),
        QtCore.QPoint(20, 20),
    )
    assert guard.eventFilter(other_btn, help_ev) is False
    assert valid_calls == 0

    # ToolTip with lsSuppressTip=True calls QToolTip.hideText() and consumes the event.
    hidden_calls = 0
    monkeypatch.setattr(
        QtWidgets.QToolTip,
        "hideText",
        staticmethod(lambda: _inc_hidden()),
    )

    def _inc_hidden() -> None:
        nonlocal hidden_calls
        hidden_calls += 1

    other_btn.setProperty("lsSuppressTip", True)
    suppressed_ev = QtCore.QEvent(QtCore.QEvent.Type.ToolTip)
    suppressed_ev.setAccepted(False)
    assert guard.eventFilter(other_btn, suppressed_ev) is True
    assert suppressed_ev.isAccepted() is True
    assert hidden_calls == 1
    assert valid_calls == 0

    # When popover is visible: outside MouseButtonPress / WindowDeactivate hide it, clicking HelpBadge keeps it.
    pop.show_for(badge, "Help", "Body")
    app.processEvents()
    assert pop.isVisible() is True

    click_outside = QtGui.QMouseEvent(
        QtCore.QEvent.Type.MouseButtonPress,
        QtCore.QPointF(1.0, 1.0),
        QtCore.QPointF(1.0, 1.0),
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    assert guard.eventFilter(other_btn, click_outside) is False
    assert pop.isVisible() is False

    pop.show_for(badge, "Help", "Body")
    app.processEvents()
    assert pop.isVisible() is True
    assert guard.eventFilter(badge, click_outside) is False
    assert pop.isVisible() is True

    assert guard.eventFilter(host, QtCore.QEvent(QtCore.QEvent.Type.WindowDeactivate)) is False
    assert pop.isVisible() is False

    pop.show_for(badge, "Help", "Body")
    app.processEvents()
    assert pop.isVisible() is True
    assert guard.eventFilter(app, QtCore.QEvent(QtCore.QEvent.Type.ApplicationDeactivate)) is False
    assert pop.isVisible() is False


_LEAK_SENTINEL_OBJECT_NAME = "_ls_test_autouse_qt_teardown_sentinel_widget"
_LEAK_SENTINEL_CHILD_NAME = "_ls_test_autouse_qt_teardown_sentinel_child"


def test_autouse_qt_teardown_creates_unclosed_toplevel_widget() -> None:
    """Create and intentionally leak a top-level widget; autouse teardown must reap it afterwards."""
    _get_app()
    leaked = QtWidgets.QWidget()
    leaked.setObjectName(_LEAK_SENTINEL_OBJECT_NAME)
    child = QtWidgets.QPushButton("Leaked child", leaked)
    child.setObjectName(_LEAK_SENTINEL_CHILD_NAME)
    leaked.show()


def test_autouse_qt_teardown_reaped_previous_tests_toplevel_widget() -> None:
    """Verify no widgets from the previous test remain alive in QApplication.allWidgets()."""
    app = _get_app()
    names = {w.objectName() for w in app.allWidgets()}
    assert _LEAK_SENTINEL_OBJECT_NAME not in names
    assert _LEAK_SENTINEL_CHILD_NAME not in names
