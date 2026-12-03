# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **分支**：`cursor/p3-ux-7-practice-coach-8c27`
- **证据提交**：`3eed4838eef45fd5f2a52ea6216590b46e467be2`
- **基线**：`main` @ `318f1122158aa29d003dea7c688af284f34c9758`
- **目标**：Issue #83，练习反馈与首次运行引导
- **结果**：跟弹按相关度给绿/琥珀/红。音准 0–100，没有音高时不给分。练习秒数和连续天数只存在本地。首次三步引导可关闭并记住。`schema_version` 仍为 2。
- **测试**（Linux/offscreen）：`6 passed in 3.00s`。未做 Windows 声卡验证。
- **下一步**：审阅本分支 PR。
