"""Realtime chord runway (current/next) and optional guitar fingering diagram."""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from analysis.chord_runway import ChordRunwayModel, guitar_fingering_for_chord
from core.i18n import bind_tr, get_current_language, translate_text


class GuitarFingeringWidget(QtWidgets.QWidget):
    """Compact 6-string fretboard diagram for common open chords."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._pattern: list[tuple[int, int]] | None = None
        self.setMinimumSize(56, 62)
        self.setMaximumSize(70, 66)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_chord(self, chord: str) -> None:
        self._pattern = guitar_fingering_for_chord(chord)
        self.setVisible(self._pattern is not None)
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._pattern:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(4, 4, -4, -4)
        strings = 6
        fret_count = 4
        left = float(rect.left())
        top = float(rect.top())
        width = float(rect.width())
        height = float(rect.height())
        string_gap = width / float(strings - 1)
        fret_gap = height / float(fret_count)
        pen = QtGui.QPen(self.palette().color(QtGui.QPalette.ColorRole.WindowText), 1.0)
        p.setPen(pen)
        for s in range(strings):
            x = left + s * string_gap
            p.drawLine(QtCore.QPointF(x, top), QtCore.QPointF(x, top + height))
        for f in range(fret_count + 1):
            y = top + f * fret_gap
            p.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(left + width, y))
        dot_brush = self.palette().color(QtGui.QPalette.ColorRole.Highlight)
        text_pen = pen
        for string_num, fret in self._pattern:
            col = strings - int(string_num)
            x = left + col * string_gap
            if fret < 0:
                p.setPen(text_pen)
                p.drawText(QtCore.QRectF(x - 6, top - 2, 12, 12), QtCore.Qt.AlignmentFlag.AlignCenter, "×")
                continue
            if fret == 0:
                y = top - 6
                p.setBrush(QtGui.QBrush(dot_brush))
                p.setPen(QtCore.Qt.PenStyle.NoPen)
                p.drawEllipse(QtCore.QPointF(x, y), 3.5, 3.5)
            else:
                y = top + (fret - 0.5) * fret_gap
                p.setBrush(QtGui.QBrush(dot_brush))
                p.setPen(QtCore.Qt.PenStyle.NoPen)
                p.drawEllipse(QtCore.QPointF(x, y), 4.5, 4.5)
        p.end()


class ChordRunwayPanel(QtWidgets.QFrame):
    """Large current chord, dimmer next chord, optional fingering."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("acidCard", True)
        self.setProperty("accentRail", "primary")
        self._model = ChordRunwayModel()
        self._show_fingering = True

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(10, 2, 10, 2)
        lay.setSpacing(10)

        text_col = QtWidgets.QVBoxLayout()
        text_col.setSpacing(2)
        hdr = QtWidgets.QLabel()
        bind_tr(hdr, "chroma.runway_title")
        hdr.setObjectName("chromaCaption")
        self.current_lbl = QtWidgets.QLabel("-")
        self.current_lbl.setObjectName("chordRunwayCurrent")
        self.next_lbl = QtWidgets.QLabel("")
        self.next_lbl.setObjectName("chordRunwayNext")
        text_col.addWidget(hdr)
        text_col.addWidget(self.current_lbl)
        text_col.addWidget(self.next_lbl)
        text_col.addStretch(1)

        self.fingering = GuitarFingeringWidget(self)
        lay.addLayout(text_col, 1)
        lay.addWidget(self.fingering, 0, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)

        font = self.current_lbl.font()
        font.setPointSize(max(font.pointSize() + 5, 17))
        font.setBold(True)
        self.current_lbl.setFont(font)
        nf = self.next_lbl.font()
        nf.setPointSize(max(nf.pointSize() + 1, 11))
        self.next_lbl.setFont(nf)

    @property
    def runway_model(self) -> ChordRunwayModel:
        return self._model

    def set_show_fingering(self, enabled: bool) -> None:
        self._show_fingering = bool(enabled)
        self.fingering.setVisible(enabled and guitar_fingering_for_chord(self._model.current) is not None)

    def refresh(self, *, lang: str | None = None) -> None:
        lang = lang or get_current_language()
        cur = self._model.current
        nxt = self._model.next
        self.current_lbl.setText(translate_text(f"当前: {cur}", lang))
        if nxt:
            self.next_lbl.setText(translate_text(f"下一和弦: {nxt}", lang))
            self.next_lbl.setVisible(True)
        else:
            self.next_lbl.setText(translate_text("下一和弦: -", lang))
            self.next_lbl.setVisible(True)
        if self._show_fingering:
            self.fingering.set_chord(cur)
        else:
            self.fingering.setVisible(False)

    def update_runway(self, current: str, next_chord: str = "") -> None:
        self._model.update(current, next_chord)
        self.refresh()