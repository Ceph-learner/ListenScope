"""P3-UX-6: beat lamps, tap spread, downbeat phase alignment (Linux/offscreen)."""

from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from analysis.tempo import TempoEstimator, _estimate_downbeat_offset_sec
from audio.metronome import PracticeMetronome, TapTempoTracker
from core.appearance import Appearance
from core.config import AnalysisConfig
from core.models import AnalysisSnapshot, ChordEstimate, KeyEstimate, PitchEstimate, TempoEstimate
from ui.chroma_widget import ChromaAndHarmonyWidget, MetronomeBeatLights


@pytest.fixture(scope="module")
def qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def test_align_downbeat_wraps_and_sets_sample_position() -> None:
    met = PracticeMetronome(sample_rate=48000, channels=2)
    met.set_bpm(120.0)
    met.reset_phase()
    period_samples = (60.0 / 120.0) * 48000.0
    met.align_downbeat(0.35)
    assert met._sample_in_beat == pytest.approx(period_samples - 0.35 * 48000.0, rel=1e-4)
    met.align_downbeat(0.75)
    assert met._sample_in_beat == pytest.approx(period_samples - 0.25 * 48000.0, rel=1e-4)
    met.align_downbeat(1.25)
    assert met._sample_in_beat == pytest.approx(period_samples - 0.25 * 48000.0, rel=1e-4)


def test_adopt_with_finite_offset_emits_alignment(qapp: QtWidgets.QApplication) -> None:
    cw = ChromaAndHarmonyWidget()
    aligned: list[float] = []
    cw.metronome_align_downbeat.connect(lambda o: aligned.append(float(o)))
    cw._latest_detected_bpm = 120.0
    cw._latest_downbeat_offset_sec = 0.2
    cw._latest_tempo_estimate = TempoEstimate(120.0, "High", 0.8, downbeat_offset_sec=0.2)
    cw._on_adopt_bpm_clicked()
    assert len(aligned) == 1
    assert aligned[0] == pytest.approx(0.2, abs=0.02)


def test_tap_spread_none_until_four_intervals() -> None:
    tr = TapTempoTracker()
    t0 = 1000.0
    for i in range(4):
        tr.tap(t0 + i * 0.5)
    assert tr.last_four_interval_spread_ms() is None
    tr.tap(t0 + 4 * 0.5)
    spread = tr.last_four_interval_spread_ms()
    assert spread is not None
    assert spread >= 0.0


def test_beat_light_count_and_accent_index(qapp: QtWidgets.QApplication) -> None:
    lights = MetronomeBeatLights()
    lights.set_beats_per_bar(6)
    assert lights._beats_per_bar == 6
    assert lights.sizeHint().width() >= 6 * 10
    lights.set_metronome_state(active=True, current_beat=0)
    lights.set_metronome_state(active=True, current_beat=2)
    assert lights._current_beat == 2
    lights.set_metronome_state(active=False, current_beat=None)
    assert lights._current_beat is None


def test_tempo_estimator_bpm_unchanged_with_downbeat_offset() -> None:
    cfg = AnalysisConfig(analysis_rate_hz=15.0, tempo_window_seconds=16)
    tempo = TempoEstimator(config=cfg, hop_frames=3200)
    total_frames = 200
    for idx in range(total_frames):
        t = idx / 15.0
        is_beat = (t % 0.5) < 0.06
        log_db = np.full(cfg.log_freq_bins, -12.0 if is_beat else -60.0, dtype=np.float32)
        est = tempo.update(log_db, is_silent=False)
    assert est.bpm is not None
    assert 112.0 <= est.bpm <= 128.0
    assert est.downbeat_offset_sec is not None
    beat_period = 60.0 / float(est.bpm)
    assert 0.0 <= est.downbeat_offset_sec < beat_period

    rate_hz = 48000.0 / 3200.0
    phase_sec = 0.08
    period_frames = (60.0 / 120.0) * rate_hz
    env = np.zeros(200, dtype=np.float32)
    for k in range(24):
        idx = int(round(phase_sec * rate_hz + k * period_frames))
        if 0 <= idx < env.shape[0]:
            env[idx] = 1.0
    off = _estimate_downbeat_offset_sec(env, 120.0, rate_hz)
    assert off == pytest.approx(phase_sec, abs=0.08)


