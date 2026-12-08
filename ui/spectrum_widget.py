"""PyQtGraph real-time waveform, FFT spectrum, log-frequency spectrum, and bounded spectrogram UI."""

from __future__ import annotations

import logging
import math
import time
from typing import Optional

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from analysis.midi_spectrum import (
    hz_array_to_midi,
    midi_axis_ticks,
    midi_to_hz,
    semitone_energies_from_fft_db,
)
from analysis.pitch import pitch_practice_score
from core.appearance import ANALYSIS_LAYOUTS, Appearance
from core.i18n import bind_combo_item, bind_tr, get_current_language, tr, tr_key, tr_key_lang
from core.models import AnalysisSnapshot
from ui.piano_keyboard import PianoSpectrumKeyboard
from ui.appearance import apply_plot_appearance
from ui.frame_clock import Ballistics
from ui.help_badge import HelpBadge
from ui.acid_style import (
    AcidGraphicOverlay,
    TelemetryHeader,
    TelemetryPulseStrip,
    acid_colormap_lut,
    apply_acid_plot_theme,
    get_acid_palette,
)

logger = logging.getLogger(__name__)

ANALYSIS_VIEWS = {
    "monitor": (((0, 0, 1, 1), (0, 1, 1, 1), (1, 0, 1, 1), (1, 1, 1, 1)), (1, 1, 0), (1, 1, 0)),
    "frequency": (((0, 1, 1, 1), (0, 0, 2, 1), (1, 1, 1, 1), (2, 0, 1, 2)), (2, 3, 2), (3, 2, 0)),
    "history": (((1, 0, 1, 1), (1, 1, 1, 1), (1, 2, 1, 1), (0, 0, 1, 3)), (5, 3, 0), (1, 1, 1)),
}


class _MidiLogFrequencyAxis(pg.AxisItem):
    """Equal spacing per MIDI semitone; labels show Hz and note name."""

    def tickValues(self, minVal, maxVal, size):
        if maxVal <= minVal or size <= 0:
            return []
        span = maxVal - minVal
        min_px = max(44.0, span / 8.0)
        lo = int(math.floor(minVal))
        hi = int(math.ceil(maxVal))
        step = 1
        while (hi - lo) / max(1, step) * min_px > size * 0.92:
            step += 1
        ticks = [float(m) for m in range(lo, hi + 1, step)]
        if not ticks:
            ticks = [(minVal + maxVal) / 2.0]
        return [(float(step), ticks)]

    def tickStrings(self, values, scale, spacing):
        from analysis.pitch import freq_to_note_and_cents

        out: list[str] = []
        for v in values:
            hz = midi_to_hz(float(v))
            note, _ = freq_to_note_and_cents(hz)
            out.append(f"{hz:.0f} Hz {note}")
        return out


class _FftFrequencyAxis(pg.AxisItem):
    """Display readable frequency labels on the FFT's log-scaled axis."""

    def logTickValues(self, minVal, maxVal, size, stdTicks):
        span = maxVal - minVal
        if span <= 0 or size <= 0:
            return []
        offsets = (1, 2, 5) if span >= 1.0 else range(1, 10)
        decades = range(math.floor(minVal), math.ceil(maxVal) + 1)
        min_spacing = 64 * span / size
        ticks = []
        # Give decade labels priority over the intervening labels.
        for multiplier in offsets:
            offset = math.log10(multiplier)
            for decade in decades:
                tick = decade + offset
                if minVal <= tick <= maxVal and all(abs(tick - old) >= min_spacing for old in ticks):
                    ticks.append(tick)
        if not ticks:
            # A deep zoom can put the entire view between two standard frequency ticks.
            ticks = [(minVal + maxVal) / 2]
        return [(min_spacing, sorted(ticks))]

    def tickValues(self, minVal, maxVal, size):
        if not self.logMode:
            return self.logTickValues(minVal, maxVal, size, [])
        return super().tickValues(minVal, maxVal, size)

    def tickStrings(self, values, scale, spacing):
        if not self.logMode:
            return self.logTickStrings(values, scale, spacing)
        return super().tickStrings(values, scale, spacing)

    def logTickStrings(self, values, scale, spacing):
        labels = []
        for tick in values:
            hz = 10**tick * scale
            labels.append(f"{hz / 1000:.4g}k" if hz >= 1000 else f"{hz:.4g}")
        return labels


