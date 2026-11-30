"""Regression tests for ChromaAndHarmonyWidget pitch/fallback display, sanitization, and i18n."""

from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _get_qapp():
    from PySide6 import QtWidgets

    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _contains_zh_leak(text: str, lang: str) -> bool:
    if not text or lang == "zh":
        return False
    if lang in ("en", "ko"):
        return bool(re.search(r"[\u4e00-\u9fff]", text))
    if lang == "ja":
        cn_markers = ("多声部", "无单一主音", "低音区", "实音 ", "等待有效音高")
        return any(m in text for m in cn_markers)
    return False


def _make_snapshot(*, pitch=None, chord=None, key=None, tempo=None):
    from core.models import AnalysisSnapshot, ChordEstimate, KeyEstimate, PitchEstimate, TempoEstimate

    return AnalysisSnapshot(
        timestamp=1.0,
        waveform_min=[],
        waveform_max=[],
        fft_freqs_hz=[],
        fft_db=[],
        log_freqs_hz=[],
        log_spectrum_db=[],
        chroma_12=[0.0] * 12,
        chord=chord
        or ChordEstimate(
            primary="N (静音)",
            secondary="-",
            stability="Silent",
            correlation=0.0,
            margin=0.0,
            is_silent=True,
        ),
        key=key
        or KeyEstimate(
            primary="Unknown",
            secondary="-",
            stability="Insufficient",
            correlation=0.0,
            margin=0.0,
        ),
        tempo=tempo or TempoEstimate(bpm=None, stability="Unknown", confidence_score=0.0),
        pitch=pitch
        if pitch is not None
        else PitchEstimate(frequency_hz=None, note_name="-", cents_offset=0.0, confidence=0.0),
        rms_dbfs=-24.0,
        peak_dbfs=-12.0,
        window_seconds=4.0,
    )


def test_polyphonic_fallback_displays_localized_notice_without_none() -> None:
    """Polyphonic pitch fallback (note_name=None, is_polyphonic=True) must never render literal 'None'."""
    from core.i18n import set_current_language
    from core.models import PitchEstimate
    from ui.chroma_widget import ChromaAndHarmonyWidget

    _get_qapp()
    cw = ChromaAndHarmonyWidget()
    try:
        snap = _make_snapshot(
            pitch=PitchEstimate(
                frequency_hz=None,
                note_name=None,
                cents_offset=0.0,
                confidence=0.73,
                is_polyphonic=True,
                source_band="full",
            )
        )
        expected = {
            "zh": ("多声部", "无单一主音"),
            "en": ("Polyphonic", "no single fundamental"),
            "ko": ("다성부", "단일 주음 없음"),
            "ja": ("ポリフォニック", "単一主音なし"),
        }
        for lang, tokens in expected.items():
            set_current_language(lang)
            cw.update_analysis(snap)
            txt = cw.pitch_lbl.text()
            assert "None" not in txt, f"[{lang}] Literal 'None' leaked into pitch label: {txt!r}"
            for tok in tokens:
                assert tok in txt, f"[{lang}] Expected {tok!r} in polyphonic pitch notice: {txt!r}"
            assert not _contains_zh_leak(txt, lang), f"[{lang}] Chinese leak in pitch label: {txt!r}"
            assert cw.tuning_bar.has_signal is False
    finally:
        set_current_language("zh")
        cw.close()


