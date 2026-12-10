"""P3-ARCH-1 user-facing error banner tests for playback, export, and live monitor failures (#71)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import wave

import numpy as np
import pytest
from PySide6 import QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from audio.ring_buffer import FixedRingBuffer
from core.config import AIConfig, AudioConfig, ResourceLimits
from core.resource_manager import ResourceManager
from streaming.live_separator import ExperimentalLiveSeparator


def _write_test_wav(path: Path, *, sample_rate: int = 48000, frames: int = 4800) -> None:
    pcm = np.zeros((frames, 2), dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def _fail_sounddevice(exc_factory) -> SimpleNamespace:
    class _FailOutputStream:
        def __init__(self, *args, **kwargs) -> None:
            raise exc_factory()

    return SimpleNamespace(OutputStream=_FailOutputStream)


@pytest.fixture(scope="module")
def qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def test_p1_stem_mixer_play_failure_shows_banner(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    wav_path = tmp_path / "vocals.wav"
    _write_test_wav(wav_path)
    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        ctrl.use_mock_ai_for_demo = False
        ctrl.window.mixer_widget._open_audio_device = True
        ctrl.mixer_engine.load_stems({"vocals": wav_path})

        banners: list[str] = []
        orig_show = ctrl.window.show_banner_message

        def _capture_banner(text: str, *, tone=None) -> None:
            banners.append(str(text))
            orig_show(text, tone=tone)

        monkeypatch.setattr(ctrl.window, "show_banner_message", _capture_banner)
        monkeypatch.setitem(
            sys.modules,
            "sounddevice",
            _fail_sounddevice(lambda: RuntimeError("device busy")),
        )

        # Entry point 1: Mixer Play button handler
        ctrl.window.mixer_widget._on_play_clicked()
        assert ctrl.mixer_engine.is_playing is False
        assert "device busy" in (ctrl.mixer_engine.last_output_error or "")
        assert any("device busy" in b for b in banners)

        # Entry point 2: Controller spacebar / active playback toggle when Mixer tab is selected
        banners.clear()
        ctrl.window.tabs.setCurrentWidget(ctrl.window.mixer_widget)
        ctrl._on_toggle_active_playback()
        assert ctrl.mixer_engine.is_playing is False
        assert "device busy" in (ctrl.mixer_engine.last_output_error or "")
        assert any("device busy" in b for b in banners)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_e1_chroma_export_progression_failure_shows_banner(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        banners: list[str] = []
        orig_show = ctrl.window.show_banner_message

        def _capture_banner(text: str, *, tone=None) -> None:
            banners.append(str(text))
            orig_show(text, tone=tone)

        monkeypatch.setattr(ctrl.window, "show_banner_message", _capture_banner)

        target_csv = tmp_path / "chord_prog.csv"
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *_args, **_kw: (str(target_csv), "CSV")),
        )
        monkeypatch.setattr(
            ctrl.window.chroma_widget._chord_history,
            "export_csv",
            lambda _out: (_ for _ in ()).throw(OSError("disk full")),
        )
        ctrl.window.chroma_widget._on_export_progression_clicked()
        assert any("disk full" in b for b in banners)

        banners.clear()
        target_txt = tmp_path / "chord_prog.txt"
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *_args, **_kw: (str(target_txt), "TXT")),
        )
        monkeypatch.setattr(
            Path,
            "write_text",
            lambda self, *_args, **_kw: (_ for _ in ()).throw(OSError("disk full")),
        )
        ctrl.window.chroma_widget._on_export_progression_clicked()
        assert any("disk full" in b for b in banners)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_p2_piano_reference_tone_failure_shows_banner(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        banners: list[str] = []
        orig_show = ctrl.window.show_banner_message

        def _capture_banner(text: str, *, tone=None) -> None:
            banners.append(str(text))
            orig_show(text, tone=tone)

        monkeypatch.setattr(ctrl.window, "show_banner_message", _capture_banner)
        monkeypatch.setattr(
            ctrl.tone_preview,
            "play",
            lambda _pcm: (_ for _ in ()).throw(RuntimeError("no audio device")),
        )
        ctrl._on_piano_reference_tone(69)
        assert any("no audio device" in b for b in banners)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_p3_metronome_standalone_failure_shows_error_not_success_banner(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        ctrl.use_mock_ai_for_demo = False
        banners: list[str] = []
        orig_show = ctrl.window.show_banner_message

        def _capture_banner(text: str, *, tone=None) -> None:
            banners.append(str(text))
            orig_show(text, tone=tone)

        monkeypatch.setattr(ctrl.window, "show_banner_message", _capture_banner)
        monkeypatch.setitem(
            sys.modules,
            "sounddevice",
            _fail_sounddevice(lambda: RuntimeError("stream open failed")),
        )

        ctrl._on_metronome_standalone_toggled(True)
        assert ctrl.metronome.standalone_playing is False
        assert ctrl.window.chroma_widget.metronome_standalone_btn.isChecked() is False
        assert any("stream open failed" in b for b in banners)
        assert not any("已开启" in b or "✅" in b for b in banners)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_p4_live_separator_output_stream_failure_logs_warning_and_surfaces_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    audio_cfg = AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=4)
    rb = FixedRingBuffer(audio_cfg)
    rm = ResourceManager(ResourceLimits())
    live = ExperimentalLiveSeparator(rb, rm, ai_config=AIConfig(), audio_config=audio_cfg)
    live._active = True

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        _fail_sounddevice(lambda: RuntimeError("monitor output unavailable")),
    )
    with caplog.at_level(logging.WARNING, logger="streaming.live_separator"):
        ok = live._ensure_output_stream()

    assert ok is False
    assert live._stream is None
    assert "monitor output unavailable" in (live.output_stream_error or "")
    assert any(
        rec.levelno >= logging.WARNING and "monitor output unavailable" in rec.getMessage()
        for rec in caplog.records
    )


def _ok_sounddevice() -> SimpleNamespace:
    class _OkOutputStream:
        def __init__(self, *args, **kwargs) -> None:
            self.started = False
            self.stopped = False
            self.closed = False

        def start(self) -> None:
            self.started = True

        def stop(self) -> None:
            self.stopped = True

        def close(self) -> None:
            self.closed = True

    return SimpleNamespace(OutputStream=_OkOutputStream)


def test_p1_stem_mixer_play_success_with_device_and_pull_only(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    wav_path = tmp_path / "vocals.wav"
    _write_test_wav(wav_path)
    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        ctrl.mixer_engine.load_stems({"vocals": wav_path})

        # Pull-only mode preserves existing open_audio_device=False contract
        assert ctrl.mixer_engine.play(open_audio_device=False) is True
        assert ctrl.mixer_engine.is_playing is True
        assert ctrl.mixer_engine.last_output_error is None
        ctrl.mixer_engine.pause()

        # Audio-device playback succeeds normally without error banner
        ctrl.use_mock_ai_for_demo = False
        ctrl.window.mixer_widget._open_audio_device = True
        banners: list[str] = []
        monkeypatch.setattr(ctrl.window, "show_banner_message", lambda txt, *, tone=None: banners.append(str(txt)))
        monkeypatch.setitem(sys.modules, "sounddevice", _ok_sounddevice())

        ctrl.window.mixer_widget._on_play_clicked()
        assert ctrl.mixer_engine.is_playing is True
        assert ctrl.mixer_engine.last_output_error is None
        assert not banners
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_e1_chroma_export_progression_success_writes_files_and_shows_ok_banner(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        ctrl.window.chroma_widget._chord_history.append(1.0, "C")
        banners: list[str] = []
        orig_show = ctrl.window.show_banner_message
        monkeypatch.setattr(
            ctrl.window,
            "show_banner_message",
            lambda txt, *, tone=None: (banners.append(str(txt)), orig_show(txt, tone=tone)),
        )

        out_csv = tmp_path / "prog.csv"
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *_args, **_kw: (str(out_csv), "CSV")),
        )
        ctrl.window.chroma_widget._on_export_progression_clicked()
        assert out_csv.exists() and "C" in out_csv.read_text(encoding="utf-8")
        assert any("✅" in b and str(out_csv) in b for b in banners)

        banners.clear()
        out_txt = tmp_path / "prog.txt"
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *_args, **_kw: (str(out_txt), "TXT")),
        )
        ctrl.window.chroma_widget._on_export_progression_clicked()
        assert out_txt.exists() and "C" in out_txt.read_text(encoding="utf-8")
        assert any("✅" in b and str(out_txt) in b for b in banners)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_p3_metronome_standalone_success_with_device_shows_ok_banner(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        ctrl.use_mock_ai_for_demo = False
        banners: list[str] = []
        orig_show = ctrl.window.show_banner_message
        monkeypatch.setattr(
            ctrl.window,
            "show_banner_message",
            lambda txt, *, tone=None: (banners.append(str(txt)), orig_show(txt, tone=tone)),
        )
        monkeypatch.setitem(sys.modules, "sounddevice", _ok_sounddevice())

        ctrl._on_metronome_standalone_toggled(True)
        assert ctrl.metronome.standalone_playing is True
        assert ctrl.metronome.last_output_error is None
        assert ctrl.window.chroma_widget.metronome_standalone_btn.isChecked() is True
        assert any("✅" in b for b in banners)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_p4_live_separator_output_stream_success_and_controller_banner(
    qapp: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolate_ai_python_discovery: Path,
) -> None:
    del isolate_ai_python_discovery
    import main as main_mod

    audio_cfg = AudioConfig(sample_rate=48000, channels=2, ring_buffer_seconds=4)
    rb = FixedRingBuffer(audio_cfg)
    rm = ResourceManager(ResourceLimits())
    live = ExperimentalLiveSeparator(rb, rm, ai_config=AIConfig(), audio_config=audio_cfg)
    live._active = True
    monkeypatch.setitem(sys.modules, "sounddevice", _ok_sounddevice())
    assert live._ensure_output_stream() is True
    assert live.output_stream_error is None
    live.close_output_stream()

    ctrl = main_mod.ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=tmp_path / "work",
        settings_path=tmp_path / "settings.json",
    )
    try:
        ctrl._timer.stop()
        from core.models import CaptureStats

        ctrl._capture_backend = SimpleNamespace(
            is_running=True,
            get_stats=lambda: CaptureStats(
                mode=main_mod.CaptureMode.SYNTHETIC_SIMULATION,
                pid=None,
                process_name="synthetic",
                sample_rate=48000,
                channels=2,
                dtype="float32",
                is_running=True,
            ),
        )
        monkeypatch.setattr(
            ctrl.live_separator,
            "start",
            lambda **_kw: (
                setattr(ctrl.live_separator, "_output_stream_error", "monitor device unavailable") or True,
                "live started",
            ),
        )
        import threading

        ctrl.window.show()
        qapp.processEvents()
        ctrl._on_live_start("mdx_low_vram_2stem")
        for th in list(threading.enumerate()):
            if th.name == "ListenScope-LiveStart":
                th.join(timeout=2.0)
        ctrl._on_ui_tick()
        assert ctrl.window.notice_banner.isVisible()
        assert "monitor device unavailable" in ctrl.window.notice_banner.text()
    finally:
        ctrl.shutdown()
        qapp.processEvents()
