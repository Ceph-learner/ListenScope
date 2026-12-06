"""Dismissible three-step first-run practice guide (local settings only)."""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from core.i18n import bind_tr, tr_key


class FirstRunCoachBanner(QtWidgets.QFrame):
    """Choose source → start capture → loop last 10 s."""

    dismissed = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("firstRunCoach")
        self.setProperty("acidCard", True)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        text_col = QtWidgets.QVBoxLayout()
        title = QtWidgets.QLabel()
        bind_tr(title, "coach.first_run_title")
        title.setObjectName("analysisEyebrow")
        text_col.addWidget(title)

        steps = QtWidgets.QLabel()
        bind_tr(steps, "coach.first_run_steps")
        steps.setWordWrap(True)
        steps.setObjectName("chromaCaption")
        text_col.addWidget(steps)
        layout.addLayout(text_col, 1)

        self._dismiss_btn = QtWidgets.QPushButton()
        bind_tr(self._dismiss_btn, "coach.first_run_dismiss")
        self._dismiss_btn.setObjectName("analysisAction")
        self._dismiss_btn.clicked.connect(self._on_dismiss)
        layout.addWidget(self._dismiss_btn)

        self._title_lbl = title
        self._steps_lbl = steps

    def _on_dismiss(self) -> None:
        self.dismissed.emit()
        self.hide()

    def refresh_i18n(self) -> None:
        self._title_lbl.setText(tr_key("coach.first_run_title"))
        self._steps_lbl.setText(tr_key("coach.first_run_steps"))
        self._dismiss_btn.setText(tr_key("coach.first_run_dismiss"))