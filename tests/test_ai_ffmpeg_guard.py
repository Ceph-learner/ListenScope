"""Tests for FFmpeg pre-check, Settings path override, worker fallback, and AI failure WARNING logs."""

from __future__ import annotations

import logging
from pathlib import Path
import queue
import sys
import types
import wave

import numpy as np
import pytest

from ai.job_manager import AIJobManager
from ai.models import MODEL_REGISTRY
from ai.worker import execute_worker_job
from audio.ring_buffer import FixedRingBuffer
from core.config import AIConfig, AudioConfig, ResourceLimits
from core.i18n import tr_key_lang, translate_text
from core.logging import PerformanceLogger
from core.models import AIJobRequest, AIJobResult, AIJobState
import core.paths as core_paths
from core.resource_manager import ResourceManager, SimulationOverrides
from core.settings_store import PersistedSettings, load_settings, save_settings
from core.system_probe import probe_system
from separation.demucs_backend import DemucsSeparatorBackend
from separation.mdx_backend import MDXSeparatorBackend
from streaming.benchmark import LiveBenchmarkResult, benchmark_live_model, benchmark_live_model_isolated
from streaming.live_separator import ExperimentalLiveSeparator


def _write_test_wav(path: Path, duration_sec: float = 2.0, sr: int = 48000) -> None:
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = 0.25 * np.sin(2.0 * np.pi * 220.0 * t)
    stereo = np.stack([sig, sig], axis=1)
    pcm = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _disable_ffmpeg_everywhere(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("LISTENSCOPE_FFMPEG_PATH", raising=False)
    monkeypatch.setattr(core_paths, "_configured_ffmpeg_executable", None, raising=False)
    monkeypatch.setattr(core_paths.shutil, "which", lambda *_a, **_kw: None)
    monkeypatch.setattr(core_paths, "find_ffmpeg_executable", lambda *_a, **_kw: None)


def test_offline_submit_job_refuses_immediately_when_ffmpeg_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _disable_ffmpeg_everywhere(monkeypatch, tmp_path)
    wav_path = tmp_path / "input.wav"
    _write_test_wav(wav_path)

    rm = ResourceManager(ResourceLimits())
    rm.set_simulation_overrides(
        SimulationOverrides(
            system_ram_available_mb=12000.0,
            main_ram_mb=256.0,
            vram_free_mb=6500.0,
            vram_total_mb=8192.0,
        )
    )
    perf = PerformanceLogger(log_dir=tmp_path / "perf")
    mgr = AIJobManager(rm, performance_logger=perf)
    launched: list[str] = []
    monkeypatch.setattr(mgr, "_launch_worker_locked", lambda req: launched.append(req.task_id))

    try:
        ok, msg = mgr.submit_job(
            AIJobRequest(
                task_id="no_ffmpeg_offline",
                input_wav_path=str(wav_path),
                output_dir=str(tmp_path / "out"),
                stem_mode="2stem",
                model_id="mdx_low_vram_2stem",
                use_gpu=False,
                use_mock_backend=False,
            )
        )
        assert ok is False
        assert launched == []
        assert "FFmpeg" in msg
        assert "PATH" in msg
        assert "tools\\ffmpeg\\bin" in msg
    finally:
        rm.close()


def test_live_separator_start_refuses_immediately_when_ffmpeg_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _disable_ffmpeg_everywhere(monkeypatch, tmp_path)
    rb = FixedRingBuffer(AudioConfig())
    rm = ResourceManager(ResourceLimits())
    rm.set_simulation_overrides(
        SimulationOverrides(
            system_ram_available_mb=12000.0,
            main_ram_mb=256.0,
            vram_free_mb=6500.0,
            vram_total_mb=8192.0,
        )
    )
    live = ExperimentalLiveSeparator(rb, rm)
    bench_called: list[str] = []
    monkeypatch.setattr(
        live,
        "run_benchmark",
        lambda **kw: bench_called.append(str(kw.get("model_id"))),  # type: ignore[return-value]
    )

    try:
        ok, msg = live.start(model_id="mdx_low_vram_2stem", use_gpu=False, use_mock_backend=False)
        assert ok is False
        assert bench_called == []
        assert "FFmpeg" in msg
        assert "tools\\ffmpeg\\bin" in msg
    finally:
        rm.close()


def test_ai_job_failure_emits_warning_log_with_stderr_tail(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    wav_path = tmp_path / "input.wav"
    _write_test_wav(wav_path)
    rm = ResourceManager(ResourceLimits())
    perf = PerformanceLogger(log_dir=tmp_path / "perf")
    mgr = AIJobManager(rm, performance_logger=perf)
    mgr._result_dispatched = False
    mgr._subproc_stderr_tail.extend(["line before", "FileNotFoundError: [WinError 2] ffmpeg missing"])
    req = AIJobRequest(
        task_id="t_warn",
        input_wav_path=str(wav_path),
        output_dir=str(tmp_path / "out"),
        stem_mode="2stem",
        model_id="mdx_low_vram_2stem",
        use_gpu=False,
        use_mock_backend=False,
    )
    caplog.set_level(logging.WARNING, logger="ai.job_manager")
    try:
        mgr._dispatch_result(
            req,
            AIJobResult(
                task_id="t_warn",
                state=AIJobState.FAILED,
                model_id="mdx_low_vram_2stem",
                error="AI 推理失败: 找不到 ffmpeg",
            ),
        )
        warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
        joined = "\n".join(warnings)
        assert "t_warn" in joined
        assert "找不到 ffmpeg" in joined
        assert "WinError 2" in joined
    finally:
        rm.close()


def test_live_separator_failure_emits_warning_log_with_stderr_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ff_bin = tmp_path / "ff" / "ffmpeg"
    ff_bin.parent.mkdir(parents=True)
    ff_bin.write_bytes(b"ok")
    monkeypatch.setattr(core_paths, "find_ffmpeg_executable", lambda *_a, **_kw: str(ff_bin))

    rb = FixedRingBuffer(AudioConfig())
    rm = ResourceManager(ResourceLimits())
    rm.set_simulation_overrides(
        SimulationOverrides(
            system_ram_available_mb=12000.0,
            main_ram_mb=256.0,
            vram_free_mb=6500.0,
            vram_total_mb=8192.0,
        )
    )
    live = ExperimentalLiveSeparator(rb, rm, ai_python_executable=sys.executable)
    monkeypatch.setattr(live, "_uses_external_python", lambda: True)
    monkeypatch.setattr(
        live,
        "run_benchmark",
        lambda **_kw: LiveBenchmarkResult(
            model_id="mdx_low_vram_2stem",
            device_used="CPU",
            test_duration_sec=2.0,
            elapsed_sec=0.5,
            rtf=0.25,
            can_run_realtime=True,
            message="ok",
        ),
    )

    def _fake_launch(**_kw):
        res_q: queue.Queue[dict[str, str]] = queue.Queue()
        res_q.put({"type": "error", "error": "fake live startup failure"})
        live._subproc_stderr_tail.append("Traceback: custom stderr tail")
        return queue.Queue(), res_q, 99999

    monkeypatch.setattr(live, "_launch_external_worker_locked", _fake_launch)
    caplog.set_level(logging.WARNING, logger="streaming.live_separator")
    try:
        ok, msg = live.start(model_id="mdx_low_vram_2stem", use_gpu=False, use_mock_backend=False)
        assert ok is False
        assert "fake live startup failure" in msg
        joined = "\n".join(r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING)
        assert "fake live startup failure" in joined
        assert "custom stderr tail" in joined
    finally:
        rm.close()


def test_mock_ai_job_still_runs_without_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _disable_ffmpeg_everywhere(monkeypatch, tmp_path)
    wav_path = tmp_path / "input.wav"
    _write_test_wav(wav_path)
    rm = ResourceManager(ResourceLimits())
    rm.set_simulation_overrides(SimulationOverrides(system_ram_available_mb=12000.0, main_ram_mb=256.0))
    mgr = AIJobManager(rm, performance_logger=PerformanceLogger(log_dir=tmp_path / "perf"))
    try:
        ok, _ = mgr.submit_job(
            AIJobRequest(
                task_id="mock_no_ffmpeg",
                input_wav_path=str(wav_path),
                output_dir=str(tmp_path / "out_mock"),
                stem_mode="2stem",
                model_id="mdx_low_vram_2stem",
                use_gpu=False,
                chunk_seconds=2.0,
                use_mock_backend=True,
            )
        )
        assert ok is True
        res = mgr.wait_for_completion(timeout=15.0)
        assert res is not None and res.state == AIJobState.COMPLETED
    finally:
        mgr.shutdown()
        rm.close()


def test_benchmark_refuses_immediately_when_ffmpeg_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _disable_ffmpeg_everywhere(monkeypatch, tmp_path)
    res_iso = benchmark_live_model_isolated(
        model_id="mdx_low_vram_2stem",
        ai_python_executable=sys.executable,
        use_gpu=False,
        use_mock_backend=False,
    )
    assert res_iso.can_run_realtime is False
    assert "FFmpeg" in res_iso.message

    res_direct = benchmark_live_model(
        model_id="mdx_low_vram_2stem",
        use_gpu=False,
        use_mock_backend=False,
    )
    assert res_direct.can_run_realtime is False
    assert "FFmpeg" in res_direct.message


def test_find_ffmpeg_executable_prioritizes_configured_path_and_tools_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LISTENSCOPE_FFMPEG_PATH", raising=False)
    monkeypatch.setattr(core_paths, "_configured_ffmpeg_executable", None, raising=False)

    path_ff = tmp_path / "sys_path" / "ffmpeg"
    path_ff.parent.mkdir(parents=True)
    path_ff.write_bytes(b"path")

    custom_dir = tmp_path / "custom_ffmpeg" / "bin"
    custom_dir.mkdir(parents=True)
    custom_ff = custom_dir / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    custom_ff.write_bytes(b"custom")

    tools_dir = tmp_path / "app" / "tools" / "ffmpeg" / "bin"
    tools_dir.mkdir(parents=True)
    tools_ff = tools_dir / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    tools_ff.write_bytes(b"tools")

    monkeypatch.setattr(core_paths.shutil, "which", lambda *_a, **_kw: str(path_ff))
    monkeypatch.setattr(core_paths, "get_app_root", lambda: tmp_path / "app")
    monkeypatch.setattr(core_paths, "get_bundle_root", lambda: tmp_path / "app")
    monkeypatch.setattr(core_paths.Path, "cwd", staticmethod(lambda: tmp_path / "other_cwd"))

    # Without override, PATH takes precedence over tools/ffmpeg/bin
    assert Path(core_paths.find_ffmpeg_executable() or "") == path_ff.resolve()

    # With configured file or dir override, configured beats PATH
    core_paths.set_configured_ffmpeg_executable(str(custom_ff))
    assert Path(core_paths.find_ffmpeg_executable() or "") == custom_ff.resolve()
    assert Path(core_paths.find_ffmpeg_executable(str(custom_dir.parent)) or "") == custom_ff.resolve()

    env = core_paths.prepend_ffmpeg_path_env({"PATH": str(path_ff.parent)})
    assert env["PATH"].split(core_paths.os.pathsep)[0] == str(custom_ff.resolve().parent)
    assert env["LISTENSCOPE_FFMPEG_PATH"] == str(custom_ff.resolve())

    # Explicitly clearing override falls back to PATH / tools dir
    core_paths.set_configured_ffmpeg_executable("")
    monkeypatch.setattr(core_paths.shutil, "which", lambda *_a, **_kw: None)
    assert Path(core_paths.find_ffmpeg_executable("") or "") == tools_ff.resolve()


def test_settings_store_persists_ffmpeg_executable_keeping_schema_v2(tmp_path: Path) -> None:
    s_path = tmp_path / "settings.json"
    save_settings(
        PersistedSettings(
            resource_limits=ResourceLimits(),
            ai_config=AIConfig(),
            ffmpeg_executable="/opt/custom/bin/ffmpeg",
        ),
        s_path,
    )
    loaded = load_settings(s_path)
    assert loaded.schema_version == 2
    assert loaded.ffmpeg_executable == "/opt/custom/bin/ffmpeg"

    # Legacy v2 payload without ffmpeg_executable still loads cleanly with empty default
    s_path.write_text('{"schema_version": 2}', encoding="utf-8")
    legacy_loaded = load_settings(s_path)
    assert legacy_loaded.schema_version == 2
    assert legacy_loaded.ffmpeg_executable == ""


def test_worker_backends_translate_winerror2_to_readable_ffmpeg_guidance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _disable_ffmpeg_everywhere(monkeypatch, tmp_path)

    class _FakeSeparator:
        def __init__(self, **_kw) -> None:
            raise FileNotFoundError(2, "系统找不到指定的文件。")

    fake_sep_mod = types.ModuleType("audio_separator.separator")
    fake_sep_mod.Separator = _FakeSeparator  # type: ignore[attr-defined]
    fake_pkg = types.ModuleType("audio_separator")
    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.get_available_providers = lambda: ["CPUExecutionProvider"]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "audio_separator", fake_pkg)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", fake_sep_mod)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    mdx = MDXSeparatorBackend(
        MODEL_REGISTRY["mdx_low_vram_2stem"],
        use_gpu=False,
        output_dir=tmp_path / "out_mdx",
    )
    with pytest.raises(RuntimeError, match="FFmpeg"):
        mdx.load_model()

    # Demucs fallback to audio_separator
    monkeypatch.setitem(sys.modules, "torch", None)  # force ImportError -> audio_separator fallback
    demucs = DemucsSeparatorBackend(
        MODEL_REGISTRY["htdemucs_4stem"],
        use_gpu=False,
        output_dir=tmp_path / "out_demucs",
    )
    with pytest.raises(RuntimeError, match="FFmpeg"):
        demucs.load_model()

    # Worker job envelope returns friendly FFmpeg message instead of raw WinError text
    wav_path = tmp_path / "in.wav"
    _write_test_wav(wav_path)
    monkeypatch.setattr("ai.worker.build_separation_backend", lambda *_a, **_kw: mdx)
    res = execute_worker_job(
        AIJobRequest(
            task_id="worker_ff",
            input_wav_path=str(wav_path),
            output_dir=str(tmp_path / "worker_out"),
            stem_mode="2stem",
            model_id="mdx_low_vram_2stem",
            use_gpu=False,
            use_mock_backend=False,
        )
    )
    assert res.state == AIJobState.FAILED
    assert res.error is not None
    assert "FFmpeg" in res.error
    assert "WinError 2" not in res.error


