"""Multi-stem synchronized mixer, OOM recovery prompt, stem analysis bridge, and Basic Pitch MIDI UI."""

from __future__ import annotations

import bisect
import logging
from pathlib import Path
from typing import Optional

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from analysis.chord_runway import apply_timeline_corrections, export_timeline_chords_midi
from analysis.chords import format_key_display
from analysis.chroma import PITCH_CLASSES
from analysis.yin import f0_overlay_plot_arrays
from analysis.drum_midi import export_drum_midi
from audio.playback import BASS_MONITOR_BOOST_DB, StemMixerEngine
from core.appearance import Appearance
from core.i18n import (
    bind_combo_item,
    bind_header,
    bind_tab,
    bind_tr,
    get_current_language,
    set_i18n_text,
    tr_key,
    translate_text,
)
from core.models import (
    AIJobProgress,
    AIJobResult,
    AIJobState,
    ChordTimelineSegment,
    MidiNoteCandidate,
    MidiTranscriptionResult,
    OOMRecoveryAction,
    StemDeepAnalysisReport,
)
from ui.appearance import apply_plot_appearance, set_widget_tone
from ui.chroma_widget import (
    spell_chord_tones,
    transpose_chord_symbol,
    transpose_key_label,
    transpose_note_name,
)
from ui.help_badge import HelpBadge
from ui.acid_style import (
    AcidGraphicOverlay,
    AcidSplitter,
    AcidTabBar,
    FlowLayout,
    SegmentedBatteryProgressBar,
    TelemetryHeader,
    TelemetryPulseStrip,
    apply_acid_plot_theme,
    get_acid_palette,
)

logger = logging.getLogger(__name__)


def _fmt_sec(sec: float) -> str:
    sec = max(0.0, float(sec))
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"{mins:02d}:{rem:04.1f}"


