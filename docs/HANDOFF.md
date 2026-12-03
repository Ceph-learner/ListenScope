# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **分支**：`cursor/p3-ux-4-piano-spectrum-8c27`
- **证据提交**：`0d1da8122c6c6fc00d260851c5657b47930a5f40`
- **基线**：`main` @ `318f1122158aa29d003dea7c688af284f34c9758`
- **目标**：Issue #80，钢琴键盘、选区平均谱、MIDI 对数刻度
- **结果**：FFT 下方有钢琴键，颜色跟能量，点击本地正弦试听。框选时间后 FFT 显示该段平均谱。频率轴可选 MIDI 等距，标签含 Hz 和音名。`schema_version` 仍为 2。
- **测试**（Linux/offscreen）：`9 passed, 1 warning in 1.40s`。未做 Windows 声卡验证。
- **下一步**：审阅本分支 PR。