def test_settings_dialog_ffmpeg_input_and_honest_status_four_languages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6 import QtWidgets
    from ui.settings_dialog import SettingsDialog

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    _disable_ffmpeg_everywhere(monkeypatch, tmp_path)

    for lang in ("zh", "en", "ko", "ja"):
        status_txt = tr_key_lang("settings.ffmpeg_not_found_wav_still_supported", lang)
        miss_txt = tr_key_lang("settings.miss_wav_only", lang)
        banner_txt = tr_key_lang("ai.ffmpeg_missing_banner", lang)
        assert "FFmpeg" in status_txt
        assert "FFmpeg" in banner_txt
        assert "AI" in status_txt and "AI" in miss_txt and "AI" in banner_txt
        assert "WAV still supported" not in status_txt

    assert "AI stem separation unavailable" in translate_text("FFmpeg 未发现（频谱等分析仍可使用，AI 分轨不可用）", "en")

    ff_bin = tmp_path / "ffmpeg_bin" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    ff_bin.parent.mkdir(parents=True)
    ff_bin.write_bytes(b"fake_ffmpeg")

    hw = probe_system()
    # Restore real find_ffmpeg_executable so editing ffmpeg_path_edit updates status live
    monkeypatch.undo()
    monkeypatch.delenv("LISTENSCOPE_FFMPEG_PATH", raising=False)
    monkeypatch.setattr(core_paths, "_configured_ffmpeg_executable", None, raising=False)
    monkeypatch.setattr(core_paths.shutil, "which", lambda *_a, **_kw: None)
    monkeypatch.setattr(core_paths, "get_app_root", lambda: tmp_path / "empty_app")
    monkeypatch.setattr(core_paths, "get_bundle_root", lambda: tmp_path / "empty_app")
    monkeypatch.setattr(core_paths.Path, "cwd", staticmethod(lambda: tmp_path / "empty_cwd"))

    dlg = SettingsDialog(hw, ResourceLimits(), AIConfig(), ffmpeg_executable="")
    try:
        assert "AI 分轨不可用" in dlg.ffmpeg_status_lbl.text()
        dlg.ffmpeg_path_edit.setText(str(ff_bin))
        _app.processEvents()
        assert str(ff_bin.resolve()) in dlg.ffmpeg_status_lbl.text()
        dlg._on_accept()
        assert dlg.updated_ffmpeg_executable == str(ff_bin)
    finally:
        dlg.close()
        dlg.deleteLater()
        _app.processEvents()


