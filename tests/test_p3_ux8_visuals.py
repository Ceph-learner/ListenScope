"""P3-UX-8: Bass F0 overlay, strobe tuning bar, and 8192-point FFT display mode."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from analysis.fft import (
    DISPLAY_HI_RES_FFT_SIZE,
    SpectrumAnalyzer,
    count_rfft_bins_below,
    rfft_bin_width_hz,
)
from analysis.stem_analyzer import analyze_bass_stem
from analysis.yin import f0_overlay_plot_arrays
from audio.playback import StemMixerEngine
from core.appearance import Appearance
from core.config import AnalysisConfig
from core.models import BassAnalysisResult, KeyEstimate, StemDeepAnalysisReport, TempoEstimate
from core.settings_store import PersistedSettings, load_settings, save_settings
from ui.chroma_widget import TuningCentsBar
from ui.mixer_widget import StemMixerWidget
from ui.acid_style import acid_stylesheet
from ui.spectrum_widget import SpectrumAnalysisWidget


SCREEN_DIR = Path(__file__).resolve().parents[1] / "docs" / "review" / "screens"


def _luminance(pixmap: QtGui.QPixmap, x: int, y: int) -> float:
    img = pixmap.toImage()
    c = img.pixelColor(x, y)
    return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()


def _write_mono_wav(path: Path, wave: np.ndarray, sr: int = 48000) -> Path:
    import wave as wave_mod

    pcm = (np.clip(wave, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave_mod.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def test_default_fft_size_unchanged() -> None:
    cfg = AnalysisConfig()
    assert cfg.fft_size == 4096
    spec = SpectrumAnalyzer(48000, cfg)
    assert spec.fft_size == 4096
    assert spec.display_hi_res is False
    assert spec.active_display_fft_size == 4096


def test_hi_res_mode_finer_low_frequency_bins() -> None:
    sr = 48000
    spec = SpectrumAnalyzer(sr)
    bw_default = rfft_bin_width_hz(spec.fft_size, sr)
    bw_hi = rfft_bin_width_hz(DISPLAY_HI_RES_FFT_SIZE, sr)
    assert bw_hi < bw_default
    assert count_rfft_bins_below(200.0, DISPLAY_HI_RES_FFT_SIZE, sr) > count_rfft_bins_below(
        200.0, spec.fft_size, sr
    )


def test_strobe_stripe_origins_continuous_across_wrap() -> None:
    period = TuningCentsBar.STROBE_STRIPE_PERIOD
    left, right = 10.0, 210.0

    def visible_rounded(shift: float) -> list[float]:
        return [round(x, 4) for x in TuningCentsBar.stripe_origins(left, right, shift, period=period)]

    at0 = visible_rounded(0.0)
    at1 = visible_rounded(1.0)
    assert at1 == [round(x + 1.0, 4) for x in at0]

    at02 = visible_rounded(0.2)
    at42 = visible_rounded(4.2)
    shifted_from_02 = [round(x - 1.0, 4) for x in at02]
    assert at42[: len(shifted_from_02)] == shifted_from_02
    assert len(at42) in (len(shifted_from_02), len(shifted_from_02) + 1)
    if len(at42) > len(shifted_from_02):
        assert at42[-1] >= right - period
    assert abs((4.2 - 0.2) - (period - 1.0)) < 1e-6


def test_strobe_shift_moves_with_cents_sign(qapp: QtWidgets.QApplication) -> None:
    bar = TuningCentsBar()
    bar.resize(200, 24)
    bar.set_strobe_mode(True)
    bar.set_pitch(440.0, 10.0)
    sharp_before = bar.strobe_shift
    bar.advance_frame(0.1)
    assert bar.strobe_shift > sharp_before

    bar.set_pitch(440.0, -10.0)
    flat_before = bar.strobe_shift
    bar.advance_frame(0.1)
    assert bar.strobe_shift < flat_before

    bar.set_pitch(440.0, 3.0)
    in_tune_before = bar.strobe_shift
    bar.advance_frame(0.1)
    assert bar.strobe_shift == in_tune_before


def test_strobe_scroll_direction_deadzone() -> None:
    dz = TuningCentsBar.STROBE_IN_TUNE_HALF_BAND_CENTS
    assert TuningCentsBar.strobe_scroll_direction(0.0) == 0
    assert TuningCentsBar.strobe_scroll_direction(dz) == 0
    assert TuningCentsBar.strobe_scroll_direction(-dz) == 0
    assert TuningCentsBar.strobe_scroll_direction(-dz - 0.1) == -1
    assert TuningCentsBar.strobe_scroll_direction(dz + 0.1) == 1


def test_f0_overlay_drops_unvoiced_and_breaks_gaps() -> None:
    track = [(0.0, 110.0), (0.01, 0.0), (0.02, 0.0), (0.50, 82.4), (0.51, 82.5)]
    voiced = [(t, f) for t, f in track if f > 0]
    xs, ys = f0_overlay_plot_arrays(voiced)
    assert xs.size == ys.size
    assert np.isfinite(ys).any()
    assert np.isnan(ys).any()


def test_bass_analysis_populates_f0_track(tmp_path: Path) -> None:
    sr = 48000
    t = np.arange(int(1.2 * sr), dtype=np.float64) / sr
    wave = 0.6 * np.sin(2.0 * np.pi * 55.0 * t)
    wav = _write_mono_wav(tmp_path / "bass.wav", wave, sr=sr)
    res = analyze_bass_stem(wav)
    assert res.f0_track
    assert all(hz > 0 for _t, hz in res.f0_track)


def test_persisted_visual_toggles_schema_v2(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = PersistedSettings(
        resource_limits=load_settings(path).resource_limits,
        ai_config=load_settings(path).ai_config,
        fft_hi_res_display=True,
        pitch_strobe_mode=True,
        mixer_bass_f0_overlay=True,
    )
    save_settings(settings, path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 2
    reloaded = load_settings(path)
    assert reloaded.fft_hi_res_display is True
    assert reloaded.pitch_strobe_mode is True
    assert reloaded.mixer_bass_f0_overlay is True


def test_piano_roll_y_range_includes_bass_f0_without_midi(qapp: QtWidgets.QApplication) -> None:
    mixer = StemMixerWidget(StemMixerEngine())
    try:
        mixer.resize(640, 400)
        mixer.show()
        qapp.processEvents()
        # A1 ≈ 55 Hz → MIDI ~33
        bass = BassAnalysisResult(
            stem_path=Path("bass.wav"),
            duration_sec=2.0,
            lowest_note="A1",
            highest_note="A1",
            f0_track=[(0.0, 55.0), (0.5, 55.0), (1.0, 55.2)],
        )
        report = StemDeepAnalysisReport(
            duration_sec=2.0,
            harmonic_source_label="bass",
            estimated_key=KeyEstimate("A minor", "C major", "High", 0.9, 0.1),
            estimated_bpm=TempoEstimate(120.0, "High", 0.9),
            bass=bass,
        )
        mixer.display_deep_analysis(report)
        mixer.set_bass_f0_overlay_enabled(True)
        qapp.processEvents()
        _x_rng, y_rng = mixer.piano_roll_plot.getPlotItem().getViewBox().viewRange()
        assert y_rng[0] < 33.0 < y_rng[1], f"expected Y range around A1 (~33), got {y_rng}"
        assert y_rng[1] - y_rng[0] < 20.0
    finally:
        mixer.close()
        qapp.processEvents()


def test_persisted_missing_visual_fields_default_off(tmp_path: Path) -> None:
    path = tmp_path / "legacy.json"
    base = json.loads(
        json.dumps(
            {
                "schema_version": 2,
                "resource_limits": {},
                "ai_config": {},
            }
        )
    )
    path.write_text(json.dumps(base), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.schema_version == 2
    assert loaded.fft_hi_res_display is False
    assert loaded.pitch_strobe_mode is False
    assert loaded.mixer_bass_f0_overlay is False


@pytest.fixture(scope="module")
def qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _make_preview_panel(qapp: QtWidgets.QApplication, *, acid_variant: str) -> QtWidgets.QWidget:
    shell = QtWidgets.QWidget()
    shell.setFixedSize(1100, 780)
    lay = QtWidgets.QVBoxLayout(shell)
    lay.setContentsMargins(8, 8, 8, 8)
    lay.setSpacing(10)
    appearance = Appearance(preset="acid_telemetry", theme_mode="dark" if acid_variant == "dark" else "light")

    spectrum = SpectrumAnalysisWidget()
    spectrum.setMinimumWidth(1080)
    spectrum.setFixedHeight(300)
    spectrum.set_hi_res_fft_display(True)
    spectrum.apply_theme(appearance, system_is_dark=(acid_variant == "dark"), acid_variant=acid_variant)
    spectrum._header.setVisible(True)
    spectrum._hi_res_fft_btn.setVisible(True)

    pitch_row = QtWidgets.QWidget()
    pitch_lay = QtWidgets.QHBoxLayout(pitch_row)
    pitch_lay.setContentsMargins(4, 2, 4, 2)
    pitch_lbl = QtWidgets.QLabel("主音高: A4")
    pitch_lbl.setObjectName("chromaSubtle")
    tuning_bar = TuningCentsBar()
    tuning_bar.setMinimumWidth(360)
    tuning_bar.set_strobe_mode(True)
    tuning_bar.set_pitch(440.0, 18.0)
    strobe_btn = QtWidgets.QPushButton("频闪")
    strobe_btn.setCheckable(True)
    strobe_btn.setChecked(True)
    strobe_btn.toggled.connect(tuning_bar.set_strobe_mode)
    pitch_lay.addWidget(pitch_lbl, 0)
    pitch_lay.addWidget(tuning_bar, 3)
    pitch_lay.addWidget(strobe_btn, 0)

    mixer = StemMixerWidget(StemMixerEngine())
    mixer.setMinimumHeight(380)
    mixer.apply_theme(appearance, system_is_dark=(acid_variant == "dark"), acid_variant=acid_variant)
    bass = BassAnalysisResult(
        stem_path=Path("bass.wav"),
        duration_sec=2.0,
        lowest_note="A1",
        highest_note="A1",
        f0_track=[
            (0.05, 55.0),
            (0.20, 55.0),
            (0.35, 57.5),
            (0.50, 58.0),
            (0.65, 58.2),
            (0.80, 59.0),
            (0.95, 62.0),
            (1.10, 62.0),
        ],
    )
    report = StemDeepAnalysisReport(
        duration_sec=2.0,
        harmonic_source_label="bass",
        estimated_key=KeyEstimate("A minor", "C major", "High", 0.9, 0.1),
        estimated_bpm=TempoEstimate(120.0, "High", 0.9),
        bass=bass,
    )
    mixer.display_deep_analysis(report)
    mixer.set_bass_f0_overlay_enabled(True)
    mixer.pr_bass_f0_chk.setChecked(True)
    for tab_i in range(mixer.analysis_tabs.count()):
        if "卷帘" in mixer.analysis_tabs.tabText(tab_i):
            mixer.analysis_tabs.setCurrentIndex(tab_i)
            break
    mixer._workspace_splitter.setSizes([32, 520])
    mixer.piano_roll_plot.setMinimumHeight(180)
    mixer._pr_empty_text.setVisible(False)

    lay.addWidget(spectrum, 0)
    lay.addWidget(pitch_row, 0)
    lay.addWidget(mixer, 1)
    shell.setStyleSheet(acid_stylesheet(appearance, acid_variant))
    shell.show()
    qapp.processEvents()
    return shell


def test_p3_ux8_visual_screenshots(qapp: QtWidgets.QApplication) -> None:
    SCREEN_DIR.mkdir(parents=True, exist_ok=True)
    samples: dict[str, tuple[str, float]] = {}

    for variant, fname in (("light", "p3_ux8_visuals_light.png"), ("dark", "p3_ux8_visuals_dark.png")):
        panel = _make_preview_panel(qapp, acid_variant=variant)
        try:
            pix = panel.grab()
            out = SCREEN_DIR / fname
            assert pix.save(str(out)), f"failed to write {out}"
            # Center may fall on bright chrome; sample an interior content pixel.
            sx, sy = max(24, pix.width() // 4), max(48, pix.height() // 4)
            lum = _luminance(pix, sx, sy)
            samples[fname] = (str(out), lum)
        finally:
            panel.close()
            qapp.processEvents()

    light_lum = samples["p3_ux8_visuals_light.png"][1]
    dark_lum = samples["p3_ux8_visuals_dark.png"][1]
    assert light_lum > 180.0, f"light screenshot too dark: {light_lum}"
    assert dark_lum < 80.0, f"dark screenshot too bright: {dark_lum}"