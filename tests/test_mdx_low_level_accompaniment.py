"""Tests for Issue #160: 2-Stem MDX low-level silent/attenuated accompaniment bug."""

from __future__ import annotations

import logging
from pathlib import Path
import types
import wave

import numpy as np
import pytest
import soundfile as sf

from ai.models import MODEL_REGISTRY
from ai.resource_guard import stream_chunked_separation
from separation.mdx_backend import MDXSeparatorBackend

SR = 48000


def _spec_normalize(wave_arr: np.ndarray, max_peak: float = 1.0, min_peak: float | None = 0.0) -> np.ndarray:
    """Exact replica of ``audio_separator.separator.uvr_lib_v5.spec_utils.normalize``."""
    arr = np.asarray(wave_arr, dtype=np.float32)
    if arr.size == 0:
        return arr
    maxv = float(np.abs(arr).max())
    if maxv > max_peak:
        arr *= max_peak / maxv
    elif min_peak is not None and 0.0 < maxv < min_peak:
        arr /= maxv
        arr *= min_peak
    return arr


def _linear_inst_demix(mix_ch_first: np.ndarray, sample_rate: int, cutoff_hz: float = 385.0) -> np.ndarray:
    """Linear ideal low-band extractor modeling UVR-MDX-NET-Inst_HQ_3 primary stem (Instrumental)."""
    n_frames = mix_ch_first.shape[-1]
    if n_frames == 0:
        return mix_ch_first.copy()
    freqs = np.fft.rfftfreq(n_frames, d=1.0 / float(sample_rate))
    mask = (freqs < cutoff_hz).astype(np.float32)
    spec = np.fft.rfft(mix_ch_first, axis=-1)
    return np.fft.irfft(spec * mask[None, :], n=n_frames, axis=-1).astype(np.float32)


