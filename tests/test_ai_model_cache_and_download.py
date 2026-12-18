"""Tests for app-managed AI model cache directory, legacy reuse, .partial cleanup, and download progress."""

from __future__ import annotations

import hashlib
import inspect
import os
from pathlib import Path
import sys
import types
import urllib.error
import wave

import numpy as np
import pytest

from ai.models import MODEL_REGISTRY
from ai.worker import execute_worker_job
from core.config import AIConfig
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

        def download_file_if_not_exists(
            self, url: str, output_path: str, verify_checksum: bool = False
        ) -> None:
            Path(output_path).write_bytes(b"weights")

        def download_file_from_first_available(self, urls: list[str], output_path: str) -> None:
            self.download_file_if_not_exists(urls[0], output_path, verify_checksum=True)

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

    class _FakeTqdm:
        def __init__(self, *args, **kwargs) -> None:
            self.total = kwargs.get("total")
            self.updated = 0
            self.closed = False

        def update(self, n: int = 1) -> None:
            self.updated += int(n)

        def close(self) -> None:
            self.closed = True

    class _FakeResp:
        def __init__(self, chunks: list[bytes], total: int | None, fail_mid: bool = False) -> None:
            self._chunks = chunks
            self.status_code = 200
            self.headers = {"content-length": str(total)} if total is not None else {}
            self._fail_mid = fail_mid

        def iter_content(self, chunk_size: int = 8192):
            for idx, c in enumerate(self._chunks):
                if self._fail_mid and idx == 1:
                    raise TimeoutError("timed out mid-download")
                yield c

    fake_upstream_mod = types.ModuleType("audio_separator.separator.separator")
    fake_upstream_mod.tqdm = _FakeTqdm  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "audio_separator.separator.separator", fake_upstream_mod)

    chunks = [b"a" * 300_000, b"b" * 300_000, b"c" * 200_000]
    total = sum(len(c) for c in chunks)
    fail_mid_flag = False
    verify_flags: list[bool] = []

    class _UpstreamSimSeparator:
        def download_file_if_not_exists(
            self, url: str, output_path: str, verify_checksum: bool = False
        ) -> None:
            verify_flags.append(verify_checksum)
            resp = _FakeResp(chunks, total=total, fail_mid=fail_mid_flag)
            total_bytes = int(resp.headers.get("content-length", 0))
            pbar = fake_upstream_mod.tqdm(total=total_bytes, unit="iB", unit_scale=True)
            partial = Path(f"{output_path}.{os.getpid()}.partial")
            try:
                with open(partial, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=8192):
                        pbar.update(len(chunk))
                        fh.write(chunk)
                pbar.close()
                os.replace(partial, output_path)
            finally:
                if partial.exists():
                    partial.unlink()

        def download_file_from_first_available(self, urls: list[str], output_path: str) -> None:
            last_exc: Exception | None = None
            for url in urls:
                try:
                    self.download_file_if_not_exists(url, output_path, verify_checksum=True)
                    return
                except RuntimeError as exc:
                    last_exc = exc
            raise RuntimeError(f"Failed to download {os.path.basename(output_path)}: {last_exc}")

    _UpstreamSimSeparator.download_file_if_not_exists.__module__ = "audio_separator.separator.separator"
    _UpstreamSimSeparator.download_file_from_first_available.__module__ = "audio_separator.separator.separator"

    sep = _UpstreamSimSeparator()
    install_download_progress_hook(
        sep,
        model_dir=model_dir,
        model_filename="UVR-MDX-NET-Inst_HQ_3.onnx",
        approx_size_mb=66,
        progress_cb=lambda msg, frac: progress_events.append((msg, frac)),
    )
    dst = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx"
    sep.download_file_from_first_available(["https://example.invalid/model.onnx"], str(dst))

    assert verify_flags == [True]
    assert not stale.exists()
    assert dst.is_file() and dst.stat().st_size == total
    assert not list(model_dir.glob("*.partial"))
    assert fake_upstream_mod.tqdm is _FakeTqdm
    assert any("首次使用正在下载模型（约 66 MB）" in m for m, _ in progress_events)
    assert any("(100%)" in m for m, _ in progress_events)

    # Verify worker progress propagation + readable error & .partial cleanup on failure
    dst.unlink()
    fail_mid_flag = True

    with pytest.raises(ModelDownloadError, match="首次下载 AI 模型失败") as exc_info:
        sep.download_file_from_first_available(["https://example.invalid/model.onnx"], str(dst))
    assert str(exc_info.value).count("首次下载 AI 模型失败") == 1
    assert not dst.exists()
    assert not list(model_dir.glob("*.partial"))
    assert fake_upstream_mod.tqdm is _FakeTqdm


