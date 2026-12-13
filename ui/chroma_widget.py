"""PyQtGraph 12-bin chroma, chord candidate, Krumhansl-Schmuckler key, BPM, and pitch display."""

from __future__ import annotations

from collections.abc import Callable
import logging
import math
from pathlib import Path
from typing import Optional
import weakref

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from analysis.chord_runway import CHORD_HISTORY_MAX, ChordProgressionHistory, KeyLockState
from analysis.chords import (
    chord_follow_feedback_color,
    chord_follow_target_template,
    chord_scale_degree,
    chroma_template_correlation,
    spell_chord_tones,
    transpose_chord_symbol,
    transpose_key_label,
    transpose_note_name,
)
from analysis.chroma import PITCH_CLASSES
from audio.drum_preview import DrumPreviewPlayer
from audio.metronome import TapTempoTracker
from core.i18n import bind_tr, get_current_language, set_i18n_text, tr, tr_key, tr_status, translate_text
from core.models import AnalysisSnapshot, TempoEstimate
from ui.appearance import apply_plot_appearance, set_widget_tone
from ui.chord_practice import ChordPracticeDialog
from ui.frame_clock import Ballistics
from ui.chord_runway_panel import ChordRunwayPanel
from ui.help_badge import HelpBadge
from ui.piano_keyboard import PianoSpectrumKeyboard
from ui.acid_style import (
    AcidGraphicOverlay,
    AcidSplitter,
    DotMatrixWidget,
    ElidedLabel,
    MarqueeLabel,
    TelemetryHeader,
    acid_colormap_lut,
    apply_acid_plot_theme,
    get_acid_palette,
)

logger = logging.getLogger(__name__)


TRANSPOSE_PRESETS: list[tuple[str, int]] = [
    (tr_key("chroma.concert_pitch_0"), 0),
    (tr_key("chroma.capo_1_1_st_shape"), -1),
    (tr_key("chroma.capo_2_2_st_shape"), -2),
    (tr_key("chroma.capo_3_3_st_shape"), -3),
    (tr_key("chroma.capo_4_4_st_shape"), -4),
    (tr_key("chroma.capo_5_5_st_shape"), -5),
    (tr_key("chroma.capo_6_6_st_shape"), -6),
    (tr_key("chroma.capo_7_7_st_shape"), -7),
    (tr_key("chroma.half_step_down_eb_1"), 1),
    (tr_key("chroma.bb_instrument_2_trumpet_clarinet"), 2),
    (tr_key("chroma.f_horn_7"), 7),
    (tr_key("chroma.eb_instrument_9_alto_sax"), 9),
]

from analysis.chords import format_key_display as _format_key_display


def _safe_finite_float(val: object, default: float = 0.0) -> float:
    """Convert numeric estimate field to finite float, falling back cleanly on None/NaN/Inf."""
    if val is None:
        return default
    try:
        out = float(val)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _safe_text(val: object, default: str) -> str:
    """Normalize optional label strings so None or blank values never render as 'None'."""
    if val is None:
        return default
    text = str(val).strip()
    return text if text else default


class TuningCentsBar(QtWidgets.QWidget):
    """Lightweight horizontal -50c..+50c pitch-accuracy needle indicator with smooth glide animation."""

    COLOR_IN_TUNE = "#007A57"
    COLOR_SLIGHT = "#D97706"
    COLOR_OFF = "#EF4444"
    COLOR_IDLE = "#64748B"
    STROBE_IN_TUNE_HALF_BAND_CENTS = 5.0
    STROBE_STRIPE_PERIOD = 5.0

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._has_signal: bool = False
        self._cents: float = 0.0
        self._display_cents: float = 0.0
        self._strobe_mode: bool = False
        self._strobe_shift: float = 0.0
        self._zone: str = "idle"
        self._track_bg: str = "#E2E8F0"
        self._track_border: str = "#CBD5E1"
        self._center_tick: str = "#334155"
        self._color_in_tune: str = self.COLOR_IN_TUNE
        self._color_slight: str = self.COLOR_SLIGHT
        self._color_off: str = self.COLOR_OFF
        self._color_idle: str = self.COLOR_IDLE

        self._needle_anim = QtCore.QVariantAnimation(self)
        self._needle_anim.setDuration(90)
        self._needle_anim.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
        self._needle_anim.valueChanged.connect(self._on_anim_value)

        self._hold_timer = QtCore.QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._on_hold_timeout)

        self.setMinimumHeight(max(18, int(self.fontMetrics().height() * 1.2)))
        self.setMinimumWidth(140)

    def _on_hold_timeout(self) -> None:
        self._needle_anim.stop()
        self._has_signal = False
        self._zone = "idle"
        self._cents = 0.0
        self._display_cents = 0.0
        self.update()

    def _on_anim_value(self, value: object) -> None:
        try:
            self._display_cents = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return
        self.update()

    @staticmethod
    def stripe_origins(
        track_left: float,
        track_right: float,
        shift: float,
        *,
        period: float | None = None,
        stripe_step: float | None = None,
    ) -> list[float]:
        """Left edges of strobe stripes visible on [track_left, track_right] (continuous across shift wrap)."""
        period = float(period if period is not None else TuningCentsBar.STROBE_STRIPE_PERIOD)
        stripe_step = float(stripe_step if stripe_step is not None else period)
        if period <= 0.0 or stripe_step <= 0.0:
            return []
        if not math.isfinite(shift):
            shift = 0.0
        shift = math.fmod(float(shift), period)
        if shift < 0.0:
            shift += period
        bar_w = period * 0.45
        x0 = float(track_left) + shift - period
        origins: list[float] = []
        while x0 < float(track_right) + stripe_step:
            if x0 + bar_w > float(track_left) and x0 < float(track_right):
                origins.append(x0)
            x0 += stripe_step
        return origins

    @staticmethod
    def strobe_scroll_direction(
        cents: float,
        *,
        deadzone: float = STROBE_IN_TUNE_HALF_BAND_CENTS,
    ) -> int:
        """Return -1 (flat/left), 0 (in-tune), +1 (sharp/right) for strobe scrolling."""
        if not math.isfinite(cents):
            return 0
        if abs(cents) <= float(deadzone):
            return 0
        return -1 if cents < 0.0 else 1

    @property
    def strobe_mode(self) -> bool:
        return self._strobe_mode

    def set_strobe_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._strobe_mode == enabled:
            return
        self._strobe_mode = enabled
        if not enabled:
            self._strobe_shift = 0.0
        self.update()

    @property
    def strobe_shift(self) -> float:
        return float(self._strobe_shift)

    def advance_frame(self, dt: float) -> None:
        """Interpolate needle position on FrameClock ticks."""
        if self._strobe_mode and self._has_signal:
            scroll = self.strobe_scroll_direction(self._cents)
            if scroll != 0:
                period = float(self.STROBE_STRIPE_PERIOD)
                delta = scroll * 72.0 * max(0.001, float(dt))
                self._strobe_shift = math.fmod(self._strobe_shift + delta, period)
                if self._strobe_shift < 0.0:
                    self._strobe_shift += period
                self.update()
        diff = self._cents - self._display_cents
        if abs(diff) <= 0.05:
            if self._display_cents != self._cents:
                self._display_cents = self._cents
                self.update()
            return
        alpha = 1.0 - math.exp(-max(0.001, float(dt)) / 0.045)
        self._display_cents += diff * alpha
        self.update()

    def set_theme_colors(
        self,
        *,
        track_bg: str,
        track_border: str,
        center_tick: str,
        in_tune: str = "#007A57",
        slight: str = "#D97706",
        off: str = "#EF4444",
        idle: str = "#64748B",
    ) -> None:
        self._track_bg = track_bg
        self._track_border = track_border
        self._center_tick = center_tick
        self._color_in_tune = in_tune
        self._color_slight = slight
        self._color_off = off
        self._color_idle = idle
        self.update()

    @property
    def has_signal(self) -> bool:
        return self._has_signal

    @property
    def cents_offset(self) -> float:
        return self._cents

    def _update_zone(self, abs_cents: float) -> str:
        # Hysteresis: in <= 5c (exit > 7c), slight <= 20c (exit > 22c)
        if self._zone == "in":
            if abs_cents <= 7.0:
                return "in"
        elif abs_cents <= 5.0:
            return "in"
        if self._zone == "slight" and abs_cents < 21.5:
            return "slight"
        if abs_cents <= 20.0:
            return "slight"
        return "off"

    @property
    def zone_color(self) -> str:
        if not self._has_signal:
            return self._color_idle
        if self._zone == "in":
            return self._color_in_tune
        if self._zone == "slight":
            return self._color_slight
        return self._color_off

    def set_pitch(self, frequency_hz: float | None, cents_offset: float = 0.0) -> None:
        if frequency_hz is None:
            if not self._has_signal and self._cents == 0.0:
                return
            self._has_signal = False
            self._zone = "idle"
            self._cents = 0.0
            if self.isVisible() and not self._hold_timer.isActive():
                self._hold_timer.start(350)
            else:
                self._on_hold_timeout()
            return
        freq = float(frequency_hz)
        if not math.isfinite(freq) or freq <= 0.0:
            if not self._has_signal and self._cents == 0.0:
                return
            self._has_signal = False
            self._zone = "idle"
            self._cents = 0.0
            if self.isVisible() and not self._hold_timer.isActive():
                self._hold_timer.start(350)
            else:
                self._on_hold_timeout()
            return
        self._hold_timer.stop()
        cents = float(cents_offset)
        if not math.isfinite(cents):
            cents = 0.0
        clamped = max(-50.0, min(50.0, cents))
        was_signal = self._has_signal
        self._has_signal = True
        self._cents = clamped
        self._zone = self._update_zone(abs(clamped))
        # Smooth exponential target update without blocking unit tests
        alpha = 0.45
        target = clamped if (not was_signal or not self.isVisible()) else (
            self._display_cents + alpha * (clamped - self._display_cents)
        )
        if not was_signal or not self.isVisible() or abs(target - self._display_cents) < 0.4:
            self._needle_anim.stop()
            self._display_cents = target
            self.update()
        else:
            self._needle_anim.stop()
            self._needle_anim.setStartValue(self._display_cents)
            self._needle_anim.setEndValue(target)
            self._needle_anim.start()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # type: ignore[override]
        super().paintEvent(event)
        rect = self.rect()
        if rect.width() <= 6 or rect.height() <= 4:
            return

        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)

        pad = 6
        track = QtCore.QRectF(pad, 3.0, max(1.0, rect.width() - 2 * pad), max(4.0, rect.height() - 6.0))
        p.setPen(QtGui.QPen(QtGui.QColor(self._track_border), 1.0))
        p.setBrush(QtGui.QColor(self._track_bg))
        p.drawRoundedRect(track, 3.0, 3.0)

        if self._strobe_mode and self._has_signal:
            stripe_w = float(self.STROBE_STRIPE_PERIOD)
            col = QtGui.QColor(self.zone_color)
            col.setAlpha(72)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(col)
            for x0 in self.stripe_origins(track.left(), track.right(), self._strobe_shift):
                p.drawRect(
                    QtCore.QRectF(x0, track.top() + 1.0, stripe_w * 0.45, max(2.0, track.height() - 2.0))
                )

        # Center ±5 cents green zone (10% of -50..+50 range)
        band_w = track.width() * 0.10
        center_x = track.center().x()
        band_rect = QtCore.QRectF(center_x - band_w * 0.5, track.top() + 1.0, band_w, max(2.0, track.height() - 2.0))
        in_tune_col = QtGui.QColor(self._color_in_tune)
        in_tune_col.setAlpha(44)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(in_tune_col)
        p.drawRect(band_rect)

        # Center 0c tick
        p.setPen(QtGui.QPen(QtGui.QColor(self._center_tick), 1.0))
        p.drawLine(QtCore.QPointF(center_x, track.top() + 1.0), QtCore.QPointF(center_x, track.bottom() - 1.0))

        if self._has_signal:
            p.setPen(QtGui.QColor(self.zone_color))
            f = p.font()
            f.setPointSize(max(7, f.pointSize() - 1))
            p.setFont(f)
            p.drawText(track.adjusted(4, 0, -4, 0), QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter, f"{self._cents:+.1f}c")

        if self._has_signal:
            ratio = (self._display_cents + 50.0) / 100.0
            nx = track.left() + ratio * track.width()
            col = QtGui.QColor(self.zone_color)
            p.setPen(QtGui.QPen(col, 1.0))
            p.setBrush(col)
            needle = QtCore.QRectF(nx - 2.0, track.top() + 1.0, 4.0, max(2.0, track.height() - 2.0))
            p.drawRoundedRect(needle, 1.0, 1.0)

        p.end()