def _make_synthetic_vocal_accompaniment_mix(
    duration_sec: float = 10.0,
    sr: int = SR,
    target_peak_dbfs: float = -46.07,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate stereo (N, 2) mix with clear vocals (440/880 Hz) & accompaniment (165/220/330 Hz)."""
    n_frames = int(round(duration_sec * sr))
    t = np.arange(n_frames, dtype=np.float64) / float(sr)

    vocals_mono = 0.70 * np.sin(2.0 * np.pi * 440.0 * t) + 0.30 * np.sin(2.0 * np.pi * 880.0 * t)
    inst_mono = (
        0.40 * np.sin(2.0 * np.pi * 165.0 * t)
        + 0.35 * np.sin(2.0 * np.pi * 220.0 * t)
        + 0.25 * np.sin(2.0 * np.pi * 330.0 * t)
    )
    vocals_raw = np.stack([vocals_mono * 0.70, vocals_mono * 0.65], axis=1)
    inst_raw = np.stack([inst_mono * 0.50, inst_mono * 0.55], axis=1)
    mix_raw = vocals_raw + inst_raw

    raw_peak = float(np.max(np.abs(mix_raw)))
    target_peak = 10.0 ** (float(target_peak_dbfs) / 20.0)
    scale = target_peak / raw_peak if raw_peak > 0.0 else 0.0

    mix = (mix_raw * scale).astype(np.float32)
    vocals_gt = (vocals_raw * scale).astype(np.float32)
    inst_gt = (inst_raw * scale).astype(np.float32)
    return mix, vocals_gt, inst_gt


def _write_pcm16_wav_file(path: Path, pcm_f32: np.ndarray, sr: int = SR) -> None:
    i16 = np.rint(np.clip(pcm_f32, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(i16.shape[1])
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(i16.tobytes())


def _read_pcm16_int_samples(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype=np.int16).reshape(-1, ch)


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(arr.astype(np.float64))))) if arr.size else 0.0


def _dominant_hz(mono: np.ndarray, sr: int = SR) -> float:
    if mono.size == 0 or float(np.max(np.abs(mono))) == 0.0:
        return 0.0
    win = np.hanning(len(mono))
    spec = np.abs(np.fft.rfft(mono.astype(np.float64) * win))
    freqs = np.fft.rfftfreq(len(mono), 1.0 / float(sr))
    return float(freqs[int(np.argmax(spec))])


class _AudioSeparator048MdxSim:
    """Faithful behavioral simulator for ``audio-separator`` ``MDXSeparator`` (v0.48.0 & PR #319).

    Simulates ``UVR-MDX-NET-Inst_HQ_3.onnx`` where primary stem is ``Instrumental``
    and secondary stem is ``Vocals = (-primary * compensate) + mix``.
    """

    def __init__(
        self,
        out_dir: Path,
        *,
        normalization_threshold: float = 1.0,
        amplification_threshold: float = 0.0,
        compensate: float = 1.0,
        patched: bool = False,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.normalization_threshold = float(normalization_threshold)
        self.amplification_threshold = float(amplification_threshold)
        self.compensate = float(compensate)
        self.patched = bool(patched)
        self.last_input_subtype: str = ""
        self.last_input_peak: float = 0.0
        self.last_input_frames: int = 0

    def separate(self, audio_file_path: str, custom_output_names: dict[str, str] | None = None) -> list[str]:
        info = sf.info(audio_file_path)
        self.last_input_subtype = str(info.subtype)
        data, sr = sf.read(audio_file_path, dtype="float32", always_2d=True)
        mix = data.T.copy()  # (channels, samples)
        self.last_input_frames = int(data.shape[0])

        peak_in = float(np.abs(mix).max()) if mix.size else 0.0
        self.last_input_peak = peak_in

        if self.patched:
            mix_norm = _spec_normalize(
                mix.copy(),
                max_peak=self.normalization_threshold,
                min_peak=self.amplification_threshold,
            )
            peak_after = float(np.abs(mix_norm).max()) if mix_norm.size else 0.0
            gain = (peak_after / peak_in) if peak_in > 0.0 else 1.0
            primary = (_linear_inst_demix(mix_norm, sr) / gain).T
            secondary = (-primary * self.compensate) + mix.T
        else:
            # Exact audio-separator 0.48.0 mdx_separator.py L168-195 bug (upstream #318):
            # spec_utils.normalize(max_peak=1.0, min_peak=0.0) is a no-op for 0 < peak <= 1.0,
            # yet demix(mix) is still multiplied by peak!
            mix = _spec_normalize(
                mix,
                max_peak=self.normalization_threshold,
                min_peak=self.amplification_threshold,
            )
            source = _linear_inst_demix(mix, sr) * peak_in
            primary = source.T
            secondary = (-primary * self.compensate) + mix.T

        primary_out = _spec_normalize(
            primary.copy(),
            max_peak=self.normalization_threshold,
            min_peak=self.amplification_threshold,
        )
        secondary_out = _spec_normalize(
            secondary.copy(),
            max_peak=self.normalization_threshold,
            min_peak=self.amplification_threshold,
        )

        # Match CommonSeparator.write_audio_soundfile subtype selection
        if "FLOAT" in self.last_input_subtype or "32" in self.last_input_subtype:
            out_subtype = "FLOAT"
        else:
            out_subtype = "PCM_16"

        out_names = custom_output_names or {}
        inst_name = f"{out_names.get('Instrumental', 'stem_instrumental')}.wav"
        voc_name = f"{out_names.get('Vocals', 'stem_vocals')}.wav"
        inst_path = self.out_dir / inst_name
        voc_path = self.out_dir / voc_name
        self.out_dir.mkdir(parents=True, exist_ok=True)
        sf.write(str(inst_path), primary_out, sr, subtype=out_subtype)
        sf.write(str(voc_path), secondary_out, sr, subtype=out_subtype)
        return [str(voc_path), str(inst_path)]


def _make_backend(tmp_path: Path, **sim_kwargs: object) -> tuple[MDXSeparatorBackend, _AudioSeparator048MdxSim]:
    spec = MODEL_REGISTRY["mdx_low_vram_2stem"]
    work_dir = tmp_path / "mdx_work"
    out_dir = work_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    sim = _AudioSeparator048MdxSim(out_dir, **sim_kwargs)  # type: ignore[arg-type]
    backend = MDXSeparatorBackend(spec, output_dir=tmp_path, use_gpu=False)
    backend._tmp_root = types.SimpleNamespace(name=str(work_dir))  # type: ignore[assignment]
    backend._loaded = True
    backend._separator = sim
    return backend, sim


def test_mdx_2stem_low_level_minus46dbfs_accompaniment_not_silent(tmp_path: Path) -> None:
    """Reproduces the -46.07 dBFS real-machine report across full 10s chunked separation."""
    mix, vocals_gt, inst_gt = _make_synthetic_vocal_accompaniment_mix(
        duration_sec=10.0,
        sr=SR,
        target_peak_dbfs=-46.07,
    )
    in_wav = tmp_path / "quiet_mix.wav"
    out_dir = tmp_path / "stems"
    _write_pcm16_wav_file(in_wav, mix, SR)

    backend, _ = _make_backend(tmp_path, patched=False)
    result = stream_chunked_separation(
        in_wav,
        out_dir,
        ("vocals", "instrumental"),
        backend.separate_chunk,
        chunk_seconds=6.0,
        overlap_seconds=1.0,
    )

    voc_i16 = _read_pcm16_int_samples(Path(result["vocals"]))
    inst_i16 = _read_pcm16_int_samples(Path(result["instrumental"]))
    assert voc_i16.shape == (SR * 10, 2)
    assert inst_i16.shape == (SR * 10, 2)

    voc_nonzero = int(np.count_nonzero(voc_i16))
    inst_nonzero = int(np.count_nonzero(inst_i16))
    assert voc_nonzero > 500_000
    assert inst_nonzero > 500_000, f"Accompaniment became near-silent ({inst_nonzero}/960000 non-zero samples)"

    inst_f32 = inst_i16.astype(np.float32) / 32767.0
    voc_f32 = voc_i16.astype(np.float32) / 32767.0
    assert 0.80 * _rms(inst_gt) <= _rms(inst_f32) <= 1.25 * _rms(inst_gt)
    assert 0.80 * _rms(vocals_gt) <= _rms(voc_f32) <= 1.25 * _rms(vocals_gt)
    assert 140.0 <= _dominant_hz(inst_f32[:, 0]) <= 360.0
    assert 410.0 <= _dominant_hz(voc_f32[:, 0]) <= 920.0


def test_mdx_2stem_normal_level_minus20dbfs_preserves_accompaniment_and_loudness(tmp_path: Path) -> None:
    """Verifies known -20 dBFS mix keeps exact stem loudness and clean vocal/accompaniment isolation."""
    mix, vocals_gt, inst_gt = _make_synthetic_vocal_accompaniment_mix(
        duration_sec=2.0,
        sr=SR,
        target_peak_dbfs=-20.0,
    )
    backend, _ = _make_backend(tmp_path, patched=False)
    stems = backend.separate_chunk(mix, SR)

    voc = stems["vocals"]
    inst = stems["instrumental"]
    assert 0.85 * _rms(inst_gt) <= _rms(inst) <= 1.15 * _rms(inst_gt)
    assert 0.85 * _rms(vocals_gt) <= _rms(voc) <= 1.15 * _rms(vocals_gt)
    # No attenuated accompaniment leaking into vocals
    voc_err = _rms(voc - vocals_gt)
    assert voc_err <= 0.15 * _rms(inst_gt), f"Excess vocal residual error {voc_err:.6f} due to missing accompaniment subtraction"


def test_mdx_2stem_cross_chunk_loudness_continuity_e1(tmp_path: Path) -> None:
    """E1 invariance: constant -50 dBFS accompaniment stays steady across -46 -> -20 dBFS vocal chunks."""
    dur = 4.0
    n_frames = int(dur * SR)
    t = np.arange(n_frames, dtype=np.float64) / float(SR)

    inst_mono = (
        0.40 * np.sin(2.0 * np.pi * 165.0 * t)
        + 0.35 * np.sin(2.0 * np.pi * 220.0 * t)
        + 0.25 * np.sin(2.0 * np.pi * 330.0 * t)
    )
    inst_unit = np.stack([inst_mono * 0.90, inst_mono], axis=1)
    inst_gt = (inst_unit / float(np.max(np.abs(inst_unit))) * (10.0 ** (-50.0 / 20.0))).astype(np.float32)

    voc_unit = np.stack(
        [
            0.70 * np.sin(2.0 * np.pi * 440.0 * t) + 0.30 * np.sin(2.0 * np.pi * 880.0 * t),
            0.65 * np.sin(2.0 * np.pi * 440.0 * t) + 0.30 * np.sin(2.0 * np.pi * 880.0 * t),
        ],
        axis=1,
    )
    voc_unit /= float(np.max(np.abs(voc_unit)))
    voc_env = np.where(t < 2.0, 10.0 ** (-47.0 / 20.0), 10.0 ** (-20.0 / 20.0))[:, None]
    vocals_gt = (voc_unit * voc_env).astype(np.float32)

    mix = vocals_gt + inst_gt
    in_wav = tmp_path / "dynamic_vocals_steady_inst.wav"
    out_dir = tmp_path / "stems"
    sf.write(str(in_wav), mix, SR, subtype="FLOAT")

    backend, _ = _make_backend(tmp_path, patched=False)
    result = stream_chunked_separation(
        in_wav,
        out_dir,
        ("vocals", "instrumental"),
        backend.separate_chunk,
        chunk_seconds=2.0,
        overlap_seconds=0.5,
    )

    inst_i16 = _read_pcm16_int_samples(Path(result["instrumental"]))
    inst_out = inst_i16.astype(np.float32) / 32767.0
    rms_first = _rms(inst_out[int(0.2 * SR) : int(1.8 * SR)])
    rms_second = _rms(inst_out[int(2.2 * SR) : int(3.8 * SR)])
    expected_rms = _rms(inst_gt[int(0.2 * SR) : int(1.8 * SR)])

    assert 0.85 * expected_rms <= rms_first <= 1.15 * expected_rms
    assert 0.85 * expected_rms <= rms_second <= 1.15 * expected_rms
    assert 0.90 <= (rms_second / max(rms_first, 1e-12)) <= 1.10


@pytest.mark.parametrize("target_peak_dbfs", [-46.07, -20.0, -3.0])
def test_mdx_2stem_compatible_with_patched_audio_separator_pr319(
    tmp_path: Path, target_peak_dbfs: float
) -> None:
    """Unit-peak gain staging also produces exact loudness against patched audio-separator (PR #319)."""
    mix, vocals_gt, inst_gt = _make_synthetic_vocal_accompaniment_mix(
        duration_sec=2.0,
        sr=SR,
        target_peak_dbfs=target_peak_dbfs,
    )
    backend, _ = _make_backend(tmp_path, patched=True)
    stems = backend.separate_chunk(mix, SR)

    assert 0.85 * _rms(inst_gt) <= _rms(stems["instrumental"]) <= 1.15 * _rms(inst_gt)
    assert 0.85 * _rms(vocals_gt) <= _rms(stems["vocals"]) <= 1.15 * _rms(vocals_gt)


def test_mdx_2stem_true_digital_silence_stays_zero_without_nan(tmp_path: Path) -> None:
    """Digital silence and sub--120 dBFS noise must stay finite and un-amplified."""
    n_frames = 4800
    backend, _ = _make_backend(tmp_path, patched=False)

    zeros = np.zeros((n_frames, 2), dtype=np.float32)
    stems_zero = backend.separate_chunk(zeros, SR)
    for stem_name in ("vocals", "instrumental"):
        arr = stems_zero[stem_name]
        assert arr.shape == (n_frames, 2)
        assert np.all(np.isfinite(arr))
        assert float(np.max(np.abs(arr))) == 0.0

    tiny = np.full((n_frames, 2), 1e-8, dtype=np.float32)
    stems_tiny = backend.separate_chunk(tiny, SR)
    for stem_name in ("vocals", "instrumental"):
        arr = stems_tiny[stem_name]
        assert arr.shape == (n_frames, 2)
        assert np.all(np.isfinite(arr))
        assert float(np.max(np.abs(arr))) < 1e-5


def test_mdx_2stem_writes_float32_temp_wav_and_falls_back_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Temp WAV uses FLOAT subtype when soundfile works, and falls back to PCM16 cleanly on error."""
    mix, vocals_gt, inst_gt = _make_synthetic_vocal_accompaniment_mix(
        duration_sec=1.0,
        sr=SR,
        target_peak_dbfs=-20.0,
    )
    backend, sim = _make_backend(tmp_path, patched=False)
    backend.separate_chunk(mix, SR)
    assert sim.last_input_subtype == "FLOAT"
    assert abs(sim.last_input_peak - 1.0) < 1e-5

    orig_sf_write = sf.write

    def _fail_sf_write(path: object, *args: object, **kwargs: object) -> object:
        if Path(str(path)).name == "chunk_in.wav":
            raise OSError("simulated sf write failure")
        return orig_sf_write(path, *args, **kwargs)

    monkeypatch.setattr(sf, "write", _fail_sf_write)
    with caplog.at_level(logging.DEBUG, logger="separation.mdx_backend"):
        stems = backend.separate_chunk(mix, SR)

    assert sim.last_input_subtype == "PCM_16"
    assert sim.last_input_peak > 0.999
    assert 0.85 * _rms(inst_gt) <= _rms(stems["instrumental"]) <= 1.15 * _rms(inst_gt)
    assert 0.85 * _rms(vocals_gt) <= _rms(stems["vocals"]) <= 1.15 * _rms(vocals_gt)
    assert any("soundfile FLOAT WAV write unavailable" in rec.message for rec in caplog.records)