def test_worker_emits_first_download_progress_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav_path = tmp_path / "in.wav"
    _write_test_wav(wav_path)
    monkeypatch.setenv("LISTENSCOPE_MODELS_DIR", str(tmp_path / "models"))

    seen_verify_checksum: list[bool] = []

    class _FakeSeparator:
        def __init__(self, **_kw) -> None:
            pass

        def download_file_if_not_exists(
            self, url: str, output_path: str, verify_checksum: bool = False
        ) -> None:
            seen_verify_checksum.append(verify_checksum)
            Path(output_path).write_bytes(b"weights")

        def download_file_from_first_available(self, urls: list[str], output_path: str) -> None:
            for url in urls:
                self.download_file_if_not_exists(url, output_path, verify_checksum=True)
                return

        def load_model(self, model_filename: str = "") -> None:
            self.download_file_from_first_available(
                ["https://example.invalid/UVR-MDX-NET-Inst_HQ_3.onnx"],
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
    assert seen_verify_checksum == [True]
    assert res.task_id == "dl_prog_job"


def test_demucs_direct_download_network_error_wraps_into_model_download_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = tmp_path / "models"
    monkeypatch.setenv("LISTENSCOPE_MODELS_DIR", str(model_dir))

    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
    fake_torch.hub = types.SimpleNamespace(set_dir=lambda _d: None)  # type: ignore[attr-defined]
    fake_demucs = types.ModuleType("demucs")
    fake_apply = types.ModuleType("demucs.apply")
    fake_apply.apply_model = lambda *_a, **_kw: None  # type: ignore[attr-defined]
    fake_pretrained = types.ModuleType("demucs.pretrained")

    def _fail_get_model(_name: str):
        raise urllib.error.URLError("timed out fetching checkpoint")

    fake_pretrained.get_model = _fail_get_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "demucs", fake_demucs)
    monkeypatch.setitem(sys.modules, "demucs.apply", fake_apply)
    monkeypatch.setitem(sys.modules, "demucs.pretrained", fake_pretrained)

    backend = DemucsSeparatorBackend(MODEL_REGISTRY["htdemucs_4stem"], use_gpu=False, output_dir=tmp_path / "out")
    with pytest.raises(ModelDownloadError, match="首次下载 AI 模型失败"):
        backend.load_model()


def test_download_messages_translate_cleanly_in_all_four_languages() -> None:
    translate_text = pytest.importorskip("core.i18n").translate_text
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


