"""P3-UX-5: editable chord timeline, key lock, chord runway, bounded history export."""

from __future__ import annotations

import json
from pathlib import Path

import mido
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from analysis.chord_practice import chord_midi_notes
from analysis.chord_runway import (
    CHORD_HISTORY_MAX,
    ChordProgressionHistory,
    ChordRunwayModel,
    KeyLockState,
    apply_timeline_corrections,
    export_timeline_chords_midi,
)
from core.appearance import Appearance
from core.models import ChordTimelineSegment
from core.settings_store import load_settings, save_settings, PersistedSettings
from core.config import AIConfig, ResourceLimits
from ui.acid_style import acid_stylesheet
from ui.chord_runway_panel import ChordRunwayPanel
from ui.chroma_widget import ChromaAndHarmonyWidget

SCREEN_DIR = Path(__file__).resolve().parents[1] / "docs" / "review" / "screens"


def _first_chord_notes_from_midi(path: Path) -> tuple[int, ...]:
    mid = mido.MidiFile(str(path))
    pitches: set[int] = set()
    for tr in mid.tracks:
        for msg in tr:
            if msg.type == "note_on" and msg.velocity > 0:
                pitches.add(int(msg.note))
    return tuple(sorted(pitches))


def test_timeline_correction_changes_midi_export(tmp_path: Path) -> None:
    segments = [
        ChordTimelineSegment(0.0, 1.0, "Am", "C", 0.9, "High"),
        ChordTimelineSegment(1.0, 2.0, "G", "Em", 0.88, "High"),
    ]
    out_raw = tmp_path / "raw.mid"
    export_timeline_chords_midi(segments, out_raw, bpm=120.0)
    raw_notes = _first_chord_notes_from_midi(out_raw)
    assert set(chord_midi_notes("Am")).issubset(set(raw_notes))

    corrected = apply_timeline_corrections(segments, {0.0: "C"})
    out_fix = tmp_path / "fixed.mid"
    export_timeline_chords_midi(corrected, out_fix, bpm=120.0)
    fix_notes = _first_chord_notes_from_midi(out_fix)
    assert set(chord_midi_notes("C")).issubset(set(fix_notes))
    assert not set(chord_midi_notes("Am")).issubset(set(fix_notes))


def test_key_lock_ignores_later_estimate() -> None:
    lock = KeyLockState(enabled=True, locked_primary="C major")
    assert lock.resolve_primary("G major") == "C major"
    assert lock.resolve_primary("A minor") == "C major"
    lock.enabled = False
    assert lock.resolve_primary("G major") == "G major"


def test_runway_model_exposes_current_and_next() -> None:
    model = ChordRunwayModel()
    model.update("G", "Am")
    assert model.current == "G"
    assert model.next == "Am"
    model.update("C", "")
    assert model.current == "C"
    assert model.next == ""


def test_history_holds_more_than_12_and_export_contains_corrected_label(tmp_path: Path) -> None:
    assert CHORD_HISTORY_MAX > 12
    hist = ChordProgressionHistory(maxlen=CHORD_HISTORY_MAX)
    for i in range(20):
        hist.append(float(i), f"C{i % 5}")
    assert len(hist.entries) == 20
    hist.append(20.0, "C*", corrected=True)
    csv_path = hist.export_csv(tmp_path / "trail.csv")
    body = csv_path.read_text(encoding="utf-8-sig")
    assert "C*" in body
    assert "20.000" in body
    assert body.count("\n") >= 21