class MetronomeBeatLights(QtWidgets.QWidget):
    """N-lamp row for beats-per-bar: accent on downbeat, muted siblings; one lamp lit when metronome runs."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._beats_per_bar: int = 4
        self._current_beat: int | None = None
        self._active: bool = False
        self._accent = QtGui.QColor("#F5A623")
        self._muted = QtGui.QColor("#64748B")
        self._dim = QtGui.QColor("#CBD5E1")
        self._lit_fill = QtGui.QColor("#F5A623")
        bind_tr(self, "chroma.beat_lights_tip", setter="setToolTip")
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_beats_per_bar(self, beats: int) -> None:
        self._beats_per_bar = max(1, min(12, int(beats)))
        self.updateGeometry()
        self.update()

    def set_metronome_state(self, *, active: bool, current_beat: int | None) -> None:
        self._active = bool(active)
        self._current_beat = current_beat if active and current_beat is not None else None
        self.update()

    def set_theme_colors(
        self,
        *,
        accent: str,
        muted: str,
        dim: str,
        lit_fill: str,
    ) -> None:
        self._accent = QtGui.QColor(accent)
        self._muted = QtGui.QColor(muted)
        self._dim = QtGui.QColor(dim)
        self._lit_fill = QtGui.QColor(lit_fill)
        self.update()

    def sizeHint(self) -> QtCore.QSize:
        n = max(1, self._beats_per_bar)
        gap = 4
        d = max(10, self.fontMetrics().height())
        return QtCore.QSize(n * d + max(0, n - 1) * gap, d + 2)

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        n = max(1, self._beats_per_bar)
        gap = 4
        d = max(10, min(self.height() - 2, (self.width() - gap * (n - 1)) // n if n else 10))
        y = (self.height() - d) / 2.0
        for i in range(n):
            x = i * (d + gap)
            base = self._accent if i == 0 else self._muted
            if not self._active:
                fill = self._dim
                border = self._dim.darker(115)
            else:
                is_lit = self._current_beat is not None and i == int(self._current_beat)
                fill = self._lit_fill if is_lit else base
                border = fill.darker(120)
            p.setPen(QtGui.QPen(border, 1.0))
            p.setBrush(fill)
            p.drawEllipse(QtCore.QRectF(x, y, float(d), float(d)))
        p.end()


class ChromaAndHarmonyWidget(QtWidgets.QWidget):
    """Displays 12-bin chroma, chord candidates, bounded transition strip, key candidates, BPM, and pitch readout."""

    reset_harmony_requested = QtCore.Signal()
    auto_reset_toggled = QtCore.Signal(bool)
    progression_mode_changed = QtCore.Signal(str)
    metronome_bpm_changed = QtCore.Signal(float)
    metronome_beats_changed = QtCore.Signal(int)
    metronome_overlay_toggled = QtCore.Signal(bool)
    metronome_standalone_toggled = QtCore.Signal(bool)
    metronome_count_in_toggled = QtCore.Signal(bool)
    metronome_volume_changed = QtCore.Signal(float)
    metronome_align_downbeat = QtCore.Signal(float)
    transpose_semitones_changed = QtCore.Signal(int)
    key_lock_changed = QtCore.Signal(bool)
    key_locked_label_changed = QtCore.Signal(str)
    show_runway_fingering_changed = QtCore.Signal(bool)
    banner_message_requested = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._chord_history = ChordProgressionHistory(maxlen=CHORD_HISTORY_MAX)
        self._progression_clock_sec: float = 0.0
        self._key_lock = KeyLockState()
        self._tap_tracker = TapTempoTracker()
        self._latest_detected_bpm: float | None = None
        self._latest_downbeat_offset_sec: float | None = None
        self._latest_tempo_estimate: TempoEstimate | None = None
        self._transpose_semitones: int = 0
        self._last_snapshot: AnalysisSnapshot | None = None
        self._practice_preview_player: DrumPreviewPlayer | None = None
        self._practice_before_play: Callable[[], str | None] | None = None
        self._active_practice_dialog: ChordPracticeDialog | None = None
        self._default_chroma_lut: np.ndarray | None = None
        self._acid_variant: Optional[str] = None
        self._acid_overlays: list[AcidGraphicOverlay] = []
        self._dot_matrices: list[DotMatrixWidget] = []
        self._latest_beat_feedback_color: str = "red"
        self._follow_target_chord: str | None = None
        self._last_beat_gen: int | None = None

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QtWidgets.QScrollArea(self)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        content = QtWidgets.QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        root = QtWidgets.QVBoxLayout(content)
        self._root_layout = root
        root.setContentsMargins(10, 4, 10, 4)
        root.setSpacing(3)

        # Harmonic summary cards (top)
        cards = QtWidgets.QHBoxLayout()
        self._cards_layout = cards
        cards.setSpacing(8)

        # Chord card
        chord_box = QtWidgets.QFrame()
        self._chord_box = chord_box
        chord_box.setProperty("acidCard", True)
        chord_box.setProperty("accentRail", "primary")
        chord_box.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        chord_l = QtWidgets.QVBoxLayout(chord_box)
        self._chord_l = chord_l
        chord_l.setContentsMargins(10, 6, 10, 6)
        chord_l.setSpacing(3)
        chord_hdr = TelemetryHeader("CHORD // 01", tr_key("chroma.card.chord_inference"), badge_text="MAJ / MIN")
        self._chord_hdr = chord_hdr
        chord_hdr.add_right_widget(
            HelpBadge(
                tr_key("chroma.help.realtime_chord_estimation_stability"),
tr_key("chroma.help.chord_body"),
            )
        )
        chord_l.addWidget(chord_hdr)
        chord_hero_row = QtWidgets.QHBoxLayout()
        self._chord_hero_row = chord_hero_row
        chord_hero_row.setContentsMargins(0, 0, 0, 0)
        chord_hero_row.setSpacing(8)
        self.chord_primary_lbl = QtWidgets.QLabel(tr_key("chroma.n_silent"))
        self.chord_primary_lbl.setObjectName("chromaPrimary")
        self.chord_echo_lbl = QtWidgets.QLabel("")
        self.chord_echo_lbl.setObjectName("chromaEcho")
        self.chord_echo_lbl.setVisible(False)
        self._chord_dots = DotMatrixWidget(0, 5)
        self._dot_matrices.append(self._chord_dots)
        chord_hero_row.addWidget(self.chord_primary_lbl)
        chord_hero_row.addWidget(self.chord_echo_lbl)
        chord_hero_row.addStretch(1)
        chord_hero_row.addWidget(self._chord_dots)
        self.chord_tones_lbl = QtWidgets.QLabel(tr_key("chroma.label.tones_dash"))
        self.chord_tones_lbl.setObjectName("chromaSubtle")
        self.chord_degree_lbl = QtWidgets.QLabel(tr_key("chroma.label.degree_dash"))
        self.chord_degree_lbl.setObjectName("chromaSubtle")
        tones_deg_row = QtWidgets.QHBoxLayout()
        tones_deg_row.setContentsMargins(0, 0, 0, 0)
        tones_deg_row.setSpacing(10)
        tones_deg_row.addWidget(self.chord_tones_lbl, 3)
        tones_deg_row.addWidget(self.chord_degree_lbl, 2)
        self.chord_secondary_lbl = QtWidgets.QLabel(tr_key("chroma.label.second_dash"))
        self.chord_secondary_lbl.setObjectName("chromaCaption")
        self.chord_stability_lbl = QtWidgets.QLabel("Silent")
        self.chord_stability_lbl.setObjectName("chromaCaption")
        self.chord_stability_lbl.setWordWrap(True)
        self.chord_stability_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        chord_l.addLayout(chord_hero_row)
        chord_l.addLayout(tones_deg_row)
        chord_l.addWidget(self.chord_secondary_lbl)
        chord_l.addWidget(self.chord_stability_lbl)
        follow_row = QtWidgets.QHBoxLayout()
        self._follow_row = follow_row
        follow_row.setSpacing(6)
        self.chord_follow_beat_lbl = QtWidgets.QLabel()
        bind_tr(self.chord_follow_beat_lbl, "chroma.follow_beat_dash")
        self.chord_follow_beat_lbl.setObjectName("chromaCaption")
        self.chord_follow_swatch = QtWidgets.QLabel()
        self.chord_follow_swatch.setFixedSize(18, 18)
        bind_tr(self.chord_follow_swatch, "chroma.follow_swatch_tip", setter="setToolTip")
        follow_row.addWidget(self.chord_follow_beat_lbl)
        follow_row.addWidget(self.chord_follow_swatch)
        follow_row.addStretch(1)
        chord_l.addLayout(follow_row)
        chord_l.addStretch(1)
        chord_ov = AcidGraphicOverlay(chord_box, stencil="01")
        chord_ov.setVisible(False)
        self._acid_overlays.append(chord_ov)
        cards.addWidget(chord_box, 3)

        # Key card
        key_box = QtWidgets.QFrame()
        self._key_box = key_box
        key_box.setProperty("acidCard", True)
        key_box.setProperty("accentRail", "secondary")
        key_box.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        key_l = QtWidgets.QVBoxLayout(key_box)
        self._key_l = key_l
        key_l.setContentsMargins(10, 6, 10, 6)
        key_l.setSpacing(3)
        key_hdr = TelemetryHeader("TONALITY // 02", tr_key("chroma.card.key_inference"), badge_text="K-S WINDOW")
        self._key_hdr = key_hdr
        key_hdr.add_right_widget(
            HelpBadge(
                tr_key("chroma.help.k_s_sliding_window_key_estimation_modulation_alert"),
tr_key("chroma.help.key_body"),
            )
        )
        key_l.addWidget(key_hdr)
        key_hero_row = QtWidgets.QHBoxLayout()
        key_hero_row.setContentsMargins(0, 0, 0, 0)
        key_hero_row.setSpacing(8)
        self.key_primary_lbl = QtWidgets.QLabel("Unknown")
        self.key_primary_lbl.setObjectName("chromaSecondaryHero")
        self._key_dots = DotMatrixWidget(0, 5)
        self._dot_matrices.append(self._key_dots)
        key_hero_row.addWidget(self.key_primary_lbl, 1)
        key_hero_row.addWidget(self._key_dots)
        self.key_secondary_lbl = QtWidgets.QLabel(tr_key("chroma.label.second_dash"))
        self.key_secondary_lbl.setObjectName("chromaSubtle")
        self.key_relation_lbl = QtWidgets.QLabel(tr_key("chroma.insufficient_waiting_for_audio"))
        self.key_relation_lbl.setObjectName("chromaCaption")
        self.key_relation_lbl.setWordWrap(True)
        self.key_relation_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        self.key_sig_note_lbl = QtWidgets.QLabel(
            tr_key("chroma.note_key_center_differs_from_key_signature_relative_majo")
        )
        self.key_sig_note_lbl.setWordWrap(True)
        self.key_sig_note_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        self.key_sig_note_lbl.setObjectName("chromaCaption")
        key_l.addLayout(key_hero_row)
        self.key_lock_chk = QtWidgets.QCheckBox()
        bind_tr(self.key_lock_chk, "chroma.key_lock")
        bind_tr(self.key_lock_chk, "chroma.key_lock_tip", setter="setToolTip")
        self.key_lock_chk.toggled.connect(self._on_key_lock_toggled)
        key_sec_row = QtWidgets.QHBoxLayout()
        key_sec_row.setContentsMargins(0, 0, 0, 0)
        key_sec_row.setSpacing(6)
        key_sec_row.addWidget(self.key_secondary_lbl, 1)
        key_sec_row.addWidget(self.key_lock_chk, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        key_l.addLayout(key_sec_row)
        key_l.addWidget(self.key_relation_lbl)
        key_l.addWidget(self.key_sig_note_lbl)
        key_l.addStretch(1)
        key_ov = AcidGraphicOverlay(key_box, stencil="02")
        key_ov.setVisible(False)
        self._acid_overlays.append(key_ov)
        cards.addWidget(key_box, 3)

        # BPM + Pitch + CPU Practice Metronome card
        rhythm_box = QtWidgets.QFrame()
        self._rhythm_box = rhythm_box
        rhythm_box.setProperty("acidCard", True)
        rhythm_box.setProperty("accentRail", "obsidian")
        rhythm_box.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        rhythm_l = QtWidgets.QVBoxLayout(rhythm_box)
        self._rhythm_l = rhythm_l
        rhythm_l.setContentsMargins(10, 6, 10, 6)
        rhythm_l.setSpacing(5)
        rhythm_hdr = TelemetryHeader("TEMPO & PITCH // 03", tr_key("chroma.card.rhythm_pitch_metronome"), badge_text="SYNTH CLICK")
        self._rhythm_hdr = rhythm_hdr
        rhythm_hdr.add_right_widget(
            HelpBadge(
                tr_key("chroma.help.bpm_tempo_dominant_pitch_cents_deviation_meter"),
tr_key("chroma.help.rhythm_body"),
            )
        )
        rhythm_l.addWidget(rhythm_hdr)

        self._tempo_multiplier: float = 1.0
        self._raw_detected_bpm: float | None = None
        bpm_hero_row = QtWidgets.QHBoxLayout()
        bpm_hero_row.setContentsMargins(0, 0, 0, 0)
        bpm_hero_row.setSpacing(6)
        self.bpm_lbl = QtWidgets.QLabel("BPM: Unknown")
        self.bpm_lbl.setObjectName("chromaWarnHero")
        self.tempo_half_btn = QtWidgets.QPushButton("÷2")
        self.tempo_half_btn.setToolTip(tr_key("chroma.display_sync_half_time_bpm_2_without_altering_analyzer_s"))
        self.tempo_half_btn.setFixedWidth(34)
        self.tempo_half_btn.clicked.connect(lambda: self._scale_tempo_display(0.5))
        self.tempo_double_btn = QtWidgets.QPushButton("×2")
        self.tempo_double_btn.setToolTip(tr_key("chroma.display_sync_double_time_bpm_2_without_altering_analyzer"))
        self.tempo_double_btn.setFixedWidth(34)
        self.tempo_double_btn.clicked.connect(lambda: self._scale_tempo_display(2.0))
        self.bpm_stab_lbl = ElidedLabel(tr_key("chroma.tempo_stability_unknown"))
        self.bpm_stab_lbl.setObjectName("chromaCaption")
        self._bpm_dots = DotMatrixWidget(0, 5)
        self._dot_matrices.append(self._bpm_dots)
        bpm_hero_row.addWidget(self.bpm_lbl)
        bpm_hero_row.addWidget(self.tempo_half_btn)
        bpm_hero_row.addWidget(self.tempo_double_btn)
        bpm_hero_row.addWidget(self.bpm_stab_lbl, 1)
        bpm_hero_row.addWidget(self._bpm_dots)
        self._beat_lights = MetronomeBeatLights(self)
        bpm_hero_row.addWidget(self._beat_lights)

        pitch_row = QtWidgets.QHBoxLayout()
        pitch_row.setSpacing(6)
        self.pitch_lbl = ElidedLabel(tr_key("chroma.pitch.elided_prefix"))
        self.pitch_lbl.setObjectName("chromaSubtle")
        self.pitch_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        self.tuning_bar = TuningCentsBar()
        self.strobe_mode_btn = QtWidgets.QPushButton()
        bind_tr(self.strobe_mode_btn, "chroma.strobe_mode")
        self.strobe_mode_btn.setCheckable(True)
        bind_tr(self.strobe_mode_btn, "chroma.strobe_mode_tip", setter="setToolTip")
        self.strobe_mode_btn.toggled.connect(self.tuning_bar.set_strobe_mode)
        pitch_row.addWidget(self.pitch_lbl, 3)
        pitch_row.addWidget(self.tuning_bar, 2)
        pitch_row.addWidget(self.strobe_mode_btn, 0)

        met_row = QtWidgets.QHBoxLayout()
        met_row.setSpacing(6)
        self.tap_tempo_btn = QtWidgets.QPushButton(tr_key("chroma.tap_tempo"))
        self.tap_tempo_btn.clicked.connect(self._on_tap_tempo_clicked)

        self.adopt_bpm_btn = QtWidgets.QPushButton(tr_key("chroma.sync_bpm"))
        self.adopt_bpm_btn.setEnabled(False)
        self.adopt_bpm_btn.clicked.connect(self._on_adopt_bpm_clicked)

        self.metronome_bpm_spin = QtWidgets.QDoubleSpinBox()
        self.metronome_bpm_spin.setRange(30.0, 240.0)
        self.metronome_bpm_spin.setDecimals(1)
        self.metronome_bpm_spin.setSingleStep(1.0)
        self.metronome_bpm_spin.setValue(120.0)
        self.metronome_bpm_spin.setSuffix(" BPM")
        self.metronome_bpm_spin.valueChanged.connect(self.metronome_bpm_changed.emit)

        self.metronome_sig_combo = QtWidgets.QComboBox()
        self.metronome_sig_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for sig_lbl, beats in [("4/4", 4), ("3/4", 3), ("2/4", 2), ("6/8", 6)]:
            self.metronome_sig_combo.addItem(sig_lbl, beats)
        self.metronome_sig_combo.currentIndexChanged.connect(
            lambda: self.metronome_beats_changed.emit(int(self.metronome_sig_combo.currentData() or 4))
        )

        self.metronome_overlay_chk = QtWidgets.QCheckBox(tr_key("chroma.overlay_click"))
        self.metronome_overlay_chk.toggled.connect(self.metronome_overlay_toggled.emit)

        self.metronome_count_in_chk = QtWidgets.QCheckBox(tr_key("chroma.count_in_1_bar"))
        self.metronome_count_in_chk.toggled.connect(self.metronome_count_in_toggled.emit)

        self.metronome_standalone_btn = QtWidgets.QPushButton(tr_key("chroma.standalone_click"))
        self.metronome_standalone_btn.setCheckable(True)
        self.metronome_standalone_btn.toggled.connect(self.metronome_standalone_toggled.emit)

        self.metronome_vol_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.metronome_vol_slider.setRange(0, 150)
        self.metronome_vol_slider.setValue(70)
        self.metronome_vol_slider.setMinimumWidth(80)
        self.metronome_vol_slider.setMaximumWidth(120)
        self.metronome_vol_lbl = QtWidgets.QLabel(tr_key("chroma.vol_70"))
        self.metronome_vol_lbl.setMinimumWidth(68)
        self.metronome_vol_slider.valueChanged.connect(self._on_metronome_vol_slider_changed)

        met_row.addWidget(self.tap_tempo_btn)
        met_row.addWidget(self.adopt_bpm_btn)
        met_row.addWidget(self.metronome_bpm_spin)
        met_row.addWidget(self.metronome_sig_combo)
        self._met_help_badge = HelpBadge(
            tr_key("chroma.help.tap_tempo_pure_cpu_metronome"),
            tr_key("chroma.help.metronome_body"),
        )
        met_row.addWidget(self._met_help_badge)

        met_row2 = QtWidgets.QHBoxLayout()
        met_row2.setSpacing(10)
        met_row2.addWidget(self.metronome_overlay_chk)
        met_row2.addWidget(self.metronome_count_in_chk)
        met_row2.addSpacing(4)
        met_row2.addWidget(self.metronome_standalone_btn)
        met_row2.addWidget(self.metronome_vol_slider)
        met_row2.addWidget(self.metronome_vol_lbl)
        self.tap_status_lbl = QtWidgets.QLabel("")
        self.tap_status_lbl.setObjectName("chromaCaption")
        met_row2.addWidget(self.tap_status_lbl, 1)

        rhythm_l.addLayout(bpm_hero_row)
        rhythm_l.addLayout(pitch_row)
        rhythm_l.addLayout(met_row)
        rhythm_l.addLayout(met_row2)
        rhythm_l.addStretch(1)
        rhythm_ov = AcidGraphicOverlay(rhythm_box, stencil="03")
        rhythm_ov.setVisible(False)
        self._acid_overlays.append(rhythm_ov)
        cards.addWidget(rhythm_box, 4)

        root.addLayout(cards)

        self.chord_runway_panel = ChordRunwayPanel()
        self.show_runway_fingering_chk = QtWidgets.QCheckBox()
        bind_tr(self.show_runway_fingering_chk, "chroma.show_runway_fingering")
        self.show_runway_fingering_chk.setChecked(True)
        self.show_runway_fingering_chk.toggled.connect(self._on_show_runway_fingering_toggled)
        self._runway_row_widget = QtWidgets.QWidget()
        runway_row = QtWidgets.QHBoxLayout(self._runway_row_widget)
        runway_row.setContentsMargins(0, 0, 0, 0)
        runway_row.setSpacing(8)
        runway_row.addWidget(self.chord_runway_panel, 1)
        runway_row.addWidget(self.show_runway_fingering_chk, 0, QtCore.Qt.AlignmentFlag.AlignTop)

        # Recent bounded chord transition strip + Practice action + Capo/Reset toolbar
        prog_bar = QtWidgets.QHBoxLayout()
        self._prog_bar = prog_bar
        prog_bar.setSpacing(8)
        self.chord_progression_lbl = MarqueeLabel(
            tr_key("chroma.progression.recent_cap_empty", v0=CHORD_HISTORY_MAX)
        )
        self.chord_progression_lbl.setObjectName("chromaProgression")
        self.chord_progression_lbl.setWordWrap(False)
        self.chord_progression_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.progression_mode_combo = QtWidgets.QComboBox()
        self.progression_mode_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for label_key, value in (("chroma.progression_mode.chords", "chords"), ("chroma.progression_mode.degrees", "degrees"), ("chroma.progression_mode.both", "both")):
            self.progression_mode_combo.addItem(tr_key(label_key), value)
        self.progression_mode_combo.setAccessibleName(tr_key("chroma.recent_progression_display_mode"))
        self.progression_mode_combo.currentIndexChanged.connect(self._on_progression_mode_changed)

        self.transpose_combo = QtWidgets.QComboBox()
        self.transpose_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for lbl, semi in TRANSPOSE_PRESETS:
            self.transpose_combo.addItem(lbl, semi)
        self.transpose_combo.currentIndexChanged.connect(self._on_transpose_changed)

        self.auto_reset_chk = QtWidgets.QCheckBox(tr_key("chroma.auto_track_reset"))
        self.auto_reset_chk.setChecked(True)
        self.auto_reset_chk.toggled.connect(self.auto_reset_toggled.emit)

        self.export_progression_btn = QtWidgets.QPushButton()
        bind_tr(self.export_progression_btn, "chroma.btn.export_progression")
        self.export_progression_btn.clicked.connect(self._on_export_progression_clicked)
        self.reset_harmony_btn = QtWidgets.QPushButton()
        bind_tr(self.reset_harmony_btn, "chroma.btn.reset_harmony_full")
        self.reset_harmony_btn.clicked.connect(self._on_reset_clicked)
        prog_bar.addWidget(self.chord_progression_lbl, 1)
        prog_bar.addWidget(self.progression_mode_combo)
        self._prog_help_badge = HelpBadge(
            tr_key("chroma.help.recent_chord_progression_practice_workflow"),
tr_key("chroma.help.progression_body"),
        )
        prog_bar.addWidget(self._prog_help_badge)
        self.practice_chords_btn = QtWidgets.QPushButton()
        bind_tr(self.practice_chords_btn, "chroma.btn.chord_practice")
        self.practice_chords_btn.setObjectName("analysisAction")
        self.practice_chords_btn.clicked.connect(self._open_chord_practice)
        prog_bar.addWidget(self.export_progression_btn)
        prog_bar.addWidget(self.practice_chords_btn)

        self._progression_history = QtWidgets.QListWidget()
        self._progression_history.setMinimumHeight(48)
        self._progression_history.setMaximumHeight(68)
        self._progression_history.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        prog_history_scroll = QtWidgets.QScrollArea()
        prog_history_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        prog_history_scroll.setWidgetResizable(True)
        prog_history_scroll.setWidget(self._progression_history)
        prog_history_scroll.setMinimumHeight(50)
        prog_history_scroll.setMaximumHeight(70)
        prog_history_scroll.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Maximum,
        )
        self._prog_history_scroll = prog_history_scroll

        self._ux5_strip_widget = QtWidgets.QWidget()
        self._ux5_strip_widget.setMaximumHeight(74)
        self._ux5_strip_widget.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Maximum,
        )
        ux5_strip_lay = QtWidgets.QHBoxLayout(self._ux5_strip_widget)
        ux5_strip_lay.setContentsMargins(0, 0, 0, 0)
        ux5_strip_lay.setSpacing(8)
        ux5_strip_lay.addWidget(self._runway_row_widget, 3)
        ux5_strip_lay.addWidget(self._prog_history_scroll, 2)
        root.addWidget(self._ux5_strip_widget)
        root.addLayout(prog_bar)

        self.transpose_combo.setToolTip(
            tr_key("chroma.transpose_capo_changes_chord_key_display_shapes_while_ke")
        )
        self.auto_reset_chk.setToolTip(
            tr_key("chroma.smtc_auto_reset_clears_chord_key_and_bpm_history_only_af")
        )
        tools_bar = QtWidgets.QHBoxLayout()
        self._tools_bar = tools_bar
        tools_bar.setSpacing(10)
        self._transpose_lbl = QtWidgets.QLabel(tr_key("chroma.transpose_capo"))
        tools_bar.addWidget(self._transpose_lbl)
        tools_bar.addWidget(self.transpose_combo)
        tools_bar.addSpacing(4)
        tools_bar.addWidget(self.auto_reset_chk)
        tools_bar.addSpacing(4)
        tools_bar.addWidget(self.reset_harmony_btn)

        self.track_status_lbl = MarqueeLabel(tr_key("chroma.track.waiting_capture"))
        self.track_status_lbl.setToolTip(tr_key("chroma.smtc_track_monitor_waiting_for_process_capture_or_click_"))
        self.track_status_lbl.setWordWrap(False)
        self.track_status_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.track_status_lbl.setObjectName("chromaTrackStatus")
        self.practice_stats_lbl = QtWidgets.QLabel()
        bind_tr(self.practice_stats_lbl, "chroma.practice_stats_zero")
        self.practice_stats_lbl.setObjectName("chromaCaption")
        bind_tr(self.practice_stats_lbl, "chroma.practice_stats_tip", setter="setToolTip")
        cap_h = QtGui.QFontMetrics(self.practice_stats_lbl.font()).height()
        self.practice_stats_lbl.setMaximumHeight(cap_h)
        self.practice_stats_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        tools_bar.addWidget(self.practice_stats_lbl)
        tools_bar.addWidget(self.track_status_lbl, 1)
        root.addLayout(tools_bar)

        # Plots splitter: 12-bin Chroma Bar + Bounded Chroma History Heatmap (tactile dot-matrix rail)
        self._chroma_splitter = splitter = AcidSplitter(QtCore.Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Ignored,
        )

        self._chroma_bar_heights = np.zeros(12, dtype=np.float32)
        self._chroma_x_idx = np.arange(12, dtype=np.float32)
        self._chroma_ballistics = Ballistics(
            12,
            floor_val=0.0,
            mode="linear",
            release_tau=0.20,
            hold_sec=1.2,
            peak_fall_rate=0.6,
        )
        self._label_cache: dict[int, str] = {}

        self.chroma_bar_plot = pg.PlotWidget(title=tr_key("chroma.12_bin_chroma"))
        self.chroma_bar_plot.setMinimumHeight(56)
        self.chroma_bar_plot.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Ignored,
        )
        try:
            self.chroma_bar_plot.hideButtons()
        except Exception:
            logger.debug("PyQtGraph hideButtons failed", exc_info=True)
        self.chroma_bar_plot.setBackground("#F8FAFC")
        self.chroma_bar_plot.setYRange(0.0, 1.05)
        self.chroma_bar_plot.showGrid(x=False, y=True, alpha=0.22)
        ax = self.chroma_bar_plot.getAxis("bottom")
        ax.setTicks([[(i, name) for i, name in enumerate(PITCH_CLASSES)]])
        self._bar_item = pg.BarGraphItem(
            x=self._chroma_x_idx,
            height=self._chroma_bar_heights,
            width=0.65,
            brush="#00A878",
            pen=pg.mkPen("#008F66", width=0.8),
        )
        self.chroma_bar_plot.addItem(self._bar_item)
        self._chroma_peak_item = pg.ScatterPlotItem(
            x=self._chroma_x_idx,
            y=self._chroma_bar_heights,
            symbol="_",
            size=16,
            pen=pg.mkPen("#F59E0B", width=2.0),
            brush=None,
        )
        self.chroma_bar_plot.addItem(self._chroma_peak_item)
        splitter.addWidget(self.chroma_bar_plot)
        self._chroma_piano = PianoSpectrumKeyboard(midi_lo=48, midi_hi=83)
        splitter.addWidget(self._chroma_piano)
        self._refresh_plot_tooltips(get_current_language())

        self.chroma_hist_plot = pg.PlotWidget(title=tr_key("chroma.chroma_heatmap_30s"))
        self.chroma_hist_plot.setMinimumHeight(96)
        self.chroma_hist_plot.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Ignored,
        )
        try:
            self.chroma_hist_plot.hideButtons()
        except Exception:
            logger.debug("PyQtGraph hideButtons failed", exc_info=True)
        self.chroma_hist_plot.setBackground("#F8FAFC")
        ay = self.chroma_hist_plot.getAxis("left")
        note_font = QtGui.QFont(self.font())
        note_font.setPixelSize(10)
        ay.setStyle(tickFont=note_font, tickTextOffset=3)
        self.chroma_hist_plot.setMinimumHeight(self.chroma_hist_full_min_height())
        ay.geometryChanged.connect(self.refresh_chroma_note_ticks)
        self.chroma_hist_plot.setLabel("bottom", tr_key("spectrum.axis.time_s"), **{"font-size": "9pt"})
        self.chroma_hist_plot.setYRange(0, len(PITCH_CLASSES), padding=0)
        self.chroma_hist_plot.setXRange(-30.0, 0.0, padding=0)
        self.chroma_hist_plot.enableAutoRange(axis="x", enable=False)
        self.chroma_hist_plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.chroma_hist_plot.setMouseEnabled(x=True, y=False)
        self.refresh_chroma_note_ticks()
        self._chroma_frame_dt = 3200.0 / 48000.0
        self._chroma_img = pg.ImageItem()
        try:
            cmap = pg.colormap.get("viridis") if hasattr(pg, "colormap") else None
        except Exception:
            cmap = None
        if cmap is not None:
            self._default_chroma_lut = cmap.getLookupTable(0.0, 1.0, 256)
        self._chroma_img.setLookupTable(acid_colormap_lut("chroma", "light"))
        self.chroma_hist_plot.addItem(self._chroma_img)
        splitter.addWidget(self.chroma_hist_plot)

        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 0)
        splitter.setStretchFactor(2, 5)
        self._chroma_piano.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        splitter.setSizes([180, self._chroma_piano.maximumHeight(), 270])
        root.addWidget(splitter, 1)
        self._apply_chroma_splitter_sizes()

    def refresh_chroma_note_ticks(self) -> None:
        axis = self.chroma_hist_plot.getAxis("left")
        if getattr(self, "_compact_mode", False):
            if getattr(self, "_chroma_tick_stride", None) != 0:
                self._chroma_tick_stride = 0
                axis.setTicks([[]])
            return
        font = axis.style["tickFont"] or self.font()
        label_height = QtGui.QFontMetrics(font).height() + 2
        available = max(1.0, axis.height())
        if available >= len(PITCH_CLASSES) * label_height:
            stride = 1
        elif available >= 6 * label_height:
            stride = 2
        else:
            stride = 3
        if stride != getattr(self, "_chroma_tick_stride", None):
            self._chroma_tick_stride = stride
            axis.setTicks([[(i + 0.5, PITCH_CLASSES[i]) for i in range(0, len(PITCH_CLASSES), stride)]])

    @property
    def transpose_semitones(self) -> int:
        return self._transpose_semitones

    @property
    def recent_progression(self) -> list[str]:
        return self._chord_history.recent_chords()

    @property
    def progression_history(self) -> ChordProgressionHistory:
        return self._chord_history

    @property
    def key_lock_enabled(self) -> bool:
        return self._key_lock.enabled

    @property
    def key_locked_label(self) -> str:
        return self._key_lock.locked_primary

    @property
    def show_runway_fingering(self) -> bool:
        return self.show_runway_fingering_chk.isChecked()

    def _on_transpose_changed(self) -> None:
        semi = int(self.transpose_combo.currentData() or 0)
        if semi != self._transpose_semitones:
            self._transpose_semitones = semi
            self._refresh_transposed_views()
            self.transpose_semitones_changed.emit(semi)

    def set_transpose_semitones(self, semitones: int) -> None:
        target = int(semitones)
        idx = self.transpose_combo.findData(target)
        if idx < 0:
            self.transpose_combo.addItem(tr_key("chroma.transpose.custom", v0=target), target)
            idx = self.transpose_combo.findData(target)
        self.transpose_combo.blockSignals(True)
        self.transpose_combo.setCurrentIndex(max(0, idx))
        self.transpose_combo.blockSignals(False)
        self._transpose_semitones = target
        self._refresh_transposed_views()

    def _refresh_transposed_views(self) -> None:
        if self._last_snapshot is not None:
            self._render_harmonic_labels(self._last_snapshot)
        self._render_recent_progression()

    @property
    def progression_mode(self) -> str:
        return self.progression_mode_combo.currentData()

    def set_progression_mode(self, mode: str) -> None:
        index = self.progression_mode_combo.findData(mode)
        self.progression_mode_combo.setCurrentIndex(max(0, index))

    def _on_progression_mode_changed(self) -> None:
        self._render_recent_progression()
        self.progression_mode_changed.emit(self.progression_mode)

    def _effective_key_primary(self) -> str:
        if self._last_snapshot is None:
            return self._key_lock.resolve_primary("Unknown")
        return self._key_lock.resolve_primary(self._last_snapshot.key.primary)

    def sync_key_lock_ui(self, *, enabled: bool, locked_label: str = "") -> None:
        self.key_lock_chk.blockSignals(True)
        self.key_lock_chk.setChecked(bool(enabled))
        self.key_lock_chk.blockSignals(False)
        self._key_lock.enabled = bool(enabled)
        clean = (locked_label or "").strip()
        if clean:
            self._key_lock.locked_primary = clean
        elif enabled and self._last_snapshot is not None:
            self._key_lock.arm(self._last_snapshot.key.primary)
        if not enabled:
            self._key_lock.clear()
        if self._last_snapshot is not None:
            self._render_harmonic_labels(self._last_snapshot)

    def sync_runway_fingering_ui(self, *, enabled: bool) -> None:
        self.show_runway_fingering_chk.blockSignals(True)
        self.show_runway_fingering_chk.setChecked(bool(enabled))
        self.show_runway_fingering_chk.blockSignals(False)
        self.chord_runway_panel.set_show_fingering(bool(enabled))
        self.chord_runway_panel.refresh()

    def _on_key_lock_toggled(self, checked: bool) -> None:
        self._key_lock.enabled = bool(checked)
        if checked:
            if self._last_snapshot is not None:
                self._key_lock.arm(self._last_snapshot.key.primary)
        else:
            self._key_lock.clear()
        if self._last_snapshot is not None:
            self._render_harmonic_labels(self._last_snapshot)
        self.key_lock_changed.emit(bool(checked))
        self.key_locked_label_changed.emit(self._key_lock.locked_primary)

    def _on_show_runway_fingering_toggled(self, checked: bool) -> None:
        self.chord_runway_panel.set_show_fingering(bool(checked))
        self.chord_runway_panel.refresh()
        self.show_runway_fingering_changed.emit(bool(checked))

    def _on_export_progression_clicked(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            tr_key("chroma.btn.export_progression"),
            "chord_progression.csv",
            tr_key("chroma.dialog.export_progression_filter"),
        )
        if not path:
            return
        try:
            if path.lower().endswith(".txt"):
                dest = Path(path)
                dest.write_text(self._chord_history.export_plain_text(), encoding="utf-8")
                saved_path = str(dest)
            else:
                out = path if path.lower().endswith(".csv") else f"{path}.csv"
                self._chord_history.export_csv(out)
                saved_path = str(out)
        except Exception as exc:
            logger.warning("Failed to export chord progression to %s: %s", path, exc)
            self.banner_message_requested.emit(tr_key("chroma.export_progression_failed", v0=exc))
            return
        self.banner_message_requested.emit(tr_key("chroma.export_progression_ok", v0=saved_path))

    def _render_recent_progression(self) -> None:
        hist = self._chord_history.recent_chords()
        key = self._effective_key_primary()
        mode = self.progression_mode
        full_labels: list[str] = []
        for chord in hist:
            name = transpose_chord_symbol(chord, self._transpose_semitones)
            degree = chord_scale_degree(chord, key) if mode != "chords" else "-"
            if degree == "-":
                full_labels.append(name)
            elif mode == "degrees":
                full_labels.append(degree)
            else:
                full_labels.append(f"{name}[{degree}]")
        full_text = " → ".join(full_labels) or "-"
        # Keep display strictly single-line: in "both" mode show latest 8 steps inline if > 8 steps exist, full 12 in tooltip
        if mode == "both" and len(full_labels) > 8:
            disp_text = "… → " + " → ".join(full_labels[-8:])
        else:
            disp_text = full_text
        cap = self._chord_history.maxlen
        self._set_cached_text(
            self.chord_progression_lbl,
            tr_key("chroma.progression.recent_cap_line", v0=cap, v1=disp_text),
        )
        self.chord_progression_lbl.setToolTip(
            tr_key("chroma.progression.recent_cap_tooltip", v0=len(full_labels), v1=cap, v2=full_text)
        )
        self._progression_history.clear()
        for entry in self._chord_history.entries[-120:]:
            tag = " *" if entry.corrected else ""
            item = QtWidgets.QListWidgetItem(f"{entry.time_sec:7.2f}s  {entry.chord}{tag}")
            self._progression_history.addItem(item)

    def configure_chord_practice(
        self,
        *,
        preview_player: DrumPreviewPlayer | None = None,
        before_play: Callable[[], str | None] | None = None,
    ) -> None:
        self._practice_preview_player = preview_player
        self._practice_before_play = before_play

    def sync_chord_preview_stopped(self, *, natural: bool = False) -> None:
        dialog = self._active_practice_dialog
        if dialog is None:
            return
        try:
            dialog.sync_preview_stopped(natural=natural)
        except RuntimeError:
            self._active_practice_dialog = None

    def open_chord_practice(self, *, modal: bool = True) -> ChordPracticeDialog:
        if self._active_practice_dialog is not None:
            prev = self._active_practice_dialog
            self._active_practice_dialog = None
            try:
                prev.stop_preview()
                prev.close()
                prev.setParent(None)
                prev.deleteLater()
            except RuntimeError:
                pass

        estimate = self._last_snapshot.key if self._last_snapshot is not None else None
        dialog = ChordPracticeDialog(
            self.recent_progression,
            estimate,
            self._transpose_semitones,
            self,
            bpm=float(self.metronome_bpm_spin.value()),
            detected_bpm=self._latest_detected_bpm,
            preview_player=self._practice_preview_player,
            before_play=self._practice_before_play,
            acid_variant=self._acid_variant,
        )
        self._active_practice_dialog = dialog
        if modal:
            try:
                dialog.exec()
            finally:
                dialog.stop_preview()
                if self._active_practice_dialog is dialog:
                    self._active_practice_dialog = None
                dialog.setParent(None)
                dialog.deleteLater()
        else:
            dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
            dialog_ref = weakref.ref(dialog)

            def _on_finished(_result: int = 0) -> None:
                dlg = dialog_ref()
                if dlg is not None:
                    try:
                        dlg.stop_preview()
                    except RuntimeError:
                        pass
                if self._active_practice_dialog is dlg:
                    self._active_practice_dialog = None
                if dlg is not None:
                    try:
                        dlg.setParent(None)
                        dlg.deleteLater()
                    except RuntimeError:
                        pass

            dialog.finished.connect(_on_finished)
            dialog.show()
        return dialog

    def _open_chord_practice(self) -> None:
        self.open_chord_practice(modal=True)

    def _tap_spread_status_suffix(self) -> str:
        spread = self._tap_tracker.last_four_interval_spread_ms()
        if spread is None:
            if self._tap_tracker.tap_count >= 2:
                return tr_key("chroma.tap.spread_need_more")
            return ""
        return tr_key("chroma.tap.spread_ms", v0=spread)

    def _on_tap_tempo_clicked(self) -> None:
        tap_bpm = self._tap_tracker.tap()
        spread_suffix = self._tap_spread_status_suffix()
        if tap_bpm is None:
            self.tap_status_lbl.setText(
                tr_key("chroma.tap.continue_with_suffix", v0=self._tap_tracker.tap_count, v1=spread_suffix)
            )
            return
        self.tap_status_lbl.setText(
            tr_key("chroma.tap.result_with_suffix", v0=tap_bpm, v1=spread_suffix)
        )
        self.metronome_bpm_spin.setValue(tap_bpm)

    def _on_adopt_bpm_clicked(self) -> None:
        if self._latest_detected_bpm is not None:
            self.metronome_bpm_spin.setValue(round(self._latest_detected_bpm, 1))
            self.tap_status_lbl.setText(tr_key("chroma.tap.adopted", v0=self._latest_detected_bpm))
            off = self._latest_downbeat_offset_sec
            if off is not None and math.isfinite(off):
                raw_bpm = _safe_finite_float(
                    getattr(self._latest_tempo_estimate, "bpm", None) if self._latest_tempo_estimate else None,
                    -1.0,
                )
                disp_bpm = float(self._latest_detected_bpm)
                if raw_bpm > 0.0 and disp_bpm > 0.0:
                    period_disp = 60.0 / disp_bpm
                    adopted_off = (float(off) * (raw_bpm / disp_bpm)) % period_disp
                else:
                    adopted_off = float(off) % (60.0 / max(disp_bpm, 1e-9))
                self.metronome_align_downbeat.emit(adopted_off)

    def sync_metronome_beat_lights(self, *, active: bool, current_beat: int | None, beats_per_bar: int | None = None) -> None:
        if beats_per_bar is not None:
            self._beat_lights.set_beats_per_bar(int(beats_per_bar))
        self._beat_lights.set_metronome_state(active=bool(active), current_beat=current_beat)

    def _on_metronome_vol_slider_changed(self, value: int) -> None:
        self.metronome_vol_lbl.setText(tr_key("chroma.metronome.volume", v0=int(value)))
        self.metronome_volume_changed.emit(float(value) / 100.0)

    def sync_auto_reset_ui(
        self,
        *,
        enabled: bool | None = None,
        track_status_text: str | None = None,
    ) -> None:
        if enabled is not None:
            self.auto_reset_chk.blockSignals(True)
            self.auto_reset_chk.setChecked(bool(enabled))
            self.auto_reset_chk.blockSignals(False)
        if track_status_text is not None:
            set_i18n_text(self.track_status_lbl, track_status_text)

    def sync_metronome_ui(
        self,
        *,
        bpm: float | None = None,
        beats_per_bar: int | None = None,
        overlay_enabled: bool | None = None,
        standalone_playing: bool | None = None,
        count_in_enabled: bool | None = None,
        volume: float | None = None,
    ) -> None:
        if bpm is not None:
            self.metronome_bpm_spin.blockSignals(True)
            self.metronome_bpm_spin.setValue(round(max(30.0, min(240.0, float(bpm))), 1))
            self.metronome_bpm_spin.blockSignals(False)
        if beats_per_bar is not None:
            idx = self.metronome_sig_combo.findData(int(beats_per_bar))
            if idx >= 0:
                self.metronome_sig_combo.blockSignals(True)
                self.metronome_sig_combo.setCurrentIndex(idx)
                self.metronome_sig_combo.blockSignals(False)
            self._beat_lights.set_beats_per_bar(int(beats_per_bar))
        if overlay_enabled is not None:
            self.metronome_overlay_chk.blockSignals(True)
            self.metronome_overlay_chk.setChecked(bool(overlay_enabled))
            self.metronome_overlay_chk.blockSignals(False)
        if standalone_playing is not None:
            self.metronome_standalone_btn.blockSignals(True)
            self.metronome_standalone_btn.setChecked(bool(standalone_playing))
            self.metronome_standalone_btn.setText(tr_key("chroma.stop_metronome") if standalone_playing else tr_key("chroma.standalone_click"))
            self.metronome_standalone_btn.blockSignals(False)
        if count_in_enabled is not None:
            self.metronome_count_in_chk.blockSignals(True)
            self.metronome_count_in_chk.setChecked(bool(count_in_enabled))
            self.metronome_count_in_chk.blockSignals(False)
        if volume is not None:
            pct = max(0, min(150, int(round(float(volume) * 100.0))))
            self.metronome_vol_slider.blockSignals(True)
            self.metronome_vol_slider.setValue(pct)
            self.metronome_vol_slider.blockSignals(False)
            self.metronome_vol_lbl.setText(tr_key("chroma.metronome.volume", v0=pct))

    def _set_cached_text(self, label: QtWidgets.QLabel, text: str) -> None:
        lang = get_current_language()
        shown = translate_text(text, lang)
        key = id(label)
        cache_val = f"{lang}\x00{text}"
        if self._label_cache.get(key) != cache_val:
            self._label_cache[key] = cache_val
            label.setProperty("_ls_orig_text", text)
            label.setText(shown)

    def update_telemetry_pulse(
        self,
        *,
        energy: float = 0.0,
        climax: float = 0.0,
        strength: float = 0.70,
        reactive: bool = True,
        locked: bool = False,
        phase: float = 0.0,
    ) -> None:
        s_val = float(strength) / 100.0 if float(strength) > 1.0 else float(strength)
        eff_energy = energy if reactive else 0.35
        eff_climax = climax if reactive else 0.0
        for dm in self._dot_matrices:
            dm.set_reactive_pulse(
                energy=eff_energy,
                climax=eff_climax,
                strength=s_val,
                phase=phase,
                locked=locked,
            )

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if hasattr(self, "_chroma_splitter"):
            self._apply_chroma_splitter_sizes()

    def chroma_bar_min_height(self) -> int:
        ax = self.chroma_bar_plot.getAxis("bottom")
        tick_font = ax.style.get("tickFont") or self.font()
        tick_h = max(12, QtGui.QFontMetrics(tick_font).height())
        # Bottom 12 pitch-class tick labels + readable bar height >= 3.5x font height
        return max(76, 4 * tick_h + 20)

    def chroma_hist_full_min_height(self) -> int:
        ax = self.chroma_hist_plot.getAxis("left")
        tick_font = ax.style.get("tickFont") or self.font()
        tick_h = max(11, QtGui.QFontMetrics(tick_font).height())
        # Title + bottom time axis (~76px) + room for >=4 left-axis pitch-class ticks
        return max(148, 4 * (tick_h + 2) + 80)

    def full_mode_min_height(self) -> int:
        key_h = self._key_box.sizeHint().height()
        rhythm_h = self._rhythm_box.sizeHint().height()
        chord_h = self._chord_box.sizeHint().height()
        peer = max(key_h, rhythm_h)
        # Caption-only chord rows (practice follow) must not raise the compact threshold.
        cards_h = max(peer, min(chord_h, peer + 24))
        piano_h = self._chroma_piano.maximumHeight() if hasattr(self, "_chroma_piano") else 28
        return max(430, cards_h + self.chroma_bar_min_height() + 170 + piano_h)

    def _apply_chroma_splitter_sizes(self) -> None:
        if not hasattr(self, "_chroma_splitter"):
            return
        sp = self._chroma_splitter
        show_piano = not getattr(self, "_compact_mode", False)
        ph = self._chroma_piano.maximumHeight() if show_piano else 0
        bar_min = self.chroma_bar_plot.minimumHeight()
        hist_min = self.chroma_hist_plot.minimumHeight()
        vis_count = 3 if show_piano else 2
        handles = max(0, vis_count - 1) * sp.handleWidth()
        min_sp_h = bar_min + ph + hist_min + handles
        if sp.minimumHeight() != min_sp_h:
            sp.setMinimumHeight(min_sp_h)
        total = max(sp.height(), min_sp_h)
        extra = max(0, total - min_sp_h)
        sp.setSizes([bar_min + extra // 2, ph, hist_min + extra - extra // 2])

    def _relocate_chord_follow(self, *, compact: bool) -> None:
        if compact == getattr(self, "_follow_row_compact", False):
            return
        self._follow_row_compact = bool(compact)
        hero = self._chord_hero_row
        if compact:
            while self._follow_row.count():
                item = self._follow_row.takeAt(0)
                wdg = item.widget()
                if wdg is not None:
                    self._follow_row.removeWidget(wdg)
            dot_idx = hero.indexOf(self._chord_dots)
            if dot_idx < 0:
                dot_idx = hero.count()
            hero.insertWidget(dot_idx, self.chord_follow_swatch, 0)
            hero.insertWidget(dot_idx, self.chord_follow_beat_lbl, 0)
        else:
            hero.removeWidget(self.chord_follow_beat_lbl)
            hero.removeWidget(self.chord_follow_swatch)
            self.chord_follow_beat_lbl.setParent(self._chord_box)
            self.chord_follow_swatch.setParent(self._chord_box)
            self._follow_row.addWidget(self.chord_follow_beat_lbl)
            self._follow_row.addWidget(self.chord_follow_swatch)
            self._follow_row.addStretch(1)

    def _relocate_practice_stats(self, *, compact: bool) -> None:
        if compact == getattr(self, "_practice_stats_compact", False):
            return
        self._practice_stats_compact = bool(compact)
        stats = self.practice_stats_lbl
        if compact:
            if self._tools_bar.indexOf(stats) >= 0:
                self._tools_bar.removeWidget(stats)
            insert = max(0, self._prog_bar.indexOf(self.practice_chords_btn) + 1)
            self._prog_bar.insertWidget(insert, stats)
        else:
            if self._prog_bar.indexOf(stats) >= 0:
                self._prog_bar.removeWidget(stats)
            idx = max(0, self._tools_bar.indexOf(self.track_status_lbl))
            self._tools_bar.insertWidget(idx, stats)

    def set_compact_mode(self, compact: bool) -> None:
        compact = bool(compact)
        self._compact_mode = compact
        self._relocate_chord_follow(compact=compact)
        self._relocate_practice_stats(compact=compact)
        # Long English captions widen the horizontal cards past a 874px window.
        self.practice_stats_lbl.setVisible(not compact)
        self.chord_follow_beat_lbl.setVisible(not compact)
        self._root_layout.setContentsMargins(6 if compact else 10, 2 if compact else 4, 6 if compact else 10, 2 if compact else 4)
        self._root_layout.setSpacing(2 if compact else 3)
        self._cards_layout.setSpacing(5 if compact else 8)
        for hdr in (self._chord_hdr, self._key_hdr, self._rhythm_hdr):
            hdr.set_compact_mode(compact)
            hdr.setVisible(not compact)
        for lay in (self._chord_l, self._key_l, self._rhythm_l):
            lay.setContentsMargins(7 if compact else 10, 2 if compact else 6, 7 if compact else 10, 2 if compact else 6)
            lay.setSpacing(1 if compact else 3)
        self._ux5_strip_widget.setVisible(not compact)
        self._runway_row_widget.setVisible(not compact)
        self._prog_history_scroll.setVisible(not compact)
        for w in (
            self.chord_tones_lbl,
            self.chord_degree_lbl,
            self.chord_secondary_lbl,
            self.chord_stability_lbl,
            self.key_secondary_lbl,
            self.key_relation_lbl,
            self.key_sig_note_lbl,
            self.key_lock_chk,
            self.bpm_stab_lbl,
            self.pitch_lbl,
            self.tuning_bar,
            self.strobe_mode_btn,
            self.tap_tempo_btn,
            self.adopt_bpm_btn,
            self.metronome_bpm_spin,
            self.metronome_sig_combo,
            self._met_help_badge,
            self.metronome_overlay_chk,
            self.metronome_count_in_chk,
            self.metronome_standalone_btn,
            self.metronome_vol_slider,
            self.metronome_vol_lbl,
            self.tap_status_lbl,
            self._beat_lights,
            self.progression_mode_combo,
            self._prog_help_badge,
            self.export_progression_btn,
            self._transpose_lbl,
            self.transpose_combo,
            self.auto_reset_chk,
            self.track_status_lbl,
        ):
            w.setVisible(not compact)

        if hasattr(self, "_chroma_piano"):
            self._chroma_piano.setVisible(not compact)
            if compact:
                self._chroma_piano.setFixedHeight(0)
            else:
                self._chroma_piano.setMinimumHeight(22)
                self._chroma_piano.setMaximumHeight(28)

        if compact:
            if self._prog_bar.indexOf(self.reset_harmony_btn) < 0:
                self._tools_bar.removeWidget(self.reset_harmony_btn)
                self._prog_bar.addWidget(self.reset_harmony_btn)
            self.reset_harmony_btn.setVisible(True)
            self._chord_box.setToolTip(
                f"{self._chord_hdr.title_lbl.text()}\n"
                f"{self.chord_tones_lbl.text()} · {self.chord_degree_lbl.text()}\n"
                f"{self.chord_secondary_lbl.text()}\n{self.chord_stability_lbl.text()}"
            )
            self._key_box.setToolTip(
                f"{self._key_hdr.title_lbl.text()}\n"
                f"{self.key_secondary_lbl.text()}\n{self.key_relation_lbl.text()}\n{self.key_sig_note_lbl.text()}"
            )
            self._rhythm_box.setToolTip(
                f"{self._rhythm_hdr.title_lbl.text()}\n"
                f"{self.bpm_stab_lbl.text()}\n{self.pitch_lbl.text()}"
            )
            bar_min = self.chroma_bar_min_height()
            self.chroma_bar_plot.setTitle(None)
            self.chroma_bar_plot.setMinimumHeight(bar_min)
            self.chroma_hist_plot.setTitle(None)
            self.chroma_hist_plot.setMinimumHeight(96)
            self._apply_chroma_splitter_sizes()
            self._chroma_tick_stride = None
            self.refresh_chroma_note_ticks()
        else:
            if self._tools_bar.indexOf(self.reset_harmony_btn) < 0:
                self._prog_bar.removeWidget(self.reset_harmony_btn)
                insert_at = max(0, self._tools_bar.indexOf(self.track_status_lbl))
                self._tools_bar.insertWidget(insert_at, self.reset_harmony_btn)
            self.reset_harmony_btn.setVisible(True)
            self._chord_box.setToolTip("")
            self._key_box.setToolTip("")
            self._rhythm_box.setToolTip("")
            self.chroma_bar_plot.setTitle(tr_key("chroma.12_bin_chroma"))
            self.chroma_bar_plot.setMinimumHeight(max(76, self.chroma_bar_min_height()))
            self.chroma_hist_plot.setTitle(tr_key("chroma.chroma_heatmap_30s"))
            self.chroma_hist_plot.setMinimumHeight(self.chroma_hist_full_min_height())
            self._chroma_tick_stride = None
            self.refresh_chroma_note_ticks()
            self._apply_chroma_splitter_sizes()

    def _refresh_plot_tooltips(self, lang: str) -> None:
        from core.i18n import tr

        hold = float(getattr(self._chroma_ballistics, "hold_sec", 1.2))
        bar_tip = tr(
            f"柱子：当前各音级的能量。黄色短条：峰值保持，保留最近 {hold:g} 秒内的最高值，之后缓慢回落。",
            f"Bars: current energy per pitch class. Yellow ticks: peak hold, keeping the maximum over the last {hold:g} s before decaying slowly.",
            f"막대: 현재 각 음계의 에너지. 노란색 막대: 피크 홀드, 최근 {hold:g}초 내 최고값을 유지한 뒤 서서히 감소합니다.",
            f"バー: 現在の各音階のエネルギー。黄色いバー: ピークホールド（直近 {hold:g} 秒間の最大値を保持後、緩やかに減衰）。",
            lang=lang,
        )
        self.chroma_bar_plot.setProperty("_ls_dynamic_tip", True)
        self.chroma_bar_plot.setToolTip(bar_tip)
        vp = self.chroma_bar_plot.viewport()
        if vp is not None:
            vp.setProperty("_ls_dynamic_tip", True)
            vp.setToolTip(bar_tip)

    def apply_theme(
        self,
        appearance,
        *,
        system_is_dark: bool | None = None,
        acid_variant: str | None = None,
    ) -> None:
        self._acid_variant = acid_variant if acid_variant in ("light", "dark") else None
        is_acid = self._acid_variant in ("light", "dark")
        self.chord_echo_lbl.setVisible(False)
        for ov in self._acid_overlays:
            ov.setVisible(is_acid)
        lang = getattr(appearance, "language", "zh")
        from core.i18n import tr

        from core.i18n import set_current_language

        set_current_language(lang)
        self.practice_chords_btn.setText(tr_key("chroma.btn.chord_practice"))
        reset_key = (
            "chroma.btn.reset_harmony_short"
            if self._acid_variant in ("light", "dark")
            else "chroma.btn.reset_harmony_full"
        )
        self.reset_harmony_btn.setText(tr_key(reset_key))
        self.practice_chords_btn.setToolTip("CHORD_PRACTICE · " + self.practice_chords_btn.text())
        self.reset_harmony_btn.setToolTip("RESET // TRACK · " + self.reset_harmony_btn.text())
        self._refresh_plot_tooltips(lang)
        self.chord_runway_panel.refresh(lang=lang)

        if self._acid_variant in ("light", "dark"):
            variant = self._acid_variant or "dark"
            p = get_acid_palette(variant)
            self._chroma_splitter.set_grip_colors(grip=p.text_muted, accent=p.accent, line=p.border)
            if variant == "dark":
                cross = QtGui.QColor(241, 242, 236, 48)
                stencil = QtGui.QColor(241, 242, 236, 7)
                checker = QtGui.QColor(206, 255, 24, 190)
            else:
                cross = QtGui.QColor(9, 13, 20, 38)
                stencil = QtGui.QColor(9, 13, 20, 6)
                checker = QtGui.QColor(0, 168, 120, 175)
            for ov in self._acid_overlays:
                ov.set_colors(cross, stencil, checker)
                ov.raise_()
            for dm in self._dot_matrices:
                dm.set_state(dm.filled_count, color=p.accent)
            for plot in (self.chroma_bar_plot, self.chroma_hist_plot):
                apply_acid_plot_theme(plot, appearance, variant)
            self.tuning_bar.set_theme_colors(
                track_bg=p.cents_track_bg,
                track_border=p.cents_track_bd,
                center_tick=p.cents_center_tick,
                in_tune=p.cents_in_tune,
                slight=p.cents_slight,
                off=p.cents_off,
                idle=p.cents_idle,
            )
            if variant == "dark":
                self._beat_lights.set_theme_colors(
                    accent=p.accent_strong,
                    muted=p.text_muted,
                    dim=QtGui.QColor(p.text_muted).darker(165).name(),
                    lit_fill=p.accent,
                )
            else:
                self._beat_lights.set_theme_colors(
                    accent="#C2410C",
                    muted="#94A3B8",
                    dim="#E2E8F0",
                    lit_fill="#FF8C00",
                )
            self._bar_item.setOpts(brush=p.accent, pen=pg.mkPen(p.accent_strong, width=0.8))
            self._chroma_img.setLookupTable(acid_colormap_lut("chroma", variant))
            return

        for plot in (self.chroma_bar_plot, self.chroma_hist_plot):
            apply_plot_appearance(plot, appearance, system_is_dark=system_is_dark)
        mode = appearance.resolve_theme_mode(system_is_dark=system_is_dark)
        bg, fg, accent = appearance.effective_colors(system_is_dark=system_is_dark)
        bg_c, fg_c = QtGui.QColor(bg), QtGui.QColor(fg)
        track_bg = QtGui.QColor(
            round(bg_c.red() + (fg_c.red() - bg_c.red()) * 0.04),
            round(bg_c.green() + (fg_c.green() - bg_c.green()) * 0.04),
            round(bg_c.blue() + (fg_c.blue() - bg_c.blue()) * 0.04),
        ).name()
        border_c = QtGui.QColor(
            round(bg_c.red() + (fg_c.red() - bg_c.red()) * 0.20),
            round(bg_c.green() + (fg_c.green() - bg_c.green()) * 0.20),
            round(bg_c.blue() + (fg_c.blue() - bg_c.blue()) * 0.20),
        ).name()
        center_c = QtGui.QColor(
            round(bg_c.red() + (fg_c.red() - bg_c.red()) * 0.55),
            round(bg_c.green() + (fg_c.green() - bg_c.green()) * 0.55),
            round(bg_c.blue() + (fg_c.blue() - bg_c.blue()) * 0.55),
        ).name()
        if mode == "light":
            self.tuning_bar.set_theme_colors(
                track_bg=track_bg,
                track_border=border_c,
                center_tick=center_c,
                in_tune="#15803D",
                slight="#B45309",
                off="#DC2626",
                idle="#6B7280",
            )
        else:
            self.tuning_bar.set_theme_colors(
                track_bg=track_bg,
                track_border=border_c,
                center_tick=center_c,
                in_tune="#2EC27E",
                slight="#F5A623",
                off="#E03E3E",
                idle="#6B7480",
            )
        self._bar_item.setOpts(brush=accent, pen=pg.mkPen(accent, width=0.8))
        if self._default_chroma_lut is not None:
            self._chroma_img.setLookupTable(self._default_chroma_lut)

    def _on_reset_clicked(self) -> None:
        self.clear_progression()
        self.reset_harmony_requested.emit()

    def clear_progression(self) -> None:
        self._chord_history.clear()
        self._tap_tracker.reset()
        self._latest_detected_bpm = None
        self._latest_downbeat_offset_sec = None
        self._latest_tempo_estimate = None
        self._last_snapshot = None
        self.adopt_bpm_btn.setEnabled(False)
        self._beat_lights.set_metronome_state(active=False, current_beat=None)
        self._set_cached_text(self.tap_status_lbl, "")
        self._set_cached_text(
            self.chord_progression_lbl,
            tr_key("chroma.progression.recent_cap_empty", v0=CHORD_HISTORY_MAX),
        )
        self._progression_history.clear()
        self._progression_clock_sec = 0.0
        self._key_lock.clear()
        self.key_lock_chk.setChecked(False)
        self.chord_runway_panel.update_runway("-", "")
        self._set_cached_text(self.chord_primary_lbl, tr_key("chroma.n_silent"))
        self._set_cached_text(self.chord_echo_lbl, "")
        self._set_cached_text(self.chord_tones_lbl, tr_key("chroma.label.tones_dash"))
        self._set_cached_text(self.chord_degree_lbl, tr_key("chroma.label.degree_dash"))
        self._set_cached_text(self.chord_secondary_lbl, tr_key("chroma.label.second_dash"))
        self._set_cached_text(self.chord_stability_lbl, "Silent")
        self.chord_stability_lbl.setToolTip("")
        self._set_cached_text(self.key_primary_lbl, "Unknown")
        self._set_cached_text(self.key_secondary_lbl, tr_key("chroma.label.second_dash"))
        self._set_cached_text(self.key_relation_lbl, tr_key("chroma.insufficient_reset_waiting_for_new_audio"))
        self.key_relation_lbl.setToolTip("")
        set_widget_tone(self.key_relation_lbl, "info")
        self._set_cached_text(self.bpm_lbl, "BPM: Unknown")
        self._set_cached_text(self.bpm_stab_lbl, tr_key("chroma.tempo_stability_unknown"))
        self._set_cached_text(self.pitch_lbl, tr_key("chroma.pitch.elided_prefix"))
        for dm in self._dot_matrices:
            dm.set_state(0)
        self.tuning_bar.set_pitch(None, 0.0)
        try:
            self._chroma_img.clear()
        except Exception:
            logger.debug("Chroma image clear failed", exc_info=True)

    def _render_harmonic_labels(self, snap: AnalysisSnapshot) -> None:
        semi = self._transpose_semitones
        ch = snap.chord
        ky = snap.key
        ch_primary = _safe_text(getattr(ch, "primary", None), "Unknown")
        ch_secondary = _safe_text(getattr(ch, "secondary", None), "-")
        ch_stability = _safe_text(
            getattr(ch, "stability", None),
            "Silent" if getattr(ch, "is_silent", False) else "Unknown",
        )
        ch_corr = _safe_finite_float(getattr(ch, "correlation", 0.0), 0.0)
        ch_margin = _safe_finite_float(getattr(ch, "margin", 0.0), 0.0)

        ky_primary = _safe_text(getattr(ky, "primary", None), "Unknown")
        ky_secondary = _safe_text(getattr(ky, "secondary", None), "-")
        ky_stability = _safe_text(getattr(ky, "stability", None), "Insufficient")
        ky_corr = _safe_finite_float(getattr(ky, "correlation", 0.0), 0.0)
        ky_margin = _safe_finite_float(getattr(ky, "margin", 0.0), 0.0)
        ky_sig_note = _safe_text(getattr(ky, "key_signature_note", None), "-")

        eff_key = self._key_lock.resolve_primary(ky_primary)
        degree = "-" if ch.is_silent else _safe_text(chord_scale_degree(ch_primary, eff_key), "-")
        if semi == 0 or ch.is_silent:
            disp_chord = ch_primary
            disp_sec = ch_secondary
            self._set_cached_text(self.chord_primary_lbl, disp_chord)
        else:
            disp_chord = _safe_text(transpose_chord_symbol(ch_primary, semi), ch_primary)
            disp_sec = _safe_text(transpose_chord_symbol(ch_secondary, semi), ch_secondary)
            self._set_cached_text(
                self.chord_primary_lbl,
                tr_key("chroma.chord.transposed_primary", v0=disp_chord, v1=ch_primary)
                if disp_chord != ch_primary
                else disp_chord,
            )
        self._set_cached_text(self.chord_echo_lbl, "")
        chord_pips = 0 if ch.is_silent else {"High": 5, "Medium": 3, "Low": 2}.get(ch_stability, 1)
        self._chord_dots.set_state(chord_pips)

        tones = "-" if ch.is_silent else _safe_text(spell_chord_tones(disp_chord), "-")
        self._set_cached_text(self.chord_tones_lbl, tr_key("chroma.label.tones", v0=tones))
        self._set_cached_text(self.chord_secondary_lbl, tr_key("chroma.label.chord_second", v0=disp_sec))
        self._set_cached_text(self.chord_stability_lbl, tr_status(ch_stability))
        self.chord_stability_lbl.setToolTip(tr_key("chroma.tooltip.corr", v0=ch_corr, v1=ch_margin, v2=tr_status(ch_stability)))
        self._chord_dots.setToolTip(tr_key("chroma.tooltip.corr", v0=ch_corr, v1=ch_margin, v2=tr_status(ch_stability)))

        self._set_cached_text(self.chord_degree_lbl, tr_key("chroma.label.degree", v0=degree))
        key_pips = (
            0
            if eff_key in ("", "Unknown", "Insufficient")
            else {"High": 5, "Medium": 3, "Low": 2}.get(ky_stability, 1)
        )
        self._key_dots.set_state(key_pips)
        lock_tag = tr_key("chroma.key_locked_tag") if self._key_lock.enabled else ""
        if semi == 0:
            self._set_cached_text(self.key_primary_lbl, f"{_format_key_display(eff_key)}{lock_tag}")
            self._set_cached_text(
                self.key_secondary_lbl,
                tr_key("chroma.label.key_second", v0=_format_key_display(ky_secondary)),
            )
        else:
            disp_key = _format_key_display(transpose_key_label(eff_key, semi))
            disp_key_sec = _format_key_display(transpose_key_label(ky_secondary, semi))
            base_key_txt = (
                tr_key("chroma.key.transposed_primary", v0=disp_key, v1=eff_key)
                if disp_key != _format_key_display(eff_key)
                else disp_key
            )
            self._set_cached_text(
                self.key_primary_lbl,
                f"{base_key_txt}{lock_tag}",
            )
            self._set_cached_text(self.key_secondary_lbl, tr_key("chroma.label.key_second", v0=disp_key_sec))
        next_runway = ""
        if not ch.is_silent and ch_secondary not in ("-", "Unknown", disp_chord):
            next_runway = disp_sec
        self.chord_runway_panel.update_runway(disp_chord if not ch.is_silent else tr_key("chroma.n_silent"), next_runway)
        mod_tag = tr_key("chroma.mod.possible") if ky.modulation_hint else ""
        set_widget_tone(self.key_relation_lbl, "warn" if ky.modulation_hint else "info")
        rel_note = _safe_text(getattr(ky, "relation_note", ""), "")
        stab = tr_status(ky_stability)
        rel_txt = f"{stab}{mod_tag}" if not rel_note else f"{stab}{mod_tag}{tr_key('chroma.sep.mid')}{rel_note}"
        self._set_cached_text(
            self.key_relation_lbl,
            rel_txt,
        )
        self.key_relation_lbl.setToolTip(tr_key("chroma.tooltip.corr", v0=ky_corr, v1=ky_margin, v2=tr_status(ky_stability)))
        self._key_dots.setToolTip(tr_key("chroma.tooltip.corr", v0=ky_corr, v1=ky_margin, v2=tr_status(ky_stability)))
        self._set_cached_text(self.key_sig_note_lbl, ky_sig_note)

        pt = getattr(snap, "pitch", None)
        freq_raw = getattr(pt, "frequency_hz", None) if pt is not None else None
        freq_hz = _safe_finite_float(freq_raw, -1.0)
        if freq_hz > 0.0:
            concert_midi = max(0, min(127, int(round(69.0 + 12.0 * math.log2(freq_hz / 440.0)))))
            fallback_note = f"{PITCH_CLASSES[concert_midi % 12]}{(concert_midi // 12) - 1}"
            raw_note = _safe_text(getattr(pt, "note_name", None), fallback_note)
            disp_note = transpose_note_name(raw_note, semi) if semi != 0 else raw_note
            disp_note = _safe_text(disp_note, raw_note)
            disp_midi = max(0, min(127, concert_midi + semi))
            cents_val = _safe_finite_float(getattr(pt, "cents_offset", 0.0), 0.0)
            is_bass_band = getattr(pt, "source_band", "full") == "bass"
            bass_tag = tr_key("chroma.pitch.bass_tag") if (freq_hz < 185.0 or is_bass_band) else ""
            if semi != 0:
                pitch_txt = tr_key(
                    "chroma.pitch.transpose",
                    v0=disp_note,
                    v1=disp_midi,
                    v2=raw_note,
                    v3=concert_midi,
                    v4=freq_hz,
                    v5=cents_val,
                    v6=bass_tag,
                )
            else:
                pitch_txt = tr_key(
                    "chroma.pitch.single",
                    v0=disp_note,
                    v1=concert_midi,
                    v2=freq_hz,
                    v3=cents_val,
                )
                if bass_tag:
                    pitch_txt = f"{pitch_txt}{bass_tag}"
            self._set_cached_text(self.pitch_lbl, pitch_txt)
            self.tuning_bar.set_pitch(freq_hz, cents_val)
        else:
            if pt is not None and getattr(pt, "is_polyphonic", False):
                self._set_cached_text(self.pitch_lbl, tr_key("chroma.pitch.polyphonic_line"))
            else:
                fallback_label = _safe_text(getattr(pt, "note_name", None), "-")
                self._set_cached_text(self.pitch_lbl, tr_key("chroma.pitch.fallback", v0=fallback_label))
            self.tuning_bar.set_pitch(None, 0.0)

    def set_beat_feedback_color(self, color: str, *, correlation: float | None = None) -> None:
        tier = str(color or "red").strip().lower()
        if tier not in ("green", "amber", "red"):
            tier = "red"
        self._latest_beat_feedback_color = tier
        css = {
            "green": "#22c55e",
            "amber": "#f59e0b",
            "red": "#ef4444",
        }[tier]
        self.chord_follow_swatch.setStyleSheet(
            f"background-color: {css}; border: 1px solid rgba(255,255,255,0.25); border-radius: 4px;"
        )
        names = {
            "green": tr_key("chroma.color_green"),
            "amber": tr_key("chroma.color_amber"),
            "red": tr_key("chroma.color_red"),
        }
        corr_txt = f" ({correlation:.2f})" if correlation is not None and math.isfinite(correlation) else ""
        self._set_cached_text(
            self.chord_follow_beat_lbl,
            tr_key("chroma.follow_beat_status", v0=names[tier], v1=corr_txt),
        )

    def update_chord_follow_beat(self, snap: AnalysisSnapshot) -> None:
        sym = getattr(snap.chord, "primary", None)
        if sym in (None, "Unknown", "-", "", tr_key("chroma.n_silent")) or getattr(snap.chord, "is_silent", False):
            sym = self._follow_target_chord
        else:
            self._follow_target_chord = str(sym)
        template = chord_follow_target_template(str(sym or ""))
        if template is None or not snap.chroma_12 or len(snap.chroma_12) != 12:
            self.set_beat_feedback_color("red", correlation=0.0)
            return
        corr = chroma_template_correlation(np.asarray(snap.chroma_12, dtype=np.float32), template)
        color = chord_follow_feedback_color(corr)
        self.set_beat_feedback_color(color, correlation=corr)

    def on_practice_beat_generation(self, beat_gen: int, snap: AnalysisSnapshot) -> None:
        if beat_gen == self._last_beat_gen:
            return
        self._last_beat_gen = int(beat_gen)
        self.update_chord_follow_beat(snap)

    def sync_practice_stats(self, total_seconds: float, streak_days: int) -> None:
        ts = max(0.0, float(total_seconds))
        streak = max(0, int(streak_days))
        self._set_cached_text(
            self.practice_stats_lbl,
            tr_key("chroma.practice_stats_fmt", v0=int(round(ts)), v1=streak),
        )

    def update_analysis(self, snap: AnalysisSnapshot, chroma_history: np.ndarray | None = None) -> None:
        previous_key = self._last_snapshot.key.primary if self._last_snapshot is not None else None
        self._last_snapshot = snap
        self._render_harmonic_labels(snap)
        ch = snap.chord
        recent = self._chord_history.recent_chords()
        new_chord = (
            not ch.is_silent and ch.primary not in ("Unknown", "-", tr_key("chroma.n_silent"))
            and (not recent or recent[-1] != ch.primary)
        )
        if new_chord:
            self._chord_history.append(float(getattr(snap, "timestamp", self._progression_clock_sec)), ch.primary)
            self._progression_clock_sec = float(getattr(snap, "timestamp", self._progression_clock_sec)) + 0.05
        eff_key = self._key_lock.resolve_primary(snap.key.primary)
        if new_chord or previous_key != eff_key:
            self._render_recent_progression()

        tp = getattr(snap, "tempo", None)
        if isinstance(tp, TempoEstimate):
            self._latest_tempo_estimate = tp
            off_raw = getattr(tp, "downbeat_offset_sec", None)
            self._latest_downbeat_offset_sec = float(off_raw) if off_raw is not None and math.isfinite(float(off_raw)) else None
        else:
            self._latest_tempo_estimate = None
            self._latest_downbeat_offset_sec = None
        tp_stability = _safe_text(getattr(tp, "stability", None), "Unknown")
        tp_conf = _safe_finite_float(getattr(tp, "confidence_score", 0.0), 0.0)
        bpm_raw = _safe_finite_float(getattr(tp, "bpm", None), -1.0)
        bpm_pips = 0 if bpm_raw <= 0.0 else {"High": 4, "Medium": 3, "Low": 2}.get(tp_stability, 1)
        self._bpm_dots.set_state(bpm_pips)
        if bpm_raw > 0.0:
            self._raw_detected_bpm = bpm_raw
            disp_bpm = round(max(30.0, min(240.0, self._raw_detected_bpm * self._tempo_multiplier)), 1)
            self._latest_detected_bpm = disp_bpm
            if not self.adopt_bpm_btn.isEnabled():
                self.adopt_bpm_btn.setEnabled(True)
            self._set_cached_text(self.bpm_lbl, f"BPM: {disp_bpm:.1f}")
        else:
            self._raw_detected_bpm = None
            self._latest_detected_bpm = None
            if self.adopt_bpm_btn.isEnabled():
                self.adopt_bpm_btn.setEnabled(False)
            self._set_cached_text(self.bpm_lbl, "BPM: Unknown")
        alt_val = _safe_finite_float(getattr(tp, "alt_bpm", None), -1.0)
        alt_txt = tr_key("chroma.bpm.alt_suffix", v0=alt_val) if alt_val > 0.0 else ""
        self._set_cached_text(self.bpm_stab_lbl, tr_key("chroma.bpm.stability_line", v0=tr_status(tp_stability), v1=tp_conf, v2=alt_txt))

        if snap.chroma_12 and len(snap.chroma_12) == 12:
            self._chroma_ballistics.set_target(snap.chroma_12)
            self._chroma_bar_heights[:] = snap.chroma_12
            self._bar_item.setOpts(height=self._chroma_bar_heights)
            if hasattr(self, "_chroma_piano"):
                self._chroma_piano.set_pitch_class_energies(snap.chroma_12)

        if chroma_history is not None and chroma_history.size > 0:
            arr = np.asarray(chroma_history, dtype=np.float32)
            if arr.ndim == 2 and arr.shape[1] != len(PITCH_CLASSES) and arr.shape[0] == len(PITCH_CLASSES):
                arr = arr.T
            self._chroma_img.setImage(arr, autoLevels=False, levels=(0.0, 0.9))
            n_frames = int(arr.shape[0])
            dt = float(getattr(self, "_chroma_frame_dt", 3200.0 / 48000.0))
            dur_s = max(0.1, n_frames * dt)
            self._chroma_img.setRect(QtCore.QRectF(-dur_s, 0.0, dur_s, float(len(PITCH_CLASSES))))

    def _scale_tempo_display(self, factor: float) -> None:
        self._tempo_multiplier = max(0.25, min(4.0, self._tempo_multiplier * float(factor)))
        if self._raw_detected_bpm is not None:
            disp_bpm = round(max(30.0, min(240.0, self._raw_detected_bpm * self._tempo_multiplier)), 1)
            self._latest_detected_bpm = disp_bpm
            self._set_cached_text(self.bpm_lbl, f"BPM: {disp_bpm:.1f}")

    def advance_frame(self, dt: float) -> None:
        self.tuning_bar.advance_frame(dt)
        cur, pk = self._chroma_ballistics.step(dt)
        self._bar_item.setOpts(height=cur)
        self._chroma_peak_item.setData(self._chroma_x_idx, pk, skipFiniteCheck=True)
        if hasattr(self, "_chroma_piano"):
            self._chroma_piano.set_pitch_class_energies(cur)

    def connect_piano_preview(self, callback: Callable[[int], None] | None) -> None:
        if hasattr(self, "_chroma_piano"):
            self._chroma_piano._on_preview = callback


ChromaChordWidget = ChromaAndHarmonyWidget

