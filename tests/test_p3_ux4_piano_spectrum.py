"""P3-UX-4: Piano keyboard row, selection-averaged FFT, and MIDI-log frequency axis."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from analysis.midi_spectrum import (
    average_fft_db,
    hz_array_to_midi,
    hz_to_midi,
    inject_fft_tone,
    midi_to_hz,
    semitone_energies_from_fft_db,
)
from audio.reference_tone import render_reference_sine
from core.appearance import Appearance
from core.config import AnalysisConfig
from core.settings_store import PersistedSettings, load_settings, save_settings
from ui.acid_style import acid_stylesheet
from ui.piano_keyboard import PianoSpectrumKeyboard
from ui.spectrum_widget import SpectrumAnalysisWidget

SCREEN_DIR = Path(__file__).resolve().parents[1] / "docs" / "review" / "screens"


def test_midi_log_positions_monotonic_equal_semitone_spacing() -> None:
    freqs = np.geomspace(55.0, 880.0, 60).astype(np.float32)
    midi = hz_array_to_midi(freqs)
    assert np.all(np.diff(midi) > 0)
    steps = np.diff(midi)
    assert float(np.std(steps)) < 0.02
    assert np.allclose(steps, steps[0], rtol=0.02, atol=0.08)
    for f in (110.0, 220.0, 440.0, 880.0):
        assert hz_to_midi(f) == pytest.approx(hz_to_midi(midi_to_hz(hz_to_midi(f))), abs=0.01)


def test_average_two_spectra_arithmetic_mean() -> None:
    a = np.array([-40.0, -30.0, -50.0], dtype=np.float32)
    b = np.array([-20.0, -50.0, -30.0], dtype=np.float32)
    mean = average_fft_db([a, b])
    assert np.allclose(mean, [-30.0, -40.0, -40.0])


def test_piano_key_energy_highest_at_injected_bin() -> None:
    freqs = np.geomspace(80.0, 2000.0, 128).astype(np.float32)
    base = np.full(128, -60.0, dtype=np.float32)
    boosted = inject_fft_tone(base, freqs, 440.0, boost_db=30.0)
    energies = semitone_energies_from_fft_db(boosted, freqs, 60, 72)
    target = int(round(hz_to_midi(440.0))) - 60
    assert 0 <= target < energies.size
    assert float(energies[target]) >= float(np.max(energies)) - 1e-6
    assert float(energies[target]) > float(np.median(energies))


def test_schema_stays_2_when_fft_scale_mode_persisted(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = PersistedSettings(
        resource_limits=load_settings().resource_limits,
        ai_config=load_settings().ai_config,
        fft_freq_scale_mode="midi_log",
    )
    save_settings(settings, path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 2
    assert raw["fft_freq_scale_mode"] == "midi_log"
    loaded = load_settings(path)
    assert loaded.schema_version == 2
    assert loaded.fft_freq_scale_mode == "midi_log"


def _luminance(pixmap: QtGui.QPixmap, x: int, y: int) -> float:
    c = pixmap.toImage().pixelColor(x, y)
    return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()


@pytest.mark.parametrize("mode", ("light", "dark"))
def test_p3_ux4_screenshots_show_piano_or_midi_axis(mode: str) -> None:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    win = QtWidgets.QMainWindow()
    win.setStyleSheet(acid_stylesheet(Appearance(), variant=mode))
    panel = SpectrumAnalysisWidget()
    panel.set_fft_scale_mode("midi_log")
    panel.apply_theme(Appearance(), acid_variant=mode)
    win.setCentralWidget(panel)
    win.resize(960, 640)
    win.show()
    app.processEvents()
    plot_local = QtCore.QPoint(panel.fft_plot.width() // 2, panel.fft_plot.height() // 2)
    geo = panel.fft_plot.mapTo(win, plot_local)
    pix = win.grab()
    lum = _luminance(pix, max(0, min(pix.width() - 1, geo.x())), max(0, min(pix.height() - 1, geo.y())))
    if mode == "light":
        assert lum > 180.0
        out = SCREEN_DIR / "p3_ux4_piano_spectrum_light.png"
    else:
        assert lum < 80.0
        out = SCREEN_DIR / "p3_ux4_piano_spectrum_dark.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out))
    assert out.exists()
    win.close()
    app.processEvents()


def test_reference_sine_render_local_no_empty() -> None:
    pcm = render_reference_sine(261.63, 48000, 2)
    assert pcm.ndim == 2
    assert pcm.shape[0] > 32
    assert float(np.max(np.abs(pcm))) <= 0.65


def test_piano_keyboard_click_emits_midi() -> None:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    kb = PianoSpectrumKeyboard(midi_lo=60, midi_hi=72)
    kb.resize(400, 48)
    kb.show()
    received: list[int] = []
    kb.note_clicked.connect(received.append)
    kb._on_preview = lambda m: received.append(m + 1000)
    rects = kb._key_rects()
    assert rects
    center = rects[0][1].center().toPoint()
    QtWidgets.QApplication.sendEvent(
        kb,
        QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseButtonPress,
            center,
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
        ),
    )
    app.processEvents()
    assert received and received[0] >= 60