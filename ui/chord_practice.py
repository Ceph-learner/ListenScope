"""On-demand practice reference built from a frozen live-analysis snapshot."""

from __future__ import annotations

from collections.abc import Callable
from math import isfinite
from pathlib import Path
import re
from typing import Optional

from PySide6 import QtCore, QtWidgets

from analysis.chord_practice import (
    DEFAULT_BEATS_PER_CHORD,
    DEFAULT_PRACTICE_BPM,
    PRACTICE_KEYS,
    PracticeProgression,
    export_chord_progression_midi,
    practice_key,
    recommend_progressions,
    render_chord_progression_preview,
    sounding_chord_progression,
)
from analysis.chords import transpose_chord_symbol, transpose_key_label
from audio.drum_preview import DrumPreviewPlayer
from core.appearance import Appearance
from core.i18n import get_current_language, set_i18n_text, tr_key, tr_status, translate_widget_tree
from core.models import KeyEstimate
from core.paths import default_export_dir
from ui.acid_style import FramelessDialogChrome, TelemetryHeader, acid_stylesheet, get_acid_palette
from ui.appearance import detect_system_is_dark, set_widget_tone
from ui.help_badge import HelpBadge, install_focus_animations


class _PracticeTableDelegate(QtWidgets.QStyledItemDelegate):
    """Strip cell focus rect indentation on Row 0 and unify column alignment with headers."""

    def initStyleOption(self, option: QtWidgets.QStyleOptionViewItem, index: QtCore.QModelIndex) -> None:  # type: ignore[override]
        super().initStyleOption(option, index)
        option.state &= ~QtWidgets.QStyle.StateFlag.State_HasFocus
        if index.column() == 2:
            option.displayAlignment = QtCore.Qt.AlignmentFlag.AlignCenter
        else:
            option.displayAlignment = (
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
            )