def test_chroma_widget_sanitizes_none_and_nonfinite_fields_and_bass_i18n() -> None:
    """Audit all ChromaAndHarmonyWidget formatters for None/NaN safety and 4-language pitch tags."""
    from core.i18n import set_current_language
    from core.models import ChordEstimate, KeyEstimate, PitchEstimate, TempoEstimate
    from ui.chroma_widget import ChromaAndHarmonyWidget

    _get_qapp()
    cw = ChromaAndHarmonyWidget()
    try:
        # Subcase A: non-polyphonic None frequency + None note_name
        set_current_language("zh")
        cw.update_analysis(
            _make_snapshot(
                pitch=PitchEstimate(
                    frequency_hz=None,
                    note_name=None,
                    cents_offset=0.0,
                    confidence=0.0,
                    is_polyphonic=False,
                )
            )
        )
        txt_a = cw.pitch_lbl.text()
        assert "None" not in txt_a and txt_a.endswith("-"), f"Expected fallback '-', got {txt_a!r}"

        # Subcase B: valid frequency_hz with missing note_name & NaN cents, both untransposed and transposed
        snap_b = _make_snapshot(
            pitch=PitchEstimate(
                frequency_hz=440.0,
                note_name=None,
                cents_offset=float("nan"),
                confidence=0.9,
            )
        )
        cw.update_analysis(snap_b)
        txt_b0 = cw.pitch_lbl.text()
        assert "A4" in txt_b0 and "None" not in txt_b0 and "nan" not in txt_b0.lower(), txt_b0

        cw._transpose_semitones = 2
        cw.update_analysis(snap_b)
        txt_b2 = cw.pitch_lbl.text()
        assert "B4" in txt_b2 and "None" not in txt_b2 and "nan" not in txt_b2.lower(), txt_b2
        cw._transpose_semitones = 0

        # Subcase C: bass fallback localized across 4 languages without Chinese leaks
        snap_c = _make_snapshot(
            pitch=PitchEstimate(
                frequency_hz=82.41,
                note_name="E2",
                cents_offset=-5.0,
                confidence=0.82,
                is_polyphonic=True,
                source_band="bass",
            )
        )
        bass_tags = {"zh": "[低音区]", "en": "[Bass]", "ko": "[저음역]", "ja": "[低音域]"}
        for lang, tag in bass_tags.items():
            set_current_language(lang)
            cw.update_analysis(snap_c)
            txt_c = cw.pitch_lbl.text()
            assert "None" not in txt_c, f"[{lang}] Literal 'None' in bass label: {txt_c!r}"
            assert tag in txt_c, f"[{lang}] Missing localized bass tag {tag!r} in {txt_c!r}"
            assert not _contains_zh_leak(txt_c, lang), f"[{lang}] Chinese leak in bass label: {txt_c!r}"

        # Subcase D: non-finite / empty optional fields on Chord/Key/Tempo estimates
        set_current_language("zh")
        cw.update_analysis(
            _make_snapshot(
                pitch=PitchEstimate(frequency_hz=float("nan"), note_name=None, cents_offset=0.0, confidence=0.0),
                chord=ChordEstimate(
                    primary="",
                    secondary="",
                    stability="",
                    correlation=float("nan"),
                    margin=float("nan"),
                    is_silent=False,
                ),
                key=KeyEstimate(
                    primary="",
                    secondary="",
                    stability="",
                    correlation=float("nan"),
                    margin=float("nan"),
                    relation_note="",
                    key_signature_note="",
                ),
                tempo=TempoEstimate(
                    bpm=None,
                    stability="",
                    confidence_score=float("nan"),
                    alt_bpm=float("nan"),
                ),
            )
        )
        for txt in (
            cw.pitch_lbl.text(),
            cw.chord_primary_lbl.text(),
            cw.chord_secondary_lbl.text(),
            cw.chord_stability_lbl.text(),
            cw.chord_stability_lbl.toolTip(),
            cw.key_primary_lbl.text(),
            cw.key_secondary_lbl.text(),
            cw.key_relation_lbl.text(),
            cw.key_relation_lbl.toolTip(),
            cw.bpm_lbl.text(),
            cw.bpm_stab_lbl.text(),
        ):
            assert "None" not in txt and "nan" not in txt.lower(), f"Unsafe None/NaN text leaked: {txt!r}"
    finally:
        set_current_language("zh")
        cw.close()


def test_normal_single_pitch_and_silent_display_preserved() -> None:
    """Single-pitch and silent states retain exact formatting in zh/en."""
    from core.i18n import set_current_language
    from core.models import PitchEstimate
    from ui.chroma_widget import ChromaAndHarmonyWidget

    _get_qapp()
    cw = ChromaAndHarmonyWidget()
    try:
        snap_a4 = _make_snapshot(
            pitch=PitchEstimate(
                frequency_hz=440.0,
                note_name="A4",
                cents_offset=1.5,
                confidence=0.98,
            )
        )
        set_current_language("zh")
        cw.update_analysis(snap_a4)
        assert cw.pitch_lbl.text() == "主音高: A4 (MIDI 69 · 440.0 Hz, +1.5 cents)"
        assert cw.tuning_bar.has_signal is True

        set_current_language("en")
        cw.update_analysis(snap_a4)
        assert cw.pitch_lbl.text() == "Pitch: A4 (MIDI 69 · 440.0 Hz, +1.5 cents)"

        cw._transpose_semitones = 2
        for lang, concert_tok in (("zh", "实音 A4"), ("en", "Concert A4"), ("ko", "실음 A4"), ("ja", "実音 A4")):
            set_current_language(lang)
            cw.update_analysis(snap_a4)
            t_txt = cw.pitch_lbl.text()
            assert "B4" in t_txt and concert_tok in t_txt, f"[{lang}] Unexpected transposed text: {t_txt!r}"
            assert not _contains_zh_leak(t_txt, lang), f"[{lang}] Chinese leak in transposed label: {t_txt!r}"
        cw._transpose_semitones = 0

        set_current_language("zh")
        cw.update_analysis(
            _make_snapshot(
                pitch=PitchEstimate(frequency_hz=None, note_name="-", cents_offset=0.0, confidence=0.0)
            )
        )
        assert cw.pitch_lbl.text() == "主音高: -"
        assert cw.tuning_bar.has_signal is False

        cw.update_analysis(
            _make_snapshot(
                pitch=PitchEstimate(frequency_hz=None, note_name="Unknown", cents_offset=0.0, confidence=0.2)
            )
        )
        assert cw.pitch_lbl.text() == "主音高: Unknown"
    finally:
        set_current_language("zh")
        cw.close()
