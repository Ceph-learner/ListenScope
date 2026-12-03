# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **分支**：`cursor/p3-ux-2-ab-speed-8c27`
- **证据提交**：`9c369a8656630cceefe35fa3399abdf8acd81fcf`
- **基线**：`main` @ `318f1122158aa29d003dea7c688af284f34c9758`
- **目标**：Issue #78，A/B 微调、节拍吸附、0.25x–1.5x 连续变速
- **结果**：速度改为滑块；微调步长 10 ms / 50 ms / 1 拍；播放中 `[` `]` 在播放头设 A/B；Shift 拖动吸附到更近的起音或拍点。WSOLA 下限改为 0.25x，常数未重调。绝对帧锁定仍在。
- **测试**（Linux/offscreen）：上述相关测试 `10 passed` 与练习测试 `16 passed`。未做 Windows 声卡验证。
- **下一步**：审阅本分支 PR。不要在本分支重做 #77/#82/#84。
