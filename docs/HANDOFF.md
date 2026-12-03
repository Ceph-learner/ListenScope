# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **分支**：`cursor/p3-alg-1-beat-track-8c27`
- **证据提交**：`1e9129822fb24c78bd04116bbbfbf1e65c3f5712`
- **基线**：`main` @ `318f1122158aa29d003dea7c688af284f34c9758`
- **目标**：Issue #85，Ellis 风格节拍跟踪
- **结果**：实时 onset 包络上用 DP 选节拍，并在周期 T 与 2T 里选对齐更好的。`TempoEstimate` 增加可选 `downbeat_offset_sec`。离线 stem 的 ACF 路径没换。
- **测试**（Linux）：新测试加既有 tempo 用例 `8 passed in 0.71s`。Composer 报告 A-BENCH `rt_tempo` 仍是 90.91%，复审未重跑该基准。
- **下一步**：审阅本分支 PR。