def test_real_audio_separator_download_hook_forwards_verify_checksum_and_preserves_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sep_mod = pytest.importorskip("audio_separator.separator")
    sep_impl_mod = pytest.importorskip("audio_separator.separator.separator")
    Separator = sep_mod.Separator

    sig = inspect.signature(Separator.download_file_if_not_exists)
    assert "verify_checksum" in sig.parameters
    assert sig.parameters["verify_checksum"].default is False

    monkeypatch.delenv("AUDIO_SEPARATOR_MODEL_DIR", raising=False)
    model_dir = tmp_path / "models"
    out_dir = tmp_path / "out"
    model_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)
    stale = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx.999.partial"
    stale.write_bytes(b"stale")

    sep = Separator(model_file_dir=str(model_dir), output_dir=str(out_dir), info_only=True)
    payload_a = b"A" * 300_000 + b"B" * 300_000 + b"C" * 200_000
    payload_b = b"D" * 256_000
    sep._model_checksums = {
        "UVR-MDX-NET-Inst_HQ_3.onnx": hashlib.sha256(payload_a).hexdigest(),
        "direct_verified.onnx": hashlib.sha256(payload_b).hexdigest(),
    }

    class _StreamResp:
        def __init__(self, data: bytes, status_code: int = 200) -> None:
            self.status_code = status_code
            self.headers = {"content-length": str(len(data))}
            self._data = data

        def iter_content(self, chunk_size: int = 8192):
            for i in range(0, len(self._data), chunk_size):
                yield self._data[i : i + chunk_size]

    request_urls: list[str] = []

    def _fake_get(url: str, **_kw):
        request_urls.append(url)
        if "direct_verified.onnx" in url:
            return _StreamResp(payload_b)
        return _StreamResp(payload_a)

    orig_tqdm = sep_impl_mod.tqdm
    monkeypatch.setattr(sep_impl_mod.requests, "get", _fake_get)

    progress_events: list[tuple[str, float | None]] = []
    install_download_progress_hook(
        sep,
        model_dir=model_dir,
        model_filename="UVR-MDX-NET-Inst_HQ_3.onnx",
        approx_size_mb=66,
        progress_cb=lambda msg, frac: progress_events.append((msg, frac)),
    )

    dst_a = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx"
    sep.download_file_from_first_available(
        ["https://mirror1.invalid/UVR-MDX-NET-Inst_HQ_3.onnx"],
        str(dst_a),
    )

    assert not stale.exists()
    assert dst_a.is_file() and dst_a.read_bytes() == payload_a
    assert not list(model_dir.glob("*.partial"))
    assert sep_impl_mod.tqdm is orig_tqdm
    assert any("首次使用正在下载模型（约 66 MB）" in m for m, _ in progress_events)
    assert any("(100%)" in m for m, _ in progress_events)

    dst_b = model_dir / "direct_verified.onnx"
    sep.download_file_if_not_exists(
        "https://mirror1.invalid/direct_verified.onnx",
        str(dst_b),
        verify_checksum=True,
    )
    assert dst_b.is_file() and dst_b.read_bytes() == payload_b

    # On initial download, upstream verifies checksum on the temp `.partial` before os.replace
    verified_paths = {entry[0] for entry in sep._verified_model_files}
    assert any(p.startswith(os.path.abspath(dst_a)) for p in verified_paths)
    assert any(p.startswith(os.path.abspath(dst_b)) for p in verified_paths)

    # Cached valid model path: re-running skips download with 0 network calls and 0 progress events
    progress_events.clear()
    request_urls.clear()
    sep.download_file_from_first_available(
        ["https://mirror1.invalid/UVR-MDX-NET-Inst_HQ_3.onnx"],
        str(dst_a),
    )
    sep.download_file_if_not_exists(
        "https://mirror1.invalid/direct_verified.onnx",
        str(dst_b),
        verify_checksum=True,
    )
    assert request_urls == []
    assert progress_events == []
    assert dst_a.read_bytes() == payload_a and dst_b.read_bytes() == payload_b
    cached_verified = {entry[0] for entry in sep._verified_model_files}
    assert os.path.abspath(dst_a) in cached_verified
    assert os.path.abspath(dst_b) in cached_verified