class _StemTrackRow(QtWidgets.QFrame):
    """Per-stem waveform, Mute/Solo, Volume, and Analyze/MIDI actions."""

    mute_changed = QtCore.Signal(str, bool)
    solo_changed = QtCore.Signal(str, bool)
    volume_changed = QtCore.Signal(str, float)
    send_to_analysis_requested = QtCore.Signal(str, str)
    transcribe_midi_requested = QtCore.Signal(str, str)

    def __init__(self, stem_name: str, stem_path: str, duration_sec: float, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.stem_name = stem_name
        self.stem_path = stem_path
        self._wave_x: Optional[np.ndarray] = None
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.setProperty("trackCard", True)

        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(8, 5, 8, 5)
        row.setSpacing(6)

        # Left column: fixed-width stem label & duration so M/S/sliders align vertically across all stems
        info_box = QtWidgets.QWidget(self)
        info_box.setObjectName("stemInfoCol")
        info_box.setFixedWidth(78)
        info = QtWidgets.QVBoxLayout(info_box)
        info.setContentsMargins(0, 0, 4, 0)
        info.setSpacing(2)
        raw_name = stem_name.upper()
        title = QtWidgets.QLabel(raw_name)
        title.setObjectName("stemTrackTitle")
        title.setToolTip(raw_name)
        elided_name = QtGui.QFontMetrics(title.font()).elidedText(
            raw_name, QtCore.Qt.TextElideMode.ElideRight, 72
        )
        title.setText(elided_name)
        title.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        dur_lbl = QtWidgets.QLabel(f"{duration_sec:.1f}s")
        dur_lbl.setObjectName("stemMetaDuration")
        dur_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        info.addWidget(title)
        info.addWidget(dur_lbl)
        row.addWidget(info_box, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        # Mute / Solo / Volume
        self.mute_btn = QtWidgets.QPushButton("M")
        self.mute_btn.setObjectName("stemMuteBtn")
        self.mute_btn.setCheckable(True)
        self.mute_btn.setFixedSize(32, 28)
        self.mute_btn.toggled.connect(lambda checked: self.mute_changed.emit(self.stem_name, checked))

        self.solo_btn = QtWidgets.QPushButton("S")
        self.solo_btn.setObjectName("stemSoloBtn")
        self.solo_btn.setCheckable(True)
        self.solo_btn.setFixedSize(32, 28)
        self.solo_btn.toggled.connect(lambda checked: self.solo_changed.emit(self.stem_name, checked))

        self.vol_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 150)
        self.vol_slider.setValue(100)
        self.vol_slider.setFixedWidth(84)
        self.vol_slider.valueChanged.connect(lambda val: self.volume_changed.emit(self.stem_name, val / 100.0))

        row.addWidget(self.mute_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.solo_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.vol_slider, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        # Waveform preview plot
        self.wave_plot = pg.PlotWidget()
        try:
            self.wave_plot.hideButtons()
        except Exception:
            logger.debug("PyQtGraph hideButtons failed", exc_info=True)
        self.wave_plot.setMaximumHeight(54)
        self.wave_plot.setMinimumHeight(44)
        self.wave_plot.setBackground("#F8FAFC")
        self.wave_plot.setYRange(-1.0, 1.0)
        self.wave_plot.hideAxis("bottom")
        self.wave_plot.hideAxis("left")
        self.wave_plot.setMouseEnabled(x=False, y=False)
        self._max_curve = self.wave_plot.plot(pen=pg.mkPen("#0F766E", width=1.1))
        self._min_curve = self.wave_plot.plot(pen=pg.mkPen("#0F766E", width=1.1))
        row.addWidget(self.wave_plot, 1)

        # Bridge actions (uniform width for clean column alignment)
        self.analyze_btn = analyze_btn = QtWidgets.QPushButton(tr_key("mixer.to_live_view"))
        analyze_btn.setMinimumWidth(96)
        analyze_btn.clicked.connect(lambda: self.send_to_analysis_requested.emit(self.stem_name, self.stem_path))
        self.midi_btn = midi_btn = QtWidgets.QPushButton(tr_key("mixer.to_midi"))
        midi_btn.setObjectName("acidPrimaryBtn")
        midi_btn.setMinimumWidth(72)
        midi_btn.clicked.connect(lambda: self.transcribe_midi_requested.emit(self.stem_name, self.stem_path))
        row.addWidget(analyze_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(midi_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

    def set_midi_busy(self, busy: bool, *, active_stem: str = "", status_text: str = "") -> None:
        is_busy = bool(busy)
        self.midi_btn.setEnabled(not is_busy)
        if is_busy:
            set_i18n_text(self.midi_btn, tr_key("mixer.busy"))
            if status_text:
                self.midi_btn.setToolTip(status_text)
        else:
            set_i18n_text(self.midi_btn, tr_key("mixer.to_midi"))
            self.midi_btn.setToolTip("")

    def apply_theme(
        self,
        appearance: Appearance,
        *,
        system_is_dark: Optional[bool] = None,
        acid_variant: Optional[str] = None,
    ) -> None:
        if acid_variant in ("light", "dark"):
            p = get_acid_palette(acid_variant)
            apply_acid_plot_theme(self.wave_plot, appearance, acid_variant)
            pen = pg.mkPen(p.plot_wave, width=1.1)
        else:
            apply_plot_appearance(self.wave_plot, appearance, system_is_dark=system_is_dark)
            _, _, accent = appearance.effective_colors(system_is_dark=system_is_dark)
            pen = pg.mkPen(accent, width=1.1)
        self._max_curve.setPen(pen)
        self._min_curve.setPen(pen)

    def set_waveform(self, mins: np.ndarray, maxs: np.ndarray) -> None:
        n = int(mins.shape[0])
        if self._wave_x is None or len(self._wave_x) != n:
            self._wave_x = np.arange(n, dtype=np.float32)
        self._min_curve.setData(self._wave_x, mins)
        self._max_curve.setData(self._wave_x, maxs)

    def sync_flags(self, muted: bool, solo: bool, volume: float) -> None:
        self.mute_btn.blockSignals(True)
        self.solo_btn.blockSignals(True)
        self.vol_slider.blockSignals(True)
        self.mute_btn.setChecked(muted)
        self.solo_btn.setChecked(solo)
        self.vol_slider.setValue(int(round(volume * 100)))
        self.mute_btn.blockSignals(False)
        self.solo_btn.blockSignals(False)
        self.vol_slider.blockSignals(False)


class StemMixerWidget(QtWidgets.QWidget):
    """Controls isolated AI separation progress, OOM 3-choice recovery, multi-stem playback, deep transcription, and MIDI output."""

    cancel_ai_requested = QtCore.Signal()
    oom_action_requested = QtCore.Signal(str)  # OOMRecoveryAction value
    export_mix_requested = QtCore.Signal(str)
    send_stem_to_analysis = QtCore.Signal(str, str)
    transcribe_stem_midi = QtCore.Signal(str, str)
    open_single_stem_midi_requested = QtCore.Signal(str)  # local single-stem WAV path
    before_play_requested = QtCore.Signal()
    drum_preview_requested = QtCore.Signal()
    deep_analyze_requested = QtCore.Signal(object)  # dict[stem_name, stem_path]
    export_sheet_requested = QtCore.Signal(str)     # output .md/.csv path
    save_midi_requested = QtCore.Signal(str)        # output .mid path
    metronome_overlay_toggled = QtCore.Signal(bool)
    midi_settings_requested = QtCore.Signal()
    clear_results_requested = QtCore.Signal()
    quick_2stem_requested = QtCore.Signal()
    quick_recent_30_requested = QtCore.Signal()
    start_capture_requested = QtCore.Signal()
    banner_message_requested = QtCore.Signal(str)

    def __init__(self, mixer_engine: StemMixerEngine, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.mixer_engine = mixer_engine
        self.plot_appearance = Appearance()
        self._system_is_dark: Optional[bool] = None
        self._acid_variant: Optional[str] = None
        self._rows: dict[str, _StemTrackRow] = {}
        self._stem_paths: dict[str, str] = {}
        self._piano_roll_item: Optional[pg.BarGraphItem] = None
        self._bass_f0_curve: Optional[pg.PlotDataItem] = None
        self._bass_f0_overlay_enabled: bool = False
        self._chord_segments: list[ChordTimelineSegment] = []
        self._chord_corrections: dict[float, str] = {}
        self._midi_notes: list[MidiNoteCandidate] = []
        self._piano_roll_max_sec: float = 0.0
        self._transpose_semitones: int = 0
        self._last_deep_report: Optional[StemDeepAnalysisReport] = None
        self._last_single_stem_dir: str = ""
        self._last_midi_stem_name: str = ""
        self._midi_busy: bool = False
        self._midi_busy_stem: str = ""
        self._cached_time_txt: str = ""
        self._cached_hud_txt: str = ""
        self._rhythm_active_col: int = -1
        self._rhythm_base_status: str = tr_key("mixer.after_analyzing_a_separation_with_an_isolated_drums_")

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 6)
        root.setSpacing(5)

        self._header = TelemetryHeader("STEM WORKSTATION // MIX & MIDI", tr_key("mixer.stem_mixer_deep_analysis_midi_transcription"))
        self._header.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self._header.setMinimumHeight(max(44, self._header.sizeHint().height()))
        self._pulse_strip = TelemetryPulseStrip(bar_count=10)
        self._header.add_right_widget(self._pulse_strip)
        root.addWidget(self._header)

        # AI Job status & segmented battery progress bar
        self._job_box = job_box = QtWidgets.QGroupBox(tr_key("mixer.ai_separation_job_queue"))
        job_box.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        job_l = QtWidgets.QHBoxLayout(job_box)
        job_l.setContentsMargins(8, 3, 8, 3)
        self.job_status_lbl = QtWidgets.QLabel("")
        bind_tr(self.job_status_lbl, "mixer.idle_select_an_a_b_excerpt_on_the_120s_history_timel", setter="setText")
        self.job_status_lbl.setWordWrap(True)
        self.job_status_lbl.setMinimumHeight(self.job_status_lbl.fontMetrics().height() + 4)
        self._ai_job_start_t: Optional[float] = None
        self._ai_last_chunk: int = 0
        self._ai_last_chunk_t: float = 0.0
        self._ai_chunk_ema: Optional[float] = None
        self._ai_last_state: Optional[AIJobState] = None

        self.job_progress = SegmentedBatteryProgressBar(cells=16)
        self.job_progress.setRange(0, 100)
        self.job_progress.setValue(0)
        self.job_progress.setMinimumWidth(160)
        self.job_progress.setFixedHeight(22)
        self.job_progress.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.job_progress.setVisible(False)
        self.progress_bar = self.job_progress
        self.cancel_btn = QtWidgets.QPushButton("")
        bind_tr(self.cancel_btn, "mixer.cancel_job", setter="setText")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._on_cancel_btn_clicked)
        job_l.addWidget(self.job_status_lbl, 2)
        job_l.addWidget(self.job_progress, 1)
        job_l.addWidget(self.cancel_btn)
        root.addWidget(job_box)

        # OOM Recovery Choice Banner (hidden unless OOM occurs)
        self.oom_banner = QtWidgets.QGroupBox("")
        bind_tr(self.oom_banner, "mixer.guardrail_gpu_vram_ram_oom_recovery_options", setter="setTitle")
        self.oom_banner.setObjectName("oomBanner")
        oom_l = QtWidgets.QHBoxLayout(self.oom_banner)
        self.oom_msg_lbl = QtWidgets.QLabel("")
        bind_tr(self.oom_msg_lbl, "mixer.oom_triggered_during_separation_residual_memory_and_", setter="setText")
        self.oom_msg_lbl.setWordWrap(True)
        oom_l.addWidget(self.oom_msg_lbl, 1)

        btn_seg = QtWidgets.QPushButton(tr_key("mixer.1_retry_smaller_segment"))
        btn_seg.clicked.connect(lambda: self.oom_action_requested.emit(OOMRecoveryAction.REDUCE_SEGMENT.value))
        btn_light = QtWidgets.QPushButton(tr_key("mixer.2_switch_to_light_2-stem"))
        btn_light.clicked.connect(lambda: self.oom_action_requested.emit(OOMRecoveryAction.LIGHTER_MODEL.value))
        btn_cpu = QtWidgets.QPushButton(tr_key("mixer.3_use_cpu_fallback"))
        btn_cpu.clicked.connect(lambda: self.oom_action_requested.emit(OOMRecoveryAction.CPU_FALLBACK.value))
        for b in (btn_seg, btn_light, btn_cpu):
            oom_l.addWidget(b)
        self.oom_dismiss_btn = QtWidgets.QPushButton("×")
        self.oom_dismiss_btn.setObjectName("noticeDismissBtn")
        self.oom_dismiss_btn.setFixedSize(22, 22)
        self.oom_dismiss_btn.clicked.connect(lambda: self.oom_banner.setVisible(False))
        oom_l.addWidget(self.oom_dismiss_btn)
        self.oom_banner.setVisible(False)
        root.addWidget(self.oom_banner)

        # Stem-dependent controls container (hidden until stems are loaded)
        self._stem_controls_box = QtWidgets.QWidget()
        self._stem_controls_box.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        stem_ctrl_v = QtWidgets.QVBoxLayout(self._stem_controls_box)
        stem_ctrl_v.setContentsMargins(0, 0, 0, 0)
        stem_ctrl_v.setSpacing(3)
        self._stem_controls_box.setVisible(False)
        root.addWidget(self._stem_controls_box)

        # Transport, Presets & Deep Analysis bar
        ctrl_bar = QtWidgets.QHBoxLayout()
        ctrl_bar.setSpacing(8)
        self.play_btn = QtWidgets.QPushButton("")
        bind_tr(self.play_btn, "mixer.play_stems", setter="setText")
        self.pause_btn = QtWidgets.QPushButton("")
        bind_tr(self.pause_btn, "mixer.pause", setter="setText")
        self.stop_btn = QtWidgets.QPushButton("")
        bind_tr(self.stop_btn, "mixer.stop", setter="setText")
        self.loop_chk = QtWidgets.QCheckBox("")
        bind_tr(self.loop_chk, "mixer.loop", setter="setText")
        self.loop_chk.setChecked(True)
        self.loop_chk.toggled.connect(self.mixer_engine.set_loop)

        self.export_btn = QtWidgets.QPushButton("")
        bind_tr(self.export_btn, "mixer.export_mix_wav", setter="setText")
        self.deep_analyze_btn = QtWidgets.QPushButton("")
        bind_tr(self.deep_analyze_btn, "mixer.analyze_chords_rhythm", setter="setText")
        self.deep_analyze_btn.setObjectName("analysisAction")
        self.deep_analyze_btn.setEnabled(False)
        self.sevenths_chk = QtWidgets.QCheckBox("")
        bind_tr(self.sevenths_chk, "mixer.extended_chords_maj7_m7_7_sus4", setter="setText")
        self.export_chord_midi_btn = QtWidgets.QPushButton("")
        bind_tr(self.export_chord_midi_btn, "mixer.btn.export_chord_midi", setter="setText")
        self.export_chord_midi_btn.setEnabled(False)
        self.export_chord_midi_btn.clicked.connect(self._on_export_chord_midi_clicked)
        self.export_sheet_btn = QtWidgets.QPushButton("")
        bind_tr(self.export_sheet_btn, "mixer.export_sheet_report", setter="setText")
        self.export_sheet_btn.setEnabled(False)
        self.open_stem_midi_btn = QtWidgets.QPushButton("")
        bind_tr(self.open_stem_midi_btn, "mixer.open_stem_wav", setter="setText")

        self.play_btn.clicked.connect(self._on_play_clicked)
        self.pause_btn.clicked.connect(self.mixer_engine.pause)
        self.stop_btn.clicked.connect(self.mixer_engine.stop)
        self.export_btn.clicked.connect(self._on_export_clicked)
        self.deep_analyze_btn.clicked.connect(self._on_deep_analyze_clicked)
        self.export_sheet_btn.clicked.connect(self._on_export_sheet_clicked)
        self.open_stem_midi_btn.clicked.connect(self._on_open_single_stem_clicked)

        ctrl_bar.addWidget(self.play_btn)
        ctrl_bar.addWidget(self.pause_btn)
        ctrl_bar.addWidget(self.stop_btn)
        ctrl_bar.addSpacing(4)
        ctrl_bar.addWidget(self.loop_chk)
        ctrl_bar.addSpacing(4)
        ctrl_bar.addWidget(self.export_btn)
        ctrl_bar.addStretch(1)
        self.clear_results_btn = QtWidgets.QPushButton("")
        bind_tr(self.clear_results_btn, "mixer.clear_stems", setter="setText")
        self.clear_results_btn.setEnabled(False)
        self.clear_results_btn.clicked.connect(self.clear_results_requested.emit)
        ctrl_bar.addWidget(self.clear_results_btn)
        stem_ctrl_v.addLayout(ctrl_bar)

        monitor_bar = QtWidgets.QHBoxLayout()
        monitor_bar.setSpacing(8)
        self._monitor_lbl = QtWidgets.QLabel("")
        bind_tr(self._monitor_lbl, "mixer.monitor", setter="setText")
        monitor_bar.addWidget(self._monitor_lbl)

        presets = [
            (tr_key("mixer.all_stems"), "all"),
            (tr_key("mixer.inst_only"), "instrumental_mix"),
            (tr_key("mixer.vocals_only"), "vocals_only"),
            (tr_key("mixer.bass_only"), "bass_only"),
            (tr_key("mixer.drums_only"), "drums_only"),
            (tr_key("mixer.other_only"), "other_only"),
        ]
        self._preset_buttons = {}
        for label, key in presets:
            b = QtWidgets.QPushButton(label)
            b.setMinimumHeight(24)
            b.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda _=False, k=key: self._apply_preset(k))
            monitor_bar.addWidget(b)
            self._preset_buttons[key] = b

        self.bass_monitor_boost_chk = QtWidgets.QCheckBox(tr_key('mixer.6e5fe1', v0=BASS_MONITOR_BOOST_DB))
        self.bass_monitor_boost_chk.setChecked(True)
        self.bass_monitor_boost_chk.toggled.connect(self._on_bass_boost_toggled)
        monitor_bar.addSpacing(6)
        monitor_bar.addWidget(self.bass_monitor_boost_chk)

        self.bass_boost_db_spin = QtWidgets.QDoubleSpinBox()
        self.bass_boost_db_spin.setRange(0.0, 24.0)
        self.bass_boost_db_spin.setSingleStep(1.0)
        self.bass_boost_db_spin.setDecimals(1)
        self.bass_boost_db_spin.setPrefix("+")
        self.bass_boost_db_spin.setSuffix(" dB")
        self.bass_boost_db_spin.setValue(float(BASS_MONITOR_BOOST_DB))
        self.bass_boost_db_spin.valueChanged.connect(self._on_bass_boost_db_changed)
        monitor_bar.addWidget(self.bass_boost_db_spin)

        self.bass_boost_warn_lbl = QtWidgets.QLabel("")
        bind_tr(self.bass_boost_warn_lbl, "mixer.high_gain_hearing_warning", setter="setText")
        self.bass_boost_warn_lbl.setObjectName("statusBadge")
        set_widget_tone(self.bass_boost_warn_lbl, "warn")
        self.bass_boost_warn_lbl.setVisible(False)
        monitor_bar.addWidget(self.bass_boost_warn_lbl)

        self.bass_boost_export_chk = QtWidgets.QCheckBox("")
        bind_tr(self.bass_boost_export_chk, "mixer.apply_boost_to_export", setter="setText")
        self.bass_boost_export_chk.setChecked(False)
        self.bass_boost_export_chk.toggled.connect(self.mixer_engine.set_apply_bass_boost_on_export)
        monitor_bar.addSpacing(4)
        monitor_bar.addWidget(self.bass_boost_export_chk)

        monitor_bar.addWidget(
            HelpBadge(title_key='mixer.b845e3', explanation_key='mixer.d63005')
        )
        self._sync_preset_availability(())
        monitor_bar.addStretch(1)
        stem_ctrl_v.addLayout(monitor_bar)

        # Practice toolbar: pitch-preserving speed, sub-region chord loop & live chord HUD
        practice_bar = QtWidgets.QHBoxLayout()
        practice_bar.setSpacing(8)
        practice_bar.addWidget(QtWidgets.QLabel(tr_key("mixer.time-stretch")))
        self.speed_combo = QtWidgets.QComboBox()
        self.speed_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for label, val in [(tr_key("mixer.0_5x_half_speed"), 0.5), ("0.65x", 0.65), ("0.75x", 0.75), ("0.85x", 0.85), (tr_key("mixer.1_0x_normal"), 1.0), ("1.25x", 1.25)]:
            self.speed_combo.addItem(label, val)
        self.speed_combo.setCurrentIndex(4)
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)

        self.loop_chord_btn = QtWidgets.QPushButton("")
        bind_tr(self.loop_chord_btn, "mixer.loop_selected_chord", setter="setText")
        self.loop_chord_btn.setEnabled(False)
        self.loop_chord_btn.clicked.connect(self._on_loop_selected_chord)

        self.clear_subloop_btn = QtWidgets.QPushButton("")
        bind_tr(self.clear_subloop_btn, "mixer.clear_sub-loop", setter="setText")
        self.clear_subloop_btn.setEnabled(False)
        self.clear_subloop_btn.clicked.connect(self._on_clear_subloop)

        self.metronome_chk = QtWidgets.QCheckBox("")
        bind_tr(self.metronome_chk, "chroma.overlay_click", setter="setText")
        self.metronome_chk.toggled.connect(self.metronome_overlay_toggled.emit)

        self.subloop_badge_lbl = QtWidgets.QLabel("")
        bind_tr(self.subloop_badge_lbl, "mixer.loop_scope_full_track", setter="setText")
        self.subloop_badge_lbl.setObjectName("bannerNotice")
        set_widget_tone(self.subloop_badge_lbl, "info")

        self.live_chord_hud_lbl = QtWidgets.QLabel("")
        bind_tr(self.live_chord_hud_lbl, "mixer.live_chord_track_-", setter="setText")
        self.live_chord_hud_lbl.setObjectName("bannerNotice")
        self.live_chord_hud_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        set_widget_tone(self.live_chord_hud_lbl, "info")

        practice_bar.addWidget(self.speed_combo)
        practice_bar.addWidget(
            HelpBadge(title_key='mixer.38e70f', explanation_key='mixer.16162e')
        )
        practice_bar.addWidget(self.loop_chord_btn)
        practice_bar.addWidget(self.clear_subloop_btn)
        practice_bar.addSpacing(4)
        practice_bar.addWidget(self.metronome_chk)
        practice_bar.addSpacing(4)
        practice_bar.addWidget(self.subloop_badge_lbl)
        practice_bar.addWidget(self.live_chord_hud_lbl, 1)
        stem_ctrl_v.addLayout(practice_bar)

        # Timeline Scrubber bar
        scrub_bar = QtWidgets.QHBoxLayout()
        scrub_bar.addWidget(QtWidgets.QLabel(tr_key("mixer.progress")))
        self.seek_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.setValue(0)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.valueChanged.connect(self._on_seek_value_changed)
        self.time_lbl = QtWidgets.QLabel("00:00.0 / 00:00.0")
        self.time_lbl.setObjectName("monoTelemetry")
        self.time_lbl.setMinimumWidth(115)
        scrub_bar.addWidget(self.seek_slider, 1)
        scrub_bar.addWidget(self.time_lbl)
        stem_ctrl_v.addLayout(scrub_bar)

        # Splitter between Stem tracks and Deep Analysis + Piano Roll + MIDI Table tabs
        self._workspace_splitter = splitter = AcidSplitter(QtCore.Qt.Orientation.Vertical)

        self._track_scroll = scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("stemTrackScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setMinimumHeight(88)
        self._tracks_container = QtWidgets.QWidget()
        self._tracks_layout = QtWidgets.QVBoxLayout(self._tracks_container)
        self._tracks_layout.setContentsMargins(6, 4, 6, 4)
        self._tracks_layout.setSpacing(4)

        self._empty_tracks_card = QtWidgets.QFrame()
        self._empty_tracks_card.setObjectName("emptyStemBay")
        self._empty_tracks_card.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Minimum,
        )
        empty_l = QtWidgets.QVBoxLayout(self._empty_tracks_card)
        empty_l.setContentsMargins(8, 6, 8, 6)
        empty_l.setSpacing(4)
        self._empty_has_audio: bool = False
        self._empty_has_selection: bool = False
        self._empty_selection_sec: float = 0.0
        self._empty_tracks_hdr = TelemetryHeader(
            "STEM BAY // STANDBY",
            tr_key("mixer.①_select_clip_②_separate_selected_last_30s"),
            badge_text="2-STEM / 4-STEM",
        )
        self._empty_tracks_hint_lbl = QtWidgets.QLabel("")
        bind_tr(self._empty_tracks_hint_lbl, "mixer.click_separate_last_30s_or_select_an_a_b_region_on_t")
        self._empty_tracks_hint_lbl.setObjectName("mutedCaption")
        self._empty_tracks_hint_lbl.setWordWrap(True)
        self._empty_tracks_hint_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Minimum,
        )
        empty_btn_row = FlowLayout(margin=0, h_spacing=6, v_spacing=4)
        self._empty_quick_2stem_btn = QtWidgets.QPushButton("")
        bind_tr(self._empty_quick_2stem_btn, "mixer.separate_last_30s", setter="setText")
        self._empty_quick_2stem_btn.setObjectName("acidPrimaryBtn")
        self._empty_quick_2stem_btn.clicked.connect(self.quick_2stem_requested.emit)
        self._empty_recent_30_btn = QtWidgets.QPushButton("")
        bind_tr(self._empty_recent_30_btn, "mixer.separate_last_30s", setter="setText")
        self._empty_recent_30_btn.clicked.connect(self.quick_recent_30_requested.emit)
        self._empty_recent_30_btn.setVisible(False)
        self._empty_start_capture_btn = QtWidgets.QPushButton("")
        bind_tr(self._empty_start_capture_btn, "btn_start_capture", setter="setText")
        self._empty_start_capture_btn.clicked.connect(self.start_capture_requested.emit)
        self._empty_open_midi_btn = QtWidgets.QPushButton("")
        bind_tr(self._empty_open_midi_btn, "mixer.open_stem_wav_to_midi", setter="setText")
        self._empty_open_midi_btn.setFlat(True)
        self._empty_open_midi_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; text-decoration: underline; padding: 2px 6px; }"
        )
        self._empty_open_midi_btn.clicked.connect(self._on_open_single_stem_clicked)
        empty_btn_row.addWidget(self._empty_quick_2stem_btn)
        empty_btn_row.addWidget(self._empty_recent_30_btn)
        empty_btn_row.addWidget(self._empty_start_capture_btn)
        empty_btn_row.addWidget(self._empty_open_midi_btn)
        empty_l.addWidget(self._empty_tracks_hdr)
        empty_l.addWidget(self._empty_tracks_hint_lbl)
        empty_l.addLayout(empty_btn_row)
        self._refresh_empty_state_ui()
        self._tracks_layout.addWidget(self._empty_tracks_card)
        self._tracks_layout.addStretch(1)
        scroll.setWidget(self._tracks_container)
        splitter.addWidget(scroll)

        self.analysis_tabs = QtWidgets.QTabWidget()
        self._analysis_tab_bar = AcidTabBar(self.analysis_tabs)
        self.analysis_tabs.setTabBar(self._analysis_tab_bar)
        self.analysis_tabs.setMinimumHeight(88)

        # Sub-tab 1: Deep Stem Arrangement & Chord Progression Timeline (non-destructive CPU analysis)
        deep_tab = QtWidgets.QWidget()
        deep_outer = QtWidgets.QVBoxLayout(deep_tab)
        deep_outer.setContentsMargins(0, 0, 0, 0)
        deep_outer.setSpacing(0)
        deep_scroll = QtWidgets.QScrollArea()
        deep_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        deep_scroll.setWidgetResizable(True)
        deep_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        deep_inner = QtWidgets.QWidget()
        deep_l = QtWidgets.QVBoxLayout(deep_inner)
        deep_l.setContentsMargins(6, 3, 6, 2)
        deep_l.setSpacing(4)
        analysis_actions = FlowLayout(margin=0, h_spacing=6, v_spacing=4)
        analysis_actions.addWidget(self.deep_analyze_btn)
        analysis_actions.addWidget(self.sevenths_chk)
        analysis_actions.addWidget(
            HelpBadge(title_key='mixer.b5190c', explanation_key='mixer.c487c5')
        )
        analysis_actions.addWidget(self.export_chord_midi_btn)
        analysis_actions.addWidget(self.export_sheet_btn)

        self.deep_rhythm_badge_lbl = QtWidgets.QLabel("")
        bind_tr(self.deep_rhythm_badge_lbl, "mixer.bpm_--_drums_tempo_drum_hit_stats_appear_after_stem_", setter="setText")
        self.deep_rhythm_badge_lbl.setToolTip("")
        bind_tr(self.deep_rhythm_badge_lbl, "mixer.bpm_--_drums_tempo_drum_hit_stats_appear_after_stem_", setter="setToolTip")
        self.deep_rhythm_badge_lbl.setObjectName("bannerNotice")
        self.deep_rhythm_badge_lbl.setWordWrap(False)
        set_widget_tone(self.deep_rhythm_badge_lbl, "info")
        self.goto_drums_btn = QtWidgets.QPushButton("")
        bind_tr(self.goto_drums_btn, "mixer.view_16-step_drums", setter="setText")
        self.goto_drums_btn.clicked.connect(lambda: self.analysis_tabs.setCurrentIndex(3))
        analysis_actions.addWidget(self.deep_rhythm_badge_lbl)
        analysis_actions.addWidget(self.goto_drums_btn)
        deep_l.addLayout(analysis_actions)

        self.deep_summary_lbl = QtWidgets.QLabel(
            tr_key("mixer.after_stem_separation_completes_analyze_chords_key_b")
        )
        self.deep_summary_lbl.setWordWrap(True)
        self.deep_summary_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Minimum,
        )
        self.deep_summary_lbl.setObjectName("bannerNotice")
        set_widget_tone(self.deep_summary_lbl, "info")
        self._deep_summary_scroll = QtWidgets.QScrollArea()
        self._deep_summary_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._deep_summary_scroll.setWidgetResizable(True)
        self._deep_summary_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._deep_summary_scroll.setMinimumHeight(54)
        self._deep_summary_scroll.setMaximumHeight(74)
        self._deep_summary_scroll.setWidget(self.deep_summary_lbl)

        self.chord_timeline_table = QtWidgets.QTableWidget(0, 7)
        self.chord_timeline_table.setMinimumHeight(64)
        self.chord_timeline_table.setHorizontalHeaderLabels(
            [tr_key("mixer.start_s"), tr_key("mixer.end_s"), tr_key("mixer.chord"), tr_key("mixer.2nd_candidate"), tr_key("mixer.corr"), tr_key("mixer.stability"), tr_key("mixer.beats")]
        )
        self.chord_timeline_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.chord_timeline_table.horizontalHeader().setStretchLastSection(True)
        self.chord_timeline_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
            | QtWidgets.QAbstractItemView.EditTrigger.SelectedClicked
            | QtWidgets.QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.chord_timeline_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.chord_timeline_table.cellClicked.connect(self._on_chord_row_clicked)
        self.chord_timeline_table.itemChanged.connect(self._on_chord_timeline_item_changed)
        self._chord_empty_lbl = QtWidgets.QLabel("")
        bind_tr(self._chord_empty_lbl, "mixer.run_stem_separation_then_click_analyze_chords_rhythm", setter="setText")
        self._chord_empty_lbl.setObjectName("mutedCaption")
        self._chord_empty_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._chord_empty_lbl.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        vp_lay = QtWidgets.QVBoxLayout(self.chord_timeline_table.viewport())
        vp_lay.setContentsMargins(8, 8, 8, 8)
        vp_lay.addWidget(self._chord_empty_lbl, 1, QtCore.Qt.AlignmentFlag.AlignCenter)
        deep_l.addWidget(self._deep_summary_scroll)
        deep_l.addWidget(self.chord_timeline_table, 1)
        deep_scroll.setWidget(deep_inner)
        deep_outer.addWidget(deep_scroll)
        self.analysis_tabs.addTab(deep_tab, "")
        bind_tab(self.analysis_tabs, self.analysis_tabs.count() - 1, "mixer.chords_rhythm")

        # Sub-tab 2: Piano Roll (PyQtGraph horizontal bar visualizer + synchronized playhead cursor + click-to-seek)
        pr_tab = QtWidgets.QWidget()
        pr_l = QtWidgets.QVBoxLayout(pr_tab)
        pr_l.setContentsMargins(6, 4, 6, 4)
        pr_l.setSpacing(4)
        pr_actions = QtWidgets.QHBoxLayout()
        pr_actions.setSpacing(8)
        self.pr_stem_combo = QtWidgets.QComboBox()
        self.pr_stem_combo.setMinimumWidth(140)
        self.pr_stem_combo.setAccessibleName("")
        bind_tr(self.pr_stem_combo, "mixer.select_stem_for_midi", setter="setAccessibleName")
        self.pr_transcribe_btn = QtWidgets.QPushButton("")
        bind_tr(self.pr_transcribe_btn, "mixer.to_midi_now", setter="setText")
        self.pr_transcribe_btn.setObjectName("acidPrimaryBtn")
        self.pr_transcribe_btn.clicked.connect(lambda: self._on_quick_transcribe_clicked(self.pr_stem_combo))
        self.pr_stem_hint_lbl = QtWidgets.QLabel("")
        bind_tr(self.pr_stem_hint_lbl, "mixer.run_ai_separation_first_or_go_to_midi_notes_and_clic", setter="setText")
        self.pr_stem_hint_lbl.setWordWrap(True)
        self.pr_stem_hint_lbl.setObjectName("chromaCaption")
        self.pr_bass_f0_chk = QtWidgets.QCheckBox()
        bind_tr(self.pr_bass_f0_chk, "mixer.bass_f0_overlay", setter="setText")
        bind_tr(self.pr_bass_f0_chk, "mixer.bass_f0_overlay_tip", setter="setToolTip")
        self.pr_bass_f0_chk.toggled.connect(self._on_bass_f0_overlay_toggled)
        pr_actions.addWidget(self.pr_stem_combo)
        pr_actions.addWidget(self.pr_transcribe_btn)
        pr_actions.addWidget(self.pr_bass_f0_chk)
        pr_actions.addWidget(self.pr_stem_hint_lbl, 1)
        pr_l.addLayout(pr_actions)

        self.piano_roll_plot = pg.PlotWidget(title=tr_key("mixer.piano_roll_midi_preview_click_to_seek"))
        self.piano_roll_plot.setMinimumHeight(72)
        try:
            self.piano_roll_plot.hideButtons()
        except Exception:
            logger.debug("PyQtGraph hideButtons failed", exc_info=True)
        self.piano_roll_plot.setBackground("#F8FAFC")
        self.piano_roll_plot.showGrid(x=True, y=True, alpha=0.22)
        self.piano_roll_plot.setLabel("bottom", "Time", units="s")
        self.piano_roll_plot.setLabel("left", "Pitch")
        self._piano_roll_cursor = pg.InfiniteLine(
            pos=0.0,
            angle=90,
            movable=False,
            pen=pg.mkPen("#EF4444", width=1.6),
        )
        self._piano_roll_cursor.setVisible(False)
        self._piano_roll_cursor.setZValue(20)
        self.piano_roll_plot.addItem(self._piano_roll_cursor)
        self._bass_f0_curve = self.piano_roll_plot.plot(
            pen=pg.mkPen("#7C3AED", width=1.4),
            connect="finite",
        )
        self._bass_f0_curve.setZValue(18)
        self._bass_f0_curve.setVisible(False)
        self._pr_empty_text = pg.TextItem(
            tr_key("mixer.no_midi_yet_select_a_stem_above_and_click_transcribe"),
            color="#64748B",
            anchor=(0.5, 0.5),
        )
        self._pr_empty_text.setPos(0.5, 0.5)
        self.piano_roll_plot.addItem(self._pr_empty_text)
        self.piano_roll_plot.setXRange(0.0, 1.0, padding=0.0)
        self.piano_roll_plot.setYRange(0.0, 1.0, padding=0.0)
        self.piano_roll_plot.scene().sigMouseClicked.connect(self._on_piano_roll_clicked)
        pr_l.addWidget(self.piano_roll_plot, 1)
        self.analysis_tabs.addTab(pr_tab, "")
        bind_tab(self.analysis_tabs, self.analysis_tabs.count() - 1, "mixer.piano_roll")

        # Sub-tab 3: MIDI Table + Save As
        midi_tab = QtWidgets.QWidget()
        midi_outer = QtWidgets.QVBoxLayout(midi_tab)
        midi_outer.setContentsMargins(0, 0, 0, 0)
        midi_outer.setSpacing(0)
        midi_scroll = QtWidgets.QScrollArea()
        midi_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        midi_scroll.setWidgetResizable(True)
        midi_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        midi_inner = QtWidgets.QWidget()
        midi_l = QtWidgets.QVBoxLayout(midi_inner)
        midi_l.setContentsMargins(6, 4, 6, 4)
        midi_l.setSpacing(4)
        midi_actions = FlowLayout(margin=0, h_spacing=4, v_spacing=4)
        self.midi_stem_combo = QtWidgets.QComboBox()
        self.midi_stem_combo.setMinimumWidth(96)
        self.midi_stem_combo.setAccessibleName("")
        bind_tr(self.midi_stem_combo, "mixer.select_separated_stem_for_midi", setter="setAccessibleName")
        self.midi_transcribe_btn = QtWidgets.QPushButton("")
        bind_tr(self.midi_transcribe_btn, "mixer.to_midi_now", setter="setText")
        self.midi_transcribe_btn.setObjectName("acidPrimaryBtn")
        self.midi_transcribe_btn.clicked.connect(lambda: self._on_quick_transcribe_clicked(self.midi_stem_combo))
        self.midi_info_lbl = QtWidgets.QLabel(
            tr_key("mixer.not_transcribed_yet_select_a_separated_stem_above_an")
        )
        self.midi_info_lbl.setWordWrap(True)
        self.midi_info_lbl.setObjectName("bannerNotice")
        set_widget_tone(self.midi_info_lbl, "info")
        self._midi_info_scroll = QtWidgets.QScrollArea()
        self._midi_info_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._midi_info_scroll.setWidgetResizable(True)
        self._midi_info_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._midi_info_scroll.setMaximumHeight(64)
        self._midi_info_scroll.setWidget(self.midi_info_lbl)
        self.midi_open_stem_btn = self.open_stem_midi_btn
        self.midi_settings_btn = QtWidgets.QPushButton("")
        bind_tr(self.midi_settings_btn, "mixer.midi_setup", setter="setText")
        self.midi_settings_btn.clicked.connect(self.midi_settings_requested.emit)
        self.save_midi_btn = QtWidgets.QPushButton("")
        bind_tr(self.save_midi_btn, "mixer.save_midi_mid", setter="setText")
        self.save_midi_btn.setObjectName("acidPrimaryBtn")
        self.save_midi_btn.setEnabled(False)
        self.save_midi_btn.clicked.connect(self._on_save_midi_clicked)
        midi_actions.addWidget(self.midi_stem_combo)
        midi_actions.addWidget(self.midi_transcribe_btn)
        midi_actions.addWidget(self.midi_open_stem_btn)
        midi_actions.addWidget(
            HelpBadge(
                tr_key("mixer.73f39b"),
                tr_key("mixer.a3cd1a"),
            )
        )
        midi_actions.addWidget(self.midi_settings_btn)
        midi_actions.addWidget(self.save_midi_btn)
        midi_l.addLayout(midi_actions)
        midi_l.addWidget(self._midi_info_scroll)

        self.midi_table = QtWidgets.QTableWidget(0, 5)
        self.midi_table.setMinimumHeight(120)
        self.midi_table.setHorizontalHeaderLabels([tr_key("mixer.note"), tr_key("mixer.midi"), tr_key("mixer.start_s"), tr_key("mixer.end_s"), tr_key("mixer.vel")])
        self.midi_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.midi_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.midi_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.midi_table.cellClicked.connect(self._on_midi_row_clicked)
        midi_l.addWidget(self.midi_table, 1)
        midi_scroll.setWidget(midi_inner)
        midi_outer.addWidget(midi_scroll)
        self.analysis_tabs.addTab(midi_tab, "")
        bind_tab(self.analysis_tabs, self.analysis_tabs.count() - 1, "mixer.midi_notes")

        rhythm_tab = QtWidgets.QWidget()
        rhythm_outer = QtWidgets.QVBoxLayout(rhythm_tab)
        rhythm_outer.setContentsMargins(0, 0, 0, 0)
        rhythm_outer.setSpacing(0)
        rhythm_scroll = QtWidgets.QScrollArea()
        rhythm_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        rhythm_scroll.setWidgetResizable(True)
        rhythm_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rhythm_inner = QtWidgets.QWidget()
        rhythm_layout = QtWidgets.QVBoxLayout(rhythm_inner)
        rhythm_layout.setContentsMargins(6, 4, 6, 4)
        rhythm_layout.setSpacing(4)
        self.rhythm_status = QtWidgets.QLabel(self._rhythm_base_status)
        self.rhythm_status.setWordWrap(True)
        rhythm_header = QtWidgets.QHBoxLayout()
        rhythm_header.addWidget(self.rhythm_status, 1)
        rhythm_header.addWidget(
            HelpBadge(title_key='mixer.0f08e3', explanation_key='mixer.ef6de9')
        )
        self.preview_drums_btn = QtWidgets.QPushButton("")
        bind_tr(self.preview_drums_btn, "mixer.preview_drums", setter="setText")
        self.preview_drums_btn.setEnabled(False)
        self.preview_drums_btn.clicked.connect(self.drum_preview_requested.emit)
        rhythm_header.addWidget(self.preview_drums_btn)
        self.export_drums_btn = QtWidgets.QPushButton("")
        bind_tr(self.export_drums_btn, "mixer.export_drum_midi", setter="setText")
        self.export_drums_btn.setObjectName("acidPrimaryBtn")
        self.export_drums_btn.setEnabled(False)
        self.export_drums_btn.clicked.connect(self._on_export_drums_clicked)
        rhythm_header.addWidget(self.export_drums_btn)
        rhythm_layout.addLayout(rhythm_header)
        self.rhythm_progress_bar = QtWidgets.QProgressBar()
        self.rhythm_progress_bar.setRange(0, 1000)
        self.rhythm_progress_bar.setValue(0)
        self.rhythm_progress_bar.setTextVisible(False)
        self.rhythm_progress_bar.setFixedHeight(4)
        self.rhythm_progress_bar.setVisible(False)
        rhythm_layout.addWidget(self.rhythm_progress_bar)
        self.rhythm_table = QtWidgets.QTableWidget(3, 16)
        self.rhythm_table.setMinimumHeight(105)
        self.rhythm_table.setAccessibleName("")
        bind_tr(self.rhythm_table, "mixer.16-step_drum_grid", setter="setAccessibleName")
        self.rhythm_table.setVerticalHeaderLabels([tr_key("mixer.kick"), tr_key("mixer.snare"), tr_key("mixer.hi-hat")])
        self.rhythm_table.setHorizontalHeaderLabels([str(step) for step in range(1, 17)])
        self.rhythm_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.rhythm_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        rhythm_layout.addWidget(self.rhythm_table, 1)
        rhythm_scroll.setWidget(rhythm_inner)
        rhythm_outer.addWidget(rhythm_scroll)
        self.analysis_tabs.addTab(rhythm_tab, "")
        bind_tab(self.analysis_tabs, self.analysis_tabs.count() - 1, "mixer.16-step_drums")
        self._sync_midi_stem_selectors({})

        splitter.addWidget(self.analysis_tabs)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([170, 310])
        root.addWidget(splitter, 1)

    def apply_workspace_layout(self, layout: str) -> None:
        splitter = self._workspace_splitter
        orientation = QtCore.Qt.Orientation
        splitter.setOrientation(orientation.Vertical if layout == "workbench" else orientation.Horizontal)
        first = self.analysis_tabs if layout == "practice" else self._track_scroll
        if splitter.widget(0) is not first:
            splitter.insertWidget(0, first)
        splitter.setSizes({
            "workbench": [170, 310],
            "split": [640, 490],
            "practice": [630, 500],
        }[layout])
        self._sync_compact_layout()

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
        self.job_progress.set_telemetry_params(
            strength=s_val,
            energy=energy if reactive else 0.35,
            climax=climax if reactive else 0.0,
            locked=locked,
        )

    def apply_theme(
        self,
        appearance: Appearance,
        *,
        system_is_dark: Optional[bool] = None,
        acid_variant: Optional[str] = None,
    ) -> None:
        self.plot_appearance = appearance
        self._system_is_dark = system_is_dark
        self._acid_variant = acid_variant
        for row in self._rows.values():
            row.apply_theme(appearance, system_is_dark=system_is_dark, acid_variant=acid_variant)
        if acid_variant in ("light", "dark"):
            p = get_acid_palette(acid_variant)
            self._pulse_strip.set_theme_color(p.accent)
            self._workspace_splitter.set_grip_colors(grip=p.text_muted, accent=p.accent, line=p.border)
            self._analysis_tab_bar.set_rail_colors(
                p.accent if acid_variant == "light" else p.ribbon_bg,
                p.accent_secondary,
            )
            self.job_progress.set_theme_colors(
                accent=p.accent,
                accent_hi=p.accent_secondary,
                shell_bg=p.bg_code,
                shell_border=p.border_strong,
                empty_cell=p.bg_elevated,
                text_fg=p.text_primary,
                is_acid=True,
            )
            apply_acid_plot_theme(self.piano_roll_plot, appearance, acid_variant)
            self._piano_roll_cursor.setPen(pg.mkPen(p.plot_pr_cursor, width=1.6))
            if self._piano_roll_item is not None:
                self._piano_roll_item.setOpts(brush=p.accent, pen=pg.mkPen(p.accent_strong, width=0.8))
            dot_color = QtGui.QColor(p.accent)
            self._pr_empty_text.setColor(p.text_muted)
        else:
            apply_plot_appearance(self.piano_roll_plot, appearance, system_is_dark=system_is_dark)
            mode = appearance.resolve_theme_mode(system_is_dark=system_is_dark)
            bg, fg, accent = appearance.effective_colors(system_is_dark=system_is_dark)
            self._pulse_strip.set_theme_color(accent)
            is_l = mode == "light"
            muted_col = "#64748B" if is_l else "#94A3B8"
            border_col = "#CBD5E1" if is_l else "#3A4254"
            self._workspace_splitter.set_grip_colors(grip=muted_col, accent=accent, line=border_col)
            self._analysis_tab_bar.set_rail_colors(accent, muted_col)
            self.job_progress.set_theme_colors(
                accent=accent,
                accent_hi=QtGui.QColor(accent).lighter(135).name(),
                shell_bg=bg,
                shell_border="#CBD5E1" if is_l else "#475569",
                empty_cell="#E2E8F0" if is_l else "#1E293B",
                text_fg=fg,
                is_acid=False,
            )
            self._piano_roll_cursor.setPen(pg.mkPen("#DC2626" if mode == "light" else "#FF6B6B", width=1.6))
            if self._piano_roll_item is not None:
                self._piano_roll_item.setOpts(brush=accent, pen=pg.mkPen(accent, width=0.8))
            dot_color = QtGui.QColor(accent)
            self._pr_empty_text.setColor(muted_col)
        for r in range(self.rhythm_table.rowCount()):
            for c in range(self.rhythm_table.columnCount()):
                item = self.rhythm_table.item(r, c)
                if item is not None:
                    item.setForeground(dot_color)

    @property
    def include_sevenths(self) -> bool:
        return bool(self.sevenths_chk.isChecked())

    def set_bass_f0_overlay_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._bass_f0_overlay_enabled == enabled:
            return
        self._bass_f0_overlay_enabled = enabled
        self.pr_bass_f0_chk.blockSignals(True)
        self.pr_bass_f0_chk.setChecked(enabled)
        self.pr_bass_f0_chk.blockSignals(False)
        self._refresh_bass_f0_overlay()

    def _on_bass_f0_overlay_toggled(self, checked: bool) -> None:
        self._bass_f0_overlay_enabled = bool(checked)
        self._refresh_bass_f0_overlay()

    def _bass_f0_overlay_series_arrays(self) -> tuple[np.ndarray, np.ndarray]:
        if not self._bass_f0_overlay_enabled or self._last_deep_report is None or self._last_deep_report.bass is None:
            return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)
        track = list(self._last_deep_report.bass.f0_track or [])
        return f0_overlay_plot_arrays(track, transpose_semitones=self._transpose_semitones)

    def _sync_piano_roll_view_range(self) -> None:
        y_candidates: list[float] = []
        x_lo = 0.0
        x_hi = 1.0

        if self._midi_notes:
            y_candidates.extend(float(n.pitch_midi) for n in self._midi_notes)
            max_end = max(float(n.end_sec) for n in self._midi_notes)
            x_hi = max(x_hi, max_end + 0.5)
            self._piano_roll_max_sec = x_hi

        f0_x, f0_y = self._bass_f0_overlay_series_arrays()
        if self._bass_f0_overlay_enabled and f0_x.size > 0:
            finite = np.isfinite(f0_y)
            if np.any(finite):
                y_candidates.extend(f0_y[finite].astype(float).tolist())
                x_lo = min(x_lo, float(np.min(f0_x[finite])))
                x_hi = max(x_hi, float(np.max(f0_x[finite])) + 0.15)

        if not y_candidates:
            self.piano_roll_plot.setXRange(0.0, 1.0, padding=0.0)
            self.piano_roll_plot.setYRange(0.0, 1.0, padding=0.0)
            return

        lo = max(0, int(np.floor(min(y_candidates))) - 2)
        hi = min(127, int(np.ceil(max(y_candidates))) + 2)
        self.piano_roll_plot.setYRange(lo, hi, padding=0.0)
        ticks = [
            (m, f"{PITCH_CLASSES[m % 12]}{(m // 12) - 1}")
            for m in range(lo, hi + 1)
            if m % 2 == 0 or (hi - lo) <= 16
        ]
        self.piano_roll_plot.getAxis("left").setTicks([ticks])
        self.piano_roll_plot.setXRange(max(0.0, x_lo), max(1.0, x_hi), padding=0.0)

    def _refresh_bass_f0_overlay(self) -> None:
        if self._bass_f0_curve is None:
            return
        if not self._bass_f0_overlay_enabled or self._last_deep_report is None or self._last_deep_report.bass is None:
            self._bass_f0_curve.setData([], [])
            self._bass_f0_curve.setVisible(False)
            self._sync_piano_roll_view_range()
            return
        xs, ys = self._bass_f0_overlay_series_arrays()
        if xs.size == 0:
            self._bass_f0_curve.setData([], [])
            self._bass_f0_curve.setVisible(False)
            self._sync_piano_roll_view_range()
            return
        self._bass_f0_curve.setData(xs, ys, connect="finite")
        self._bass_f0_curve.setVisible(True)
        self._sync_piano_roll_view_range()

    def set_transpose_semitones(self, semitones: int) -> None:
        self._transpose_semitones = int(semitones)
        if self._last_deep_report is not None:
            self.display_deep_analysis(self._last_deep_report)
        else:
            self.sync_playback_position()
        self._refresh_bass_f0_overlay()

    def _tr_chord(self, chord: str) -> str:
        return transpose_chord_symbol(chord, self._transpose_semitones) if self._transpose_semitones != 0 else chord

    def _tr_key(self, key: str) -> str:
        raw = transpose_key_label(key, self._transpose_semitones) if self._transpose_semitones != 0 else key
        return format_key_display(raw)

    def _tr_note(self, note: str) -> str:
        return transpose_note_name(note, self._transpose_semitones) if self._transpose_semitones != 0 else note

    def _on_play_clicked(self) -> None:
        self.before_play_requested.emit()
        ok = self.mixer_engine.play(open_audio_device=bool(getattr(self, "_open_audio_device", True)))
        if not ok and self.mixer_engine.last_output_error:
            self.banner_message_requested.emit(
                tr_key("mixer.playback_failed", v0=self.mixer_engine.last_output_error)
            )

    def _on_speed_changed(self) -> None:
        speed = float(self.speed_combo.currentData() or 1.0)
        self.mixer_engine.set_speed(speed)

    def _on_loop_selected_chord(self) -> None:
        if not self._chord_segments or self.mixer_engine.max_frames <= 0:
            return
        row = self.chord_timeline_table.currentRow()
        if row < 0 or row >= len(self._chord_segments):
            row = 0
        seg = self._chord_segments[row]
        s_sec, e_sec = self.mixer_engine.set_loop_region(seg.start_sec, seg.end_sec)
        self.loop_chk.blockSignals(True)
        self.loop_chk.setChecked(True)
        self.loop_chk.blockSignals(False)
        set_i18n_text(self.subloop_badge_lbl, tr_key('mixer.60f9c9', v0=self._tr_chord(seg.chord), v1=s_sec, v2=e_sec))
        set_widget_tone(self.subloop_badge_lbl, "ok")
        self.clear_subloop_btn.setEnabled(True)
        self.sync_playback_position()

    def _on_clear_subloop(self) -> None:
        self.mixer_engine.clear_loop_region()
        set_i18n_text(self.subloop_badge_lbl, tr_key("mixer.loop_scope_full_track"))
        set_widget_tone(self.subloop_badge_lbl, "info")
        self.clear_subloop_btn.setEnabled(False)

    def sync_metronome_ui(self, enabled: bool) -> None:
        self.metronome_chk.blockSignals(True)
        self.metronome_chk.setChecked(bool(enabled))
        self.metronome_chk.blockSignals(False)

    def _on_seek_released(self) -> None:
        max_f = self.mixer_engine.max_frames
        if max_f > 0:
            target = int(round((self.seek_slider.value() / 1000.0) * max_f))
            self.mixer_engine.seek(target)
            self.sync_playback_position()

    def _on_seek_value_changed(self, value: int) -> None:
        if self.seek_slider.isSliderDown():
            max_f = self.mixer_engine.max_frames
            if max_f > 0:
                target = int(round((value / 1000.0) * max_f))
                self.mixer_engine.seek(target)
                self.sync_playback_position()

    def _seek_to_sec(self, start_sec: float) -> None:
        sr = max(1, self.mixer_engine.sample_rate)
        target = int(round(max(0.0, float(start_sec)) * sr))
        self.mixer_engine.seek(target)
        self.sync_playback_position()

    def _on_piano_roll_clicked(self, event) -> None:
        if event is None or event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        vb = self.piano_roll_plot.getPlotItem().getViewBox()
        if vb is None:
            return
        scene_pos = event.scenePos()
        if not vb.sceneBoundingRect().contains(scene_pos):
            return
        view_pt = vb.mapSceneToView(scene_pos)
        dur = max(self.mixer_engine.total_duration_sec, self._piano_roll_max_sec)
        if dur <= 0.0:
            return
        target_sec = max(0.0, min(dur, float(view_pt.x())))
        self._seek_to_sec(target_sec)

    @QtCore.Slot(int, int)
    def _on_chord_row_clicked(self, row: int, _col: int) -> None:
        item = self.chord_timeline_table.item(row, 0)
        if item is None:
            return
        try:
            self._seek_to_sec(float(item.text()))
        except ValueError:
            pass

    @QtCore.Slot(int, int)
    def _on_midi_row_clicked(self, row: int, _col: int) -> None:
        item = self.midi_table.item(row, 2)
        if item is None:
            return
        try:
            self._seek_to_sec(float(item.text()))
        except ValueError:
            pass

    def sync_playback_position(self) -> None:
        dur = self.mixer_engine.total_duration_sec
        pos = self.mixer_engine.position_sec
        t_txt = f"{_fmt_sec(pos)} / {_fmt_sec(dur)}"
        if t_txt != self._cached_time_txt:
            self._cached_time_txt = t_txt
            self.time_lbl.setText(t_txt)
        if self._piano_roll_item is not None:
            self._piano_roll_cursor.setValue(pos)
            if not self._piano_roll_cursor.isVisible():
                self._piano_roll_cursor.setVisible(True)
        if not self.seek_slider.isSliderDown():
            val = int(round((pos / dur) * 1000.0)) if dur > 1e-6 else 0
            clamped_val = max(0, min(1000, val))
            if self.seek_slider.value() != clamped_val:
                self.seek_slider.blockSignals(True)
                self.seek_slider.setValue(clamped_val)
                self.seek_slider.blockSignals(False)

        subloop = self.mixer_engine.loop_region_sec
        if subloop is None and self.clear_subloop_btn.isEnabled():
            set_i18n_text(self.subloop_badge_lbl, tr_key("mixer.loop_scope_full_track"))
            set_widget_tone(self.subloop_badge_lbl, "info")
            self.clear_subloop_btn.setEnabled(False)

        # Live active/next chord HUD & table row sync
        segments = self.effective_chord_segments()
        if segments:
            chord_starts = getattr(self, "_chord_starts", None)
            if chord_starts is None or len(chord_starts) != len(segments):
                chord_starts = [float(s.start_sec) for s in segments]
                self._chord_starts = chord_starts
            cand = bisect.bisect_right(chord_starts, pos + 1e-4) - 1
            active_idx = -1
            if 0 <= cand < len(segments):
                seg = segments[cand]
                if seg.start_sec - 1e-4 <= pos < seg.end_sec:
                    active_idx = cand
            if active_idx == -1 and pos >= segments[-1].start_sec - 1e-4:
                active_idx = len(segments) - 1
            if 0 <= active_idx < len(segments):
                cur = segments[active_idx]
                cur_chord = self._tr_chord(cur.chord)
                tones = spell_chord_tones(cur_chord)
                cur_disp = f"{cur_chord} ({tones})" if tones != "-" else cur_chord
                nxt = (
                    self._tr_chord(segments[active_idx + 1].chord)
                    if active_idx + 1 < len(segments)
                    else tr_key("mixer.end")
                )
                hud_txt = tr_key('mixer.d24d4d', v0=cur_disp, v1=nxt)
                if hud_txt != self._cached_hud_txt:
                    self._cached_hud_txt = hud_txt
                    set_i18n_text(self.live_chord_hud_lbl, hud_txt)
                    set_widget_tone(self.live_chord_hud_lbl, "ok")
                if self.mixer_engine.is_playing and self.chord_timeline_table.currentRow() != active_idx:
                    self.chord_timeline_table.blockSignals(True)
                    self.chord_timeline_table.selectRow(active_idx)
                    self.chord_timeline_table.blockSignals(False)

        # Highlight sounding MIDI note during active playback
        if self._midi_notes and self.mixer_engine.is_playing:
            note_starts = getattr(self, "_note_starts", None)
            if note_starts is None or len(note_starts) != len(self._midi_notes):
                note_starts = [float(n.start_sec) for n in self._midi_notes]
                self._note_starts = note_starts
            note_idx = -1
            cand = bisect.bisect_right(note_starts, pos + 1e-4) - 1
            while cand >= 0:
                n = self._midi_notes[cand]
                if n.start_sec - 1e-4 <= pos <= n.end_sec:
                    note_idx = cand
                    break
                if pos - n.start_sec > 8.0:
                    break
                cand -= 1
            if 0 <= note_idx < self.midi_table.rowCount() and self.midi_table.currentRow() != note_idx:
                self.midi_table.blockSignals(True)
                self.midi_table.selectRow(note_idx)
                self.midi_table.blockSignals(False)

    def _on_export_clicked(self) -> None:
        from core.paths import default_export_dir

        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            tr_key("mixer.export_mixed_wav"),
            str(default_export_dir() / "listenscope_mix.wav"),
            "WAV Audio (*.wav)",
        )
        if file_path:
            self.export_mix_requested.emit(file_path)

    def _on_deep_analyze_clicked(self) -> None:
        if self._stem_paths:
            self.deep_analyze_requested.emit(dict(self._stem_paths))

    def effective_chord_segments(self) -> list[ChordTimelineSegment]:
        return apply_timeline_corrections(self._chord_segments, self._chord_corrections)

    @property
    def chord_timeline_corrections(self) -> dict[float, str]:
        return dict(self._chord_corrections)

    def _on_chord_timeline_item_changed(self, item: QtWidgets.QTableWidgetItem) -> None:
        if item.column() != 2:
            return
        row = item.row()
        if row < 0 or row >= len(self._chord_segments):
            return
        seg = self._chord_segments[row]
        text = item.text().strip()
        if not text:
            return
        self._chord_corrections[float(seg.start_sec)] = text
        self.sync_playback_position()

    def _on_export_chord_midi_clicked(self) -> None:
        if not self._chord_segments:
            QtWidgets.QMessageBox.information(
                self,
                tr_key("mixer.dialog.export_chord_midi_title"),
                tr_key("mixer.dialog.export_chord_midi_need_analysis"),
            )
            return
        from core.paths import default_export_dir

        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            tr_key("mixer.dialog.export_chord_midi_save_title"),
            str(default_export_dir() / "listenscope_chords.mid"),
            "MIDI (*.mid)",
        )
        if not file_path:
            return
        effective = self.effective_chord_segments()
        bpm = 120.0
        if self._last_deep_report is not None and self._last_deep_report.estimated_bpm.bpm:
            bpm = float(self._last_deep_report.estimated_bpm.bpm)
        key_sig = None
        if self._last_deep_report is not None:
            key_sig = self._last_deep_report.estimated_key.primary
        try:
            export_timeline_chords_midi(
                effective,
                file_path,
                bpm=bpm,
                key_signature=key_sig,
            )
            QtWidgets.QMessageBox.information(
                self,
                tr_key("mixer.dialog.export_chord_midi_title"),
                tr_key("mixer.dialog.export_chord_midi_done", v0=len(effective), v1=file_path),
            )
        except ValueError as exc:
            msg = str(exc)
            if msg == "empty_chord_timeline":
                msg = tr_key("mixer.dialog.export_chord_midi_empty")
            QtWidgets.QMessageBox.warning(self, tr_key("mixer.dialog.export_chord_midi_title"), msg)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self,
                tr_key("mixer.dialog.export_chord_midi_title"),
                str(exc),
            )

    def _on_export_sheet_clicked(self) -> None:
        from core.paths import default_export_dir

        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            tr_key("mixer.export_transcription_report"),
            str(default_export_dir() / "listenscope_transcription.md"),
            tr_key("mixer.markdown_report_md_csv_table_csv"),
        )
        if file_path:
            self.export_sheet_requested.emit(file_path)

    def _on_open_single_stem_clicked(self) -> None:
        from core.paths import default_export_dir

        start_dir = self._last_single_stem_dir or str(default_export_dir())
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            tr_key("mixer.open_an_existing_stem_wav_for_midi_transcription_e_g"),
            start_dir,
            "WAV Audio (*.wav);;All Files (*)",
        )
        if file_path:
            self._last_single_stem_dir = str(Path(file_path).parent)
            self.open_single_stem_midi_requested.emit(file_path)

    def _sync_midi_stem_selectors(self, stem_paths: dict[str, str]) -> None:
        combos = (self.pr_stem_combo, self.midi_stem_combo)
        if not stem_paths:
            for combo in combos:
                combo.blockSignals(True)
                combo.clear()
                combo.addItem("", None)
                bind_combo_item(combo, combo.count() - 1, "mixer.run_ai_separation_first")
                combo.setEnabled(False)
                combo.blockSignals(False)
            self.pr_transcribe_btn.setEnabled(False)
            self.midi_transcribe_btn.setEnabled(False)
            self.pr_stem_hint_lbl.setVisible(True)
            return

        items = list(stem_paths.items())
        priority = ("vocals", "other", "bass", "instrumental")
        default_idx = 0
        lowered = [name.lower() for name, _ in items]
        for pref in priority:
            if pref in lowered:
                default_idx = lowered.index(pref)
                break

        for combo in combos:
            combo.blockSignals(True)
            combo.clear()
            for stem_name, stem_path in items:
                combo.addItem(f"{stem_name}", (stem_name, str(stem_path)))
            combo.setCurrentIndex(default_idx)
            combo.setEnabled(True)
            combo.blockSignals(False)
        self.pr_transcribe_btn.setEnabled(True)
        self.midi_transcribe_btn.setEnabled(True)
        self.pr_stem_hint_lbl.setVisible(False)

    def _on_quick_transcribe_clicked(self, combo: QtWidgets.QComboBox) -> None:
        data = combo.currentData()
        if isinstance(data, tuple) and len(data) == 2:
            stem_name, stem_path = data
            if stem_name and stem_path:
                self.transcribe_stem_midi.emit(str(stem_name), str(stem_path))

    def _clear_rhythm_step_highlight(self) -> None:
        prev = self._rhythm_active_col
        self._rhythm_active_col = -1
        if 0 <= prev < self.rhythm_table.columnCount():
            for row in range(self.rhythm_table.rowCount()):
                item = self.rhythm_table.item(row, prev)
                if item is not None:
                    item.setData(QtCore.Qt.ItemDataRole.BackgroundRole, None)

    def set_drum_preview_playing(self, playing: bool) -> None:
        self.preview_drums_btn.setText(tr_key("chord_practice.L492") if playing else tr_key("mixer.preview_drums"))
        if playing:
            self.rhythm_progress_bar.setValue(0)
            self.rhythm_progress_bar.setVisible(True)
        else:
            self._clear_rhythm_step_highlight()
            self.rhythm_progress_bar.setValue(0)
            self.rhythm_progress_bar.setVisible(False)
            self.rhythm_status.setText(self._rhythm_base_status)

    def update_drum_preview_progress(self, pos_sec: float, dur_sec: float) -> None:
        bpm = 120.0
        if (
            self._last_deep_report is not None
            and self._last_deep_report.estimated_bpm.bpm is not None
            and self._last_deep_report.estimated_bpm.bpm > 0
        ):
            bpm = float(self._last_deep_report.estimated_bpm.bpm)
        sixteenth_sec = max(1e-3, (60.0 / bpm) / 4.0)
        active_step = int(max(0.0, float(pos_sec)) / sixteenth_sec) % 16

        if active_step != self._rhythm_active_col:
            self._clear_rhythm_step_highlight()
            self._rhythm_active_col = active_step
            if self._acid_variant in ("light", "dark"):
                accent = QtGui.QColor(get_acid_palette(self._acid_variant).accent)
            else:
                _, _, ac_hex = self.plot_appearance.effective_colors(system_is_dark=self._system_is_dark)
                accent = QtGui.QColor(ac_hex)
            accent.setAlpha(60)
            brush = QtGui.QBrush(accent)
            for row in range(self.rhythm_table.rowCount()):
                item = self.rhythm_table.item(row, active_step)
                if item is None:
                    item = QtWidgets.QTableWidgetItem("")
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                    self.rhythm_table.setItem(row, active_step, item)
                item.setBackground(brush)

        self.rhythm_status.setText(
            tr_key('mixer.8dabbb', v0=max(0.0, float(pos_sec)), v1=max(0.0, float(dur_sec)), v2=active_step + 1)
        )
        val = int(round((float(pos_sec) / float(dur_sec)) * 1000.0)) if dur_sec > 1e-6 else 0
        self.rhythm_progress_bar.setValue(max(0, min(1000, val)))
        if not self.rhythm_progress_bar.isVisible():
            self.rhythm_progress_bar.setVisible(True)

    def _on_export_drums_clicked(self) -> None:
        from core.paths import default_export_dir

        report = self._last_deep_report
        if report is None or report.drums is None:
            return
        selected, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr_key("mixer.export_drum_midi"), str(default_export_dir() / "listenscope_drums.mid"),
            tr_key("chord_practice.L434"),
        )
        if not selected or self._last_deep_report is not report:
            return
        destination = Path(selected)
        if not destination.suffix:
            destination = destination.with_suffix(".mid")
        try:
            count = export_drum_midi(report.drums, destination)
        except (OSError, ValueError) as exc:
            self.rhythm_status.setText(tr_key('mixer.60b739', v0=exc))
            return
        self.rhythm_status.setText(tr_key('mixer.8d597d', v0=count, v1=destination.name))

    def _on_save_midi_clicked(self) -> None:
        from core.paths import default_export_dir

        stem_base = (self._last_midi_stem_name or "listenscope_stem").strip() or "listenscope_stem"
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            tr_key("mixer.save_transcribed_midi"),
            str(default_export_dir() / f"{stem_base}.mid"),
            "MIDI File (*.mid)",
        )
        if file_path:
            self.save_midi_requested.emit(file_path)

    @property
    def is_midi_busy(self) -> bool:
        return bool(self._midi_busy)

    def set_midi_busy(self, busy: bool, stem_name: str = "", *, queued_stem: str = "") -> None:
        is_busy = bool(busy)
        self._midi_busy = is_busy
        self._midi_busy_stem = stem_name if is_busy else ""
        lang = get_current_language()
        if is_busy:
            if queued_stem:
                raw_status = tr_key('mixer.4cd385', v0=stem_name, v1=queued_stem)
            else:
                raw_status = tr_key('main.L1807_j', v0=stem_name)
            status_tr = translate_text(raw_status, lang)
            for row in self._rows.values():
                row.set_midi_busy(True, active_stem=stem_name, status_text=status_tr)
            self.pr_stem_combo.setEnabled(False)
            self.midi_stem_combo.setEnabled(False)
            self.pr_transcribe_btn.setEnabled(False)
            self.midi_transcribe_btn.setEnabled(False)
            self.deep_analyze_btn.setEnabled(False)
            self.open_stem_midi_btn.setEnabled(False)
            self._empty_open_midi_btn.setEnabled(False)
            self.save_midi_btn.setEnabled(False)
            self.pr_stem_hint_lbl.setText(status_tr)
            self.pr_stem_hint_lbl.setProperty("_ls_orig_text", raw_status)
            self.pr_stem_hint_lbl.setVisible(True)
            if queued_stem:
                set_widget_tone(self.midi_info_lbl, "info")
                self.midi_info_lbl.setProperty("_ls_orig_text", raw_status)
                self.midi_info_lbl.setText(status_tr)
            return

        for row in self._rows.values():
            row.set_midi_busy(False)
        has_rows = bool(self._rows)
        has_stems = bool(self._stem_paths)
        self.pr_stem_combo.setEnabled(has_stems)
        self.midi_stem_combo.setEnabled(has_stems)
        self.pr_transcribe_btn.setEnabled(has_stems)
        self.midi_transcribe_btn.setEnabled(has_stems)
        self.deep_analyze_btn.setEnabled(has_rows)
        self.open_stem_midi_btn.setEnabled(True)
        self._empty_open_midi_btn.setEnabled(True)
        if has_stems:
            self.pr_stem_hint_lbl.setVisible(False)
        else:
            set_i18n_text(
                self.pr_stem_hint_lbl,
                tr_key("mixer.run_ai_separation_first_or_go_to_midi_notes_and_clic"),
            )
            self.pr_stem_hint_lbl.setVisible(True)

    def set_midi_transcribing(self, stem_name: str, midi_python: str = "") -> None:
        self.analysis_tabs.setCurrentIndex(2)
        self._last_midi_stem_name = stem_name or "listenscope_stem"
        self.set_midi_busy(True, self._last_midi_stem_name)
        set_widget_tone(self.midi_info_lbl, "info")
        if midi_python and Path(midi_python).exists():
            self.midi_info_lbl.setText(
                tr_key('mixer.66869b', v0=midi_python, v1=self._last_midi_stem_name)
            )
        else:
            self.midi_info_lbl.setText(
                tr_key('mixer.8de6cf', v0=self._last_midi_stem_name)
            )

    def set_midi_error(self, message: str) -> None:
        self.set_midi_busy(False)
        self.save_midi_btn.setEnabled(False)
        set_widget_tone(self.midi_info_lbl, "error")
        self.midi_info_lbl.setText(f"[ERR] {message}")

    def _on_bass_boost_toggled(self, checked: bool) -> None:
        self.mixer_engine.set_bass_monitor_boost(bool(checked))
        db = float(self.bass_boost_db_spin.value())
        self.bass_boost_warn_lbl.setVisible(bool(checked) and db > 12.0 + 1e-4)

    def _on_bass_boost_db_changed(self, value: float) -> None:
        clamped = self.mixer_engine.set_bass_monitor_boost_db(float(value))
        db_disp = int(round(clamped)) if abs(clamped - round(clamped)) < 1e-3 else round(clamped, 1)
        self.bass_monitor_boost_chk.setText(tr_key('mixer.6e5fe1', v0=db_disp))
        is_high = bool(self.bass_monitor_boost_chk.isChecked()) and clamped > 12.0 + 1e-4
        self.bass_boost_warn_lbl.setVisible(is_high)

    def _sync_preset_availability(self, track_names) -> None:
        names = {name.lower() for name in track_names}
        has_bass = "bass" in names
        self.bass_monitor_boost_chk.setEnabled(has_bass)
        self.bass_boost_db_spin.setEnabled(has_bass)
        self.bass_boost_export_chk.setEnabled(has_bass)
        for key, button in self._preset_buttons.items():
            if key.endswith("_only"):
                available = key.removesuffix("_only") in names
            elif key == "instrumental_mix":
                available = "instrumental" in names or ("vocals" in names and len(names) > 1)
            else:
                available = bool(names)
            button.setEnabled(available)

    def _apply_preset(self, preset: str) -> None:
        self.mixer_engine.apply_preset(preset)
        for name, track in self.mixer_engine.tracks.items():
            row = self._rows.get(name)
            if row is not None:
                row.sync_flags(track.muted, track.solo, track.volume)

    def _on_cancel_btn_clicked(self) -> None:
        if self._ai_last_state == AIJobState.LOADING_MODEL:
            set_i18n_text(self.job_status_lbl, tr_key("mixer.canceling_load_and_freeing_vram"))
        else:
            set_i18n_text(self.job_status_lbl, tr_key("mixer.canceling_job_and_freeing_vram"))
        self.cancel_ai_requested.emit()

    def update_ai_progress(self, prog: AIJobProgress) -> None:
        import time as _time

        running = prog.state in (
            AIJobState.PREPARING,
            AIJobState.LOADING_MODEL,
            AIJobState.INFERRING,
            AIJobState.WRITING,
        )
        now = _time.monotonic()
        if running and (self._ai_job_start_t is None or prog.state == AIJobState.PREPARING):
            self._ai_job_start_t = now
            self._ai_last_chunk = 0
            self._ai_last_chunk_t = now
            self._ai_chunk_ema = None
        self._ai_last_state = prog.state

        self.cancel_btn.setEnabled(running)
        self.cancel_btn.setVisible(running)
        self.clear_results_btn.setEnabled(bool(self._rows) and not running)
        self.job_progress.set_active(running)
        self.job_progress.setVisible(running)
        self.job_progress.setValue(int(round(prog.progress * 100)))
        stage_labels = {
            AIJobState.IDLE: tr_key("mixer.idle"),
            AIJobState.PREPARING: tr_key("mixer.prepare"),
            AIJobState.LOADING_MODEL: tr_key("mixer.load_model"),
            AIJobState.INFERRING: tr_key("mixer.infer"),
            AIJobState.WRITING: tr_key("mixer.write"),
            AIJobState.COMPLETED: tr_key("mixer.done"),
            AIJobState.CANCELLED: tr_key("mixer.canceled"),
            AIJobState.FAILED: tr_key("main.failed"),
            AIJobState.OOM_ERROR: tr_key("mixer.low_vram"),
            AIJobState.EMERGENCY_STOPPED: tr_key("mixer.e-stopped"),
        }
        stage_txt = stage_labels.get(prog.state, tr_key("mixer.processing"))
        chunk_txt = (
            tr_key('mixer.7e8601', v0=prog.current_chunk, v1=prog.total_chunks)
            if prog.total_chunks > 0 and prog.current_chunk > 0
            else ""
        )
        eta_parts: list[str] = []
        if self._ai_job_start_t is not None and running:
            elapsed = max(0.0, now - self._ai_job_start_t)
            eta_parts.append(tr_key('mixer.5c9515', v0=elapsed))
            if prog.total_chunks > 0 and prog.current_chunk > self._ai_last_chunk:
                delta_c = prog.current_chunk - self._ai_last_chunk
                per_chunk = max(0.05, (now - self._ai_last_chunk_t) / float(delta_c))
                self._ai_chunk_ema = per_chunk if self._ai_chunk_ema is None else (0.35 * per_chunk + 0.65 * self._ai_chunk_ema)
                self._ai_last_chunk = prog.current_chunk
                self._ai_last_chunk_t = now
            if self._ai_chunk_ema is not None and prog.total_chunks > prog.current_chunk:
                rem = max(0.0, (prog.total_chunks - prog.current_chunk) * self._ai_chunk_ema)
                eta_parts.append(tr_key('mixer.1f12b6', v0=rem))
        msg_txt = prog.message or chunk_txt or stage_txt
        suffix = f" ({' · '.join(eta_parts)})" if eta_parts else ""
        set_i18n_text(self.job_status_lbl, f"{stage_txt}：{msg_txt}{suffix}")
        if running:
            self.oom_banner.setVisible(False)
        self._sync_compact_layout()

    def handle_ai_result(self, res: AIJobResult) -> None:
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setVisible(False)
        self.clear_results_btn.setEnabled(bool(self._rows))
        self.job_progress.set_active(False)
        self.job_progress.setVisible(False)
        if res.state == AIJobState.COMPLETED:
            self.job_progress.setValue(100)
            set_i18n_text(
                self.job_status_lbl,
                tr_key('mixer.45e5bc', v0=res.model_id, v1=res.device_used, v2=res.elapsed_sec, v3=res.peak_ram_mb),
            )
            self.oom_banner.setVisible(False)
            self.load_stem_paths(res.stem_paths)
        elif res.state == AIJobState.OOM_ERROR:
            self.job_progress.setValue(0)
            err_txt = translate_text(res.error or tr_key("mixer.insufficient_vram_ram_please_choose_a_safe_recovery_"), get_current_language()) if res.error else tr_key("mixer.insufficient_vram_ram_please_choose_a_safe_recovery_")
            set_i18n_text(self.job_status_lbl, f"[WARN] GPU OOM: {err_txt}")
            set_i18n_text(self.oom_msg_lbl, res.error or tr_key("mixer.insufficient_vram_ram_please_choose_a_safe_recovery_"))
            self.oom_banner.setVisible(True)
        else:
            self.job_progress.setValue(0)
            raw_err = res.error or tr_key("mixer.stopped")
            err_txt = translate_text(raw_err, get_current_language())
            set_i18n_text(self.job_status_lbl, f"[{res.state.value}] {err_txt}")
        self._sync_compact_layout()

    def clear_results(self) -> None:
        self.load_stem_paths({})
        self.job_progress.set_active(False)
        self.job_progress.setVisible(False)
        self.job_progress.setValue(0)
        set_i18n_text(self.job_status_lbl, tr_key("mixer.stem_results_cleared_select_a_new_range_on_the_timel"))

    def load_stem_paths(self, stem_paths: dict[str, str]) -> None:
        for row in self._rows.values():
            self._tracks_layout.removeWidget(row)
            row.deleteLater()
        self._rows.clear()
        self._stem_paths = dict(stem_paths)
        self._midi_busy = False
        self._midi_busy_stem = ""
        self._chord_segments.clear()
        self._chord_corrections.clear()
        self._midi_notes.clear()
        self._last_deep_report = None
        self._last_midi_stem_name = ""
        self._piano_roll_max_sec = 0.0
        self._cached_time_txt = ""
        self._cached_hud_txt = ""

        if self._piano_roll_item is not None:
            self.piano_roll_plot.removeItem(self._piano_roll_item)
            self._piano_roll_item = None
        self.piano_roll_plot.setTitle("")
        bind_tr(self.piano_roll_plot, "mixer.piano_roll_midi_preview_click_to_seek", setter="setTitle")
        self._pr_empty_text.setVisible(True)
        self.piano_roll_plot.setXRange(0.0, 1.0, padding=0.0)
        self.piano_roll_plot.setYRange(0.0, 1.0, padding=0.0)
        self._refresh_bass_f0_overlay()
        self.midi_table.setRowCount(0)
        self.rhythm_table.clearContents()
        self.export_drums_btn.setEnabled(False)
        self.preview_drums_btn.setEnabled(False)
        self._rhythm_base_status = tr_key("mixer.after_analyzing_a_separation_with_an_isolated_drums_")
        self.set_drum_preview_playing(False)
        self.analysis_tabs.setTabText(3, tr_key("mixer.04_16-step_drums"))
        set_widget_tone(self.midi_info_lbl, "info")
        self.midi_info_lbl.setText(
            tr_key("mixer.not_transcribed_yet_select_a_separated_stem_above_an")
        )
        self.save_midi_btn.setEnabled(False)
        self.loop_chord_btn.setEnabled(False)
        self.clear_subloop_btn.setEnabled(False)
        set_i18n_text(self.subloop_badge_lbl, tr_key("mixer.loop_scope_full_track"))
        set_widget_tone(self.subloop_badge_lbl, "info")
        set_i18n_text(self.live_chord_hud_lbl, tr_key("mixer.live_chord_track_-"))
        set_widget_tone(self.live_chord_hud_lbl, "info")
        self._sync_midi_stem_selectors(stem_paths)
        set_widget_tone(self.deep_rhythm_badge_lbl, "info")
        badge_txt = (
            tr_key("mixer.bpm_--_drums_click_analyze_chords_rhythm_to_populate")
            if stem_paths
            else tr_key("mixer.bpm_--_drums_tempo_drum_hit_stats_appear_after_stem_")
        )
        self.deep_rhythm_badge_lbl.setText(badge_txt)
        self.deep_rhythm_badge_lbl.setToolTip(badge_txt)

        tracks = self.mixer_engine.load_stems(stem_paths)
        self._empty_tracks_card.setVisible(not bool(tracks))
        if hasattr(self, "_stem_controls_box"):
            self._stem_controls_box.setVisible(bool(tracks))
        self._sync_preset_availability(tracks)
        self.deep_analyze_btn.setEnabled(bool(tracks))
        self.clear_results_btn.setEnabled(bool(tracks))
        self.export_sheet_btn.setEnabled(False)
        self.chord_timeline_table.setRowCount(0)
        if hasattr(self, "_chord_empty_lbl"):
            self._chord_empty_lbl.setVisible(True)
        self.analysis_tabs.setCurrentIndex(0)
        set_widget_tone(self.deep_summary_lbl, "info")
        self.deep_summary_lbl.setText(
            tr_key("mixer.click_analyze_chords_rhythm_to_generate_chord_timeli")
            if tracks else tr_key("mixer.after_stem_separation_completes_analyze_chords_key_b")
        )
        self._piano_roll_cursor.setVisible(False)
        self.sync_playback_position()

        for name, state in tracks.items():
            row = _StemTrackRow(name, str(state.path), state.duration_sec)
            row.apply_theme(
                self.plot_appearance,
                system_is_dark=self._system_is_dark,
                acid_variant=self._acid_variant,
            )
            mins, maxs = self.mixer_engine.get_stem_waveform_envelope(name)
            row.set_waveform(mins, maxs)
            row.mute_changed.connect(self.mixer_engine.set_mute)
            row.solo_changed.connect(self.mixer_engine.set_solo)
            row.volume_changed.connect(self.mixer_engine.set_volume)
            row.send_to_analysis_requested.connect(self.send_stem_to_analysis.emit)
            row.transcribe_midi_requested.connect(self.transcribe_stem_midi.emit)
            self._tracks_layout.insertWidget(self._tracks_layout.count() - 1, row)
            self._rows[name] = row
        self._sync_compact_layout()

    def display_deep_analysis(self, report: StemDeepAnalysisReport) -> None:
        same_report = self._last_deep_report is report
        prev_row = self.chord_timeline_table.currentRow()
        if not same_report:
            self._chord_corrections.clear()
        self._last_deep_report = report
        bpm_val = float(report.estimated_bpm.bpm) if report.estimated_bpm.bpm and report.estimated_bpm.bpm > 0 else None
        bpm_txt = f"{bpm_val:.1f} ({report.estimated_bpm.stability})" if bpm_val is not None else "Unknown"
        key_p = self._tr_key(report.estimated_key.primary)
        key_s = self._tr_key(report.estimated_key.secondary)
        tr_tag = tr_key('mixer.318933', v0=self._transpose_semitones) if self._transpose_semitones != 0 else ""
        parts = [
            tr_key('mixer.9ab0ce', v0=key_p, v1=key_s, v2=report.estimated_key.stability, v3=tr_tag, v4=bpm_txt, v5=report.harmonic_source_label)
        ]
        mod_flags: list[str] = []
        if report.estimated_key.modulation_hint:
            mod_flags.append(tr_key("mixer.key_shift_possible_modulation"))
        if report.bass is None:
            parts.append(tr_key("mixer.bass_no_isolated_bass_stem"))
        elif not report.bass.notes:
            state = tr_key("mixer.below_silence_gate") if report.bass.signal_detected is False else tr_key("mixer.not_enough_stable_notes")
            parts.append(tr_key('mixer.8b946f', v0=state))
        else:
            low_raw = report.bass.lowest_note or "-"
            high_raw = report.bass.highest_note or "-"
            low_b = self._tr_note(low_raw) or "-"
            high_b = self._tr_note(high_raw) or "-"
            low_midi = report.bass.lowest_midi
            high_midi = report.bass.highest_midi
            if low_midi is not None and self._transpose_semitones != 0:
                trans_low_midi = max(0, min(127, low_midi + self._transpose_semitones))
                midi_low_txt = tr_key('mixer.4d5857', v0=trans_low_midi, v1=low_raw, v2=low_midi)
            elif low_midi is not None:
                midi_low_txt = f"MIDI {low_midi}"
            else:
                midi_low_txt = ""
            freq_txt = f"{report.bass.lowest_freq_hz:.1f}Hz" if report.bass.lowest_freq_hz is not None else ""
            time_txt = f"@{report.bass.lowest_note_time_sec:.2f}s" if report.bass.lowest_note_time_sec is not None else ""
            low_meta = " · ".join(p for p in (midi_low_txt, freq_txt, time_txt) if p)
            low_disp = f"{low_b} ({low_meta})" if low_meta else low_b
            high_midi_txt = f"MIDI {max(0, min(127, high_midi + self._transpose_semitones))}" if high_midi is not None else ""
            high_disp = f"{high_b} ({high_midi_txt})" if high_midi_txt else high_b
            roots_b = ", ".join(self._tr_note(r) for r in report.bass.root_pitch_classes) or "-"
            if report.bass.modulation_detected:
                mod_flags.append(report.bass.modulation_note or tr_key("mixer.bass_register_key_center_shifted_in_excerpt"))
            mod_suffix = tr_key('mixer.783c24', v0='；'.join(mod_flags)) if mod_flags else ""
            parts.append(
                tr_key('mixer.f2beaa', v0=low_disp, v1=high_disp, v2=roots_b, v3=len(report.bass.notes), v4=mod_suffix)
            )
        if report.bass is None or not report.bass.notes:
            if mod_flags:
                parts.append(tr_key('mixer.f8f3b5', v0='；'.join(mod_flags)))

        if self._acid_variant in ("light", "dark"):
            accent = get_acid_palette(self._acid_variant).accent
        else:
            _, _, accent = self.plot_appearance.effective_colors(system_is_dark=self._system_is_dark)
        has_hits = False
        if report.drums is not None:
            self._clear_rhythm_step_highlight()
            self.rhythm_table.clearContents()
            has_hits = bool(report.drums.kick_times_sec or report.drums.snare_times_sec or report.drums.hihat_times_sec)
            self.export_drums_btn.setEnabled(has_hits)
            self.preview_drums_btn.setEnabled(has_hits)
            self._rhythm_base_status = (
                tr_key("mixer.16-step_drum_overview_midi_preserves_original_hit_ti") if has_hits else tr_key("mixer.no_drum_hits_detected_in_the_drum_stem")
            )
            self.rhythm_status.setText(self._rhythm_base_status)
            for column, step in enumerate(report.drums.groove_16_step[:16]):
                for row, hit in enumerate(("K", "S", "H")):
                    if hit in step.split("+"):
                        item = QtWidgets.QTableWidgetItem("●")
                        item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                        item.setForeground(QtGui.QColor(accent))
                        self.rhythm_table.setItem(row, column, item)
            k_cnt = len(report.drums.kick_times_sec)
            s_cnt = len(report.drums.snare_times_sec)
            h_cnt = len(report.drums.hihat_times_sec)
            parts.append(
                tr_key('mixer.30022e', v0=k_cnt, v1=s_cnt, v2=h_cnt, v3=' '.join(report.drums.groove_16_step))
            )
            set_widget_tone(self.deep_rhythm_badge_lbl, "ok" if has_hits else "info")
            badge_txt = tr_key('mixer.7a27c0', v0=bpm_txt, v1=k_cnt, v2=s_cnt, v3=h_cnt)
            self.deep_rhythm_badge_lbl.setText(badge_txt)
            self.deep_rhythm_badge_lbl.setToolTip(badge_txt)
        else:
            self._clear_rhythm_step_highlight()
            self.rhythm_table.clearContents()
            self.export_drums_btn.setEnabled(False)
            self.preview_drums_btn.setEnabled(False)
            self._rhythm_base_status = tr_key("mixer.no_isolated_drum_stem_in_the_current_result")
            self.rhythm_status.setText(self._rhythm_base_status)
            set_widget_tone(self.deep_rhythm_badge_lbl, "info")
            badge_txt = tr_key('mixer.ada137', v0=bpm_txt)
            self.deep_rhythm_badge_lbl.setText(badge_txt)
            self.deep_rhythm_badge_lbl.setToolTip(badge_txt)
        self.analysis_tabs.setTabText(3, tr_key("mixer.16-step_drums_2") if has_hits else tr_key("mixer.16-step_drums"))
        if report.melody is not None:
            low_m = self._tr_note(report.melody.lowest_note) or "-"
            high_m = self._tr_note(report.melody.highest_note) or "-"
            med_m = self._tr_note(report.melody.median_note) or "-"
            parts.append(
                tr_key('mixer.eb8161', v0=report.melody.stem_name, v1=low_m, v2=high_m, v3=med_m, v4=report.melody.voiced_ratio * 100)
            )
        set_widget_tone(self.deep_summary_lbl, "warn" if mod_flags else "info")
        self.deep_summary_lbl.setText("\n".join(parts))

        rows = list(report.chord_timeline[:400])
        self._chord_segments = rows
        self._chord_starts = [float(s.start_sec) for s in rows]
        self.chord_timeline_table.setRowCount(len(rows))
        if hasattr(self, "_chord_empty_lbl"):
            self._chord_empty_lbl.setVisible(len(rows) == 0)
        for idx, seg in enumerate(rows):
            dur_s = max(0.0, float(seg.end_sec - seg.start_sec))
            beats_txt = tr_key('mixer.183db5', v0=dur_s / (60.0 / bpm_val)) if bpm_val is not None else f"{dur_s:.1f}s"
            chord_override = self._chord_corrections.get(float(seg.start_sec))
            chord_txt = self._tr_chord(chord_override) if chord_override else self._tr_chord(seg.chord)
            vals = [
                f"{seg.start_sec:.2f}",
                f"{seg.end_sec:.2f}",
                chord_txt,
                self._tr_chord(seg.secondary),
                f"{seg.correlation:.3f}",
                seg.stability,
                beats_txt,
            ]
            for col, text in enumerate(vals):
                item = QtWidgets.QTableWidgetItem(text)
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                if col == 2:
                    item.setFlags(
                        item.flags()
                        | QtCore.Qt.ItemFlag.ItemIsEditable
                        | QtCore.Qt.ItemFlag.ItemIsEnabled
                        | QtCore.Qt.ItemFlag.ItemIsSelectable
                    )
                else:
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                self.chord_timeline_table.setItem(idx, col, item)

        self.export_chord_midi_btn.setEnabled(bool(rows))
        self.loop_chord_btn.setEnabled(bool(rows))
        if rows:
            target_row = prev_row if (same_report and 0 <= prev_row < len(rows)) else 0
            self.chord_timeline_table.blockSignals(True)
            self.chord_timeline_table.selectRow(target_row)
            self.chord_timeline_table.blockSignals(False)
        self.export_sheet_btn.setEnabled(True)
        if not same_report:
            self.analysis_tabs.setCurrentIndex(0)
        self.sync_playback_position()
        self._refresh_bass_f0_overlay()

    def display_midi_result(self, result: MidiTranscriptionResult) -> None:
        self._last_midi_stem_name = str(result.source_stem_name or self._last_midi_stem_name or "listenscope_stem")
        backend = str(result.backend_used or "unknown")
        if backend == "basic-pitch":
            algo_desc = "Spotify Basic Pitch CPU (basic-pitch)"
            set_widget_tone(self.midi_info_lbl, "ok")
        else:
            algo_desc = tr_key('mixer.79e6e0', v0=backend)
            set_widget_tone(self.midi_info_lbl, "warn")
        self.piano_roll_plot.setTitle(
            tr_key('mixer.46afbf', v0=result.source_stem_name, v1=algo_desc)
        )
        warn = tr_key('mixer.83f9f2', v0=result.warning) if result.warning else ""
        self.midi_info_lbl.setText(
            tr_key('mixer.f848bc', v0=result.source_stem_name, v1=algo_desc, v2=len(result.notes), v3=result.output_midi_path, v4=warn)
        )
        if self.analysis_tabs.currentIndex() == 0:
            self.analysis_tabs.setCurrentIndex(2)
        show = list(result.notes[:250])
        self._midi_notes = show
        self._note_starts = [float(n.start_sec) for n in show]
        self.midi_table.setRowCount(len(show))
        for idx, n in enumerate(show):
            vals = [n.note_name, str(n.pitch_midi), f"{n.start_sec:.2f}", f"{n.end_sec:.2f}", str(n.velocity)]
            for col, text in enumerate(vals):
                item = QtWidgets.QTableWidgetItem(text)
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.midi_table.setItem(idx, col, item)

        # Render batched Piano Roll bars (bounded to <= 600 notes)
        if self._piano_roll_item is not None:
            self.piano_roll_plot.removeItem(self._piano_roll_item)
            self._piano_roll_item = None

        pr_notes = result.notes[:600]
        if pr_notes:
            self._pr_empty_text.setVisible(False)
            if self._acid_variant in ("light", "dark"):
                ap = get_acid_palette(self._acid_variant)
                bar_brush = ap.accent
                bar_pen = pg.mkPen(ap.accent_strong, width=0.8)
            else:
                _, _, accent = self.plot_appearance.effective_colors(system_is_dark=self._system_is_dark)
                bar_brush = accent
                bar_pen = pg.mkPen(accent, width=0.8)
            starts = np.array([float(n.start_sec) for n in pr_notes], dtype=np.float32)
            widths = np.array([max(0.04, float(n.end_sec - n.start_sec)) for n in pr_notes], dtype=np.float32)
            pitches = np.array([float(n.pitch_midi) for n in pr_notes], dtype=np.float32)
            self._piano_roll_item = pg.BarGraphItem(
                x0=starts,
                width=widths,
                y=pitches,
                height=0.72,
                brush=bar_brush,
                pen=bar_pen,
            )
            self.piano_roll_plot.addItem(self._piano_roll_item)
            self._piano_roll_cursor.setValue(self.mixer_engine.position_sec)
            self._piano_roll_cursor.setVisible(True)
        else:
            self._piano_roll_max_sec = 0.0
            self._piano_roll_cursor.setVisible(False)
            self._pr_empty_text.setVisible(True)

        self._sync_piano_roll_view_range()
        self.set_midi_busy(False)
        self.save_midi_btn.setEnabled(result.output_midi_path is not None and Path(result.output_midi_path).exists())

    def _refresh_empty_state_ui(self) -> None:
        has_sel = bool(self._empty_has_selection and self._empty_selection_sec >= 0.5)
        if has_sel:
            dur_s = float(self._empty_selection_sec)
            primary_zh = tr_key('mixer.17d2f9', v0=dur_s)
            hint_zh = (
                tr_key('mixer.722dd1', v0=dur_s)
            )
        else:
            primary_zh = tr_key("mixer.separate_last_30s")
            hint_zh = tr_key("mixer.click_separate_last_30s_or_select_an_a_b_region_on_t")
        set_i18n_text(self._empty_tracks_hdr.title_lbl, tr_key("mixer.①_select_clip_②_separate_selected_last_30s"))
        set_i18n_text(self._empty_quick_2stem_btn, primary_zh)
        set_i18n_text(self._empty_recent_30_btn, tr_key("mixer.separate_last_30s"))
        set_i18n_text(self._empty_start_capture_btn, tr_key("btn_start_capture"))
        set_i18n_text(self._empty_open_midi_btn, tr_key("mixer.open_stem_wav_to_midi"))
        set_i18n_text(self._empty_tracks_hint_lbl, hint_zh)
        self._empty_recent_30_btn.setVisible(has_sel)
        self._empty_start_capture_btn.setVisible(not self._empty_has_audio)

    def set_empty_state_context(
        self,
        *,
        has_audio: bool,
        has_selection: bool,
        selection_sec: float = 0.0,
    ) -> None:
        key = (bool(has_audio), bool(has_selection), round(max(0.0, float(selection_sec)), 1))
        if key == getattr(self, "_empty_ctx_key", None):
            return
        self._empty_ctx_key = key
        self._empty_has_audio = bool(has_audio)
        self._empty_has_selection = bool(has_selection)
        self._empty_selection_sec = max(0.0, float(selection_sec))
        self._refresh_empty_state_ui()

    def _sync_compact_layout(self) -> None:
        compact = self.height() < 340
        if hasattr(self, "_empty_tracks_hdr"):
            self._empty_tracks_hdr.setVisible(not compact)
        if hasattr(self, "_header"):
            self._header.setVisible(not (bool(self._rows) and self.height() < 380))
        if hasattr(self, "_job_box"):
            hide_job = (
                bool(self._rows)
                and self.height() < 285
                and not self.job_progress.isVisible()
                and not self.oom_banner.isVisible()
            )
            self._job_box.setVisible(not hide_job)
        if (
            not self._rows
            and hasattr(self, "_workspace_splitter")
            and self._workspace_splitter.orientation() == QtCore.Qt.Orientation.Vertical
        ):
            card_h = max(125, self._empty_tracks_card.sizeHint().height() + 14)
            avail_h = max(210, self._workspace_splitter.height() or (self.height() - 90))
            if compact:
                top_h = max(125, min(max(155, card_h), max(130, avail_h - 90)))
                self._workspace_splitter.setSizes([top_h, max(80, avail_h - top_h)])
            else:
                top_h = max(185, min(max(185, card_h), max(185, avail_h - 120)))
                self._workspace_splitter.setSizes([top_h, max(120, avail_h - top_h)])

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._sync_compact_layout()


