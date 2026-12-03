# Phase 3 Verification — P3-UX-6 (Linux/offscreen)

- **验证环境**：Linux Ubuntu + `QT_QPA_PLATFORM=offscreen`（非 Windows 11 RTX 5060 Ti 真机实测）
- **说明**：Ellis 2007 动态规划节拍跟踪 **未纳入本变更**，仍由 [#85](https://github.com/Ceph-learner/ListenScope/issues/85) / P3-ALG-1 负责。

| ID | 状态 | 测试 / 证据 | 说明 |
| --- | --- | --- | --- |
| P3-UX-6 | `CONFIRMED` | `tests/test_p3_ux6_beat_lights.py` | BPM 卡片拍灯（拍号 1–12）、Tap 四间隔离散度、`TempoEstimate.downbeat_offset_sec` + `align_downbeat` + 同步检测 BPM 相位对齐；截图 `docs/review/screens/p3_ux6_beat_lights_light.png` / `_dark.png`。Linux/offscreen only。 |