def test_chroma_tap_status_spread_text(qapp: QtWidgets.QApplication) -> None:
    cw = ChromaAndHarmonyWidget()
    base = 200.0
    for i in range(5):
        cw._tap_tracker.tap(base + i * 0.5)
    suffix = cw._tap_spread_status_suffix()
    assert "敲击离散度" in suffix
    assert "ms" in suffix
    cw._tap_tracker.reset()
    cw._tap_tracker.tap(base)
    cw._tap_tracker.tap(base + 0.5)
    assert "需要更多点击" in cw._tap_spread_status_suffix()


def _luminance(img: QtGui.QImage, x: int, y: int) -> float:
    c = img.pixelColor(x, y)
    return 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()


def test_screenshots_bpm_beat_lights(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    repo = Path(__file__).resolve().parents[1]
    shot_dir = repo / "docs" / "review" / "screens"
    shot_dir.mkdir(parents=True, exist_ok=True)

    samples: dict[str, float] = {}

    for mode in ("light", "dark"):
        ctrl = main_mod.ListenScopeController(
            use_mock_ai_for_demo=True,
            ai_python_executable="",
            midi_python_executable="",
            work_dir=tmp_path / f"work_{mode}",
            settings_path=tmp_path / f"settings_{mode}.json",
        )
        try:
            ctrl._timer.stop()
            win = ctrl.window
            win.apply_appearance(Appearance(preset="acid_telemetry", theme_mode=mode, language="zh"))
            win.tabs.setCurrentWidget(win.chroma_widget)
            cw = win.chroma_widget
            cw.sync_metronome_ui(bpm=120.0, beats_per_bar=4, standalone_playing=True)
            ctrl.metronome.start_standalone(open_audio_device=False)
            ctrl.metronome.set_beats_per_bar(4)
            snap = AnalysisSnapshot(
                timestamp=1.0,
                waveform_min=[0.0, 0.0],
                waveform_max=[0.1, 0.1],
                fft_freqs_hz=[100.0, 440.0],
                fft_db=[-40.0, -10.0],
                log_freqs_hz=[100.0, 440.0],
                log_spectrum_db=[-40.0, -10.0],
                chroma_12=[0.2] * 12,
                chord=ChordEstimate("C major", "A minor", "Stable", 0.9, 0.1, False),
                key=KeyEstimate("C major", "A minor", "Stable", 0.85, 0.15, "相对大小调"),
                tempo=TempoEstimate(120.0, "High", 0.84, alt_bpm=60.0, downbeat_offset_sec=0.05),
                pitch=PitchEstimate(440.0, "A4", 0.0, 0.9),
                rms_dbfs=-18.0,
                peak_dbfs=-6.0,
                window_seconds=2.0,
            )
            cw.update_analysis(snap)
            cw.sync_metronome_beat_lights(
                active=True,
                current_beat=0,
                beats_per_bar=4,
            )
            win.resize(1180, 760)
            win.show()
            qapp.processEvents()
            lights = cw._beat_lights
            lights.update()
            qapp.processEvents()
            rhythm_pix = cw._rhythm_box.grab()
            out = shot_dir / f"p3_ux6_beat_lights_{mode}.png"
            rhythm_pix.save(str(out))
            assert rhythm_pix.width() > 200
            lights_pix = lights.grab()
            lamp_img = lights_pix.toImage()
            assert lights.width() > 40
            if mode == "light":
                bg_img = rhythm_pix.toImage()
                hero = cw.bpm_lbl
                hp = hero.mapTo(cw._rhythm_box, QtCore.QPoint(hero.width() // 2, hero.height() // 2))
                samples[mode] = _luminance(bg_img, hp.x(), hp.y()) * 255.0
            else:
                bg_img = rhythm_pix.toImage()
                samples[mode] = _luminance(bg_img, 12, bg_img.height() - 8) * 255.0
        finally:
            ctrl.shutdown()
            qapp.processEvents()

    assert samples["light"] > 180, f"light sample luminance {samples['light']}"
    assert samples["dark"] < 80, f"dark sample luminance {samples['dark']}"