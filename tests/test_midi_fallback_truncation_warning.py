"""Tests for explicit >120s truncation warning during lightweight fallback MIDI transcription."""

from __future__ import annotations

import builtins
from pathlib import Path
import wave

import numpy as np
import pytest


def _write_two_note_wav(path: Path, *, total_sec: float = 132.0, sr: int = 22050) -> None:
    nframes = int(round(total_sec * sr))
    pcm = np.zeros(nframes, dtype=np.float32)
    t_note = np.arange(sr, dtype=np.float32) / float(sr)
    tone = 0.35 * np.sin(2.0 * np.pi * 220.0 * t_note)  # A3 (MIDI 57)

    s1 = int(round(8.0 * sr))
    pcm[s1 : s1 + sr] = tone
    if total_sec >= 126.0:
        s2 = int(round(125.0 * sr))
        pcm[s2 : s2 + sr] = tone

    pcm_i16 = (pcm * 32767.0).clip(-32767, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_i16.tobytes())


def _block_basic_pitch(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "basic_pitch" or name.startswith("basic_pitch."):
            raise ImportError("basic_pitch intentionally unavailable in fallback test")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _guarded_import)


def test_append_b_fallback_warns_explicitly_when_truncating_over_120s(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from analysis.midi_transcription import transcribe_stem_to_midi
    from core.i18n import translate_text

    wav_path = tmp_path / "long_bass.wav"
    out_mid = tmp_path / "long_bass.mid"
    _write_two_note_wav(wav_path, total_sec=132.0, sr=22050)
    _block_basic_pitch(monkeypatch)

    res = transcribe_stem_to_midi(
        wav_path,
        out_mid,
        stem_name="bass",
        allow_cpu_pitch_fallback=True,
    )

    assert res.backend_used == "cpu_monophonic_fallback_test"
    assert len(res.notes) == 1
    assert res.notes[0].start_sec == pytest.approx(8.0, abs=0.25)
    assert all(n.start_sec < 120.0 for n in res.notes)

    warn = res.warning or ""
    assert "仅转录前" in warn
    assert "120" in warn
    assert "132" in warn

    for lang in ("en", "ko", "ja"):
        tr = translate_text(warn, lang)
        assert tr != warn
        assert "120.0" in tr and "132.0" in tr
        if lang in ("en", "ko"):
            assert not any("\u4e00" <= ch <= "\u9fff" for ch in tr), f"[{lang}] Chinese leak: {tr!r}"


def test_append_b_fallback_short_audio_has_no_truncation_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from analysis.midi_transcription import transcribe_stem_to_midi

    wav_path = tmp_path / "short_bass.wav"
    out_mid = tmp_path / "short_bass.mid"
    _write_two_note_wav(wav_path, total_sec=12.0, sr=22050)
    _block_basic_pitch(monkeypatch)

    res = transcribe_stem_to_midi(
        wav_path,
        out_mid,
        stem_name="bass",
        allow_cpu_pitch_fallback=True,
    )

    assert res.backend_used == "cpu_monophonic_fallback_test"
    assert len(res.notes) == 1
    assert "仅转录前" not in (res.warning or "")
