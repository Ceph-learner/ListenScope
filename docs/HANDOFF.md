# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **分支**：`cursor/p3-ux-1-shortcuts-8c27`
- **证据提交**：`e7bc31f53c0a3ee2149ebebedc823875d7bd431f`（功能与测试；本交接在其后的文档提交里）
- **基线**：`main` @ `318f1122158aa29d003dea7c688af284f34c9758`
- **目标**：Issue #77，P3-UX-1 可自定义快捷键
- **结果**：设置页可编辑窗口快捷键，并立即生效。新增 `1`–`9` 跳转 A/B 书签、保留 `F1` 焦点帮助、`Ctrl+/` 速查、`F11` 切换全屏。覆盖项写入 `settings.json` 的可选字段 `shortcut_bindings`，`schema_version` 仍为 2。对话框在冲突时拒绝保存；写入和加载只保留不冲突的覆盖，默认键被其主人改走之后可以被别的动作占用。
- **关键路径**：`core/shortcut_bindings.py`、`core/settings_store.py`、`ui/main_window.py`、`ui/settings_dialog.py`、`ui/shortcut_cheatsheet.py`、`main.py`、`tests/test_p3_ux1_shortcuts.py`、`docs/review/PHASE3_VERIFY.md`、`docs/review/screens/p3_ux1_shortcuts_light.png`、`docs/review/screens/p3_ux1_shortcuts_dark.png`
- **测试**（Linux/offscreen，非 Windows 11 / 声卡 / GPU / exe）：
  - `QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=line`
  - 观察到：`1 failed, 487 passed, 12 skipped in 893.21s`
  - 失败项：`tests/test_audit3_regressions.py::test_benchmark_cancel_event_and_chunk_stem_alignment`，隔离子进程报 `ModuleNotFoundError: No module named 'scipy'`。该失败不在本 diff 的文件里。`pip install 'scipy>=1.10.0'` 之后单测仍是同一错误。
  - `QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short tests/test_p3_ux1_shortcuts.py`：`12 passed`
- **已知限制**：F11 在 Windows 无边框窗口上未实测。不要把这项写成目标机已验证。
- **未做**：#84 及其他未结 Phase 3 Issue。不要重做 #77。
- **下一步**：审阅本分支的 PR。通过后，下一项低优先级且当时无人占用的是 #84（P3-UX-8 可视化扩展）。
