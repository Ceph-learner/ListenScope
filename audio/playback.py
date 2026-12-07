"""History A/B loop playback (from FixedRingBuffer) and synchronized multi-stem mixer."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from math import gcd
from operator import index
from pathlib import Path
import threading
from typing import Any, Optional
import wave

import numpy as np

from core.config import AudioConfig

from .metronome import PracticeMetronome
from .pcm_utils import decode_wave_bytes, normalize_to_canonical_pcm
from .ring_buffer import FixedRingBuffer, atomic_pcm16_wav
# Default pitch-preserving stretch: WSOLA (`StreamingTimeStretcher`). Alternate offline engine:
# `audio.phase_vocoder.phase_locked_stretch` (not wired into live playback).
from .time_stretch import StreamingTimeStretcher

logger = logging.getLogger(__name__)

BASS_MONITOR_BOOST_DB = 12

AB_PAUSE_PLAYER_HINT = "建议暂停原播放器（如 QQ 音乐），避免与 ListenScope A/B 回放重音叠加。"


@dataclass
class StemTrackState:
    name: str
    path: Path
    duration_sec: float
    total_frames: int       # Total frames aligned to StemMixerEngine.sample_rate
    sample_rate: int        # Native source WAV sample rate
    channels: int
    muted: bool = False
    solo: bool = False
    volume: float = 1.0
    native_total_frames: int = 0


class _StemHandle:
    """Streaming reader over `soundfile.SoundFile` (with stdlib `wave` fallback)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.sf_handle: Any = None
        self.wf_handle: Any = None
        try:
            import soundfile as sf  # type: ignore[import-untyped]

            handle = sf.SoundFile(str(path), "r")
            self.sf_handle = handle
            self.sample_rate = int(handle.samplerate)
            self.channels = int(handle.channels)
            self.total_frames = int(handle.frames)
        except Exception:
            wf = wave.open(str(path), "rb")
            self.wf_handle = wf
            self.sample_rate = int(wf.getframerate())
            self.channels = int(wf.getnchannels())
            self.total_frames = int(wf.getnframes())

    def read_frames_f32(self, start_frame: int, num_frames: int) -> np.ndarray:
        if start_frame < 0:
            start_frame = 0
        if start_frame >= self.total_frames or num_frames <= 0:
            return np.empty((0, max(1, self.channels)), dtype=np.float32)

        take = min(num_frames, self.total_frames - start_frame)
        if self.sf_handle is not None:
            self.sf_handle.seek(start_frame)
            data = np.asarray(self.sf_handle.read(take, dtype="float32", always_2d=True), dtype=np.float32)
            if data.ndim == 1:
                data = data.reshape(-1, 1)
            if data.size > 0 and not np.all(np.isfinite(data)):
                data = np.nan_to_num(data, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32, copy=False)
            return data

        assert self.wf_handle is not None
        self.wf_handle.setpos(start_frame)
        raw = self.wf_handle.readframes(take)
        sw = int(self.wf_handle.getsampwidth())
        ch = max(1, self.channels)
        try:
            return decode_wave_bytes(raw, sw, ch)
        except ValueError:
            return np.empty((0, ch), dtype=np.float32)

    def close(self) -> None:
        for h in (self.sf_handle, self.wf_handle):
            if h is not None:
                try:
                    h.close()
                except Exception:
                    pass  # intentional cleanup: close stem file handle
        self.sf_handle = None
        self.wf_handle = None


