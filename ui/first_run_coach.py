"""Dismissible three-step first-run practice guide (local settings only)."""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from core.i18n import get_current_language, translate_text, tr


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
        title = QtWidgets.QLabel(
            tr("首次练习引导", "First-Run Practice Guide", "첫 연습 안내", "初回練習ガイド")
        )
        title.setObjectName("analysisEyebrow")
        text_col.addWidget(title)

        steps = QtWidgets.QLabel(
            translate_text("① 选择音源　② 开始捕获　③ 框选最近 10 秒循环", get_current_language())
        )
        steps.setWordWrap(True)
        steps.setObjectName("chromaCaption")
        text_col.addWidget(steps)
        layout.addLayout(text_col, 1)

        self._dismiss_btn = QtWidgets.QPushButton(
            tr("知道了，不再显示", "Got it — don’t show again", "알겠습니다. 다시 표시 안 함", "了解しました（再表示しない）")
        )
        self._dismiss_btn.setObjectName("analysisAction")
        self._dismiss_btn.clicked.connect(self._on_dismiss)
        layout.addWidget(self._dismiss_btn)

        self._title_lbl = title
        self._steps_lbl = steps

    def _on_dismiss(self) -> None:
        self.dismissed.emit()
        self.hide()

    def refresh_i18n(self) -> None:
        lang = get_current_language()
        self._title_lbl.setText(
            tr("首次练习引导", "First-Run Practice Guide", "첫 연습 안내", "初回練習ガイド", lang=lang)
        )
        self._steps_lbl.setText(
            translate_text(
                "① 选择音源　② 开始捕获　③ 框选最近 10 秒循环",
                lang,
            )
        )
        self._dismiss_btn.setText(
            tr("知道了，不再显示", "Got it — don’t show again", "알겠습니다. 다시 표시 안 함", "了解しました（再表示しない）", lang=lang)
        )