def test_controller_persists_and_applies_ffmpeg_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolate_ai_python_discovery: Path
) -> None:
    from PySide6 import QtWidgets
    from main import ListenScopeController

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    ff_bin = tmp_path / "custom_ff" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    ff_bin.parent.mkdir(parents=True)
    ff_bin.write_bytes(b"fake_ffmpeg")

    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True)
    settings_file = ws_dir / "settings.json"
    save_settings(
        PersistedSettings(
            resource_limits=ResourceLimits(),
            ai_config=AIConfig(),
            ffmpeg_executable=str(ff_bin),
        ),
        settings_file,
    )

    monkeypatch.setattr(core_paths.shutil, "which", lambda *_a, **_kw: None)
    monkeypatch.setattr(core_paths, "_configured_ffmpeg_executable", None, raising=False)

    ctrl = ListenScopeController(
        use_mock_ai_for_demo=True,
        ai_python_executable="",
        midi_python_executable="",
        work_dir=ws_dir,
        settings_path=settings_file,
    )
    try:
        assert ctrl._ffmpeg_executable == str(ff_bin)
        assert Path(core_paths.find_ffmpeg_executable() or "") == ff_bin.resolve()

        ff_bin2 = tmp_path / "custom_ff2" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
        ff_bin2.parent.mkdir(parents=True)
        ff_bin2.write_bytes(b"fake_ffmpeg2")
        ctrl._on_settings_applied(
            ctrl.resource_limits,
            ctrl.ai_config,
            "",
            ffmpeg_executable=str(ff_bin2),
        )
        assert ctrl._ffmpeg_executable == str(ff_bin2)
        assert load_settings(settings_file).ffmpeg_executable == str(ff_bin2)
        assert Path(core_paths.find_ffmpeg_executable() or "") == ff_bin2.resolve()
    finally:
        ctrl.window.close()
        ctrl.shutdown()
        del ctrl
        _app.processEvents()
