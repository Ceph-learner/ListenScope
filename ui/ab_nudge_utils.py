"""Pure helpers for A/B nudge steps and beat-grid snapping (P3-UX-2)."""

from __future__ import annotations

import math
from typing import Iterable, Sequence


def beat_period_sec(bpm: float | None) -> float:
    b = 120.0
    if bpm is not None and math.isfinite(bpm) and bpm > 0:
        b = float(bpm)
    return 60.0 / b


def nudge_step_seconds(step_key: str, bpm: float | None) -> float:
    key = (step_key or "50ms").strip().lower()
    if key in ("10ms", "10"):
        return 0.01
    if key in ("50ms", "50"):
        return 0.05
    if key in ("1beat", "beat", "1"):
        return beat_period_sec(bpm)
    return 0.05


def snap_song_sec_to_nearest_beat(song_sec: float, bpm: float | None) -> float:
    beat = beat_period_sec(bpm)
    if beat <= 0:
        return float(song_sec)
    return round(float(song_sec) / beat) * beat


def snap_song_sec_to_nearest_onset_or_beat(
    song_sec: float,
    *,
    bpm: float | None,
    onset_song_secs: Sequence[float] | None,
) -> float:
    target = float(song_sec)
    candidates: list[float] = [snap_song_sec_to_nearest_beat(target, bpm)]
    if onset_song_secs:
        candidates.extend(float(t) for t in onset_song_secs if math.isfinite(float(t)))
    return min(candidates, key=lambda t: abs(t - target))


def song_sec_from_frames(frame: int, oldest_frame: int, sample_rate: int) -> float:
    sr = max(1, int(sample_rate))
    return (int(frame) - int(oldest_frame)) / float(sr)


def frame_from_song_sec(song_sec: float, oldest_frame: int, sample_rate: int) -> int:
    sr = max(1, int(sample_rate))
    return int(oldest_frame) + int(round(float(song_sec) * sr))


def ago_sec_from_frame(frame: int, newest_frame: int, sample_rate: int) -> float:
    sr = max(1, int(sample_rate))
    return max(0.0, (int(newest_frame) - int(frame)) / float(sr))


def snap_ago_to_grid(
    ago_sec: float,
    *,
    oldest_frame: int,
    newest_frame: int,
    sample_rate: int,
    bpm: float | None,
    onset_ago_secs: Iterable[float] | None = None,
) -> float:
    sr = max(1, int(sample_rate))
    frame = int(newest_frame) - int(round(float(ago_sec) * sr))
    song_sec = song_sec_from_frames(frame, oldest_frame, sr)
    onset_song: list[float] | None = None
    if onset_ago_secs is not None:
        onset_song = []
        for a in onset_ago_secs:
            af = int(newest_frame) - int(round(float(a) * sr))
            onset_song.append(song_sec_from_frames(af, oldest_frame, sr))
    snapped_song = snap_song_sec_to_nearest_onset_or_beat(
        song_sec, bpm=bpm, onset_song_secs=onset_song,
    )
    snapped_frame = frame_from_song_sec(snapped_song, oldest_frame, sr)
    return ago_sec_from_frame(snapped_frame, newest_frame, sr)