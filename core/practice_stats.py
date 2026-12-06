"""Local-only practice duration and streak tracking (no network telemetry)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math


def local_calendar_day(now_utc: datetime | None = None) -> str:
    """Return local YYYY-MM-DD for streak boundaries."""
    dt = now_utc or datetime.now(timezone.utc).astimezone()
    return dt.strftime("%Y-%m-%d")


@dataclass
class PracticeStatsState:
    practice_total_seconds: float = 0.0
    practice_streak_days: int = 0
    practice_last_local_day: str = ""

    def snapshot(self) -> "PracticeStatsState":
        return PracticeStatsState(
            practice_total_seconds=float(self.practice_total_seconds),
            practice_streak_days=int(self.practice_streak_days),
            practice_last_local_day=str(self.practice_last_local_day or ""),
        )


def _coerce_non_negative_float(value: object) -> float:
    try:
        v = float(value)
        if not math.isfinite(v) or v < 0.0:
            return 0.0
        return v
    except (TypeError, ValueError):
        return 0.0


def _coerce_non_negative_int(value: object) -> int:
    try:
        v = int(value)
        return max(0, v)
    except (TypeError, ValueError):
        return 0


def practice_stats_from_mapping(raw: dict | None) -> PracticeStatsState:
    if not isinstance(raw, dict):
        raw = {}
    day = raw.get("practice_last_local_day", "")
    last_day = str(day).strip() if isinstance(day, str) else ""
    return PracticeStatsState(
        practice_total_seconds=_coerce_non_negative_float(raw.get("practice_total_seconds", 0.0)),
        practice_streak_days=_coerce_non_negative_int(raw.get("practice_streak_days", 0)),
        practice_last_local_day=last_day,
    )


def tick_practice_stats(
    state: PracticeStatsState,
    *,
    delta_seconds: float,
    active: bool,
    local_day: str | None = None,
) -> PracticeStatsState:
    """Accumulate practice seconds when active and update streak on day rollover."""
    out = state.snapshot()
    day = str(local_day or local_calendar_day()).strip()
    if not active:
        return out
    ds = float(delta_seconds)
    if not math.isfinite(ds) or ds <= 0.0:
        return out
    out.practice_total_seconds = round(out.practice_total_seconds + ds, 3)
    prev = str(out.practice_last_local_day or "").strip()
    if not prev:
        out.practice_streak_days = max(1, out.practice_streak_days)
        out.practice_last_local_day = day
        return out
    if prev == day:
        return out
    # New local calendar day with active practice extends streak; gaps reset to 1.
    try:
        from datetime import date

        d_prev = date.fromisoformat(prev)
        d_cur = date.fromisoformat(day)
        gap = (d_cur - d_prev).days
    except ValueError:
        gap = 2
    if gap == 1:
        out.practice_streak_days = max(1, out.practice_streak_days) + 1
    else:
        out.practice_streak_days = 1
    out.practice_last_local_day = day
    return out