class HistoryABPlayer:
    """Sample-accurate A/B loop player reading directly from ListenScope's 120s FixedRingBuffer."""

    def __init__(
        self,
        ring_buffer: FixedRingBuffer,
        *,
        audio_config: Optional[AudioConfig] = None,
        metronome: Optional[PracticeMetronome] = None,
    ) -> None:
        self.ring_buffer = ring_buffer
        self.audio_config = audio_config or ring_buffer.audio_config
        self.metronome = metronome
        self._lock = threading.RLock()
        self._closing = threading.Event()

        self._a_frame: int = 0
        self._b_frame: int = 0
        self._range_generation = ring_buffer.frame_state()[2]
        self._cursor_frame: int = 0
        self._loop_enabled: bool = True
        self._speed: float = 1.0
        self._is_playing: bool = False
        self._loop_completion_pending: int = 0
        self._stream: Any = None
        self._stretcher = StreamingTimeStretcher(
            sample_rate=self.audio_config.sample_rate,
            channels=self.audio_config.channels,
        )

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._is_playing

    @property
    def last_output_error(self) -> Optional[str]:
        with self._lock:
            return self._last_output_error

    @property
    def loop_enabled(self) -> bool:
        with self._lock:
            return self._loop_enabled

    @property
    def speed(self) -> float:
        with self._lock:
            return self._speed

    @property
    def loop_range(self) -> tuple[int, int]:
        with self._lock:
            return self._a_frame, self._b_frame

    @property
    def range_generation(self) -> int:
        with self._lock:
            return self._range_generation

    @property
    def position_frame(self) -> int:
        with self._lock:
            return self._cursor_frame

    @property
    def position_ago_sec(self) -> float:
        with self._lock:
            newest = self.ring_buffer.total_written_frames
            sr = float(max(1, self.ring_buffer.sample_rate))
            return max(0.0, (newest - self._cursor_frame) / sr)

    def select_recent_seconds(self, seconds: float) -> tuple[int, int]:
        """Select the latest N seconds currently retained in the 120s ring buffer."""
        sr = self.ring_buffer.sample_rate
        oldest, newest, generation = self.ring_buffer.frame_state()
        req = max(1, int(round(seconds * sr)))
        a = max(oldest, newest - req)
        b = newest
        with self._lock:
            self._set_range_locked(a, b, generation)
        return a, b

    def set_ab_range(self, a_frame: int, b_frame: int) -> tuple[int, int]:
        oldest, newest, generation = self.ring_buffer.frame_state()
        a = max(oldest, min(int(a_frame), newest))
        b = max(a, min(int(b_frame), newest))
        with self._lock:
            self._set_range_locked(a, b, generation)
        return a, b

    def snap_ab_to_zero(self) -> tuple[int, int, int, int, int]:
        with self._lock:
            if self._is_playing:
                raise ValueError("请先停止 A/B 播放，再微调边界。")
            a, b = self._a_frame, self._b_frame
            if b <= a:
                raise ValueError("请先在历史波形上设定 A/B 区间。")
            snapped_a, snapped_b, newest = self.ring_buffer.snap_ab_to_zero(a, b, self._range_generation)
            if (snapped_a, snapped_b) != (a, b):
                self._set_range_locked(snapped_a, snapped_b, self._range_generation)
            return snapped_a, snapped_b, newest, snapped_a - a, snapped_b - b

    def _set_range_locked(self, a: int, b: int, generation: int) -> None:
        self._a_frame = a
        self._b_frame = b
        self._range_generation = generation
        self._cursor_frame = a
        self._stretcher.reset(0.0)
        if self.metronome is not None:
            self.metronome.cancel_count_in()
            if self.metronome.overlay_enabled:
                self.metronome.reset_phase()

    def set_loop(self, enabled: bool) -> None:
        with self._lock:
            self._loop_enabled = bool(enabled)

    def drain_loop_completions(self) -> int:
        with self._lock:
            n = int(self._loop_completion_pending)
            self._loop_completion_pending = 0
            return n

    def _register_loop_completion_locked(self) -> None:
        if self._loop_enabled and self._is_playing:
            self._loop_completion_pending += 1

    def set_speed(self, speed: float) -> float:
        clamped = max(0.25, min(1.5, float(speed)))
        with self._lock:
            if abs(clamped - self._speed) > 1e-4:
                self._speed = clamped
                rel = max(0, self._cursor_frame - self._a_frame)
                self._stretcher.reset(float(rel))
            return self._speed

    def seek(self, abs_frame: int) -> None:
        with self._lock:
            self._cursor_frame = max(self._a_frame, min(int(abs_frame), self._b_frame))
            self._stretcher.reset(float(max(0, self._cursor_frame - self._a_frame)))
            if self.metronome is not None:
                self.metronome.cancel_count_in()
                if self.metronome.overlay_enabled:
                    self.metronome.reset_phase()

    def start_playback(self, *, open_audio_device: bool = True, require_device: bool = False) -> str:
        """Start A/B playback and return user-facing QQ Music pause reminder."""
        hint = AB_PAUSE_PLAYER_HINT
        with self._lock:
            oldest, newest, generation = self.ring_buffer.frame_state()
            if self._b_frame <= self._a_frame:
                raise ValueError("请先在 120s 历史时间轴选择有效的 A/B 片段。")
            if generation != self._range_generation:
                raise ValueError("音频历史已重置，请重新选择 A/B 区间。")
            if self._b_frame <= oldest:
                raise ValueError("所选 A/B 片段已滚出最近 120s 环形缓冲，请重新选择区间。")
            if self._b_frame > newest:
                raise ValueError("A/B 选区结束位置超出了当前历史音频，请重新选择区间。")
            effective_a = max(oldest, self._a_frame)
            if not self._is_playing and not self.ring_buffer.range_has_audio(effective_a, self._b_frame, generation):
                hint = "当前 A/B 选区的原始音频是静音。可拖动 A/B 边界，或重新选择有波形的片段。"
            if self._cursor_frame < effective_a or self._cursor_frame >= self._b_frame:
                self._cursor_frame = effective_a
                self._stretcher.reset(0.0)
            self._is_playing = True
            if self.metronome is not None:
                if self.metronome.count_in_enabled:
                    self.metronome.begin_count_in(rate_scale=self._speed)
                elif self.metronome.overlay_enabled:
                    self.metronome.reset_phase()

        if open_audio_device:
            self._ensure_output_stream(require_device=require_device)
        return hint

    def pause(self) -> None:
        with self._lock:
            self._is_playing = False
            self._stretcher.reset(float(max(0, self._cursor_frame - self._a_frame)))
            if self.metronome is not None:
                self.metronome.cancel_count_in()
        self._close_output_stream()

    def stop(self) -> None:
        self._closing.set()
        with self._lock:
            self._is_playing = False
            self._cursor_frame = self._a_frame
            self._stretcher.reset(0.0)
            if self.metronome is not None:
                self.metronome.cancel_count_in()
        self._close_output_stream()

    def close_if_finished(self) -> None:
        """Close idle sounddevice stream cleanly from a non-callback thread after one-shot ends."""
        with self._lock:
            should_close = (not self._is_playing) and (self._stream is not None)
        if should_close:
            self._close_output_stream()

    def export_ab_practice_wav_streaming(
        self,
        out_path: Path | str,
        start_abs_frame: int,
        end_abs_frame: int,
        *,
        speed: float = 1.0,
        include_metronome: bool = False,
        bpm: float = 120.0,
        beats_per_bar: int = 4,
        metronome_volume: float = 0.7,
        chunk_frames: int = 8192,
    ) -> tuple[Path, float]:
        """Export A/B excerpt in small chunks with optional WSOLA speed stretch & metronome overlay."""
        chunk_frames = index(chunk_frames)
        if chunk_frames <= 0:
            raise ValueError("chunk_frames must be positive")
        chunk_frames = min(chunk_frames, self.ring_buffer.sample_rate)
        eff_speed = max(0.25, min(1.5, float(speed)))
        if abs(eff_speed - 1.0) < 1e-3 and not include_metronome:
            return self.ring_buffer.export_wav_streaming(
                out_path, start_abs_frame, end_abs_frame, chunk_frames=chunk_frames
            )

        path = Path(out_path)
        sr = self.ring_buffer.sample_rate
        ch = self.ring_buffer.channels
        a, b, read = self.ring_buffer.prepare_export(start_abs_frame, end_abs_frame)
        span = b - a

        stretcher = StreamingTimeStretcher(sample_rate=sr, channels=ch)
        local_met: Optional[PracticeMetronome] = None
        if include_metronome:
            local_met = PracticeMetronome(sample_rate=sr, channels=ch)
            local_met.set_bpm(bpm)
            local_met.set_beats_per_bar(beats_per_bar)
            local_met.set_volume(metronome_volume)
            local_met.set_overlay_enabled(True)
            local_met.reset_phase()

        def _read_ab_rel(rel_start: int, count: int) -> np.ndarray:
            s_abs = a + max(0, int(rel_start))
            e_abs = min(b, s_abs + max(0, int(count)))
            if e_abs <= s_abs:
                return np.empty((0, ch), dtype=np.float32)
            return read(s_abs, e_abs)

        written_frames = 0
        with atomic_pcm16_wav(path, sr, ch) as wf:
            if abs(eff_speed - 1.0) >= 1e-3:
                expected_out_frames = max(1, int(round(span / eff_speed)))
                rel_cursor = 0
                while written_frames < expected_out_frames:
                    blk, _new_rel, hit_eof = stretcher.render_block(
                        chunk_frames,
                        speed=eff_speed,
                        span_frames=span,
                        rel_cursor=rel_cursor,
                        loop_enabled=False,
                        read_rel_fn=_read_ab_rel,
                    )
                    take = min(int(blk.shape[0]), expected_out_frames - written_frames)
                    if take > 0:
                        out_blk = blk[:take].copy()
                        if local_met is not None:
                            local_met.overlay_into(out_blk, rate_scale=eff_speed)
                        i16 = (np.clip(out_blk, -1.0, 1.0) * 32767.0).astype("<i2")
                        wf.writeframesraw(i16.tobytes())
                        written_frames += take
                    if hit_eof:
                        break
                    rel_cursor = _new_rel
            else:
                cursor = a
                while cursor < b:
                    stop = min(b, cursor + chunk_frames)
                    chunk = read(cursor, stop)
                    out_blk = chunk.copy()
                    if local_met is not None:
                        local_met.overlay_into(out_blk, rate_scale=1.0)
                    i16 = (np.clip(out_blk, -1.0, 1.0) * 32767.0).astype("<i2")
                    wf.writeframesraw(i16.tobytes())
                    written_frames += int(out_blk.shape[0])
                    cursor = stop

        return path, written_frames / float(sr)

    def render_block(self, num_frames: int) -> np.ndarray:
        """Pull exact PCM block of shape (num_frames, 2) float32 with optional pitch-preserved speed & A/B wrap."""
        out = np.zeros((num_frames, self.audio_config.channels), dtype=np.float32)
        did_render = False
        rendered_frames = 0
        music_offset = 0
        speed_snapshot = 1.0
        with self._lock:
            if not self._is_playing or self._b_frame <= self._a_frame:
                return out

            oldest, _, generation = self.ring_buffer.frame_state()
            if generation != self._range_generation:
                self._is_playing = False
                return out
            a = max(oldest, self._a_frame)
            b = self._b_frame
            if b <= a:
                self._is_playing = False
                return out

            speed_snapshot = self._speed
            rem_frames = num_frames
            if self.metronome is not None and self.metronome.is_counting_in:
                ci_block, ci_n = self.metronome.consume_count_in_block(rem_frames, rate_scale=speed_snapshot)
                if ci_n > 0:
                    if ci_block.shape[1] >= self.audio_config.channels:
                        out[:ci_n] = ci_block[:, : self.audio_config.channels]
                    else:
                        out[:ci_n] = np.repeat(ci_block[:, :1], self.audio_config.channels, axis=1)
                    music_offset = ci_n
                    rem_frames -= ci_n
            if rem_frames <= 0:
                return out

            if abs(self._speed - 1.0) >= 1e-3:
                span = b - a
                if self._cursor_frame < a or self._cursor_frame >= b:
                    if self._loop_enabled:
                        self._register_loop_completion_locked()
                        self._cursor_frame = a
                        self._stretcher.reset(0.0)
                    else:
                        self._is_playing = False
                        return out

                rel_before = max(0, min(span - 1, self._cursor_frame - a))
                rel_cursor = rel_before

                def _read_ab_rel(rel_start: int, count: int) -> np.ndarray:
                    s_abs = a + max(0, int(rel_start))
                    e_abs = min(b, s_abs + max(0, int(count)))
                    if e_abs <= s_abs:
                        return np.empty((0, self.audio_config.channels), dtype=np.float32)
                    return self.ring_buffer.read_range(s_abs, e_abs)

                stretched, new_rel, hit_eof = self._stretcher.render_block(
                    rem_frames,
                    speed=self._speed,
                    span_frames=span,
                    rel_cursor=rel_cursor,
                    loop_enabled=self._loop_enabled,
                    read_rel_fn=_read_ab_rel,
                )
                if self._loop_enabled and span > 1 and new_rel + max(1, span // 64) < rel_before:
                    self._register_loop_completion_locked()
                self._cursor_frame = min(b, a + new_rel)
                if hit_eof and not self._loop_enabled:
                    self._is_playing = False
                    self._cursor_frame = b
                rendered_frames = min(rem_frames, int(stretched.shape[0]))
                if rendered_frames > 0:
                    out[music_offset : music_offset + rendered_frames] = stretched[:rendered_frames]
                    did_render = True
            else:
                written = 0
                while written < rem_frames:
                    if self._cursor_frame < a or self._cursor_frame >= b:
                        if self._loop_enabled:
                            self._register_loop_completion_locked()
                            self._cursor_frame = a
                        else:
                            self._is_playing = False
                            break

                    take = min(rem_frames - written, b - self._cursor_frame)
                    seg, first = self.ring_buffer.read_positioned(self._cursor_frame, self._cursor_frame + take)
                    if seg.shape[0] == 0:
                        if self._loop_enabled:
                            self._register_loop_completion_locked()
                            self._cursor_frame = a
                            break
                        self._is_playing = False
                        break
                    actual = int(seg.shape[0])
                    out[music_offset + written : music_offset + written + actual] = seg
                    written += actual
                    self._cursor_frame = first + actual
                    if self._cursor_frame >= b and not self._loop_enabled:
                        self._is_playing = False
                        break
                rendered_frames = written
                did_render = written > 0

        if did_render and rendered_frames > 0 and self.metronome is not None:
            self.metronome.overlay_into(
                out[music_offset : music_offset + rendered_frames],
                rate_scale=speed_snapshot,
            )
        return out

    def _ensure_output_stream(self, *, require_device: bool = False) -> None:
        with self._lock:
            if self._stream is not None or not self._is_playing:
                return
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except (ImportError, OSError) as exc:
            if require_device:
                self.pause()
                raise RuntimeError("当前音频输出不可用，请检查系统默认播放设备。") from exc
            logger.debug("sounddevice not installed; HistoryABPlayer running in pull-only mode")
            return

        self._closing.clear()

        def _callback(outdata, frames, _time_info, _status) -> None:
            if self._closing.is_set():
                outdata.fill(0.0)
                return
            outdata[:] = self.render_block(frames)

        stream = None
        try:
            stream = sd.OutputStream(
                samplerate=self.audio_config.sample_rate,
                channels=self.audio_config.channels,
                dtype="float32",
                callback=_callback,
            )
            stream.start()
            discard = False
            with self._lock:
                if not self._is_playing or self._stream is not None:
                    discard = True
                else:
                    self._stream = stream
            if discard:
                stream.stop()
                stream.close()
        except Exception as exc:
            logger.warning("Failed to open sounddevice output stream (pull-only mode active): %s", exc)
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass  # intentional cleanup: close output stream after open failure
            with self._lock:
                self._stream = None
            if require_device:
                self.pause()
                raise RuntimeError(f"无法打开播放设备，请检查系统默认输出设备。{exc}") from exc

    def _close_output_stream(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass  # intentional cleanup: close playback output stream


class StemMixerEngine:
    """Time-synchronized multi-stem player, sub-region practice looper, and streaming WAV exporter."""

    def __init__(
        self,
        sample_rate: int = 48000,
        channels: int = 2,
        *,
        metronome: Optional[PracticeMetronome] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self.metronome = metronome
        self._lock = threading.RLock()
        self._closing = threading.Event()
        self._tracks: dict[str, StemTrackState] = {}
        self._bass_monitor_boost_enabled = True
        self._bass_monitor_boost_db: float = float(BASS_MONITOR_BOOST_DB)
        self._apply_bass_boost_on_export: bool = False
        self._wave_handles: dict[str, _StemHandle] = {}
        self._position_frame: int = 0
        self._max_frames: int = 0
        self._is_playing: bool = False
        self._loop_enabled: bool = True
        self._speed: float = 1.0
        self._loop_start_frame: Optional[int] = None
        self._loop_end_frame: Optional[int] = None
        self._stream: Any = None
        self._last_output_error: Optional[str] = None
        self._stretcher = StreamingTimeStretcher(sample_rate=sample_rate, channels=channels)

    @property
    def tracks(self) -> dict[str, StemTrackState]:
        with self._lock:
            return dict(self._tracks)

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._is_playing

    @property
    def last_output_error(self) -> Optional[str]:
        with self._lock:
            return self._last_output_error

    @property
    def loop_enabled(self) -> bool:
        with self._lock:
            return self._loop_enabled

    @property
    def speed(self) -> float:
        with self._lock:
            return self._speed

    @property
    def loop_region_sec(self) -> Optional[tuple[float, float]]:
        with self._lock:
            if self._loop_start_frame is None or self._loop_end_frame is None:
                return None
            sr = float(max(1, self.sample_rate))
            return self._loop_start_frame / sr, self._loop_end_frame / sr

    @property
    def position_frame(self) -> int:
        with self._lock:
            return self._position_frame

    @property
    def max_frames(self) -> int:
        with self._lock:
            return self._max_frames

    @property
    def position_sec(self) -> float:
        with self._lock:
            return self._position_frame / float(max(1, self.sample_rate))

    @property
    def total_duration_sec(self) -> float:
        with self._lock:
            return self._max_frames / float(max(1, self.sample_rate))

    def _active_window_locked(self) -> tuple[int, int]:
        if (
            self._loop_start_frame is not None
            and self._loop_end_frame is not None
            and self._max_frames > 0
            and self._loop_end_frame > self._loop_start_frame
        ):
            ws = max(0, min(self._loop_start_frame, self._max_frames - 1))
            we = max(ws + 1, min(self._max_frames, self._loop_end_frame))
            return ws, we
        return 0, self._max_frames

    def set_loop(self, enabled: bool) -> None:
        with self._lock:
            self._loop_enabled = bool(enabled)

    def set_speed(self, speed: float) -> float:
        clamped = max(0.25, min(1.5, float(speed)))
        with self._lock:
            if abs(clamped - self._speed) > 1e-4:
                self._speed = clamped
                ws, _ = self._active_window_locked()
                self._stretcher.reset(float(max(0, self._position_frame - ws)))
            return self._speed

    def set_loop_region(self, start_sec: float, end_sec: float) -> tuple[float, float]:
        """Enable loop playback confined to `[start_sec, end_sec)` in source timeline coordinates."""
        with self._lock:
            if self._max_frames <= 0:
                raise ValueError("当前没有已加载的分轨。")
            sr = self.sample_rate
            min_frames = max(1, int(round(0.1 * sr)))
            s_f = max(0, min(self._max_frames - 1, int(round(float(start_sec) * sr))))
            e_f = max(s_f + min_frames, min(self._max_frames, int(round(float(end_sec) * sr))))
            if e_f > self._max_frames:
                e_f = self._max_frames
                s_f = max(0, e_f - min_frames)
            self._loop_start_frame = s_f
            self._loop_end_frame = e_f
            self._loop_enabled = True
            if self._position_frame < s_f or self._position_frame >= e_f:
                self._position_frame = s_f
            self._stretcher.reset(float(max(0, self._position_frame - s_f)))
            if self.metronome is not None:
                self.metronome.cancel_count_in()
                if self.metronome.overlay_enabled:
                    self.metronome.reset_phase()
            return s_f / float(sr), e_f / float(sr)

    def clear_loop_region(self) -> None:
        with self._lock:
            self._loop_start_frame = None
            self._loop_end_frame = None
            self._stretcher.reset(float(self._position_frame))
            if self.metronome is not None:
                self.metronome.cancel_count_in()
                if self.metronome.overlay_enabled:
                    self.metronome.reset_phase()

    def clear(self) -> None:
        self.stop()
        with self._lock:
            for h in self._wave_handles.values():
                h.close()
            self._wave_handles.clear()
            self._tracks.clear()
            self._max_frames = 0
            self._position_frame = 0
            self._loop_start_frame = None
            self._loop_end_frame = None
            self._stretcher.reset(0.0)

    def close(self) -> None:
        self.clear()

    def load_stems(self, stem_paths: dict[str, str | Path]) -> dict[str, StemTrackState]:
        """Register stem WAV files using streaming handles (supports 16/24/32-bit/float32 & resampling)."""
        self.clear()
        with self._lock:
            try:
                for stem_name, raw_path in stem_paths.items():
                    path = Path(raw_path)
                    if not path.exists():
                        continue
                    handle = _StemHandle(path)
                    native_frames = handle.total_frames
                    sr = handle.sample_rate
                    ch = handle.channels
                    engine_frames = (
                        native_frames
                        if sr == self.sample_rate
                        else int(round(native_frames * (self.sample_rate / float(max(1, sr)))))
                    )
                    self._wave_handles[stem_name] = handle
                    self._tracks[stem_name] = StemTrackState(
                        name=stem_name,
                        path=path,
                        duration_sec=native_frames / float(max(1, sr)),
                        total_frames=engine_frames,
                        sample_rate=sr,
                        channels=ch,
                        native_total_frames=native_frames,
                    )
                    self._max_frames = max(self._max_frames, engine_frames)
                return dict(self._tracks)
            except Exception:
                self.clear()
                raise

    def set_mute(self, stem_name: str, muted: bool) -> None:
        with self._lock:
            if stem_name in self._tracks:
                self._tracks[stem_name].muted = muted

    def set_solo(self, stem_name: str, solo: bool) -> None:
        with self._lock:
            if stem_name in self._tracks:
                self._tracks[stem_name].solo = solo

    def set_volume(self, stem_name: str, volume: float) -> None:
        with self._lock:
            if stem_name in self._tracks:
                self._tracks[stem_name].volume = max(0.0, min(1.5, float(volume)))

    def apply_preset(self, preset: str) -> None:
        """Apply quick listening presets: bass_only, drums_only, vocals_only, other_only, instrumental_mix, all."""
        with self._lock:
            if preset.endswith("_only"):
                target = preset.removesuffix("_only").lower()
                if not any(name.lower() == target for name in self._tracks):
                    return
            for t in self._tracks.values():
                t.solo = False
                t.muted = False
            if preset == "all":
                return
            if preset == "instrumental_mix":
                if "instrumental" in self._tracks:
                    for name, t in self._tracks.items():
                        t.muted = name != "instrumental"
                elif "vocals" in self._tracks:
                    self._tracks["vocals"].muted = True
                return
            target = preset.replace("_only", "").lower()
            for name, t in self._tracks.items():
                t.muted = name.lower() != target

    def seek(self, frame: int) -> None:
        with self._lock:
            pos = max(0, min(int(frame), self._max_frames))
            self._position_frame = pos
            if self._loop_start_frame is not None and self._loop_end_frame is not None:
                if pos < self._loop_start_frame or pos >= self._loop_end_frame:
                    self._loop_start_frame = None
                    self._loop_end_frame = None
            ws, _ = self._active_window_locked()
            self._stretcher.reset(float(max(0, pos - ws)))
            if self.metronome is not None:
                self.metronome.cancel_count_in()
                if self.metronome.overlay_enabled:
                    self.metronome.reset_phase()

    def play(self, *, open_audio_device: bool = True) -> bool:
        with self._lock:
            self._last_output_error = None
            if self._max_frames <= 0:
                return False
            ws, we = self._active_window_locked()
            if self._position_frame < ws or self._position_frame >= we:
                self._position_frame = ws
                self._stretcher.reset(0.0)
            self._is_playing = True
            if self.metronome is not None:
                if self.metronome.count_in_enabled:
                    self.metronome.begin_count_in(rate_scale=self._speed)
                elif self.metronome.overlay_enabled:
                    self.metronome.reset_phase()
        if open_audio_device:
            return self._ensure_output_stream()
        return True

    def pause(self) -> None:
        with self._lock:
            self._is_playing = False
            ws, _ = self._active_window_locked()
            self._stretcher.reset(float(max(0, self._position_frame - ws)))
            if self.metronome is not None:
                self.metronome.cancel_count_in()
        self._close_output_stream()

    def stop(self) -> None:
        self._closing.set()
        with self._lock:
            self._is_playing = False
            ws, _ = self._active_window_locked()
            self._position_frame = ws
            self._stretcher.reset(0.0)
            if self.metronome is not None:
                self.metronome.cancel_count_in()
        self._close_output_stream()

    def close_if_finished(self) -> None:
        """Close idle sounddevice stream cleanly from a non-callback thread after one-shot ends."""
        with self._lock:
            should_close = (not self._is_playing) and (self._stream is not None)
        if should_close:
            self._close_output_stream()

    def set_bass_monitor_boost(self, enabled: bool) -> None:
        with self._lock:
            self._bass_monitor_boost_enabled = bool(enabled)

    @property
    def bass_monitor_boost_db(self) -> float:
        with self._lock:
            return self._bass_monitor_boost_db

    def set_bass_monitor_boost_db(self, db: float) -> float:
        clamped = max(0.0, min(24.0, float(db)))
        with self._lock:
            self._bass_monitor_boost_db = clamped
            return self._bass_monitor_boost_db

    @property
    def apply_bass_boost_on_export(self) -> bool:
        with self._lock:
            return self._apply_bass_boost_on_export

    def set_apply_bass_boost_on_export(self, enabled: bool) -> None:
        with self._lock:
            self._apply_bass_boost_on_export = bool(enabled)

    @staticmethod
    def _apply_soft_knee_bass_boost_inplace(buf: np.ndarray, boost_db: float) -> None:
        if buf.size == 0 or boost_db <= 1e-4:
            return
        buf *= float(10.0 ** (boost_db / 20.0))
        hot = np.abs(buf) > 0.8
        if hot.any():
            buf[hot] = np.sign(buf[hot]) * (0.8 + 0.2 * np.tanh((np.abs(buf[hot]) - 0.8) / 0.2))

    def _effective_gain(self, track: StemTrackState, any_solo: bool) -> float:
        if any_solo:
            return track.volume if (track.solo and not track.muted) else 0.0
        return 0.0 if track.muted else track.volume

    def _read_track_chunk_from_handle(
        self,
        handle: _StemHandle,
        track: StemTrackState,
        start_frame: int,
        num_frames: int,
    ) -> np.ndarray:
        if start_frame >= track.total_frames or num_frames <= 0:
            return np.zeros((num_frames, self.channels), dtype=np.float32)

        if track.sample_rate == self.sample_rate:
            raw_arr = handle.read_frames_f32(start_frame, num_frames)
            if raw_arr.shape[0] == 0:
                return np.zeros((num_frames, self.channels), dtype=np.float32)
            ch = raw_arr.shape[1]
            if ch == 1 and self.channels == 2:
                raw_arr = np.repeat(raw_arr, 2, axis=1)
            elif ch > 2 and self.channels == 2:
                raw_arr = raw_arr[:, :2]
        else:
            divisor = gcd(self.sample_rate, track.sample_rate)
            up = self.sample_rate // divisor
            down = track.sample_rate // divisor
            halo_in = (10 * max(up, down) + up - 1) // up + 2
            first_src = (start_frame * down) // up
            last_src = ((start_frame + num_frames) * down + up - 1) // up
            left_src = max(0, ((first_src - halo_in) // down) * down)
            right_src = min(handle.total_frames, last_src + halo_in)
            raw_arr = handle.read_frames_f32(left_src, max(0, right_src - left_src))
            if raw_arr.shape[0] == 0:
                return np.zeros((num_frames, self.channels), dtype=np.float32)
            converted = normalize_to_canonical_pcm(
                raw_arr,
                src_rate=track.sample_rate,
                src_channels=max(1, track.channels),
                dst_rate=self.sample_rate,
                dst_channels=self.channels,
            )
            origin_out = (left_src * up) // down
            offset = max(0, start_frame - origin_out)
            raw_arr = converted[offset : offset + num_frames]

        if raw_arr.shape[0] > num_frames:
            return raw_arr[:num_frames]
        if raw_arr.shape[0] < num_frames:
            padded = np.zeros((num_frames, self.channels), dtype=np.float32)
            padded[: raw_arr.shape[0]] = raw_arr
            return padded
        return raw_arr

    def _read_track_chunk(self, name: str, start_frame: int, num_frames: int) -> np.ndarray:
        handle = self._wave_handles.get(name)
        track = self._tracks.get(name)
        if handle is None or track is None:
            return np.zeros((num_frames, self.channels), dtype=np.float32)
        return self._read_track_chunk_from_handle(handle, track, start_frame, num_frames)

    def _mix_range_locked(self, start_frame: int, num_frames: int) -> np.ndarray:
        mix = np.zeros((num_frames, self.channels), dtype=np.float32)
        if num_frames <= 0:
            return mix
        any_solo = any(t.solo for t in self._tracks.values())
        for name, track in self._tracks.items():
            gain = self._effective_gain(track, any_solo)
            if gain <= 1e-6:
                continue
            mix += self._read_track_chunk(name, start_frame, num_frames) * gain
        return mix

    def render_block(self, num_frames: int, *, advance: bool = True) -> np.ndarray:
        """Render synchronized mixed audio block across active stems with optional stretch and sub-region loop."""
        req_frames = max(0, int(num_frames))
        mix = np.zeros((req_frames, self.channels), dtype=np.float32)
        if req_frames == 0:
            return mix
        did_render = False
        rendered_frames = 0
        music_offset = 0
        speed_snapshot = 1.0
        boost_db_snapshot = float(BASS_MONITOR_BOOST_DB)
        with self._lock:
            if self._max_frames <= 0 or (advance and not self._is_playing):
                return mix

            if not advance:
                mix = self._mix_range_locked(self._position_frame, req_frames)
                np.clip(mix, -1.0, 1.0, out=mix)
                return mix

            win_start, win_end = self._active_window_locked()
            span = win_end - win_start
            if span <= 0:
                self._is_playing = False
                return mix

            if self._position_frame < win_start:
                self._position_frame = win_start
                self._stretcher.reset(0.0)
            if self._position_frame >= win_end:
                if self._loop_enabled:
                    self._position_frame = win_start
                    self._stretcher.reset(0.0)
                else:
                    self._is_playing = False
                    self._position_frame = win_end
                    return mix

            speed_snapshot = self._speed
            boost_db_snapshot = self._bass_monitor_boost_db
            boost_bass = False
            if self._bass_monitor_boost_enabled and boost_db_snapshot > 1e-4:
                any_solo = any(t.solo for t in self._tracks.values())
                audible = [
                    name for name, track in self._tracks.items()
                    if self._effective_gain(track, any_solo) > 1e-6
                ]
                boost_bass = len(audible) == 1 and audible[0].lower() == "bass"
            rem_frames = req_frames
            if self.metronome is not None and self.metronome.is_counting_in:
                ci_block, ci_n = self.metronome.consume_count_in_block(rem_frames, rate_scale=speed_snapshot)
                if ci_n > 0:
                    if ci_block.shape[1] >= self.channels:
                        mix[:ci_n] = ci_block[:, : self.channels]
                    else:
                        mix[:ci_n] = np.repeat(ci_block[:, :1], self.channels, axis=1)
                    music_offset = ci_n
                    rem_frames -= ci_n
            if rem_frames <= 0:
                np.clip(mix, -1.0, 1.0, out=mix)
                return mix

            if abs(self._speed - 1.0) >= 1e-3:
                rel_cursor = max(0, min(span - 1, self._position_frame - win_start))

                def _read_mixer_rel(rel_start: int, count: int) -> np.ndarray:
                    s_abs = win_start + max(0, int(rel_start))
                    take = max(0, min(int(count), win_end - s_abs))
                    if take <= 0:
                        return np.empty((0, self.channels), dtype=np.float32)
                    return self._mix_range_locked(s_abs, take)

                stretched, new_rel, hit_eof = self._stretcher.render_block(
                    rem_frames,
                    speed=self._speed,
                    span_frames=span,
                    rel_cursor=rel_cursor,
                    loop_enabled=self._loop_enabled,
                    read_rel_fn=_read_mixer_rel,
                )
                self._position_frame = min(win_end, win_start + new_rel)
                if hit_eof and not self._loop_enabled:
                    self._is_playing = False
                    self._position_frame = win_end
                rendered_frames = min(rem_frames, int(stretched.shape[0]))
                if rendered_frames > 0:
                    mix[music_offset : music_offset + rendered_frames] = stretched[:rendered_frames]
                    did_render = True
            else:
                written = 0
                while written < rem_frames:
                    if self._position_frame >= win_end:
                        if self._loop_enabled:
                            self._position_frame = win_start
                        else:
                            self._is_playing = False
                            self._position_frame = win_end
                            break
                    take = min(rem_frames - written, win_end - self._position_frame)
                    mix[music_offset + written : music_offset + written + take] = self._mix_range_locked(
                        self._position_frame, take
                    )
                    written += take
                    self._position_frame += take
                    if self._position_frame >= win_end:
                        if self._loop_enabled:
                            self._position_frame = win_start
                        else:
                            self._is_playing = False
                            self._position_frame = win_end
                            break
                rendered_frames = written
                did_render = written > 0

        if boost_bass and rendered_frames:
            # Boost only the rendered bass, leaving the metronome untouched.
            self._apply_soft_knee_bass_boost_inplace(
                mix[music_offset : music_offset + rendered_frames],
                boost_db_snapshot,
            )
        np.clip(mix, -1.0, 1.0, out=mix)
        if did_render and rendered_frames > 0 and self.metronome is not None:
            self.metronome.overlay_into(
                mix[music_offset : music_offset + rendered_frames],
                rate_scale=speed_snapshot,
            )
        return mix

    def export_mix_streaming(
        self,
        out_path: Path | str,
        *,
        chunk_frames: int = 48000,
        use_loop_region: bool = False,
        speed: float = 1.0,
        include_metronome: bool = False,
        bpm: float = 120.0,
        beats_per_bar: int = 4,
        metronome_volume: float = 0.7,
        apply_bass_boost: Optional[bool] = None,
    ) -> Path:
        """Export current mute/solo/volume mix cleanly in chunks without blocking concurrent playback."""
        eff_speed = max(0.25, min(1.5, float(speed)))
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if self._max_frames <= 0:
                raise ValueError("当前没有可导出的分离音轨。")
            if use_loop_region:
                win_start, win_end = self._active_window_locked()
            else:
                win_start, win_end = 0, int(self._max_frames)
            any_solo = any(t.solo for t in self._tracks.values())
            export_specs: list[tuple[StemTrackState, float]] = []
            for track in self._tracks.values():
                gain = self._effective_gain(track, any_solo)
                if gain > 1e-6:
                    export_specs.append((StemTrackState(**track.__dict__), gain))
            use_boost = self._apply_bass_boost_on_export if apply_bass_boost is None else bool(apply_bass_boost)
            export_boost_db = (
                self._bass_monitor_boost_db
                if (
                    use_boost
                    and self._bass_monitor_boost_enabled
                    and len(export_specs) == 1
                    and export_specs[0][0].name.lower() == "bass"
                )
                else 0.0
            )

        local_handles: list[tuple[_StemHandle, StemTrackState, float]] = []
        tmp_path = path.with_name(path.name + ".tmp")

        def _mix_local_window(start_abs: int, count: int) -> np.ndarray:
            buf = np.zeros((count, self.channels), dtype=np.float32)
            for handle, track, gain in local_handles:
                buf += self._read_track_chunk_from_handle(handle, track, start_abs, count) * gain
            if export_boost_db > 1e-4:
                self._apply_soft_knee_bass_boost_inplace(buf, export_boost_db)
            np.clip(buf, -1.0, 1.0, out=buf)
            return buf

        try:
            for track, gain in export_specs:
                local_handles.append((_StemHandle(track.path), track, gain))

            local_met: Optional[PracticeMetronome] = None
            if include_metronome:
                local_met = PracticeMetronome(sample_rate=self.sample_rate, channels=self.channels)
                local_met.set_bpm(bpm)
                local_met.set_beats_per_bar(beats_per_bar)
                local_met.set_volume(metronome_volume)
                local_met.set_overlay_enabled(True)
                local_met.reset_phase()

            span = max(0, win_end - win_start)
            with wave.open(str(tmp_path), "wb") as out_wf:
                out_wf.setnchannels(self.channels)
                out_wf.setsampwidth(2)
                out_wf.setframerate(self.sample_rate)

                if abs(eff_speed - 1.0) >= 1e-3 and span > 0:
                    stretcher = StreamingTimeStretcher(sample_rate=self.sample_rate, channels=self.channels)
                    stretch_step = min(chunk_frames, 8192)
                    expected_out_frames = max(1, int(round(span / eff_speed)))
                    written_frames = 0
                    rel_cursor = 0

                    def _read_local_rel(rel_start: int, count: int) -> np.ndarray:
                        s_abs = win_start + max(0, int(rel_start))
                        take = max(0, min(int(count), win_end - s_abs))
                        if take <= 0:
                            return np.empty((0, self.channels), dtype=np.float32)
                        return _mix_local_window(s_abs, take)

                    while written_frames < expected_out_frames:
                        blk, _new_rel, hit_eof = stretcher.render_block(
                            stretch_step,
                            speed=eff_speed,
                            span_frames=span,
                            rel_cursor=rel_cursor,
                            loop_enabled=False,
                            read_rel_fn=_read_local_rel,
                        )
                        take = min(int(blk.shape[0]), expected_out_frames - written_frames)
                        if take > 0:
                            out_blk = blk[:take].copy()
                            if local_met is not None:
                                local_met.overlay_into(out_blk, rate_scale=eff_speed)
                            np.clip(out_blk, -1.0, 1.0, out=out_blk)
                            out_wf.writeframes((out_blk * 32767.0).astype(np.int16).tobytes())
                            written_frames += take
                        if hit_eof:
                            break
                        rel_cursor = _new_rel
                else:
                    cursor = win_start
                    while cursor < win_end:
                        n = min(chunk_frames, win_end - cursor)
                        mix = _mix_local_window(cursor, n)
                        if local_met is not None:
                            local_met.overlay_into(mix, rate_scale=1.0)
                        np.clip(mix, -1.0, 1.0, out=mix)
                        out_wf.writeframes((mix * 32767.0).astype(np.int16).tobytes())
                        cursor += n
            tmp_path.replace(path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        finally:
            for handle, _, _ in local_handles:
                handle.close()
        return path

    def get_stem_waveform_envelope(self, stem_name: str, num_points: int = 240) -> tuple[np.ndarray, np.ndarray]:
        """Compute bounded-cost downsampled waveform min/max envelope via streaming reads."""
        with self._lock:
            track = self._tracks.get(stem_name)
            handle = self._wave_handles.get(stem_name)
            if track is None or handle is None or track.native_total_frames <= 0:
                z = np.zeros(num_points, dtype=np.float32)
                return z, z
            step = max(1, track.native_total_frames // num_points)
            read_per_bin = min(step, 2048)  # Keep UI preview O(1) fast even for 30-min WAVs
            mins = np.zeros(num_points, dtype=np.float32)
            maxs = np.zeros(num_points, dtype=np.float32)
            for i in range(num_points):
                start = i * step
                if start >= track.native_total_frames:
                    break
                chunk = handle.read_frames_f32(start, min(read_per_bin, track.native_total_frames - start))
                if chunk.size == 0:
                    continue
                mono = np.mean(chunk, axis=1)
                mins[i] = float(np.min(mono))
                maxs[i] = float(np.max(mono))
            return mins, maxs

    def _ensure_output_stream(self) -> bool:
        with self._lock:
            self._last_output_error = None
            if self._stream is not None:
                return True
            if not self._is_playing:
                return False
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except (ImportError, OSError) as exc:
            logger.warning("Failed to import sounddevice for stem mixer: %s", exc)
            with self._lock:
                self._is_playing = False
                self._last_output_error = str(exc)
            return False

        self._closing.clear()

        def _callback(outdata, frames, _time_info, _status) -> None:
            if self._closing.is_set():
                outdata.fill(0.0)
                return
            outdata[:] = self.render_block(frames, advance=True)

        stream = None
        try:
            stream = sd.OutputStream(
                samplerate=self.sample_rate,
                channels=self.channels,
                dtype="float32",
                callback=_callback,
            )
            stream.start()
            discard = False
            with self._lock:
                if not self._is_playing or self._stream is not None:
                    discard = True
                else:
                    self._stream = stream
            if discard:
                stream.stop()
                stream.close()
            return True
        except Exception as exc:
            logger.warning("Failed to open stem mixer output stream: %s", exc)
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass  # intentional cleanup: close stem mixer stream after open failure
            with self._lock:
                self._stream = None
                self._is_playing = False
                self._last_output_error = str(exc)
            return False

    def _close_output_stream(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass  # intentional cleanup: close stem mixer output stream