def test_real_audio_separator_download_hook_checksum_rejection_mirrors_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sep_mod = pytest.importorskip("audio_separator.separator")
    sep_impl_mod = pytest.importorskip("audio_separator.separator.separator")
    Separator = sep_mod.Separator

    monkeypatch.delenv("AUDIO_SEPARATOR_MODEL_DIR", raising=False)
    model_dir = tmp_path / "models"
    out_dir = tmp_path / "out"
    model_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)

    valid_bytes = b"V" * 400_000
    bad_bytes = b"X" * 400_000

    sep = Separator(model_file_dir=str(model_dir), output_dir=str(out_dir), info_only=True)
    sep._model_checksums = {
        "corrupt_dl.onnx": hashlib.sha256(valid_bytes).hexdigest(),
        "UVR-MDX-NET-Inst_HQ_3.onnx": hashlib.sha256(valid_bytes).hexdigest(),
    }

    class _StreamResp:
        def __init__(self, data: bytes, status_code: int = 200) -> None:
            self.status_code = status_code
            self.headers = {"content-length": str(len(data))}
            self._data = data

        def iter_content(self, chunk_size: int = 8192):
            for i in range(0, len(self._data), chunk_size):
                yield self._data[i : i + chunk_size]

    progress_events: list[tuple[str, float | None]] = []
    cancel_after_first = False

    def _progress_cb(msg: str, frac: float | None) -> None:
        progress_events.append((msg, frac))
        if cancel_after_first and "MB" in msg and len(progress_events) >= 2:
            raise InterruptedError("user cancelled")

    install_download_progress_hook(
        sep,
        model_dir=model_dir,
        model_filename="UVR-MDX-NET-Inst_HQ_3.onnx",
        approx_size_mb=66,
        progress_cb=_progress_cb,
    )

    # 1) Bad downloaded SHA-256 must be rejected by real upstream verification and leave no target/.partial
    monkeypatch.setattr(sep_impl_mod.requests, "get", lambda *_a, **_kw: _StreamResp(bad_bytes))
    bad_dl = model_dir / "corrupt_dl.onnx"
    with pytest.raises(ModelDownloadError, match="首次下载 AI 模型失败") as bad_exc:
        sep.download_file_if_not_exists("https://mirror1.invalid/corrupt_dl.onnx", str(bad_dl), verify_checksum=True)
    assert "checksum" in str(bad_exc.value).lower()
    assert not bad_dl.exists()
    assert not list(model_dir.glob("*.partial"))

    # 2) Corrupted cached file on disk + verify_checksum=True must delete bad cache and re-download validly
    progress_events.clear()
    primary = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx"
    primary.write_bytes(bad_bytes)

    def _mirror_fallback_get(url: str, **_kw):
        if "mirror1.invalid" in url:
            return _StreamResp(b"", status_code=503)
        return _StreamResp(valid_bytes, status_code=200)

    monkeypatch.setattr(sep_impl_mod.requests, "get", _mirror_fallback_get)
    sep.download_file_from_first_available(
        [
            "https://mirror1.invalid/UVR-MDX-NET-Inst_HQ_3.onnx",
            "https://mirror2.invalid/UVR-MDX-NET-Inst_HQ_3.onnx",
        ],
        str(primary),
    )
    assert primary.read_bytes() == valid_bytes
    assert any("(100%)" in m for m, _ in progress_events)
    assert not list(model_dir.glob("*.partial"))

    # 3) All mirrors fail -> single-wrapped ModelDownloadError & clean .partial
    primary.unlink()
    monkeypatch.setattr(sep_impl_mod.requests, "get", lambda *_a, **_kw: _StreamResp(b"", status_code=503))
    with pytest.raises(ModelDownloadError, match="首次下载 AI 模型失败") as multi_exc:
        sep.download_file_from_first_available(
            [
                "https://mirror1.invalid/UVR-MDX-NET-Inst_HQ_3.onnx",
                "https://mirror2.invalid/UVR-MDX-NET-Inst_HQ_3.onnx",
            ],
            str(primary),
        )
    assert str(multi_exc.value).count("首次下载 AI 模型失败") == 1
    assert not primary.exists()
    assert not list(model_dir.glob("*.partial"))

    # 4) Cancellation via progress_cb InterruptedError propagates unwrapped & cleans .partial
    cancel_after_first = True
    monkeypatch.setattr(sep_impl_mod.requests, "get", lambda *_a, **_kw: _StreamResp(valid_bytes, status_code=200))
    with pytest.raises(InterruptedError):
        sep.download_file_from_first_available(
            ["https://mirror2.invalid/UVR-MDX-NET-Inst_HQ_3.onnx"],
            str(primary),
        )
    assert not primary.exists()
    assert not list(model_dir.glob("*.partial"))


