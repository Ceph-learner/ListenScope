"""Qt-free planning helpers for A/B practice WAV export."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

RefuseReason = Literal["empty_path", "buffer_too_short", "export_busy"]


@dataclass(frozen=True, slots=True)
class AbExportPlan:
    proceed: bool
    refuse_reason: Optional[RefuseReason] = None
    refuse_message: Optional[str] = None
    tag_suffix: str = ""


def plan_ab_export(
    *,
    out_path: str,
    available_seconds: float,
    export_busy: bool,
    loop_start: int,
    loop_end: int,
    speed: float,
    include_metronome: bool,
    bpm: float,
) -> AbExportPlan:
    """Decide whether A/B export may proceed and build the success banner tag suffix."""
    if not out_path:
        return AbExportPlan(proceed=False, refuse_reason="empty_path")
    if available_seconds < 0.2:
        return AbExportPlan(
            proceed=False,
            refuse_reason="buffer_too_short",
            refuse_message="当前 120s 环形缓冲可用音频不足，请先捕获或导入本地音频。",
        )
    if export_busy:
        return AbExportPlan(
            proceed=False,
            refuse_reason="export_busy",
            refuse_message="正在导出 A/B 片段，请稍候...",
        )

    tags: list[str] = []
    if abs(speed - 1.0) >= 1e-3:
        tags.append(f"{speed:.2f}x不变调")
    if include_metronome:
        tags.append(f"节拍器{bpm:.0f}BPM")
    tag_suffix = f" | {'+'.join(tags)}" if tags else ""
    _ = (loop_start, loop_end)
    return AbExportPlan(proceed=True, tag_suffix=tag_suffix)