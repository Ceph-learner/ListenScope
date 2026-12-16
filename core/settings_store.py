"""Persistent settings loader/saver for ResourceLimits, AIConfig, AI worker path, and practice tools."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
import json
import logging
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Any, Optional

from audio.speed_trainer import SpeedTrainerConfig, clamp_speed_trainer_config

from .config import AIConfig, ResourceLimits
from .appearance import Appearance
from .paths import _is_writable_dir, get_app_root
from .shortcut_bindings import overrides_for_persist, sanitize_persisted_overrides

logger = logging.getLogger(__name__)


@dataclass
class PersistedSettings:
    resource_limits: ResourceLimits
    ai_config: AIConfig
    ai_python_executable: str = ""
    midi_python_executable: str = ""
    ffmpeg_executable: str = ""
    metronome_bpm: float = 120.0
    metronome_beats_per_bar: int = 4
    metronome_volume: float = 0.70
    metronome_count_in: bool = False
    transpose_semitones: int = 0
    auto_reset_on_track_change: bool = True
    schema_version: int = 2
    appearance: Appearance = Appearance()
    progression_mode: str = "chords"
    key_lock_enabled: bool = False
    key_locked_label: str = ""
    show_chord_runway_fingering: bool = True
    window_geometry: str = ""
    fft_hi_res_display: bool = False
    pitch_strobe_mode: bool = False
    mixer_bass_f0_overlay: bool = False
    bottom_panel_collapsed: bool = False
    follow_default_device: bool = True
    close_behavior: str = "ask"
    auto_check_updates: bool = True
    include_prerelease_updates: bool = False
    update_mirror_prefix: str = ""
    skipped_update_version: str = ""
    last_update_check_ts: float = 0.0
    practice_total_seconds: float = 0.0
    practice_streak_days: int = 0
    practice_last_local_day: str = ""
    first_run_coach_dismissed: bool = False
    speed_trainer_enabled: bool = False
    speed_trainer_start_speed: float = 0.6
    speed_trainer_end_speed: float = 1.0
    speed_trainer_step_count: int = 5
    speed_trainer_loops_per_step: int = 3
    fft_freq_scale_mode: str = "hz_log"
    shortcut_bindings: dict[str, str] = field(default_factory=dict)


def default_settings_path() -> Path:
    app_root = get_app_root()
    if _is_writable_dir(app_root):
        return app_root / "settings.json"
    return Path.home() / ".listenscope" / "settings.json"


def _clamp_practice_values(
    *,
    metronome_bpm: Any = 120.0,
    metronome_beats_per_bar: Any = 4,
    metronome_volume: Any = 0.70,
    metronome_count_in: Any = False,
    transpose_semitones: Any = 0,
    auto_reset_on_track_change: Any = True,
) -> dict[str, Any]:
    try:
        bpm = float(metronome_bpm)
        if not math.isfinite(bpm):
            bpm = 120.0
    except Exception:
        bpm = 120.0
    bpm = round(max(30.0, min(240.0, bpm)), 1)

    try:
        beats = int(metronome_beats_per_bar)
    except Exception:
        beats = 4
    if beats not in (2, 3, 4, 6):
        beats = max(1, min(12, beats))

    try:
        vol = float(metronome_volume)
        if not math.isfinite(vol):
            vol = 0.70
    except Exception:
        vol = 0.70
    vol = round(max(0.0, min(1.5, vol)), 2)

    count_in = bool(metronome_count_in) if isinstance(metronome_count_in, bool) else False

    try:
        semi = int(transpose_semitones)
    except Exception:
        semi = 0
    semi = max(-11, min(11, semi))

    auto_reset = bool(auto_reset_on_track_change) if isinstance(auto_reset_on_track_change, bool) else True

    return {
        "metronome_bpm": bpm,
        "metronome_beats_per_bar": beats,
        "metronome_volume": vol,
        "metronome_count_in": count_in,
        "transpose_semitones": semi,
        "auto_reset_on_track_change": auto_reset,
    }


def _filter_dataclass_kwargs(cls: type[Any], raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    valid_names = {f.name for f in fields(cls)}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k not in valid_names:
            continue
        if k == "demucs_segment_ladder" and isinstance(v, list):
            try:
                v = tuple(int(x) for x in v)
            except Exception:
                continue
        out[k] = v
    return out


def load_settings(path: Optional[Path | str] = None) -> PersistedSettings:
    """Load settings JSON with strict validation and safe fallback on malformed/unsafe values."""
    target = Path(path) if path is not None else default_settings_path()
    default_limits = ResourceLimits()
    default_ai = AIConfig()
    if not target.exists():
        return PersistedSettings(
            resource_limits=default_limits,
            ai_config=default_ai,
            ai_python_executable="",
            midi_python_executable="",
        )

    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("settings root JSON must be an object")
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("Failed to parse settings file %s (%s); using safe defaults.", target, exc)
        if target.exists():
            backup = target.with_name(f"{target.stem}.corrupt-{int(time.time())}.json")
            try:
                target.replace(backup)
                logger.warning("Backed up corrupt settings file to %s", backup)
            except Exception as backup_exc:
                logger.warning("Failed to back up corrupt settings file %s: %s", target, backup_exc)
        return PersistedSettings(
            resource_limits=default_limits,
            ai_config=default_ai,
            ai_python_executable="",
            midi_python_executable="",
        )

    try:
        lim_kwargs = _filter_dataclass_kwargs(ResourceLimits, payload.get("resource_limits"))
        # Hard safety invariants enforced on load
        lim_kwargs["max_concurrent_ai_jobs"] = 1
        lim_kwargs["max_loaded_models"] = 1
        limits = ResourceLimits(**lim_kwargs)
    except Exception as exc:
        logger.warning("Invalid saved ResourceLimits in %s (%s); using safe defaults.", target, exc)
        limits = default_limits

    try:
        ai_kwargs = _filter_dataclass_kwargs(AIConfig, payload.get("ai_config"))
        ai_kwargs["demucs_jobs"] = 1
        ai_kwargs["demucs_shifts"] = 1
        ai_cfg = AIConfig(**ai_kwargs)
    except Exception as exc:
        logger.warning("Invalid saved AIConfig in %s (%s); using safe defaults.", target, exc)
        ai_cfg = default_ai

    raw_py = payload.get("ai_python_executable", "")
    ai_python = str(raw_py).strip() if isinstance(raw_py, str) else ""
    raw_midi_py = payload.get("midi_python_executable", "")
    midi_python = str(raw_midi_py).strip() if isinstance(raw_midi_py, str) else ""
    raw_ffmpeg = payload.get("ffmpeg_executable", "")
    ffmpeg_executable = str(raw_ffmpeg).strip() if isinstance(raw_ffmpeg, str) else ""
    practice = _clamp_practice_values(
        metronome_bpm=payload.get("metronome_bpm", 120.0),
        metronome_beats_per_bar=payload.get("metronome_beats_per_bar", 4),
        metronome_volume=payload.get("metronome_volume", 0.70),
        metronome_count_in=payload.get("metronome_count_in", False),
        transpose_semitones=payload.get("transpose_semitones", 0),
        auto_reset_on_track_change=payload.get("auto_reset_on_track_change", True),
    )
    raw_geom = payload.get("window_geometry", "")
    window_geometry = str(raw_geom).strip() if isinstance(raw_geom, str) else ""
    fft_hi_res_display = bool(payload.get("fft_hi_res_display", False)) if isinstance(
        payload.get("fft_hi_res_display", False), bool
    ) else False
    pitch_strobe_mode = bool(payload.get("pitch_strobe_mode", False)) if isinstance(
        payload.get("pitch_strobe_mode", False), bool
    ) else False
    mixer_bass_f0_overlay = bool(payload.get("mixer_bass_f0_overlay", False)) if isinstance(
        payload.get("mixer_bass_f0_overlay", False), bool
    ) else False
    bottom_collapsed = bool(payload.get("bottom_panel_collapsed", False))
    raw_follow = payload.get("follow_default_device", True)
    follow_default_device = bool(raw_follow) if isinstance(raw_follow, bool) else True
    raw_cb = str(payload.get("close_behavior", "ask") or "ask").strip().lower()
    close_behavior = raw_cb if raw_cb in ("ask", "tray", "quit") else "ask"
    raw_auto_upd = payload.get("auto_check_updates", True)
    auto_check_updates = bool(raw_auto_upd) if isinstance(raw_auto_upd, bool) else True
    raw_pre_upd = payload.get("include_prerelease_updates", False)
    include_prerelease_updates = bool(raw_pre_upd) if isinstance(raw_pre_upd, bool) else False
    raw_mirror = payload.get("update_mirror_prefix", "")
    update_mirror_prefix = str(raw_mirror).strip() if isinstance(raw_mirror, str) else ""
    raw_skip = payload.get("skipped_update_version", "")
    skipped_update_version = str(raw_skip).strip() if isinstance(raw_skip, str) else ""
    try:
        last_update_check_ts = float(payload.get("last_update_check_ts", 0.0) or 0.0)
        if not math.isfinite(last_update_check_ts) or last_update_check_ts < 0.0:
            last_update_check_ts = 0.0
    except Exception:
        last_update_check_ts = 0.0
    try:
        practice_total_seconds = float(payload.get("practice_total_seconds", 0.0) or 0.0)
        if not math.isfinite(practice_total_seconds) or practice_total_seconds < 0.0:
            practice_total_seconds = 0.0
    except (TypeError, ValueError):
        practice_total_seconds = 0.0
    try:
        practice_streak_days = int(payload.get("practice_streak_days", 0) or 0)
        if practice_streak_days < 0:
            practice_streak_days = 0
    except (TypeError, ValueError):
        practice_streak_days = 0
    raw_last_day = payload.get("practice_last_local_day", "")
    practice_last_local_day = str(raw_last_day).strip() if isinstance(raw_last_day, str) else ""
    raw_coach = payload.get("first_run_coach_dismissed", False)
    first_run_coach_dismissed = bool(raw_coach) if isinstance(raw_coach, bool) else False
    trainer = clamp_speed_trainer_config(
        enabled=payload.get("speed_trainer_enabled", False),
        start_speed=payload.get("speed_trainer_start_speed", 0.6),
        end_speed=payload.get("speed_trainer_end_speed", 1.0),
        step_count=payload.get("speed_trainer_step_count", 5),
        loops_per_step=payload.get("speed_trainer_loops_per_step", 3),
    )
    raw_key_lock = payload.get("key_lock_enabled", False)
    key_lock_enabled = bool(raw_key_lock) if isinstance(raw_key_lock, bool) else False
    raw_locked = payload.get("key_locked_label", "")
    key_locked_label = str(raw_locked).strip() if isinstance(raw_locked, str) else ""
    raw_finger = payload.get("show_chord_runway_fingering", True)
    show_chord_runway_fingering = bool(raw_finger) if isinstance(raw_finger, bool) else True
    raw_fft_scale = payload.get("fft_freq_scale_mode", "hz_log")
    fft_freq_scale_mode = "midi_log" if str(raw_fft_scale).strip().lower() == "midi_log" else "hz_log"
    shortcut_bindings = sanitize_persisted_overrides(payload.get("shortcut_bindings"))
    return PersistedSettings(
        resource_limits=limits,
        ai_config=ai_cfg,
        ai_python_executable=ai_python,
        midi_python_executable=midi_python,
        ffmpeg_executable=ffmpeg_executable,
        appearance=Appearance.from_mapping(payload.get("appearance")),
        progression_mode=_progression_mode(payload.get("progression_mode")),
        key_lock_enabled=key_lock_enabled,
        key_locked_label=key_locked_label,
        show_chord_runway_fingering=show_chord_runway_fingering,
        window_geometry=window_geometry,
        fft_hi_res_display=fft_hi_res_display,
        pitch_strobe_mode=pitch_strobe_mode,
        mixer_bass_f0_overlay=mixer_bass_f0_overlay,
        bottom_panel_collapsed=bottom_collapsed,
        follow_default_device=follow_default_device,
        close_behavior=close_behavior,
        auto_check_updates=auto_check_updates,
        include_prerelease_updates=include_prerelease_updates,
        update_mirror_prefix=update_mirror_prefix,
        skipped_update_version=skipped_update_version,
        last_update_check_ts=last_update_check_ts,
        practice_total_seconds=practice_total_seconds,
        practice_streak_days=practice_streak_days,
        practice_last_local_day=practice_last_local_day,
        first_run_coach_dismissed=first_run_coach_dismissed,
        speed_trainer_enabled=trainer.enabled,
        speed_trainer_start_speed=trainer.start_speed,
        speed_trainer_end_speed=trainer.end_speed,
        speed_trainer_step_count=trainer.step_count,
        speed_trainer_loops_per_step=trainer.loops_per_step,
        fft_freq_scale_mode=fft_freq_scale_mode,
        shortcut_bindings=shortcut_bindings,
        **practice,
    )


def _progression_mode(value: object) -> str:
    return value if isinstance(value, str) and value in ("chords", "degrees", "both") else "chords"


def save_settings(settings: PersistedSettings, path: Optional[Path | str] = None) -> Path:
    """Atomically write user settings JSON to disk."""
    target = Path(path) if path is not None else default_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    practice = _clamp_practice_values(
        metronome_bpm=settings.metronome_bpm,
        metronome_beats_per_bar=settings.metronome_beats_per_bar,
        metronome_volume=settings.metronome_volume,
        metronome_count_in=settings.metronome_count_in,
        transpose_semitones=settings.transpose_semitones,
        auto_reset_on_track_change=settings.auto_reset_on_track_change,
    )
    raw_cb = str(getattr(settings, "close_behavior", "ask") or "ask").strip().lower()
    close_behavior = raw_cb if raw_cb in ("ask", "tray", "quit") else "ask"
    trainer = clamp_speed_trainer_config(
        enabled=settings.speed_trainer_enabled,
        start_speed=settings.speed_trainer_start_speed,
        end_speed=settings.speed_trainer_end_speed,
        step_count=settings.speed_trainer_step_count,
        loops_per_step=settings.speed_trainer_loops_per_step,
    )
    shortcut_bindings = overrides_for_persist(getattr(settings, "shortcut_bindings", None) or {})
    payload = {
        "schema_version": int(settings.schema_version),
        "resource_limits": asdict(settings.resource_limits),
        "ai_config": asdict(settings.ai_config),
        "ai_python_executable": str(settings.ai_python_executable or "").strip(),
        "midi_python_executable": str(settings.midi_python_executable or "").strip(),
        "ffmpeg_executable": str(getattr(settings, "ffmpeg_executable", "") or "").strip(),
        "appearance": asdict(settings.appearance),
        "progression_mode": _progression_mode(settings.progression_mode),
        "key_lock_enabled": bool(getattr(settings, "key_lock_enabled", False)),
        "key_locked_label": str(getattr(settings, "key_locked_label", "") or "").strip(),
        "show_chord_runway_fingering": bool(getattr(settings, "show_chord_runway_fingering", True)),
        "window_geometry": str(getattr(settings, "window_geometry", "") or "").strip(),
        "fft_hi_res_display": bool(getattr(settings, "fft_hi_res_display", False)),
        "pitch_strobe_mode": bool(getattr(settings, "pitch_strobe_mode", False)),
        "mixer_bass_f0_overlay": bool(getattr(settings, "mixer_bass_f0_overlay", False)),
        "bottom_panel_collapsed": bool(getattr(settings, "bottom_panel_collapsed", False)),
        "follow_default_device": bool(getattr(settings, "follow_default_device", True)),
        "close_behavior": close_behavior,
        "auto_check_updates": bool(getattr(settings, "auto_check_updates", True)),
        "include_prerelease_updates": bool(getattr(settings, "include_prerelease_updates", False)),
        "update_mirror_prefix": str(getattr(settings, "update_mirror_prefix", "") or "").strip(),
        "skipped_update_version": str(getattr(settings, "skipped_update_version", "") or "").strip(),
        "last_update_check_ts": float(getattr(settings, "last_update_check_ts", 0.0) or 0.0),
        "practice_total_seconds": round(
            max(0.0, float(getattr(settings, "practice_total_seconds", 0.0) or 0.0)),
            3,
        ),
        "practice_streak_days": max(0, int(getattr(settings, "practice_streak_days", 0) or 0)),
        "practice_last_local_day": str(getattr(settings, "practice_last_local_day", "") or "").strip(),
        "first_run_coach_dismissed": bool(getattr(settings, "first_run_coach_dismissed", False)),
        "speed_trainer_enabled": trainer.enabled,
        "speed_trainer_start_speed": trainer.start_speed,
        "speed_trainer_end_speed": trainer.end_speed,
        "speed_trainer_step_count": trainer.step_count,
        "speed_trainer_loops_per_step": trainer.loops_per_step,
        "fft_freq_scale_mode": (
            "midi_log"
            if str(getattr(settings, "fft_freq_scale_mode", "hz_log") or "hz_log").strip().lower() == "midi_log"
            else "hz_log"
        ),
        **practice,
    }
    if shortcut_bindings:
        payload["shortcut_bindings"] = shortcut_bindings
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
            mode="w",
            encoding="utf-8",
        ) as f:
            tmp_path = Path(f.name)
            f.write(json.dumps(payload, ensure_ascii=False, indent=2))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    return target


load_persisted_settings = load_settings
save_persisted_settings = save_settings

