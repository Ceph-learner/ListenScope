"""P3-UX-7: chord follow colors, pitch practice score, local stats, first-run coach."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from analysis.chords import chord_follow_feedback_color, chord_follow_target_template, chroma_template_correlation
from analysis.pitch import pitch_practice_score
from core.practice_stats import PracticeStatsState, tick_practice_stats
from core.models import AnalysisSnapshot, ChordEstimate, KeyEstimate, PitchEstimate, TempoEstimate
from core.settings_store import load_settings, save_settings, PersistedSettings
from core.config import AIConfig, ResourceLimits
from core.appearance import Appearance


@pytest.fixture(scope="module")
def qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def test_high_chroma_correlation_green_low_red() -> None:
    template = chord_follow_target_template("C")
    assert template is not None
    high = chroma_template_correlation(template, template)
    assert chord_follow_feedback_color(high) == "green"
    flat = np.ones(12, dtype=np.float32) / np.sqrt(12.0)
    low = chroma_template_correlation(flat, template)
    assert chord_follow_feedback_color(low) == "red"


def test_pitch_score_drops_with_cents_missing_not_100() -> None:
    assert pitch_practice_score(0.0, 440.0) == 100
    assert pitch_practice_score(5.0, 440.0) == 100
    mid = pitch_practice_score(30.0, 440.0)
    assert mid is not None and mid < 100
    assert pitch_practice_score(80.0, 440.0) is not None
    assert pitch_practice_score(0.0, None) is None
    assert pitch_practice_score(None, None) is None
    assert pitch_practice_score(0.0, 440.0, is_polyphonic=True) is None


def test_streak_increments_new_day_same_day_stable_schema_v2(tmp_path: Path) -> None:
    s0 = PracticeStatsState(practice_streak_days=2, practice_last_local_day="2026-12-01")
    s1 = tick_practice_stats(s0, delta_seconds=5.0, active=True, local_day="2026-12-01")
    assert s1.practice_streak_days == 2
    assert s1.practice_last_local_day == "2026-12-01"
    s2 = tick_practice_stats(s1, delta_seconds=5.0, active=True, local_day="2026-12-02")
    assert s2.practice_streak_days == 3
    assert s2.practice_last_local_day == "2026-12-02"

    settings_path = tmp_path / "settings.json"
    base = PersistedSettings(
        resource_limits=ResourceLimits(),
        ai_config=AIConfig(),
        practice_total_seconds=120.0,
        practice_streak_days=3,
        practice_last_local_day="2026-12-02",
    )
    save_settings(base, settings_path)
    payload = json.loads(settings_path.read_text(encoding="utf-8"))
    assert int(payload.get("schema_version", 0)) == 2
    loaded = load_settings(settings_path)
    assert loaded.practice_streak_days == 3
    assert loaded.schema_version == 2


def test_dismissed_coach_stays_dismissed_after_reload(
    tmp_path: Path,
    qapp: QtWidgets.QApplication,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    settings_path = tmp_path / "settings.json"
    save_settings(
        PersistedSettings(
            resource_limits=ResourceLimits(),
            ai_config=AIConfig(),
            first_run_coach_dismissed=True,
        ),
        settings_path,
    )
    loaded = load_settings(settings_path)
    assert loaded.first_run_coach_dismissed is True

    import main as main_mod

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=settings_path,
    )
    try:
        ctrl._timer.stop()
        assert ctrl.window._first_run_coach.isVisible() is False
        assert ctrl._first_run_coach_dismissed is True
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def _luminance(img: QtGui.QImage, x: int, y: int) -> float:
    c = img.pixelColor(x, y)
    return 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()


def test_screenshots_practice_coach_and_feedback(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    repo = Path(__file__).resolve().parents[1]
    shot_dir = repo / "docs" / "review" / "screens"
    shot_dir.mkdir(parents=True, exist_ok=True)

    template = chord_follow_target_template("C")
    assert template is not None
    chroma = (template * 1.05).tolist()

    samples: dict[str, float] = {}

    for mode in ("light", "dark"):
        settings_path = tmp_path / f"settings_{mode}.json"
        save_settings(
            PersistedSettings(
                resource_limits=ResourceLimits(),
                ai_config=AIConfig(),
                first_run_coach_dismissed=False,
            ),
            settings_path,
        )
        ctrl = main_mod.ListenScopeController(
            use_mock_ai_for_demo=True,
            ai_python_executable="",
            midi_python_executable="",
            work_dir=tmp_path / f"work_{mode}",
            settings_path=settings_path,
        )
        try:
            ctrl._timer.stop()
            win = ctrl.window
            win.apply_appearance(Appearance(preset="acid_telemetry", theme_mode=mode, language="zh"))
            win.tabs.setCurrentWidget(win.chroma_widget)
            cw = win.chroma_widget
            snap = AnalysisSnapshot(
                timestamp=1.0,
                waveform_min=[0.0, 0.0],
                waveform_max=[0.1, 0.1],
                fft_freqs_hz=[100.0, 440.0],
                fft_db=[-40.0, -10.0],
                log_freqs_hz=[100.0, 440.0],
                log_spectrum_db=[-40.0, -10.0],
                chroma_12=chroma,
                chord=ChordEstimate("C", "G", "Stable", 0.9, 0.1, False),
                key=KeyEstimate("C major", "A minor", "Stable", 0.85, 0.15, "相对大小调"),
                tempo=TempoEstimate(120.0, "High", 0.84),
                pitch=PitchEstimate(440.0, "A4", 2.0, 0.9),
                rms_dbfs=-18.0,
                peak_dbfs=-6.0,
                window_seconds=2.0,
            )
            cw.update_analysis(snap)
            cw.update_chord_follow_beat(snap)
            win.spectrum_widget.update_analysis(snap)
            win.configure_first_run_coach(visible=True)
            win.resize(1180, 760)
            win.show()
            qapp.processEvents()
            target = win._first_run_coach if win._first_run_coach.isVisible() else cw.chord_follow_swatch
            global_pt = target.mapTo(win, QtCore.QPoint(target.width() // 2, target.height() // 2))
            pix = win.grab()
            out = shot_dir / f"p3_ux7_practice_coach_{mode}.png"
            pix.save(str(out))
            img = pix.toImage()
            gx = max(0, min(img.width() - 1, global_pt.x()))
            gy = max(0, min(img.height() - 1, global_pt.y()))
            samples[mode] = _luminance(img, gx, gy) * 255.0
            assert pix.width() > 400
        finally:
            ctrl.shutdown()
            qapp.processEvents()

    assert samples["light"] > 180, f"light luminance {samples['light']}"
    assert samples["dark"] < 80, f"dark luminance {samples['dark']}"