class ChordPracticeDialog(QtWidgets.QDialog):
    def __init__(
        self,
        recent: list[str],
        estimate: KeyEstimate | None,
        transpose: int,
        parent=None,
        *,
        bpm: float = DEFAULT_PRACTICE_BPM,
        detected_bpm: float | None = None,
        preview_player: DrumPreviewPlayer | None = None,
        before_play: Callable[[], str | None] | None = None,
        acid_variant: Optional[str] = None,
        frameless: Optional[bool] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr_key('chord_practice.L65'))
        self.resize(760, 530)
        self.setMinimumSize(640, 440)
        parent_app: Optional[Appearance] = None
        if parent is not None:
            win = parent.window()
            if hasattr(win, "appearance") and isinstance(getattr(win, "appearance"), Appearance):
                parent_app = getattr(win, "appearance")
        want_frameless = (
            bool(frameless)
            if frameless is not None
            else (bool(parent_app.frameless) if parent_app is not None else True)
        )
        if parent is None and acid_variant in ("light", "dark"):
            self.setStyleSheet(acid_stylesheet(Appearance(frameless=want_frameless), acid_variant))

        self._raw_recent = tuple(recent)
        self._transpose = int(transpose)
        self._recent = tuple(transpose_chord_symbol(chord, self._transpose) for chord in recent)
        suggested = None
        if (
            estimate is not None
            and estimate.primary not in ("", "Unknown", "Insufficient")
            and estimate.stability in ("High", "Medium", "Low")
        ):
            suggested = practice_key(transpose_key_label(estimate.primary, self._transpose))

        self._estimated_key_selected = suggested is not None
        self._estimate_low_or_mod = bool(
            estimate is not None and (estimate.stability == "Low" or estimate.modulation_hint)
        )
        if suggested is None:
            suggested = "C major"
            self._default_fallback_selected = True
        else:
            self._default_fallback_selected = False
        self._insufficient_history = len(set(recent)) < 3
        self._items: list[PracticeProgression] = []
        self._player = preview_player if preview_player is not None else DrumPreviewPlayer(48000, 2)
        self._before_play = before_play
        self._preview_playing = False

        self._preview_timer = QtCore.QTimer(self)
        self._preview_timer.setInterval(50)
        self._preview_timer.timeout.connect(self._on_preview_tick)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._shell_frame = QtWidgets.QFrame(self)
        outer.addWidget(self._shell_frame)

        root = QtWidgets.QVBoxLayout(self._shell_frame)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # Zone 1: Frozen live-analysis snapshot reference (kept distinct from local practice templates)
        self._snapshot_card = QtWidgets.QFrame()
        self._snapshot_card.setObjectName("practiceCard")
        snap_layout = QtWidgets.QVBoxLayout(self._snapshot_card)
        snap_layout.setContentsMargins(12, 9, 12, 9)
        snap_layout.setSpacing(5)

        capo_badge = f"CAPO // {self._transpose:+d} ST" if self._transpose else "CONCERT // PITCH"
        self._snap_header = TelemetryHeader(
            "CHORD PRACTICE // SNAPSHOT",
            tr_key('chord_practice.L131'),
            badge_text=capo_badge,
        )
        self._chrome = FramelessDialogChrome(self, self._shell_frame, self._snap_header, resizable=True)
        if acid_variant in ("light", "dark"):
            pal = get_acid_palette(acid_variant)
            self._chrome.sync_colors(pal.text_secondary, "#FFFFFF")
        elif parent_app is not None:
            _, fg, _ = parent_app.effective_colors(system_is_dark=detect_system_is_dark())
            self._chrome.sync_colors(fg, "#FFFFFF")
        else:
            self._chrome.sync_colors("#334155", "#FFFFFF")
        self._chrome.apply_frameless(want_frameless)

        snap_note = QtWidgets.QLabel("SNAPSHOT_ONLY")
        snap_note.setObjectName("chromaCaption")
        self._snap_header.add_right_widget(snap_note)
        self._snap_header.add_right_widget(
            HelpBadge(
                tr_key("chord_practice.help.snapshot_title"),
                tr_key("chord_practice.help.snapshot_body"),
            )
        )
        self._snap_header.add_right_widget(self._chrome.close_btn)
        snap_layout.addWidget(self._snap_header)

        key_text = (
            tr_key(
                "chord_practice.key_with_stability",
                v0=estimate.primary,
                v1=tr_status(estimate.stability),
            )
            if estimate is not None and estimate.primary not in ("", "Unknown", "Insufficient")
            else tr_key('chord_practice.L165')
        )
        mod_text = tr_key('chord_practice.L167') if (estimate is not None and estimate.modulation_hint) else ""
        det_bpm_text = (
            tr_key('chord_practice.L169_j', v0=float(detected_bpm))
            if detected_bpm is not None and isfinite(float(detected_bpm)) and float(detected_bpm) > 0
            else ""
        )
        self._snapshot_key_lbl = QtWidgets.QLabel(
            tr_key("chord_practice.snapshot_key_heading", v0=key_text, v1=det_bpm_text, v2=mod_text)
        )
        self._snapshot_key_lbl.setObjectName("practiceMeta")
        self._snapshot_key_lbl.setWordWrap(True)
        snap_layout.addWidget(self._snapshot_key_lbl)

        recent_text = " → ".join(self._raw_recent[-8:]) if self._raw_recent else "-"
        capo_text = (
            tr_key("chord_practice.capo_offset", v0=self._transpose) if self._transpose else ""
        )
        self._snapshot_chords_lbl = QtWidgets.QLabel(tr_key('chord_practice.L180_j', v0=recent_text, v1=capo_text))
        self._snapshot_chords_lbl.setObjectName("chromaCaption")
        self._snapshot_chords_lbl.setWordWrap(True)
        snap_layout.addWidget(self._snapshot_chords_lbl)
        root.addWidget(self._snapshot_card)

        # Zone 2: Practice key, tempo, status & progressions table
        controls = QtWidgets.QHBoxLayout()
        controls.setSpacing(8)
        key_lbl = QtWidgets.QLabel(tr_key('chord_practice.L189'))
        self._key = QtWidgets.QComboBox()
        self._key.setMinimumWidth(155)
        self._key.addItem(tr_key('chord_practice.L192'), None)
        for key in PRACTICE_KEYS:
            label = key.replace(" major", tr_key("chord_practice.suffix_major")).replace(
                " minor", tr_key("chord_practice.suffix_minor")
            )
            self._key.addItem(label, key)
        self._key.setAccessibleName(tr_key('chord_practice.L195'))
        key_lbl.setBuddy(self._key)
        key_help = HelpBadge(
            tr_key("chord_practice.help.key_title"),
            tr_key("chord_practice.help.key_body"),
        )

        bpm_lbl = QtWidgets.QLabel(tr_key('chord_practice.L202'))
        self._bpm = QtWidgets.QDoubleSpinBox()
        self._bpm.setRange(30.0, 240.0)
        self._bpm.setDecimals(1)
        self._bpm.setSingleStep(1.0)
        self._bpm.setSuffix(" BPM")
        init_bpm = float(bpm) if isfinite(float(bpm)) else DEFAULT_PRACTICE_BPM
        self._bpm.setValue(max(30.0, min(240.0, init_bpm)))
        self._bpm.setMinimumWidth(112)
        self._bpm.setAccessibleName(tr_key('chord_practice.L211'))
        bpm_lbl.setBuddy(self._bpm)
        bpm_help = HelpBadge(
            tr_key("chord_practice.help.bpm_title"),
            tr_key("chord_practice.help.bpm_body"),
        )

        self._status = QtWidgets.QLabel()
        self._status.setObjectName("practicePill")
        self._status.setWordWrap(True)

        controls.addWidget(key_lbl)
        controls.addWidget(self._key)
        controls.addWidget(key_help)
        controls.addWidget(bpm_lbl)
        controls.addWidget(self._bpm)
        controls.addWidget(bpm_help)
        controls.addWidget(self._status, 1)
        root.addLayout(controls)

        self._results = QtWidgets.QTableWidget(0, 3)
        self._results.setObjectName("practiceTable")
        self._results.setAccessibleName(tr_key('chord_practice.L234'))
        self._results.setItemDelegate(_PracticeTableDelegate(self._results))
        self._results.setWordWrap(False)
        chords_col_title = tr_key('chord_practice.L237') if self._transpose else tr_key('chord_practice.L237')
        self._results.setHorizontalHeaderLabels([tr_key('chord_practice.L238'), chords_col_title, tr_key('chord_practice.L238')])
        for col, align in (
            (0, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter),
            (1, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter),
            (2, QtCore.Qt.AlignmentFlag.AlignCenter),
        ):
            hdr_item = self._results.horizontalHeaderItem(col)
            if hdr_item is not None:
                hdr_item.setTextAlignment(align)
        header = self._results.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self._results.verticalHeader().hide()
        self._results.verticalHeader().setDefaultSectionSize(32)
        self._results.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._results.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self._results.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self._results.setAlternatingRowColors(True)
        self._results.setShowGrid(True)
        self._results.setMinimumHeight(204)
        root.addWidget(self._results, 1)

        # Zone 3: Pitch/Tempo convention Strip + Feedback + Footer Actions
        self._convention_lbl = QtWidgets.QLabel()
        self._convention_lbl.setObjectName("practiceConvention")
        self._convention_lbl.setWordWrap(True)
        root.addWidget(self._convention_lbl)

        self._feedback_lbl = QtWidgets.QLabel(tr_key('chord_practice.L267'))
        self._feedback_lbl.setObjectName("practiceFeedback")
        self._feedback_lbl.setProperty("tone", "info")
        self._feedback_lbl.setWordWrap(True)
        root.addWidget(self._feedback_lbl)

        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(8)
        self._preview_btn = QtWidgets.QPushButton(tr_key('chord_practice.L275'))
        self._preview_btn.setAutoDefault(False)
        self._preview_btn.clicked.connect(self._on_preview_clicked)

        self._export_midi_btn = QtWidgets.QPushButton(tr_key('chord_practice.L279'))
        self._export_midi_btn.setObjectName("acidPrimaryBtn")
        self._export_midi_btn.setAutoDefault(False)
        self._export_midi_btn.clicked.connect(self._on_export_midi_clicked)
        midi_help = HelpBadge(
            tr_key("chord_practice.help.midi_title"),
            tr_key("chord_practice.help.midi_body"),
        )

        self._close_btn = QtWidgets.QPushButton(tr_key('main.toggle.off_word'))
        self._close_btn.setAutoDefault(False)
        self._close_btn.clicked.connect(self.close)

        footer.addWidget(self._preview_btn)
        footer.addWidget(self._export_midi_btn)
        footer.addWidget(midi_help)
        footer.addStretch(1)
        footer.addWidget(self._close_btn)
        root.addLayout(footer)

        if suggested:
            self._key.setCurrentIndex(self._key.findData(suggested))
        self._key.activated.connect(self._on_key_selected)
        self._key.currentIndexChanged.connect(self._refresh)
        self._bpm.valueChanged.connect(self._on_tempo_changed)
        self._results.currentCellChanged.connect(self._on_selection_changed)
        self.finished.connect(self._on_dialog_finished)
        self._refresh()
        install_focus_animations(self)
        translate_widget_tree(self, get_current_language())

    def _set_feedback(self, text: str, tone: str = "info") -> None:
        set_i18n_text(self._feedback_lbl, text)
        set_widget_tone(self._feedback_lbl, tone)

    def tempo_bpm(self) -> float:
        return float(self._bpm.value())

    def selected_progression(self) -> PracticeProgression | None:
        if not self._items:
            return None
        row = self._results.currentRow()
        if row < 0 or row >= len(self._items):
            row = 0
        return self._items[row]

    def sounding_chords(self, progression: PracticeProgression | None = None) -> tuple[str, ...]:
        item = progression if progression is not None else self.selected_progression()
        if item is None:
            return ()
        return sounding_chord_progression(item.chords, self._transpose)

    def _on_key_selected(self) -> None:
        self._estimated_key_selected = False
        self._default_fallback_selected = False
        self._refresh()

    def _on_tempo_changed(self) -> None:
        self._update_convention_label()

    def _on_selection_changed(self, _row: int, _col: int, _prev_row: int, _prev_col: int) -> None:
        if _row != _prev_row:
            self.stop_preview()
        self._update_convention_label()

    def _refresh(self) -> None:
        self.stop_preview()
        key = self._key.currentData()
        if key is None:
            reason = tr_key('chord_practice.L348') if self._insufficient_history else tr_key('chord_practice.L348')
            self._status.setText(tr_key('chord_practice.RJ354', v0=reason))
            self._items = []
            self._results.setRowCount(0)
            self._update_convention_label()
            return

        items = recommend_progressions(key, self._recent)
        self._items = items
        if self._default_fallback_selected:
            basis = tr_key('chord_practice.L358')
        elif self._estimated_key_selected:
            if self._estimate_low_or_mod:
                basis = tr_key('chord_practice.L361')
            else:
                basis = tr_key('chord_practice.L363')
        else:
            basis = tr_key('chord_practice.L365')
        if self._transpose:
            basis += tr_key('chord_practice.RJ372', v0=self._transpose)
        self._status.setText(basis)

        self._results.blockSignals(True)
        self._results.setRowCount(len(items))
        for row, item in enumerate(items):
            match = tr_key('chord_practice.RJ378', v0=item.matched_steps) if item.matched_steps else tr_key('chord_practice.L373')
            for column, text in enumerate((" → ".join(item.degrees), " → ".join(item.chords), match)):
                cell = QtWidgets.QTableWidgetItem(text)
                if column == 2:
                    cell.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                else:
                    cell.setTextAlignment(
                        QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
                    )
                self._results.setItem(row, column, cell)
        if items:
            self._results.selectRow(0)
        self._results.blockSignals(False)
        self._update_convention_label()

    def _update_convention_label(self) -> None:
        item = self.selected_progression()
        has_selection = item is not None
        self._preview_btn.setEnabled(has_selection)
        self._export_midi_btn.setEnabled(has_selection)
        if item is None:
            self._convention_lbl.setText(tr_key('chord_practice.L394'))
            return

        bpm = self.tempo_bpm()
        displayed = " → ".join(item.chords)
        sounding = " → ".join(self.sounding_chords(item))
        if self._transpose:
            self._convention_lbl.setText(
                tr_key(
                    "chord_practice.RJ407",
                    v0=displayed,
                    v1=sounding,
                    v2=bpm,
                    v3=DEFAULT_BEATS_PER_CHORD,
                )
            )
        else:
            self._convention_lbl.setText(
                tr_key('chord_practice.RJ412', v0=sounding, v1=bpm, v2=DEFAULT_BEATS_PER_CHORD)
            )

    def _suggest_midi_filename(self, item: PracticeProgression) -> str:
        key_val = str(self._key.currentData() or "practice").replace(" ", "_")
        chords_slug = "-".join(self.sounding_chords(item))
        raw = f"listenscope_{key_val}_{chords_slug}".replace("#", "sharp")
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_") or "listenscope_chord_practice"
        return f"{cleaned}.mid"

    def _on_export_midi_clicked(self) -> None:
        item = self.selected_progression()
        if item is None:
            return
        sounding = self.sounding_chords(item)
        bpm = self.tempo_bpm()
        selected_key = str(self._key.currentData() or "")
        sounding_key = (
            transpose_key_label(selected_key, -self._transpose)
            if (selected_key and self._transpose != 0)
            else selected_key
        ) or None
        default_path = default_export_dir() / self._suggest_midi_filename(item)
        selected, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            tr_key('chord_practice.L432'),
            str(default_path),
            tr_key('chord_practice.L434'),
        )
        if not selected:
            self._set_feedback(tr_key('chord_practice.L437'), "info")
            return
        destination = Path(selected)
        if not destination.suffix:
            destination = destination.with_suffix(".mid")
        try:
            count = export_chord_progression_midi(
                sounding,
                destination,
                bpm=bpm,
                beats_per_chord=DEFAULT_BEATS_PER_CHORD,
                key_signature=sounding_key,
            )
        except (OSError, ValueError) as exc:
            self._set_feedback(tr_key('chord_practice.RJ456', v0=exc), "error")
            return
        self._set_feedback(
            tr_key('chord_practice.RJ459', v0=count, v1=' → '.join(sounding), v2=bpm, v3=destination.name),
            "ok",
        )

    def _on_preview_clicked(self) -> None:
        if self._preview_playing:
            if self.stop_preview():
                self._set_feedback(tr_key('chord_practice.L461'), "info")
            return
        item = self.selected_progression()
        if item is None:
            return
        if self._before_play is not None:
            blocked_reason = self._before_play()
            if blocked_reason:
                self._set_feedback(blocked_reason, "error")
                return
        sounding = self.sounding_chords(item)
        bpm = self.tempo_bpm()
        try:
            pcm = render_chord_progression_preview(
                sounding,
                self._player.sample_rate,
                bpm=bpm,
                beats_per_chord=DEFAULT_BEATS_PER_CHORD,
            )
        except ValueError as exc:
            self._set_feedback(tr_key('chord_practice.RJ486', v0=exc), "error")
            return
        if not pcm.size:
            return
        try:
            self._player.play(pcm)
        except Exception as exc:
            self.stop_preview()
            self._set_feedback(tr_key('chord_practice.RJ494', v0=exc), "error")
            return
        self._preview_playing = True
        self._preview_btn.setText(tr_key('chord_practice.L492'))
        self._preview_timer.start()
        self._set_feedback(tr_key('chord_practice.RJ499', v0=' → '.join(sounding), v1=bpm), "ok")

    def _on_preview_tick(self) -> None:
        if not self._preview_playing:
            self._preview_timer.stop()
            return
        if self._player.close_if_finished() or self._player._stream is None:
            self.sync_preview_stopped(natural=True)

    def sync_preview_stopped(self, *, natural: bool = False) -> None:
        self._preview_timer.stop()
        was_playing = self._preview_playing
        self._preview_playing = False
        self._preview_btn.setText(tr_key('chord_practice.L507'))
        if was_playing:
            self._set_feedback(tr_key('chord_practice.L509') if natural else tr_key('chord_practice.L509'), "info")

    def stop_preview(self) -> bool:
        self._preview_timer.stop()
        stopped = self._player.stop()
        was_playing = self._preview_playing
        self._preview_playing = False
        self._preview_btn.setText(tr_key('chord_practice.L516'))
        return bool(stopped or was_playing)

    def _on_dialog_finished(self, _result: int) -> None:
        self.stop_preview()

    def _teardown_ui_helpers(self) -> None:
        self.stop_preview()
        if hasattr(self, "_chrome"):
            self._chrome.teardown()
        anim = getattr(self, "_focus_ring_animator", None)
        if anim is not None and hasattr(anim, "teardown"):
            anim.teardown()

    def done(self, result: int) -> None:  # type: ignore[override]
        self._teardown_ui_helpers()
        super().done(result)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._teardown_ui_helpers()
        super().closeEvent(event)