def test_schema_version_stays_2_with_key_lock_field(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    base = PersistedSettings(
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        key_lock_enabled=True,
        key_locked_label="D major",
        show_chord_runway_fingering=False,
    )
    save_settings(base, path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 2
    loaded = load_settings(path)
    assert loaded.schema_version == 2
    assert loaded.key_lock_enabled is True
    assert loaded.key_locked_label == "D major"
    assert loaded.show_chord_runway_fingering is False


def _luminance(pixmap: QtGui.QPixmap, x: int, y: int) -> float:
    img = pixmap.toImage()
    c = img.pixelColor(x, y)
    return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()


@pytest.fixture(scope="module")
def qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def test_p3_ux5_chord_runway_screenshots(qapp: QtWidgets.QApplication) -> None:
    SCREEN_DIR.mkdir(parents=True, exist_ok=True)
    samples: dict[str, float] = {}

    for variant, fname in (("light", "p3_ux5_chord_runway_light.png"), ("dark", "p3_ux5_chord_runway_dark.png")):
        shell = QtWidgets.QWidget()
        shell.setFixedSize(920, 360)
        lay = QtWidgets.QVBoxLayout(shell)
        lay.setContentsMargins(10, 10, 10, 10)

        chroma = ChromaAndHarmonyWidget()
        chroma.chord_runway_panel.update_runway("G", "Am")
        chroma.show_runway_fingering_chk.setChecked(True)
        chroma.chord_runway_panel.set_show_fingering(True)
        chroma.chord_runway_panel.refresh()
        runway = chroma.chord_runway_panel
        runway.setMinimumHeight(110)

        appearance = Appearance(preset="acid_telemetry", theme_mode="dark" if variant == "dark" else "light")
        chroma.apply_theme(appearance, system_is_dark=(variant == "dark"), acid_variant=variant)
        lay.addWidget(runway, 0)

        shell.setStyleSheet(acid_stylesheet(appearance, variant))
        shell.show()
        qapp.processEvents()

        pix = runway.grab()
        mapped = runway.mapTo(shell, QtCore.QPoint(0, 0))
        full = shell.grab()
        cropped = full.copy(mapped.x(), mapped.y(), runway.width(), runway.height())
        out = SCREEN_DIR / fname
        assert cropped.save(str(out)), f"failed to write {out}"
        sx, sy = cropped.width() // 2, cropped.height() // 2
        samples[fname] = _luminance(cropped, sx, sy)
        shell.close()
        qapp.processEvents()

    assert samples["p3_ux5_chord_runway_light.png"] > 180.0
    assert samples["p3_ux5_chord_runway_dark.png"] < 80.0


def test_ux4_and_ux5_chroma_layout_non_overlapping_and_key_lock(qapp: QtWidgets.QApplication) -> None:
    from audio.playback import StemMixerEngine
    from core.config import AIConfig, ResourceLimits
    from core.i18n import set_current_language
    from core.models import AnalysisSnapshot, ChordEstimate, KeyEstimate, PitchEstimate, TempoEstimate
    from core.system_probe import probe_system
    from ui.main_window import ListenScopeMainWindow

    set_current_language("zh")
    mixer = StemMixerEngine(sample_rate=48000, channels=2)
    win = ListenScopeMainWindow(
        hardware_report=probe_system(),
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        mixer_engine=mixer,
    )
    try:
        app_cfg = Appearance(preset="acid_telemetry", theme_mode="light", language="zh")
        win.apply_appearance(app_cfg)
        win.setStyleSheet(acid_stylesheet(app_cfg, "light"))
        win.resize(1366, 768)
        win.tabs.setCurrentWidget(win.chroma_widget)
        win.show()
        for _ in range(4):
            qapp.processEvents()

        cw = win.chroma_widget

        def _snap(ts: float, chord: str, sec_chord: str, key: str, sec_key: str) -> AnalysisSnapshot:
            chroma = [0.1] * 12
            chroma[0] = 0.9
            chroma[4] = 0.7
            chroma[7] = 0.8
            return AnalysisSnapshot(
                timestamp=ts,
                waveform_min=[-0.2],
                waveform_max=[0.2],
                fft_freqs_hz=[100.0, 200.0],
                fft_db=[-20.0, -30.0],
                log_freqs_hz=[100.0, 200.0],
                log_spectrum_db=[-20.0, -30.0],
                chroma_12=chroma,
                chord=ChordEstimate(chord, sec_chord, "High", 0.9, 0.25, False),
                key=KeyEstimate(key, sec_key, "High", 0.92, 0.22),
                tempo=TempoEstimate(120.0, "High", 0.85),
                pitch=PitchEstimate(261.63, "C4", 0.0, 0.95),
                rms_dbfs=-18.0,
                peak_dbfs=-6.0,
                window_seconds=2.0,
            )

        cw.update_analysis(_snap(1.0, "C", "G", "C major", "A minor"))
        cw.update_analysis(_snap(2.0, "G", "Am", "C major", "A minor"))
        for _ in range(3):
            qapp.processEvents()

        # Every UX-4 + UX-5 chroma sub-widget must be visible with positive bounds and no overlap
        required = (
            cw.key_lock_chk,
            cw._runway_row_widget,
            cw.chord_runway_panel,
            cw._prog_history_scroll,
            cw.chroma_bar_plot,
            cw._chroma_piano,
            cw.chroma_hist_plot,
        )
        for widget in required:
            assert widget.isVisibleTo(cw), f"{widget!r} should be visible"
            assert widget.width() > 20 and widget.height() > 16, f"{widget!r} invalid size: {widget.size()}"

        def _rect(widget: QtWidgets.QWidget) -> QtCore.QRect:
            tl = widget.mapTo(win, QtCore.QPoint(0, 0))
            return QtCore.QRect(tl, widget.rect().size())

        assert _rect(cw._key_box).bottom() <= _rect(cw._ux5_strip_widget).top() + 2
        assert _rect(cw._runway_row_widget).right() <= _rect(cw._prog_history_scroll).left() + 4
        assert _rect(cw._ux5_strip_widget).bottom() <= _rect(cw._chroma_splitter).top() + 2
        assert _rect(cw.chroma_bar_plot).bottom() <= _rect(cw._chroma_piano).top() + 2
        assert _rect(cw._chroma_piano).bottom() <= _rect(cw.chroma_hist_plot).top() + 2

        scroll = cw.findChild(QtWidgets.QScrollArea)
        assert scroll is not None
        vp = scroll.viewport()
        content = scroll.widget()
        assert content is not None and content.height() <= vp.height() + 100
        for w in (cw.key_lock_chk, cw.chord_runway_panel, cw._prog_history_scroll, cw.chroma_bar_plot, cw._chroma_piano):
            br = w.mapTo(vp, QtCore.QPoint(w.width(), w.height()))
            assert br.y() <= vp.height() + 2, f"{w!r} clipped at y={br.y()} > vp={vp.height()}"
        hist_tl = cw.chroma_hist_plot.mapTo(vp, QtCore.QPoint(0, 0))
        assert hist_tl.y() <= vp.height() - 30, f"chroma_hist_plot hidden at y={hist_tl.y()} vp={vp.height()}"

        # Verify 1440x900 renders everything with zero scrollbar overflow
        win.resize(1440, 900)
        for _ in range(3):
            qapp.processEvents()
        assert scroll.verticalScrollBar().maximum() == 0

        # Restore 1366x768 and verify key_lock_chk prevents subsequent key updates and restores on unlock
        win.resize(1366, 768)
        qapp.processEvents()
        assert "C major" in cw.key_primary_lbl.text()
        cw.key_lock_chk.setChecked(True)
        qapp.processEvents()
        cw.update_analysis(_snap(3.0, "F#m", "A", "F# minor", "A major"))
        qapp.processEvents()
        assert "C major" in cw.key_primary_lbl.text()
        assert "已锁定" in cw.key_primary_lbl.text()
        assert "F# minor" not in cw.key_primary_lbl.text()

        cw.key_lock_chk.setChecked(False)
        qapp.processEvents()
        cw.update_analysis(_snap(4.0, "F#m", "A", "F# minor", "A major"))
        qapp.processEvents()
        assert "F# minor" in cw.key_primary_lbl.text()
        assert "已锁定" not in cw.key_primary_lbl.text()
    finally:
        win.close()
        mixer.clear()
        qapp.processEvents()
