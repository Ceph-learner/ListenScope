"""Modal cheatsheet listing effective keyboard shortcuts (P3-UX-1)."""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from core.i18n import translate_widget_tree
from core.shortcut_bindings import SHORTCUT_ACTION_LABELS, effective_bindings, iter_actions_for_ui


class ShortcutCheatsheetDialog(QtWidgets.QDialog):
    def __init__(
        self,
        binding_overrides: dict[str, str] | None,
        *,
        language: str = "zh",
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("快捷键速查")
        self.setModal(True)
        self.resize(480, 520)
        self._language = language

        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel("快捷键速查")
        heading.setObjectName("settingsPageHeading")
        layout.addWidget(heading)
        hint = QtWidgets.QLabel("以下为当前生效的快捷键（含自定义覆盖）。")
        hint.setObjectName("settingsSubtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        table = QtWidgets.QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["功能", "按键"])
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        eff = effective_bindings(binding_overrides)
        rows = [(label, eff[action_id]) for action_id, label, _ in iter_actions_for_ui()]
        table.setRowCount(len(rows))
        for i, (label, seq) in enumerate(rows):
            label_item = QtWidgets.QTableWidgetItem(label)
            label_item.setData(QtCore.Qt.ItemDataRole.UserRole, SHORTCUT_ACTION_LABELS)
            seq_item = QtWidgets.QTableWidgetItem(QtGui.QKeySequence(seq).toString(QtGui.QKeySequence.SequenceFormat.NativeText))
            table.setItem(i, 0, label_item)
            table.setItem(i, 1, seq_item)
        layout.addWidget(table, 1)

        close_btn = QtWidgets.QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close_btn)
        layout.addLayout(row)

        translate_widget_tree(self, language)