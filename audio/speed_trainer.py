"""Gradual A/B loop speed trainer: linear steps from start to end speed."""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass
class SpeedTrainerConfig:
    enabled: bool = False
    start_speed: float = 0.6
    end_speed: float = 1.0
    step_count: int = 5
    loops_per_step: int = 3


def clamp_speed_trainer_config(
    *,
    enabled: object = False,
    start_speed: object = 0.6,
    end_speed: object = 1.0,
    step_count: object = 5,
    loops_per_step: object = 3,
) -> SpeedTrainerConfig:
    try:
        lo = float(start_speed)
        if not math.isfinite(lo):
            lo = 0.6
    except (TypeError, ValueError):
        lo = 0.6
    try:
        hi = float(end_speed)
        if not math.isfinite(hi):
            hi = 1.0
    except (TypeError, ValueError):
        hi = 1.0
    lo = round(max(0.5, min(1.25, lo)), 3)
    hi = round(max(0.5, min(1.25, hi)), 3)
    if hi < lo:
        lo, hi = hi, lo
    try:
        steps = int(step_count)
    except (TypeError, ValueError):
        steps = 5
    steps = max(1, min(32, steps))
    try:
        loops = int(loops_per_step)
    except (TypeError, ValueError):
        loops = 3
    loops = max(1, min(99, loops))
    on = bool(enabled) if isinstance(enabled, bool) else False
    return SpeedTrainerConfig(enabled=on, start_speed=lo, end_speed=hi, step_count=steps, loops_per_step=loops)


def speed_for_step_index(start: float, end: float, step_count: int, step_index: int) -> float:
    n = max(1, int(step_count))
    idx = max(0, min(n - 1, int(step_index)))
    if n <= 1:
        return round(float(end), 4)
    t = idx / float(n - 1)
    return round(float(start) + (float(end) - float(start)) * t, 4)


class GradualSpeedTrainer:
    """After M completed A/B loop wraps per step, advance linearly through N speed steps."""

    def __init__(self, config: SpeedTrainerConfig | None = None) -> None:
        self.config = config or SpeedTrainerConfig()
        self._step_index = 0
        self._loops_in_step = 0
        self._finished = False

    @property
    def step_index(self) -> int:
        return self._step_index

    @property
    def loops_in_step(self) -> int:
        return self._loops_in_step

    @property
    def finished(self) -> bool:
        return self._finished

    def reset(self) -> None:
        self._step_index = 0
        self._loops_in_step = 0
        self._finished = False

    def current_speed(self) -> float:
        if self._finished:
            return round(float(self.config.end_speed), 4)
        return speed_for_step_index(
            self.config.start_speed,
            self.config.end_speed,
            self.config.step_count,
            self._step_index,
        )

    def on_loop_completed(self) -> float | None:
        """Record one A/B loop wrap; return new speed when a step boundary is crossed."""
        if not self.config.enabled:
            return None
        if self._finished:
            return None
        self._loops_in_step += 1
        if self._loops_in_step < self.config.loops_per_step:
            return None
        self._loops_in_step = 0
        at_last = self._step_index >= self.config.step_count - 1
        if at_last:
            self._finished = True
            return round(float(self.config.end_speed), 4)
        self._step_index += 1
        return self.current_speed()