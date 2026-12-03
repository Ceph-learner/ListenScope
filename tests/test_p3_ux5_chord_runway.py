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