def test_real_audio_separator_backend_init_kwargs_match_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sep_mod = pytest.importorskip("audio_separator.separator")
    Separator = sep_mod.Separator
    sig_params = set(inspect.signature(Separator.__init__).parameters) - {"self"}

    assert {
        "output_dir",
        "output_format",
        "use_soundfile",
        "use_autocast",
        "model_file_dir",
        "mdx_params",
        "mdxc_params",
        "demucs_params",
        "sample_rate",
        "normalization_threshold",
        "amplification_threshold",
        "use_directml",
    }.issubset(sig_params)

    monkeypatch.delenv("AUDIO_SEPARATOR_MODEL_DIR", raising=False)
    monkeypatch.setenv("LISTENSCOPE_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(Separator, "setup_accelerated_inferencing_device", lambda self: None)
    monkeypatch.setattr(Separator, "load_model", lambda self, model_filename="": None)

    mdx = MDXSeparatorBackend(MODEL_REGISTRY["mdx_low_vram_2stem"], use_gpu=False, output_dir=tmp_path / "out_mdx")
    mdx.load_model()
    assert Path(mdx._separator.model_file_dir).resolve() == (tmp_path / "models").resolve()
    assert getattr(mdx._separator.download_file_if_not_exists, "_listenscope_download_hook", False) is True
    assert getattr(mdx._separator.download_file_from_first_available, "_listenscope_download_hook", False) is True

    monkeypatch.setitem(sys.modules, "torch", None)
    demucs = DemucsSeparatorBackend(MODEL_REGISTRY["htdemucs_4stem"], use_gpu=False, output_dir=tmp_path / "out_dem")
    demucs.load_model()
    assert Path(demucs._separator.model_file_dir).resolve() == (tmp_path / "models").resolve()
    assert getattr(demucs._separator.download_file_if_not_exists, "_listenscope_download_hook", False) is True


def test_download_hook_forwards_verify_checksum_and_future_kwargs_contract(
    tmp_path: Path,
) -> None:
    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True)
    recorded_calls: list[dict[str, object]] = []

    class _RealShapeSeparator:
        def download_file_if_not_exists(
            self,
            url: str,
            output_path: str,
            verify_checksum: bool = False,
            **extra,
        ) -> None:
            recorded_calls.append(
                {
                    "url": url,
                    "output_path": output_path,
                    "verify_checksum": verify_checksum,
                    "extra": dict(extra),
                }
            )
            Path(output_path).write_bytes(b"ok")

        def download_file_from_first_available(self, urls: list[str], output_path: str) -> None:
            for url in urls:
                self.download_file_if_not_exists(url, output_path, verify_checksum=True)
                return

    sep = _RealShapeSeparator()
    events: list[tuple[str, float | None]] = []
    install_download_progress_hook(
        sep,
        model_dir=model_dir,
        model_filename="UVR-MDX-NET-Inst_HQ_3.onnx",
        approx_size_mb=66,
        progress_cb=lambda msg, frac: events.append((msg, frac)),
    )

    dst_a = model_dir / "UVR-MDX-NET-Inst_HQ_3.onnx"
    sep.download_file_from_first_available(["https://example.invalid/m.onnx"], str(dst_a))

    dst_b = model_dir / "other.onnx"
    sep.download_file_if_not_exists(
        "https://example.invalid/other.onnx",
        str(dst_b),
        verify_checksum=True,
        custom_future_flag="v2",
    )

    assert len(recorded_calls) == 2
    assert recorded_calls[0]["verify_checksum"] is True
    assert recorded_calls[1]["verify_checksum"] is True
    assert recorded_calls[1]["extra"] == {"custom_future_flag": "v2"}
    assert dst_a.read_bytes() == b"ok" and dst_b.read_bytes() == b"ok"
