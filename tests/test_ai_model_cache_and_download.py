"""Tests for app-managed AI model cache directory, legacy reuse, .partial cleanup, and download progress."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import types
import wave

import numpy as np
import pytest

from ai.models import MODEL_REGISTRY
from ai.worker import execute_worker_job
from core.config import AIConfig
from core.i18n import translate_text
from core.models import AIJobProgress, AIJobRequest, AIJobState
import core.paths as core_paths
from separation.demucs_backend import DemucsSeparatorBackend
from separation.mdx_backend import MDXSeparatorBackend
from separation.model_cache import (
    ModelDownloadError,
    cleanup_stale_partial_downloads,
    install_download_progress_hook,
    resolve_model_cache_dir,
    reuse_legacy_model_if_present,
)


def _write_test_wav(path: Path, duration_sec: float = 1.5, sr: int = 48000) -> None:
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


def test_default_ai_model_dir_independent_of_cwd_and_frozen_app_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LISTENSCOPE_MODELS_DIR", raising=False)

    bundle_root = tmp_path / "repo_root"
    bundle_root.mkdir(parents=True)
    other_cwd = tmp_path / "other_drive_cwd"
    other_cwd.mkdir(parents=True)
    monkeypatch.setattr(core_paths, "get_bundle_root", lambda: bundle_root)

    prev_cwd = Path.cwd()
    try:
        os.chdir(other_cwd)
        resolved_source = core_paths.default_ai_model_dir()
        assert resolved_source == (bundle_root / "models").resolve()
        assert resolved_source.parent != other_cwd.resolve()

        # Frozen Windows layout resolves next to sys.executable regardless of cwd
        frozen_app = tmp_path / "InstallDrive" / "ListenScope"
        frozen_app.mkdir(parents=True)
        fake_exe = frozen_app / "ListenScope.exe"
        fake_exe.write_bytes(b"exe")
        monkeypatch.setattr(core_paths.sys, "frozen", True, raising=False)
        monkeypatch.setattr(core_paths.sys, "executable", str(fake_exe))
        assert core_paths.default_ai_model_dir() == (frozen_app / "models").resolve()

        # Unwritable app dir safely falls back to ~/.listenscope/models
        fake_home = tmp_path / "home"
        fake_home.mkdir(parents=True)
        monkeypatch.setattr(core_paths.Path, "home", staticmethod(lambda: fake_home))
        monkeypatch.setattr(core_paths, "_is_writable_dir", lambda _d: False)
        assert core_paths.default_ai_model_dir() == (fake_home / ".listenscope" / "models").resolve()
    finally:
        os.chdir(prev_cwd)


def test_prepare_ai_worker_env_exports_listenscope_models_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LISTENSCOPE_MODELS_DIR", raising=False)
    models_dir = tmp_path / "app_models"
    monkeypatch.setattr(core_paths, "default_ai_model_dir", lambda: models_dir)
    env = core_paths.prepare_ai_worker_env({"PATH": ""})
    assert env["LISTENSCOPE_MODELS_DIR"] == str(models_dir)


def test_backends_always_pass_explicit_model_file_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_models = tmp_path / "app" / "models"
    monkeypatch.setenv("LISTENSCOPE_MODELS_DIR", str(app_models))

    captured_kwargs: list[dict[str, object]] = []

    class _FakeSeparator:
        def __init__(self, **kw) -> None:
            captured_kwargs.append(dict(kw))

        def load_model(self, model_filename: str = "") -> None:
            (Path(str(captured_kwargs[-1]["model_file_dir"])) / model_filename).write_bytes(b"weights")

    fake_pkg = types.ModuleType("audio_separator")
    fake_sep_mod = types.ModuleType("audio_separator.separator")
    fake_sep_mod.Separator = _FakeSeparator  # type: ignore[attr-defined]
    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.get_available_providers = lambda: ["CPUExecutionProvider"]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "audio_separator", fake_pkg)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", fake_sep_mod)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    mdx = MDXSeparatorBackend(MODEL_REGISTRY["mdx_low_vram_2stem"], use_gpu=False, output_dir=tmp_path / "out_mdx")
    mdx.load_model()
    assert len(captured_kwargs) == 1
    assert Path(str(captured_kwargs[0]["model_file_dir"])) == app_models.resolve()
    assert "/tmp/audio-separator-models" not in str(captured_kwargs[0]["model_file_dir"]).replace("\\", "/")

    monkeypatch.setitem(sys.modules, "torch", None)  # exercise audio_separator fallback in Demucs
    demucs = DemucsSeparatorBackend(MODEL_REGISTRY["htdemucs_4stem"], use_gpu=False, output_dir=tmp_path / "out_demucs")
    demucs.load_model()
    assert len(captured_kwargs) == 2
    assert Path(str(captured_kwargs[1]["model_file_dir"])) == app_models.resolve()


def test_reuse_legacy_model_preserves_original_and_skips_partial(tmp_path: Path) -> None:
    legacy_dir = tmp_path / "legacy_tmp" / "audio-separator-models"
    legacy_dir.mkdir(parents=True)
    new_dir = tmp_path / "app" / "models"
    new_dir.mkdir(parents=True)

    # Legacy incomplete model with .partial must NOT be copied
    (legacy_dir / "bad.onnx").write_bytes(b"half")
    (legacy_dir / "bad.onnx.999.partial").write_bytes(b"partial")
    assert reuse_legacy_model_if_present(new_dir, "bad.onnx", extra_legacy_dirs=(legacy_dir,)) is None
    assert not (new_dir / "bad.onnx").exists()

    # Complete legacy model IS copied atomically AND source file remains untouched
    legacy_weights = legacy_dir / "UVR-MDX-NET-Inst_HQ_3.onnx"
    legacy_weights.write_bytes(b"COMPLETE_MODEL_DATA")
    reused = reuse_legacy_model_if_present(
        new_dir,
        "UVR-MDX-NET-Inst_HQ_3.onnx",
        extra_legacy_dirs=(legacy_dir,),
    )
    assert reused == (new_dir / "UVR-MDX-NET-Inst_HQ_3.onnx")
    assert reused.read_bytes() == b"COMPLETE_MODEL_DATA"
    assert legacy_weights.is_file() and legacy_weights.read_bytes() == b"COMPLETE_MODEL_DATA"


def test_cleanup_stale_partial_downloads_targets_only_matching_partials(tmp_path: Path) -> None:
    model_dir = resolve_model_cache_dir(tmp_path / "models")
    target = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx"
    stale_a = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx.partial"
    stale_b = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx.4321.partial"
    stale_c = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx.4321.copy.tmp"
    other_model = model_dir / "htdemucs.yaml"
    other_partial = model_dir / "other.onnx.partial"

    for p in (target, stale_a, stale_b, stale_c, other_model, other_partial):
        p.write_bytes(b"x")

    removed = cleanup_stale_partial_downloads(model_dir, "UVR-MDX-NET-Inst_HQ_3.onnx")
    assert set(removed) == {stale_a, stale_b, stale_c}
    assert not stale_a.exists() and not stale_b.exists() and not stale_c.exists()
    assert target.exists()
    assert other_model.exists() and other_partial.exists()


def test_first_time_download_reports_size_progress_cleans_partial_and_handles_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True)
    stale = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx.777.partial"
    stale.write_bytes(b"stale")

    progress_events: list[tuple[str, float | None]] = []

    class _FakeResp:
        def __init__(self, chunks: list[bytes], total: int | None, fail_mid: bool = False) -> None:
            self._chunks = chunks
            self.headers = {"content-length": str(total)} if total is not None else {}
            self._fail_mid = fail_mid

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *_a) -> None:
            return None

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int = 65536):
            for idx, c in enumerate(self._chunks):
                if self._fail_mid and idx == 1:
                    raise TimeoutError("timed out mid-download")
                yield c

    class _UpstreamSimSeparator:
        def download_file_if_not_exists(self, url: str, output_path: str) -> str:
            raise AssertionError("should have streamed via hook")

    _UpstreamSimSeparator.download_file_if_not_exists.__module__ = "audio_separator.separator.separator"

    chunks = [b"a" * 300_000, b"b" * 300_000, b"c" * 200_000]
    total = sum(len(c) for c in chunks)
    fake_requests = types.SimpleNamespace(
        get=lambda *_a, **_kw: _FakeResp(chunks, total=total, fail_mid=False)
    )
    monkeypatch.setitem(sys.modules, "requests", fake_requests)

    sep = _UpstreamSimSeparator()
    install_download_progress_hook(
        sep,
        model_dir=model_dir,
        model_filename="UVR-MDX-NET-Inst_HQ_3.onnx",
        approx_size_mb=66,
        progress_cb=lambda msg, frac: progress_events.append((msg, frac)),
    )
    dst = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx"
    sep.download_file_if_not_exists("https://example.invalid/model.onnx", str(dst))

    assert not stale.exists()
    assert dst.is_file() and dst.stat().st_size == total
    assert not list(model_dir.glob("*.partial"))
    assert any("首次使用正在下载模型（约 66 MB）" in m for m, _ in progress_events)
    assert any("(100%)" in m for m, _ in progress_events)

    # Verify worker progress propagation + readable error & .partial cleanup on failure
    dst.unlink()
    fake_requests_fail = types.SimpleNamespace(
        get=lambda *_a, **_kw: _FakeResp(chunks, total=total, fail_mid=True)
    )
    monkeypatch.setitem(sys.modules, "requests", fake_requests_fail)

    with pytest.raises(ModelDownloadError, match="首次下载 AI 模型失败"):
        sep.download_file_if_not_exists("https://example.invalid/model.onnx", str(dst))
    assert not dst.exists()
    assert not list(model_dir.glob("*.partial"))


def test_worker_emits_first_download_progress_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav_path = tmp_path / "in.wav"
    _write_test_wav(wav_path)
    monkeypatch.setenv("LISTENSCOPE_MODELS_DIR", str(tmp_path / "models"))

    class _FakeSeparator:
        def __init__(self, **_kw) -> None:
            pass

        def download_file_if_not_exists(self, url: str, output_path: str) -> None:
            Path(output_path).write_bytes(b"weights")

        def load_model(self, model_filename: str = "") -> None:
            self.download_file_if_not_exists(
                "https://example.invalid/UVR-MDX-NET-Inst_HQ_3.onnx",
                str(Path(os.environ["LISTENSCOPE_MODELS_DIR"]) / model_filename),
            )

        def separate(self, *_a, **_kw):
            return []

    fake_pkg = types.ModuleType("audio_separator")
    fake_sep_mod = types.ModuleType("audio_separator.separator")
    fake_sep_mod.Separator = _FakeSeparator  # type: ignore[attr-defined]
    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.get_available_providers = lambda: ["CPUExecutionProvider"]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "audio_separator", fake_pkg)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", fake_sep_mod)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    seen_progress: list[AIJobProgress] = []
    res = execute_worker_job(
        AIJobRequest(
            task_id="dl_prog_job",
            input_wav_path=str(wav_path),
            output_dir=str(tmp_path / "out"),
            stem_mode="2stem",
            model_id="mdx_low_vram_2stem",
            use_gpu=False,
            use_mock_backend=False,
        ),
        emit_progress=seen_progress.append,
        ai_config=AIConfig(),
    )
    loading_msgs = [p.message for p in seen_progress if p.state == AIJobState.LOADING_MODEL]
    assert any("首次使用正在下载模型（约 66 MB）" in m for m in loading_msgs)
    assert res.task_id == "dl_prog_job"


def test_download_messages_translate_cleanly_in_all_four_languages() -> None:
    samples = [
        "首次使用正在下载模型（约 66 MB）...",
        "首次使用正在下载模型（约 66 MB）：12.4 / 66.0 MB (19%)",
        "首次使用正在下载模型（约 66 MB）：已下载 12.4 MB",
        "首次下载 AI 模型失败（UVR-MDX-NET-Inst_HQ_3.onnx）：timed out。请检查网络连接后重试。",
    ]
    for src in samples:
        for lang in ("en", "ja", "ko"):
            out = translate_text(src, lang)
            assert out != src, f"[{lang}] failed to translate: {src!r}"
            if lang in ("en", "ko"):
                assert not any("\u4e00" <= ch <= "\u9fff" for ch in out), f"[{lang}] leaked Han: {out!r}"
