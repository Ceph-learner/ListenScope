"""One-row piano keyboard driven by per-semitone energy (P3-UX-4)."""

from __future__ import annotations

from typing import Callable, Optional

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

_BLACK_PCS = (1, 3, 6, 8, 10)


def _is_black_pc(pc: int) -> bool:
    return pc in _BLACK_PCS


class PianoSpectrumKeyboard(QtWidgets.QWidget):
    """Compact multi-octave keyboard; *energies* length must match midi_hi - midi_lo + 1."""

    note_clicked = QtCore.Signal(int)

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        *,
        midi_lo: int = 48,
        midi_hi: int = 83,
        on_preview: Optional[Callable[[int], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._midi_lo = int(midi_lo)
        self._midi_hi = int(midi_hi)
        self._n_keys = self._midi_hi - self._midi_lo + 1
        self._energies = np.zeros(self._n_keys, dtype=np.float32)
        self._on_preview = on_preview
        self._white_fill = "#F8FAFC"
        self._white_border = "#94A3B8"
        self._black_fill = "#1E293B"
        self._black_border = "#0F172A"
        self._accent = "#00A878"
        self.setMinimumHeight(22)
        self.setMaximumHeight(28)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.setAccessibleName("频谱钢琴键盘")
        self.setToolTip("按当前频谱/色度能量高亮琴键；单击播放简短参考音。")
        self.setMouseTracking(True)

    def set_theme(
        self,
        *,
        white_fill: str,
        white_border: str,
        black_fill: str,
        black_border: str,
        accent: str,
    ) -> None:
        self._white_fill = white_fill
        self._white_border = white_border
        self._black_fill = black_fill
        self._black_border = black_border
        self._accent = accent
        self.update()

    def set_energies(self, energies: object) -> None:
        arr = np.asarray(energies, dtype=np.float32).reshape(-1)
        if arr.shape[0] != self._n_keys:
            return
        self._energies = np.clip(arr, 0.0, 1.0)
        self.update()

    def set_pitch_class_energies(self, chroma12: object) -> None:
        """Map 12-bin chroma onto each key by pitch class."""
        c = np.asarray(chroma12, dtype=np.float32).reshape(-1)
        if c.shape[0] != 12:
            return
        out = np.zeros(self._n_keys, dtype=np.float32)
        for i in range(self._n_keys):
            out[i] = float(c[(self._midi_lo + i) % 12])
        self.set_energies(out)

    def _key_rects(self) -> list[tuple[int, QtCore.QRectF, bool]]:
        w = float(max(1, self.width()))
        h = float(max(1, self.height()))
        white_count = sum(
            1 for m in range(self._midi_lo, self._midi_hi + 1) if not _is_black_pc(m % 12)
        )
        white_count = max(1, white_count)
        white_w = w / float(white_count)
        rects: list[tuple[int, QtCore.QRectF, bool]] = []
        white_pos: dict[int, float] = {}
        wi = 0
        for i, midi in enumerate(range(self._midi_lo, self._midi_hi + 1)):
            if _is_black_pc(midi % 12):
                continue
            x0 = wi * white_w
            white_pos[midi] = x0
            rects.append((i, QtCore.QRectF(x0, 0.0, max(1.0, white_w - 1.0), h), False))
            wi += 1
        for i, midi in enumerate(range(self._midi_lo, self._midi_hi + 1)):
            if not _is_black_pc(midi % 12):
                continue
            prev_white = midi - 1
            while prev_white >= self._midi_lo and _is_black_pc(prev_white % 12):
                prev_white -= 1
            if prev_white < self._midi_lo or prev_white not in white_pos:
                continue
            x0 = white_pos[prev_white] + white_w * 0.66
            bw = white_w * 0.58
            bh = h * 0.62
            rects.append((i, QtCore.QRectF(x0, 0.0, bw, bh), True))
        return rects

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # type: ignore[override]
        _ = event
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rects = self._key_rects()
        rects.sort(key=lambda t: (t[2], t[1].x()))
        for idx, rect, is_black in rects:
            e = float(self._energies[idx]) if idx < self._energies.shape[0] else 0.0
            base = QtGui.QColor(self._black_fill if is_black else self._white_fill)
            tint = QtGui.QColor(self._accent)
            mix = min(1.0, 0.15 + 0.85 * e)
            r = int(base.red() * (1 - mix) + tint.red() * mix)
            g = int(base.green() * (1 - mix) + tint.green() * mix)
            b = int(base.blue() * (1 - mix) + tint.blue() * mix)
            p.fillRect(rect, QtGui.QColor(r, g, b))
            p.setPen(QtGui.QColor(self._black_border if is_black else self._white_border))
            p.drawRect(rect)
        p.end()

    def _midi_at(self, pos: QtCore.QPoint) -> Optional[int]:
        x, y = float(pos.x()), float(pos.y())
        best: Optional[tuple[float, int]] = None
        for idx, rect, is_black in self._key_rects():
            if rect.contains(x, y):
                area = -1.0 if is_black else 0.0
                cand = (area, idx)
                if best is None or cand[0] < best[0]:
                    best = cand
        if best is None:
            return None
        return self._midi_lo + best[1]

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # type: ignore[override]
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        midi = self._midi_at(event.position().toPoint())
        if midi is None:
            return
        self.note_clicked.emit(int(midi))
        if self._on_preview is not None:
            self._on_preview(int(midi))