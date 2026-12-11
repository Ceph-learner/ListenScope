"""Regression tests for P0-1: MIDI transcription cross-stem isolation and serialization."""

from __future__ import annotations

import os
from pathlib import Path
import threading
import time
import wave

import mido
import numpy as np
import pytest
from PySide6 import QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _ensure_qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app  # type: ignore[return-value]


def _write_test_wav(path: Path, freq_hz: float = 220.0, duration_sec: float = 0.25) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sr = 48000
    t = np.arange(int(sr * duration_sec), dtype=np.float32) / float(sr)
    wave_f = 0.2 * np.sin(2.0 * np.pi * freq_hz * t)
    pcm = (np.column_stack([wave_f, wave_f]) * 32767.0).clip(-32767, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _write_tagged_midi(out_path: Path, *, pitch_midi: int, track_name: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    mf = mido.MidiFile(ticks_per_beat=480)
    tr = mido.MidiTrack()
    mf.tracks.append(tr)
    tr.append(mido.MetaMessage("track_name", name=track_name, time=0))
    tr.append(mido.Message("note_on", note=pitch_midi, velocity=96, time=0))
    tr.append(mido.Message("note_off", note=pitch_midi, velocity=0, time=240))
    tr.append(mido.MetaMessage("end_of_track", time=0))
    mf.save(str(out_path))


def _midi_track_names(path: Path) -> list[str]:
    mf = mido.MidiFile(str(path))
    return [
        str(msg.name)
        for tr in mf.tracks
        for msg in tr
        if msg.type == "track_name"
    ]


def _pump_until(app: QtWidgets.QApplication, ctrl, pred, *, timeout_sec: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        ctrl._on_ui_tick()
        app.processEvents()
        if pred():
            ctrl._on_ui_tick()
            app.processEvents()
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for controller condition")


def test_p0_1_rapid_cross_stem_clicks_keep_last_clicked_preview_and_save_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod
    from core.models import MidiNoteCandidate, MidiTranscriptionResult

    app = _ensure_qapp()
    vocals_wav = tmp_path / "stems" / "vocals.wav"
    bass_wav = tmp_path / "stems" / "bass.wav"
    _write_test_wav(vocals_wav, freq_hz=440.0)
    _write_test_wav(bass_wav, freq_hz=110.0)

    state_lock = threading.Lock()
    active_workers = 0
    max_concurrent = 0
    completed_stems: list[str] = []
    bass_finished = threading.Event()
    vocals_started = threading.Event()

    def _stub_transcribe(audio_path: Path, output_midi: Path, *, stem_name: str, **_kwargs):
        nonlocal active_workers, max_concurrent
        with state_lock:
            active_workers += 1
            if active_workers > max_concurrent:
                max_concurrent = active_workers
        try:
            if stem_name == "vocals":
                vocals_started.set()
                bass_finished.wait(timeout=0.35)
                pitch, note_name = 69, "A4"
            else:
                pitch, note_name = 45, "A2"
                bass_finished.set()

            _write_tagged_midi(Path(output_midi), pitch_midi=pitch, track_name=f"STEM:{stem_name}")
            res = MidiTranscriptionResult(
                source_stem_name=stem_name,
                output_midi_path=Path(output_midi),
                notes=[
                    MidiNoteCandidate(
                        pitch_midi=pitch,
                        note_name=note_name,
                        start_sec=0.0,
                        end_sec=0.5,
                        velocity=96,
                        confidence=0.95,
                    )
                ],
                backend_used="basic-pitch",
                warning=None,
            )
            with state_lock:
                completed_stems.append(stem_name)
            return res
        finally:
            with state_lock:
                active_workers -= 1

    monkeypatch.setattr(main_mod, "transcribe_stem_to_midi", _stub_transcribe)

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        ctrl.window.mixer_widget.load_stem_paths(
            {"vocals": str(vocals_wav), "bass": str(bass_wav)}
        )

        # User clicks vocals first, then clicks bass shortly after before vocals completes.
        ctrl._on_transcribe_stem_midi("vocals", str(vocals_wav))
        assert vocals_started.wait(timeout=3.0)
        ctrl._on_transcribe_stem_midi("bass", str(bass_wav))

        _pump_until(
            app,
            ctrl,
            lambda: (
                len(completed_stems) >= 2
                and ctrl._ui_midi_result_q.empty()
                and ctrl._ui_callbacks_q.empty()
                and ctrl._midi_busy_stem is None
            ),
        )

        assert max_concurrent == 1
        assert isinstance(ctrl._midi_results_by_stem, dict)
        assert "bass" in ctrl._midi_results_by_stem
        assert ctrl._latest_midi_result is not None
        assert ctrl._latest_midi_result.source_stem_name == "bass"

        mw = ctrl.window.mixer_widget
        assert mw._last_midi_stem_name == "bass"
        assert "源音轨: bass" in mw.midi_info_lbl.text()
        plot_title = mw.piano_roll_plot.getPlotItem().titleLabel.text
        assert "bass" in plot_title and "vocals" not in plot_title

        saved_mid = tmp_path / "exported" / "final_selected.mid"
        ctrl._on_save_midi_as(str(saved_mid))
        assert saved_mid.exists()
        assert _midi_track_names(saved_mid) == ["STEM:bass"]
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()


def test_p0_1_single_stem_and_sequential_stems_isolate_preview_and_save(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod
    from core.models import MidiNoteCandidate, MidiTranscriptionResult

    app = _ensure_qapp()
    vocals_wav = tmp_path / "stems" / "vocals.wav"
    bass_wav = tmp_path / "stems" / "bass.wav"
    _write_test_wav(vocals_wav, freq_hz=440.0)
    _write_test_wav(bass_wav, freq_hz=110.0)

    def _stub_transcribe(audio_path: Path, output_midi: Path, *, stem_name: str, **_kwargs):
        pitch, note = (69, "A4") if stem_name == "vocals" else (45, "A2")
        _write_tagged_midi(Path(output_midi), pitch_midi=pitch, track_name=f"STEM:{stem_name}")
        return MidiTranscriptionResult(
            source_stem_name=stem_name,
            output_midi_path=Path(output_midi),
            notes=[MidiNoteCandidate(pitch_midi=pitch, note_name=note, start_sec=0.0, end_sec=0.4, velocity=90, confidence=0.9)],
            backend_used="basic-pitch",
            warning=None,
        )

    monkeypatch.setattr(main_mod, "transcribe_stem_to_midi", _stub_transcribe)

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work_seq",
        settings_path=tmp_path / "settings_seq.json",
    )
    try:
        ctrl._timer.stop()
        ctrl.window.mixer_widget.load_stem_paths(
            {"vocals": str(vocals_wav), "bass": str(bass_wav)}
        )

        # 1) Normal single-stem run: vocals
        ctrl._on_transcribe_stem_midi("vocals", str(vocals_wav))
        _pump_until(app, ctrl, lambda: ctrl._midi_busy_stem is None and "vocals" in ctrl._midi_results_by_stem)
        mw = ctrl.window.mixer_widget
        assert mw._last_midi_stem_name == "vocals"
        assert "源音轨: vocals" in mw.midi_info_lbl.text()
        out_vocals = tmp_path / "exports" / "vocals.mid"
        ctrl._on_save_midi_as(str(out_vocals))
        assert _midi_track_names(out_vocals) == ["STEM:vocals"]

        # 2) Sequential second run: bass
        ctrl._on_transcribe_stem_midi("bass", str(bass_wav))
        _pump_until(app, ctrl, lambda: ctrl._midi_busy_stem is None and "bass" in ctrl._midi_results_by_stem)
        assert set(ctrl._midi_results_by_stem.keys()) == {"vocals", "bass"}
        assert ctrl._latest_midi_result is ctrl._midi_results_by_stem["bass"]
        assert mw._last_midi_stem_name == "bass"
        assert "源音轨: bass" in mw.midi_info_lbl.text()
        out_bass = tmp_path / "exports" / "bass.mid"
        ctrl._on_save_midi_as(str(out_bass))
        assert _midi_track_names(out_bass) == ["STEM:bass"]
        assert _midi_track_names(out_vocals) == ["STEM:vocals"]
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()


def test_p0_1_busy_ui_lock_guards_and_stale_generation_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod
    from core.models import MidiNoteCandidate, MidiTranscriptionResult

    app = _ensure_qapp()
    vocals_wav = tmp_path / "stems" / "vocals.wav"
    bass_wav = tmp_path / "stems" / "bass.wav"
    _write_test_wav(vocals_wav, freq_hz=440.0)
    _write_test_wav(bass_wav, freq_hz=110.0)

    started = threading.Event()
    release = threading.Event()

    def _stub_transcribe(audio_path: Path, output_midi: Path, *, stem_name: str, **_kwargs):
        started.set()
        release.wait(timeout=5.0)
        _write_tagged_midi(Path(output_midi), pitch_midi=69, track_name=f"STEM:{stem_name}")
        return MidiTranscriptionResult(
            source_stem_name=stem_name,
            output_midi_path=Path(output_midi),
            notes=[MidiNoteCandidate(pitch_midi=69, note_name="A4", start_sec=0.0, end_sec=0.3, velocity=92, confidence=0.9)],
            backend_used="basic-pitch",
            warning=None,
        )

    monkeypatch.setattr(main_mod, "transcribe_stem_to_midi", _stub_transcribe)

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work_busy",
        settings_path=tmp_path / "settings_busy.json",
    )
    try:
        ctrl._timer.stop()
        mw = ctrl.window.mixer_widget
        mw.load_stem_paths({"vocals": str(vocals_wav), "bass": str(bass_wav)})

        gen_before = ctrl._stem_generation
        ctrl._on_transcribe_stem_midi("vocals", str(vocals_wav))
        assert started.wait(timeout=3.0)
        assert ctrl._stem_generation == gen_before + 1

        # All UI MIDI / deep / single-stem entrypoints must be disabled with clear busy text
        assert mw.is_midi_busy is True
        assert mw._rows["vocals"].midi_btn.isEnabled() is False
        assert mw._rows["bass"].midi_btn.isEnabled() is False
        assert "正在处理 vocals 轨" in mw._rows["bass"].midi_btn.toolTip()
        assert mw.pr_transcribe_btn.isEnabled() is False
        assert mw.midi_transcribe_btn.isEnabled() is False
        assert mw.deep_analyze_btn.isEnabled() is False
        assert mw.open_stem_midi_btn.isEnabled() is False
        assert mw._empty_open_midi_btn.isEnabled() is False
        assert "正在处理 vocals 轨" in mw.pr_stem_hint_lbl.text()

        # Deep analyze & single-stem WAV import must explicitly reject while busy
        ctrl._on_deep_analyze_stems({"vocals": str(vocals_wav), "bass": str(bass_wav)})
        assert "正在处理 vocals 轨，请稍候" in ctrl.window.notice_banner.text()
        ctrl._on_open_single_stem_midi(str(bass_wav))
        assert "正在处理 vocals 轨，请稍候" in ctrl.window.notice_banner.text()

        # Inject a stale generation packet and verify it is ignored
        stale_mid = tmp_path / "stale_bass.mid"
        _write_tagged_midi(stale_mid, pitch_midi=45, track_name="STEM:stale_bass")
        stale_res = MidiTranscriptionResult(
            source_stem_name="bass",
            output_midi_path=stale_mid,
            notes=[],
            backend_used="basic-pitch",
            warning=None,
        )
        ctrl._put_latest(ctrl._ui_midi_result_q, (ctrl._stem_generation - 1, stale_res, "stale"))
        ctrl._on_ui_tick()
        app.processEvents()
        assert "bass" not in ctrl._midi_results_by_stem
        assert mw._last_midi_stem_name == "vocals"

        release.set()
        _pump_until(app, ctrl, lambda: ctrl._midi_busy_stem is None and "vocals" in ctrl._midi_results_by_stem)
        assert mw.is_midi_busy is False
        assert mw._rows["vocals"].midi_btn.isEnabled() is True
        assert mw._rows["bass"].midi_btn.isEnabled() is True
        assert mw.deep_analyze_btn.isEnabled() is True
        assert mw.open_stem_midi_btn.isEnabled() is True
        assert mw.save_midi_btn.isEnabled() is True

        saved_mid = tmp_path / "exports" / "vocals_only.mid"
        ctrl._on_save_midi_as(str(saved_mid))
        assert _midi_track_names(saved_mid) == ["STEM:vocals"]
    finally:
        release.set()
        ctrl.window.close()
        ctrl.shutdown()
        app.processEvents()
