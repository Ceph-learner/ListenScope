"""Qt-free admission checks for launching offline AI separation from the controller."""

from __future__ import annotations


_LIVE_SEPARATOR_BLOCK_MSG = (
    "请先停止实验性近实时分轨，系统禁止并行运行多个人工智能分轨任务。"
)


def decide_ai_launch(
    *,
    live_separator_active: bool,
    resource_allowed: bool,
    resource_reason: str,
) -> tuple[bool, str]:
    """Return (allowed, user_facing_or_log_message)."""
    if live_separator_active:
        return False, _LIVE_SEPARATOR_BLOCK_MSG
    if not resource_allowed:
        return False, resource_reason
    return True, ""