class SpectrumAnalysisWidget(QtWidgets.QWidget):
    """Lightweight GPU/CPU-friendly PyQtGraph display consuming precomputed AnalysisSnapshot only."""

    hi_res_fft_toggled = QtCore.Signal(bool)
    fft_time_selection_requested = QtCore.Signal(float, float)

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        *,
        analysis_config: Optional["AnalysisConfig"] = None,
    ) -> None:
        super().__init__(parent)
        from core.config import AnalysisConfig

        cfg = analysis_config or AnalysisConfig()
        self._waveform_window_seconds: float = float(cfg.waveform_window_seconds)
        self._waveform_display_points: int = max(1, int(cfg.waveform_display_points))
        self._cached_wave_x: np.ndarray = np.linspace(
            -self._waveform_window_seconds, 0.0, self._waveform_display_points, dtype=np.float32
        )
        self._cached_fft_freqs: Optional[list[float]] = None
        self._fft_x: Optional[np.ndarray] = None
        self._fft_slope_offset: Optional[np.ndarray] = None
        self._fft_ballistics: Optional[Ballistics] = None
        self._last_text_t: float = 0.0
        self._clip_latched: bool = False
        self._cached_texts: dict[str, str] = {}
        self._last_level_val: int = -1
        self._default_spec_lut: Optional[np.ndarray] = None
        self._metric_overlays: list[AcidGraphicOverlay] = []
        self._compact_mode: bool = False
        self._eyebrow_labels: list[QtWidgets.QLabel] = []
        self._metric_cards: list[QtWidgets.QFrame] = []
        self._fft_scale_mode: str = "hz_log"
        self._fft_selection_active: bool = False
        self._avg_fft_db: Optional[np.ndarray] = None
        self._avg_fft_freqs: Optional[list[float]] = None
        self._piano_midi_lo = 48
        self._piano_midi_hi = 83

        root = QtWidgets.QVBoxLayout(self)
        self._root_layout = root
        root.setContentsMargins(10, 6, 10, 8)
        root.setSpacing(6)
        self._header = TelemetryHeader("AUDIO SPECTRUM // REALTIME", "")
        bind_tr(self._header.title_lbl, "spectrum.realtime_spectrum_waveform_analysis")
        self._pulse_strip = TelemetryPulseStrip(bar_count=10)
        self._header.add_right_widget(self._pulse_strip)
        self._slope_combo = QtWidgets.QComboBox()
        for lbl, slp in (("0 dB/oct", 0.0), ("3 dB/oct", 3.0), ("4.5 dB/oct", 4.5)):
            self._slope_combo.addItem(lbl, slp)
        bind_tr(self._slope_combo, "spectrum.fft_spectrum_slope_tilt_db_oct", setter="setToolTip")
        self._slope_combo.currentIndexChanged.connect(self._on_slope_changed)
        self._header.add_right_widget(self._slope_combo)
        self._hi_res_fft_btn = QtWidgets.QPushButton("8192 FFT")
        self._hi_res_fft_btn.setCheckable(True)
        bind_tr(self._hi_res_fft_btn, "spectrum.hi_res_fft_tip", setter="setToolTip")
        self._hi_res_fft_btn.toggled.connect(self._on_hi_res_fft_toggled)
        self._header.add_right_widget(self._hi_res_fft_btn)
        self._fft_scale_combo = QtWidgets.QComboBox()
        bind_tr(self._fft_scale_combo, "spectrum.fft_scale_tip", setter="setToolTip")
        self._fft_scale_combo.addItem("", "hz_log")
        self._fft_scale_combo.addItem("", "midi_log")
        bind_combo_item(self._fft_scale_combo, 0, "spectrum.fft_scale.hz_log")
        bind_combo_item(self._fft_scale_combo, 1, "spectrum.fft_scale.midi_log")
        self._fft_scale_combo.currentIndexChanged.connect(self._on_fft_scale_changed)
        self._header.add_right_widget(self._fft_scale_combo)
        self._clip_latch_btn = QtWidgets.QPushButton("CLIP")
        self._clip_latch_btn.setCheckable(True)
        self._clip_latch_btn.setEnabled(False)
        bind_tr(self._clip_latch_btn, "spectrum.peak_0_3_dbfs_clip_latch_indicator_click_to_clear", setter="setToolTip")
        self._clip_latch_btn.clicked.connect(self._clear_clip_latch)
        self._header.add_right_widget(self._clip_latch_btn)
        self.view_combo = QtWidgets.QComboBox()
        self.view_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        bind_tr(self.view_combo, "spectrum.live_analysis_layout", setter="setAccessibleName")
        for key, name in ANALYSIS_LAYOUTS.items():
            self.view_combo.addItem(name, key)
        self._header.add_right_widget(self.view_combo)
        self._header.add_right_widget(
            HelpBadge(
                tr_key("spectrum.help.live_analysis_layouts_4_acoustic_plots"),
                tr_key("spectrum.help.layout_body"),
            )
        )
        root.addWidget(self._header)

        metrics = QtWidgets.QHBoxLayout()
        metrics.setSpacing(8)
        self.pitch_label = QtWidgets.QLabel("—")
        self.pitch_label.setObjectName("analysisPitch")
        self.pitch_detail = QtWidgets.QLabel()
        self.pitch_detail.setObjectName("analysisCaption")
        self.pitch_detail.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.pitch_practice_score_lbl = QtWidgets.QLabel()
        bind_tr(self.pitch_practice_score_lbl, "spectrum.pitch_practice_dash")
        self.pitch_practice_score_lbl.setObjectName("chromaCaption")
        bind_tr(self.pitch_practice_score_lbl, "spectrum.pitch_practice_tip", setter="setToolTip")
        self.pitch_practice_score_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.pitch_practice_score_lbl.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self._pitch_detail_row = QtWidgets.QWidget()
        self._pitch_detail_row.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        pitch_detail_l = QtWidgets.QHBoxLayout(self._pitch_detail_row)
        pitch_detail_l.setContentsMargins(0, 0, 0, 0)
        pitch_detail_l.setSpacing(8)
        pitch_detail_l.addWidget(self.pitch_detail, 3)
        pitch_detail_l.addWidget(self.pitch_practice_score_lbl, 2)
        self.rms_label = QtWidgets.QLabel("−120.0 dBFS")
        self.peak_label = QtWidgets.QLabel("−120.0 dBFS")
        self.window_label = QtWidgets.QLabel("0.0 / 120 s")
        self.level_meter = QtWidgets.QProgressBar()
        self.level_meter.setObjectName("analysisLevel")
        self.level_meter.setRange(0, 60)
        self.level_meter.setValue(0)
        self.level_meter.setTextVisible(False)
        bind_tr(self.level_meter, "spectrum.rms_level_60_to_0_dbfs", setter="setAccessibleName")
        self.level_meter.setFixedHeight(4)
        for eyebrow, caption_key, value, detail, stretch, rail, help_key in (
            (
                "PITCH // F0",
                "spectrum.metric.fundamental_pitch",
                self.pitch_label,
                self._pitch_detail_row,
                5,
                "primary",
                "spectrum.help.pitch_body",
            ),
            (
                "LEVEL // RMS",
                "spectrum.metric.rms_caption",
                self.rms_label,
                self.level_meter,
                4,
                "secondary",
                "spectrum.help.rms_body",
            ),
            (
                "PEAK // dBFS",
                "spectrum.metric.peak_caption",
                self.peak_label,
                None,
                3,
                "secondary",
                "spectrum.help.peak_body",
            ),
            (
                "RING // BUFFER",
                "spectrum.metric.ring_buffer",
                self.window_label,
                None,
                3,
                "primary",
                "spectrum.help.ring_body",
            ),
        ):
            card = self._metric_card(eyebrow, caption_key, value, detail, accent_rail=rail, help_key=help_key)
            self._metric_cards.append(card)
            ov = AcidGraphicOverlay(card, stencil="")
            ov.setVisible(False)
            self._metric_overlays.append(ov)
            metrics.addWidget(card, stretch)
        root.addLayout(metrics)
        self._plot_stack = QtWidgets.QStackedWidget()
        self._grid_page = QtWidgets.QWidget()
        self._plot_grid = QtWidgets.QGridLayout(self._grid_page)
        self._plot_grid.setContentsMargins(0, 0, 0, 0)
        self._plot_grid.setSpacing(8)
        self._plot_stack.addWidget(self._grid_page)

        self._compact_tabs = QtWidgets.QTabWidget()
        self._compact_tab1 = QtWidgets.QWidget()
        self._compact_tab1_l = QtWidgets.QHBoxLayout(self._compact_tab1)
        self._compact_tab1_l.setContentsMargins(0, 2, 0, 0)
        self._compact_tab1_l.setSpacing(6)
        self._compact_tab2 = QtWidgets.QWidget()
        self._compact_tab2_l = QtWidgets.QHBoxLayout(self._compact_tab2)
        self._compact_tab2_l.setContentsMargins(0, 2, 0, 0)
        self._compact_tab2_l.setSpacing(6)
        self._compact_tabs.addTab(self._compact_tab1, tr_key("spectrum.tab.waveform_and_fft"))
        self._compact_tabs.addTab(self._compact_tab2, tr_key("spectrum.tab.bands_and_spectrogram"))
        self._plot_stack.addWidget(self._compact_tabs)
        root.addWidget(self._plot_stack, 1)

        # Row 1: Waveform
        self._wave_auto_gain: bool = True
        self._wave_gain_scale: float = 1.0
        self.wave_plot = pg.PlotWidget()
        self.wave_plot.setLabel("bottom", tr_key("spectrum.axis.time_sec"), **{"font-size": "9pt"})
        self.wave_plot.setBackground("#F8FAFC")
        self.wave_plot.setYRange(-1.05, 1.05)
        self.wave_plot.showGrid(x=True, y=True, alpha=0.22)
        self._wave_max_curve = self.wave_plot.plot(pen=pg.mkPen("#0F766E", width=1.2))
        self._wave_min_curve = self.wave_plot.plot(pen=pg.mkPen("#0F766E", width=1.2))
        self._wave_fill = pg.FillBetweenItem(
            self._wave_min_curve,
            self._wave_max_curve,
            brush=pg.mkBrush(15, 118, 110, 72),
        )
        self.wave_plot.addItem(self._wave_fill)
        for wc in (self._wave_max_curve, self._wave_min_curve):
            wc.setClipToView(True)
            wc.setDownsampling(auto=True, method="peak")
        frequency_axis = _FftFrequencyAxis(orientation="bottom")
        self.fft_plot = pg.PlotWidget(axisItems={"bottom": frequency_axis})
        self.fft_plot.setBackground("#F8FAFC")
        self.fft_plot.setLabel("bottom", tr_key("spectrum.axis.freq_hz"), **{"font-size": "9pt"})
        self.fft_plot.setYRange(-95, 5)
        self.fft_plot.setLogMode(x=False, y=False)
        self.fft_plot.showGrid(x=True, y=True, alpha=0.22)
        self._fft_curve = self.fft_plot.plot(pen=pg.mkPen("#00A878", width=1.5))
        self._fft_peak_curve = self.fft_plot.plot(
            pen=pg.mkPen("#F59E0B", width=1.0, style=QtCore.Qt.PenStyle.DashLine)
        )
        log_axis = _FftFrequencyAxis(orientation="bottom")
        self.log_plot = pg.PlotWidget(axisItems={"bottom": log_axis})
        self.log_plot.setBackground("#F8FAFC")
        self.log_plot.setLabel("bottom", tr_key("spectrum.axis.freq_hz"), **{"font-size": "9pt"})
        self.log_plot.setLogMode(x=True, y=False)
        self.log_plot.setYRange(-95, 5)
        self.log_plot.showGrid(x=True, y=True, alpha=0.22)
        self._log_curve = self.log_plot.plot(
            pen=pg.mkPen("#0284C7", width=1.8),
            fillLevel=-95,
            brush=(2, 132, 199, 34),
        )
        from core.config import AnalysisConfig

        n_bins = int(AnalysisConfig().log_freq_bins)
        self.spec_plot = pg.PlotWidget()
        self.spec_plot.setBackground("#F8FAFC")
        self.spec_plot.setLabel("bottom", tr_key("spectrum.axis.time_s"), **{"font-size": "9pt"})
        self.spec_plot.setLabel("left", tr_key("spectrum.axis.freq_hz"), **{"font-size": "9pt"})
        self.spec_plot.setYRange(0, n_bins, padding=0)
        self.spec_plot.setXRange(-30.0, 0.0, padding=0)
        self.spec_plot.enableAutoRange(axis="x", enable=False)
        self.spec_plot.getAxis("bottom").enableAutoSIPrefix(False)
        self._spec_n_bins = n_bins
        self._spec_bin_freqs = np.geomspace(27.5, 16000.0, n_bins)
        self._refresh_axis_ticks()
        self._spec_img = pg.ImageItem()
        self._spec_img.setLookupTable(acid_colormap_lut("spectrogram", "light"))
        self.spec_plot.addItem(self._spec_img)
        self._spec_empty_item = pg.TextItem(
            text=tr_key("spectrum.spec.await_capture"),
            color=(120, 130, 145, 190),
            anchor=(0.5, 0.5),
        )
        self._spec_empty_item.setPos(-15.0, float(n_bins) * 0.5)
        self.spec_plot.addItem(self._spec_empty_item)
        self._spec_sel_region = pg.LinearRegionItem(
            values=(-8.0, -2.0),
            brush=pg.mkBrush(0, 168, 120, 42),
            movable=True,
            pen=pg.mkPen("#00A878", width=1.2),
        )
        self._spec_sel_region.setZValue(8)
        self._spec_sel_region.sigRegionChangeFinished.connect(self._on_spec_selection_finished)
        self.spec_plot.addItem(self._spec_sel_region)
        self._syncing_spec_region = False
        self._has_spec_data: bool = False
        self._piano_keyboard = PianoSpectrumKeyboard(midi_lo=self._piano_midi_lo, midi_hi=self._piano_midi_hi)
        self._plots = (self.wave_plot, self.fft_plot, self.log_plot, self.spec_plot)
        for p in self._plots:
            try:
                p.hideButtons()
            except Exception:
                logger.debug("PyQtGraph hideButtons failed", exc_info=True)
            p.getAxis("left").setWidth(46)
        self._FFT_HOLD_SEC = 1.5
        self._FFT_PEAK_FALL_RATE = 12.0
        self._refresh_plot_tooltips(get_current_language())
        from core.config import AnalysisConfig

        spec_hist_sec = int(AnalysisConfig().spectrum_history_seconds)
        self._wave_gain_btn = QtWidgets.QPushButton()
        bind_tr(self._wave_gain_btn, "spectrum.wave.auto_gain")
        self._wave_gain_btn.setObjectName("miniToolbarBtn")
        self._wave_gain_btn.setCheckable(True)
        self._wave_gain_btn.setChecked(True)
        self._wave_gain_btn.setAutoDefault(False)
        self._wave_gain_btn.setMaximumHeight(18)
        self._wave_gain_btn.setStyleSheet("QPushButton { padding: 0px 6px; min-height: 16px; max-height: 18px; font-size: 9px; }")
        bind_tr(self._wave_gain_btn, "spectrum.toggle_waveform_auto_gain_vs_fixed_1_range", setter="setToolTip")
        self._wave_gain_btn.toggled.connect(self.set_wave_auto_gain)

        self._chart_cards = tuple(
            self._chart_card(
                tag,
                key,
                unit,
                plot,
                extra_widget=(self._wave_gain_btn if tag == "CH-01" else None),
                footer_widget=(self._piano_keyboard if tag == "CH-02" else None),
            )
            for tag, key, unit, plot in zip(
                ("CH-01", "CH-02", "CH-03", "CH-04"),
                (
                    "spectrum.chart.live_waveform",
                    "spectrum.chart.fft_spectrum",
                    "spectrum.chart.log_band_energy",
                    "spectrum.chart.recent_spectrogram",
                ),
                ("AMP", "dBFS", "LOG BANDS", f"{spec_hist_sec}S HISTORY"),
                self._plots,
            )
        )
        self.view_combo.currentIndexChanged.connect(self._arrange_plots)
        self._arrange_plots()

    def update_telemetry(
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
        self._pulse_strip.set_telemetry(
            energy=energy,
            climax=climax,
            strength=s_val,
            reactive=reactive,
            locked=locked,
            phase=phase,
        )

    def apply_theme(
        self,
        appearance: Appearance,
        *,
        system_is_dark: Optional[bool] = None,
        acid_variant: Optional[str] = None,
    ) -> None:
        if hasattr(self, "_spec_empty_item"):
            self._spec_empty_item.setText(tr_key("spectrum.spec.await_capture"))
            self._spec_empty_item.setVisible(not self._has_spec_data)
        self._refresh_plot_tooltips(getattr(appearance, "language", get_current_language()))
        if hasattr(self, "_fft_scale_combo"):
            self._apply_fft_axis_mode()
        if acid_variant in ("light", "dark"):
            p = get_acid_palette(acid_variant)
            self._pulse_strip.set_theme_color(p.accent)
            cross = QtGui.QColor(241, 242, 236, 55) if acid_variant == "dark" else QtGui.QColor(9, 13, 20, 45)
            stencil = QtGui.QColor(241, 242, 236, 14) if acid_variant == "dark" else QtGui.QColor(9, 13, 20, 11)
            checker = QtGui.QColor(206, 255, 24, 175) if acid_variant == "dark" else QtGui.QColor(0, 168, 120, 165)
            for ov in self._metric_overlays:
                ov.set_colors(cross, stencil, checker)
                ov.setVisible(True)
                ov.raise_()
            for plot in self._plots:
                apply_acid_plot_theme(plot, appearance, acid_variant)
            wave_pen = pg.mkPen(p.plot_wave, width=1.2)
            self._wave_max_curve.setPen(wave_pen)
            self._wave_min_curve.setPen(wave_pen)
            wqc = QtGui.QColor(p.plot_wave)
            self._wave_fill.setBrush(pg.mkBrush(wqc.red(), wqc.green(), wqc.blue(), 64 if acid_variant == "light" else 76))
            self._fft_curve.setPen(pg.mkPen(p.plot_fft, width=1.5))
            qc = QtGui.QColor(p.plot_log)
            self._log_curve.setPen(pg.mkPen(p.plot_log, width=1.8))
            self._log_curve.setBrush((qc.red(), qc.green(), qc.blue(), 34 if acid_variant == "light" else 42))
            self._spec_img.setLookupTable(acid_colormap_lut("spectrogram", acid_variant))
            return

        for ov in self._metric_overlays:
            ov.setVisible(False)

        mode = appearance.resolve_theme_mode(system_is_dark=system_is_dark)
        _bg, _fg, accent = appearance.effective_colors(system_is_dark=system_is_dark)
        self._pulse_strip.set_theme_color(accent)
        for plot in self._plots:
            apply_plot_appearance(plot, appearance, system_is_dark=system_is_dark)
        wave_pen = pg.mkPen(accent, width=1.2)
        self._wave_max_curve.setPen(wave_pen)
        self._wave_min_curve.setPen(wave_pen)
        wqc = QtGui.QColor(accent)
        self._wave_fill.setBrush(pg.mkBrush(wqc.red(), wqc.green(), wqc.blue(), 64 if mode == "light" else 76))
        fft_color = "#0D9488" if mode == "light" else "#2EC27E"
        self._fft_curve.setPen(pg.mkPen(fft_color, width=1.5))
        log_color = "#C2410C" if mode == "light" else "#F5A623"
        qc = QtGui.QColor(log_color)
        self._log_curve.setPen(pg.mkPen(log_color, width=1.8))
        self._log_curve.setBrush((qc.red(), qc.green(), qc.blue(), 38 if mode == "light" else 45))
        self._spec_img.setLookupTable(acid_colormap_lut("spectrogram", "light" if mode == "light" else "dark"))

    def _metric_card(
        self,
        eyebrow: str,
        caption_key: str,
        value,
        detail,
        *,
        accent_rail: str = "primary",
        help_key: str = "",
    ):
        card = QtWidgets.QFrame()
        card.setObjectName("analysisMetric")
        card.setProperty("accentRail", accent_rail)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(11, 7, 11, 7)
        layout.setSpacing(2)
        top_row = QtWidgets.QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)
        eb = QtWidgets.QLabel(eyebrow)
        eb.setObjectName("telemetryEyebrow")
        self._eyebrow_labels.append(eb)
        title = QtWidgets.QLabel()
        bind_tr(title, caption_key)
        title.setObjectName("analysisCaption")
        top_row.addWidget(eb)
        top_row.addWidget(title, 1)
        if help_key:
            # Store the Chinese source so a later language switch can use the catalog.
            top_row.addWidget(
                HelpBadge(
                    f"{eyebrow} · {tr_key_lang(caption_key, 'zh')}",
                    tr_key_lang(help_key, "zh"),
                )
            )
        layout.addLayout(top_row)
        if not value.objectName():
            value.setObjectName("analysisValue")
        layout.addWidget(value)
        if detail is not None:
            if isinstance(detail, QtWidgets.QLabel):
                detail.setObjectName("analysisCaption")
            layout.addWidget(detail)
        layout.addStretch(1)
        return card

    def set_compact_mode(self, compact: bool, *, compact_cards: Optional[bool] = None) -> None:
        compact = bool(compact)
        cards_compact = compact if compact_cards is None else bool(compact_cards)
        if self._compact_mode == compact and getattr(self, "_cards_compact", None) == cards_compact:
            return
        self._compact_mode = compact
        self._cards_compact = cards_compact
        if cards_compact:
            self._root_layout.setContentsMargins(6, 0, 6, 0)
            self._root_layout.setSpacing(2)
            self._plot_grid.setSpacing(4)
            self._header.setMaximumHeight(16777215)
        else:
            self._root_layout.setContentsMargins(10, 6, 10, 8)
            self._root_layout.setSpacing(6)
            self._plot_grid.setSpacing(8)
            self._header.setMaximumHeight(16777215)
        for eb in self._eyebrow_labels:
            eb.setVisible(not cards_compact)
        self._pitch_detail_row.setVisible(not cards_compact)
        self.pitch_detail.setVisible(not cards_compact)
        self.pitch_practice_score_lbl.setVisible(not cards_compact)
        self.level_meter.setVisible(not cards_compact)
        for lbl, px in (
            (self.pitch_label, 14),
            (self.rms_label, 13),
            (self.peak_label, 13),
            (self.window_label, 13),
        ):
            lbl.setStyleSheet(f"font-size: {px}px; font-weight: 700;" if cards_compact else "")
            lbl.updateGeometry()
        for card in self._metric_cards:
            card.setMaximumHeight(16777215)
            lay = card.layout()
            if lay is not None:
                lay.setContentsMargins(8 if cards_compact else 11, 2 if cards_compact else 7, 8 if cards_compact else 11, 2 if cards_compact else 7)
                lay.setSpacing(0 if cards_compact else 2)
                lay.activate()
            card.updateGeometry()
        self._arrange_plots()
        self._refresh_axis_ticks()

    def _refresh_plot_tooltips(self, lang: str) -> None:
        from core.i18n import tr

        ball = getattr(self, "_fft_ballistics", None)
        hold = float(getattr(ball, "hold_sec", getattr(self, "_FFT_HOLD_SEC", 1.5)))
        fall = float(getattr(ball, "peak_fall_rate", getattr(self, "_FFT_PEAK_FALL_RATE", 12.0)))
        secs = float(getattr(self, "_waveform_window_seconds", 4.0))

        fft_tip = tr(
            f"实线：当前频谱。黄色虚线：峰值保持，保留 {hold:g} 秒，之后每秒回落 {fall:g} dB。",
            f"Solid line: current spectrum. Yellow dashed line: peak hold for {hold:g} s, then falling at {fall:g} dB/s.",
            f"실선: 현재 스펙트럼. 노란색 점선: 피크 홀드({hold:g}초 유지 후 초당 {fall:g} dB 하강).",
            f"実線: 現在のスペクトラム。黄色い破線: ピークホールド（{hold:g} 秒保持後、毎秒 {fall:g} dB 減衰）。",
            lang=lang,
        )
        self.fft_plot.setProperty("_ls_dynamic_tip", True)
        self.fft_plot.setToolTip(fft_tip)
        fft_vp = self.fft_plot.viewport()
        if fft_vp is not None:
            fft_vp.setProperty("_ls_dynamic_tip", True)
            fft_vp.setToolTip(fft_tip)

        wave_tip = tr(
            f"最近 {secs:g} 秒的振幅包络：每一小段的最高点和最低点，中间填充。新的声音从右侧进入，向左移出。开启「自动增益」时，小信号会放大显示。",
            f"Amplitude envelope over the last {secs:g} s: min/max range per slice with filled interior. New audio enters from the right and scrolls left. With Auto Gain enabled, quiet signals are scaled up.",
            f"최근 {secs:g}초 진폭 포락선: 각 구간의 최댓값과 최솟값 사이를 채워 표시합니다. 새 소리는 오른쪽에서 들어와 왼쪽으로 이동하며, '자동 게인'을 켜면 작은 신호가 확대됩니다.",
            f"直近 {secs:g} 秒の振幅エンベロープ: 各区間の最大値と最小値の間を塗りつぶして表示します。新しい音は右から入り左へ流れ、「オートゲイン」有効時は小信号が拡大表示されます。",
            lang=lang,
        )
        self.wave_plot.setProperty("_ls_dynamic_tip", True)
        self.wave_plot.setToolTip(wave_tip)
        wave_vp = self.wave_plot.viewport()
        if wave_vp is not None:
            wave_vp.setProperty("_ls_dynamic_tip", True)
            wave_vp.setToolTip(wave_tip)

    def _refresh_axis_ticks(self) -> None:
        """Adapt spectrogram and FFT Y-axis ticks to available pixel height (>= 1.6x font height)."""
        font_h = max(10.0, float(self.fontMetrics().height()))
        min_px_gap = 1.6 * font_h

        # 1. Spectrogram left axis (frequency bins)
        spec_h = float(max(40, self.spec_plot.height() - 28))
        n_bins = max(2, int(getattr(self, "_spec_n_bins", 96)))
        bin_freqs = getattr(self, "_spec_bin_freqs", np.geomspace(27.5, 16000.0, n_bins))
        tick_freqs = (31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
        kept_spec: list[tuple[float, str]] = []
        last_px: Optional[float] = None
        for f in tick_freqs:
            y_val = float(np.interp(np.log(f), np.log(bin_freqs), np.arange(n_bins)))
            px_y = (y_val / float(n_bins - 1)) * spec_h
            if last_px is None or (px_y - last_px) >= min_px_gap:
                lbl = f"{int(f // 1000)}k" if f >= 1000.0 else f"{f:g}"
                kept_spec.append((y_val, lbl))
                last_px = px_y
        lang = get_current_language()
        self.spec_plot.getAxis("left").setTicks([kept_spec])
        self.spec_plot.setLabel("left", "" if spec_h < 90.0 else tr_key("spectrum.axis.freq_hz"), **{"font-size": "9pt"})

        # 2. FFT & Log-band Y-axis (-95..5 dBFS) fixed ticks: 0 / -30 / -60 / -90 dB
        db_candidates = (-90.0, -60.0, -30.0, 0.0)
        for plot in (self.fft_plot, self.log_plot):
            ph = float(max(40, plot.height() - 28))
            kept_db: list[tuple[float, str]] = []
            prev_db_px: Optional[float] = None
            for db in db_candidates:
                px_y = ((db - (-95.0)) / 100.0) * ph
                if prev_db_px is None or (px_y - prev_db_px) >= min_px_gap:
                    kept_db.append((db, f"{int(db)}"))
                    prev_db_px = px_y
            plot.getAxis("left").setTicks([kept_db])
        fft_axis_key = "spectrum.axis.freq_midi_equal" if self._fft_scale_mode == "midi_log" else "spectrum.axis.freq_hz"
        for plot, axis_key in (
            (self.wave_plot, "spectrum.axis.time_sec"),
            (self.fft_plot, fft_axis_key),
            (self.log_plot, "spectrum.axis.freq_hz"),
            (self.spec_plot, "spectrum.axis.time_s"),
        ):
            plot.setLabel("bottom", "" if plot.height() < 150 else tr_key(axis_key), **{"font-size": "9pt"})

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        win = self.window()
        if win is not None and win is not self:
            compact = win.height() < 760 or (win.isVisible() and self.height() < 360)
        else:
            compact = self.height() < 360
        cards_compact = compact or (self.height() < 460)
        self.set_compact_mode(compact, compact_cards=cards_compact)
        self._header.setVisible(self.height() >= 255)
        self._refresh_axis_ticks()

    def _arrange_plots(self) -> None:
        for card in self._chart_cards:
            self._plot_grid.removeWidget(card)
            self._compact_tab1_l.removeWidget(card)
            self._compact_tab2_l.removeWidget(card)

        if self._compact_mode:
            self._compact_tab1_l.addWidget(self._chart_cards[0], 1)
            self._compact_tab1_l.addWidget(self._chart_cards[1], 1)
            self._compact_tab2_l.addWidget(self._chart_cards[2], 1)
            self._compact_tab2_l.addWidget(self._chart_cards[3], 1)
            self._plot_stack.setCurrentWidget(self._compact_tabs)
            return

        self._plot_stack.setCurrentWidget(self._grid_page)
        view_key = self.view_combo.currentData()
        positions, rows, columns = ANALYSIS_VIEWS[view_key]
        for card, position in zip(self._chart_cards, positions):
            self._plot_grid.addWidget(card, *position)
        for index, weight in enumerate(rows):
            self._plot_grid.setRowStretch(index, weight)
        for index, weight in enumerate(columns):
            self._plot_grid.setColumnStretch(index, weight)

    def _chart_card(
        self,
        tag: str,
        name_key: str,
        unit: str,
        plot: pg.PlotWidget,
        *,
        extra_widget: Optional[QtWidgets.QWidget] = None,
        footer_widget: Optional[QtWidgets.QWidget] = None,
    ) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("analysisChart")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(2, 5, 2, 2)
        layout.setSpacing(3)
        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(8, 0, 8, 0)
        header.setSpacing(6)
        tag_lbl = QtWidgets.QLabel(tag)
        tag_lbl.setObjectName("telemetryEyebrow")
        title = QtWidgets.QLabel()
        bind_tr(title, name_key)
        title.setObjectName("analysisChartHeading")
        caption = QtWidgets.QLabel(unit)
        caption.setObjectName("telemetryPill")
        header.addWidget(tag_lbl)
        header.addWidget(title, 1)
        if extra_widget is not None:
            header.addWidget(extra_widget)
        header.addWidget(caption)
        layout.addLayout(header)
        plot.setMinimumHeight(54)
        layout.addWidget(plot, 1)
        if footer_widget is not None:
            layout.addWidget(footer_widget)
        return card

    def _set_text_cached(self, key: str, lbl: QtWidgets.QLabel, text: str) -> None:
        lang = get_current_language()
        rendered = text
        cache_val = f"{lang}:{rendered}"
        if self._cached_texts.get(key) != cache_val:
            self._cached_texts[key] = cache_val
            lbl.setProperty("_ls_orig_text", text)
            lbl.setText(rendered)

    def _on_slope_changed(self) -> None:
        self._fft_slope_offset = None

    def _on_hi_res_fft_toggled(self, checked: bool) -> None:
        self._cached_fft_freqs = None
        self._fft_x = None
        self._fft_slope_offset = None
        self._fft_ballistics = None
        self.hi_res_fft_toggled.emit(bool(checked))

    def set_hi_res_fft_display(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._hi_res_fft_btn.isChecked() == enabled:
            return
        self._hi_res_fft_btn.blockSignals(True)
        self._hi_res_fft_btn.setChecked(enabled)
        self._hi_res_fft_btn.blockSignals(False)
        self._on_hi_res_fft_toggled(enabled)

    def _clear_clip_latch(self) -> None:
        self._clip_latched = False
        self._clip_latch_btn.setChecked(False)
        self._clip_latch_btn.setEnabled(False)

    def advance_frame(self, dt: float) -> None:
        if self._fft_ballistics is not None and self._fft_x is not None:
            cur, pk = self._fft_ballistics.step(dt)
            self._fft_curve.setData(self._fft_x, cur, skipFiniteCheck=True)
            self._fft_peak_curve.setData(self._fft_x, pk, skipFiniteCheck=True)

    def set_wave_auto_gain(self, enabled: bool) -> None:
        self._wave_auto_gain = bool(enabled)
        if hasattr(self, "_wave_gain_btn"):
            self._wave_gain_btn.blockSignals(True)
            self._wave_gain_btn.setChecked(self._wave_auto_gain)
            self._wave_gain_btn.setText(tr_key("spectrum.wave.auto_gain") if self._wave_auto_gain else tr_key("spectrum.wave.fixed_range"))
            self._wave_gain_btn.blockSignals(False)
        if not self._wave_auto_gain:
            self._wave_gain_scale = 1.05
            self.wave_plot.setYRange(-1.05, 1.05, padding=0)

    def _apply_waveform_auto_gain(self, w_min: np.ndarray, w_max: np.ndarray) -> None:
        if not self._wave_auto_gain:
            return
        if w_min.size == 0 or w_max.size == 0:
            return
        peak = max(float(np.max(np.abs(w_min))), float(np.max(np.abs(w_max))))
        target = max(0.1, min(1.05, 1.2 * peak))
        alpha = 0.5 if target > self._wave_gain_scale else 0.2
        self._wave_gain_scale = (1.0 - alpha) * self._wave_gain_scale + alpha * target
        self.wave_plot.setYRange(-self._wave_gain_scale, self._wave_gain_scale, padding=0)

    def update_snapshot(self, snap: AnalysisSnapshot, spectrogram: np.ndarray | None = None) -> None:
        self.update_analysis(snap, spectrogram)

    def update_analysis(self, snap: AnalysisSnapshot, spectrogram: np.ndarray | None = None) -> None:
        if snap.peak_dbfs > -0.3 and not self._clip_latched:
            self._clip_latched = True
            self._clip_latch_btn.setEnabled(True)
            self._clip_latch_btn.setChecked(True)

        now = time.monotonic()
        if now - self._last_text_t >= 0.18:
            self._last_text_t = now
            self._set_text_cached("rms", self.rms_label, f"{snap.rms_dbfs:.1f} dBFS")
            self._set_text_cached("peak", self.peak_label, f"{snap.peak_dbfs:.1f} dBFS")

        lvl = round(max(0.0, min(60.0, snap.rms_dbfs + 60)))
        if lvl != self._last_level_val:
            self._last_level_val = lvl
            self.level_meter.setValue(lvl)
        pscore = pitch_practice_score(
            snap.pitch.cents_offset,
            snap.pitch.frequency_hz,
            is_polyphonic=bool(getattr(snap.pitch, "is_polyphonic", False)),
        )
        if pscore is None:
            self._set_text_cached("pitch_practice", self.pitch_practice_score_lbl, tr_key("spectrum.pitch_practice_dash"))
        else:
            self._set_text_cached("pitch_practice", self.pitch_practice_score_lbl, tr_key("spectrum.pitch_practice_fmt", v0=pscore))

        if snap.pitch.frequency_hz is not None:
            if getattr(snap.pitch, "source_band", "full") == "bass":
                self._set_text_cached(
                    "pitch",
                    self.pitch_label,
                    tr_key("spectrum.pitch.bass_line", v0=snap.pitch.note_name, v1=snap.pitch.cents_offset),
                )
                self._set_text_cached(
                    "pitch_det",
                    self.pitch_detail,
                    tr_key("spectrum.pitch.bass_detail", v0=snap.pitch.frequency_hz),
                )
            else:
                self._set_text_cached("pitch", self.pitch_label, snap.pitch.note_name or "—")
                self._set_text_cached(
                    "pitch_det",
                    self.pitch_detail,
                    tr_key("spectrum.pitch.hz_cents", v0=snap.pitch.frequency_hz, v1=snap.pitch.cents_offset),
                )
        elif getattr(snap.pitch, "is_polyphonic", False):
            self._set_text_cached("pitch", self.pitch_label, tr_key("spectrum.pitch.polyphonic"))
            self._set_text_cached("pitch_det", self.pitch_detail, tr_key("spectrum.pitch.polyphonic_none"))
        else:
            self._set_text_cached("pitch", self.pitch_label, "—")
            self._set_text_cached("pitch_det", self.pitch_detail, tr_key("spectrum.pitch.waiting"))
        self._set_text_cached("window", self.window_label, f"{snap.window_seconds:.1f} / 120 s")

        if snap.waveform_min and snap.waveform_max:
            n_w = len(snap.waveform_min)
            if self._cached_wave_x.shape[0] != n_w:
                self._cached_wave_x = np.linspace(-self._waveform_window_seconds, 0.0, n_w, dtype=np.float32)
            w_max = np.asarray(snap.waveform_max, dtype=np.float32)
            w_min = np.asarray(snap.waveform_min, dtype=np.float32)
            self._apply_waveform_auto_gain(w_min, w_max)
            self._wave_max_curve.setData(self._cached_wave_x, w_max, skipFiniteCheck=True)
            self._wave_min_curve.setData(self._cached_wave_x, w_min, skipFiniteCheck=True)

        if self._fft_selection_active and self._avg_fft_db is not None and self._avg_fft_freqs:
            self._push_fft_curve(self._avg_fft_freqs, self._avg_fft_db)
        elif snap.fft_freqs_hz and snap.fft_db:
            if self._cached_fft_freqs is not snap.fft_freqs_hz and self._cached_fft_freqs != snap.fft_freqs_hz:
                freqs = np.asarray(snap.fft_freqs_hz, dtype=np.float32)
                valid = freqs > 0
                self._cached_fft_freqs = snap.fft_freqs_hz
                self._fft_valid_mask = valid
                self._fft_x = self._fft_x_from_freqs(freqs, valid)
                self._fft_slope_offset = None
                if self._fft_x is not None and self._fft_x.size > 0:
                    self._fft_ballistics = Ballistics(
                        int(self._fft_x.shape[0]),
                        floor_val=-120.0,
                        release_rate=20.0,
                        hold_sec=self._FFT_HOLD_SEC,
                        peak_fall_rate=self._FFT_PEAK_FALL_RATE,
                        mode="db",
                    )
                if self._fft_scale_mode == "midi_log" and self._fft_x is not None and self._fft_x.size > 1:
                    self.fft_plot.setXRange(float(np.min(self._fft_x)), float(np.max(self._fft_x)), padding=0.02)
            fft_y = np.asarray(snap.fft_db, dtype=np.float32)
            if self._fft_x is not None and fft_y.shape[0] == self._fft_valid_mask.shape[0]:
                y_sel = fft_y[self._fft_valid_mask] if not np.all(self._fft_valid_mask) else fft_y
                slope = float(self._slope_combo.currentData() or 0.0)
                if slope > 0.0:
                    if self._fft_slope_offset is None:
                        if self._fft_scale_mode == "midi_log":
                            hz_v = np.asarray(snap.fft_freqs_hz, dtype=np.float32)
                            hz_v = hz_v[self._fft_valid_mask] if not np.all(self._fft_valid_mask) else hz_v
                            octaves = np.log2(np.maximum(hz_v, 1e-6) / 1000.0)
                        else:
                            octaves = (self._fft_x - float(np.log10(1000.0))) / math.log10(2.0)
                        self._fft_slope_offset = (octaves * slope).astype(np.float32)
                    y_sel = y_sel + self._fft_slope_offset
                if self._fft_ballistics is not None:
                    self._fft_ballistics.set_target(y_sel)
                self._fft_curve.setData(self._fft_x, y_sel, skipFiniteCheck=True)

        if snap.log_freqs_hz and len(snap.log_freqs_hz) == len(snap.log_spectrum_db):
            self._log_curve.setData(snap.log_freqs_hz, snap.log_spectrum_db, skipFiniteCheck=True)

        if spectrogram is not None and spectrogram.size > 0:
            self._has_spec_data = True
            self._spec_empty_item.setVisible(False)
            self._spec_img.setImage(spectrogram, autoLevels=False, levels=(-90.0, -5.0))
            frames = int(spectrogram.shape[0])
            bins = int(spectrogram.shape[1]) if spectrogram.ndim > 1 else 96
            dur_s = max(1.0 / 15.0, frames / 15.0)
            self._spec_img.setRect(QtCore.QRectF(-dur_s, 0.0, dur_s, float(bins)))
        elif not self._has_spec_data:
            self._spec_empty_item.setVisible(True)

        fft_for_piano = (
            np.asarray(self._avg_fft_db, dtype=np.float32)
            if self._fft_selection_active and self._avg_fft_db is not None
            else (np.asarray(snap.fft_db, dtype=np.float32) if snap.fft_db else None)
        )
        freqs_for_piano = (
            self._avg_fft_freqs
            if self._fft_selection_active and self._avg_fft_freqs
            else snap.fft_freqs_hz
        )
        if fft_for_piano is not None and freqs_for_piano:
            energies = semitone_energies_from_fft_db(
                fft_for_piano,
                np.asarray(freqs_for_piano, dtype=np.float32),
                self._piano_midi_lo,
                self._piano_midi_hi,
            )
            self._piano_keyboard.set_energies(energies)

    def set_fft_scale_mode(self, mode: str) -> None:
        mode_key = "midi_log" if str(mode).strip().lower() == "midi_log" else "hz_log"
        self._fft_scale_mode = mode_key
        if hasattr(self, "_fft_scale_combo"):
            idx = max(0, self._fft_scale_combo.findData(mode_key))
            self._fft_scale_combo.blockSignals(True)
            self._fft_scale_combo.setCurrentIndex(idx)
            self._fft_scale_combo.blockSignals(False)
        self._apply_fft_axis_mode()
        self._cached_fft_freqs = None

    def _on_fft_scale_changed(self, _idx: int = 0) -> None:
        self.set_fft_scale_mode(str(self._fft_scale_combo.currentData() or "hz_log"))

    def _apply_fft_axis_mode(self) -> None:
        if self._fft_scale_mode == "midi_log":
            axis = _MidiLogFrequencyAxis(orientation="bottom")
        else:
            axis = _FftFrequencyAxis(orientation="bottom")
        self.fft_plot.setAxisItems({"bottom": axis})
        axis_key = "spectrum.axis.freq_midi_equal" if self._fft_scale_mode == "midi_log" else "spectrum.axis.freq_hz"
        self.fft_plot.setLabel("bottom", tr_key(axis_key), **{"font-size": "9pt"})

    def _fft_x_from_freqs(self, freqs: np.ndarray, valid: np.ndarray) -> np.ndarray:
        f = np.asarray(freqs, dtype=np.float32)
        mask = np.asarray(valid, dtype=bool) if valid is not None else np.ones(f.shape, dtype=bool)
        sel = f[mask]
        if self._fft_scale_mode == "midi_log":
            return hz_array_to_midi(sel)
        return np.log10(np.maximum(sel, 1e-9)).astype(np.float32)

    def set_fft_selection_average(self, freqs_hz: list[float], fft_db: list[float]) -> None:
        self._fft_selection_active = True
        self._avg_fft_freqs = list(freqs_hz)
        self._avg_fft_db = np.asarray(fft_db, dtype=np.float32)
        self._push_fft_curve(self._avg_fft_freqs, self._avg_fft_db)

    def clear_fft_selection_average(self) -> None:
        self._fft_selection_active = False
        self._avg_fft_db = None
        self._avg_fft_freqs = None

    def sync_spec_region_from_ago(self, start_ago: float, end_ago: float) -> None:
        self._syncing_spec_region = True
        try:
            self._spec_sel_region.setRegion((-max(0.05, float(start_ago)), -max(0.0, float(end_ago))))
        finally:
            self._syncing_spec_region = False

    def _on_spec_selection_finished(self) -> None:
        if self._syncing_spec_region:
            return
        lo, hi = self._spec_sel_region.getRegion()
        start_ago = max(0.0, -float(lo))
        end_ago = max(0.0, -float(hi))
        if start_ago - end_ago < 0.08:
            self.clear_fft_selection_average()
            return
        self.fft_time_selection_requested.emit(start_ago, end_ago)

    def _push_fft_curve(self, freqs_hz: list[float], fft_db: np.ndarray) -> None:
        freqs = np.asarray(freqs_hz, dtype=np.float32)
        valid = freqs > 0
        self._fft_x = self._fft_x_from_freqs(freqs, valid)
        y_sel = np.asarray(fft_db, dtype=np.float32)
        if y_sel.shape[0] == valid.shape[0] and not np.all(valid):
            y_sel = y_sel[valid]
        if self._fft_scale_mode == "midi_log" and self._fft_x is not None and self._fft_x.size > 1:
            self.fft_plot.setXRange(float(np.min(self._fft_x)), float(np.max(self._fft_x)), padding=0.02)
        slope = float(self._slope_combo.currentData() or 0.0)
        if slope > 0.0 and self._fft_x is not None:
            if self._fft_scale_mode == "midi_log":
                hz_v = freqs[valid] if not np.all(valid) else freqs
                octaves = (np.log2(np.maximum(hz_v, 1e-6) / 1000.0))
            else:
                octaves = (self._fft_x - float(np.log10(1000.0))) / math.log10(2.0)
            self._fft_slope_offset = (octaves * slope).astype(np.float32)
            y_sel = y_sel + self._fft_slope_offset
        if self._fft_ballistics is not None:
            self._fft_ballistics.set_target(y_sel)
        self._fft_curve.setData(self._fft_x, y_sel, skipFiniteCheck=True)

    def connect_piano_preview(self, callback: Optional[Callable[[int], None]]) -> None:
        self._piano_keyboard._on_preview = callback
