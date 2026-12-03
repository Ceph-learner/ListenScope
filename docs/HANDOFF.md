# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03
- **当前分支与基线**：`cursor/p3-win-snap-layouts-8c27` @ `dad920d8730ff2b4030070db92839485eb1d17bd`；Issue **#76** Snap Layouts
- **验证环境**：Linux + `QT_QPA_PLATFORM=offscreen`（**非 Windows 11 真机**；Snap Layouts 悬停菜单与多显示器拖动 **未在 Windows 实机验收**）

## Issue #76（进行中，offscreen 已验）

1. 新增 [`ui/snap_layout.py`](../ui/snap_layout.py)：`snap_hit_test` / `logical_rect_to_device`（无 ctypes），供 `WM_NCHITTEST` 在最大化按钮区域返回 `HTMAXBUTTON`（9）。
2. [`ui/main_window.py`](../ui/main_window.py)：`setMinimumSize(500, 520)`（宽度降至 500 以进入 Snap 分屏区）；Windows 仅在 `frameless` 下覆写 `nativeEvent` 处理 `WM_NCHITTEST` / `WM_NCLBUTTONDOWN` / `WM_NCLBUTTONUP`；保留 `win_max_btn.clicked` 路径。
3. **Linux/offscreen 测试**：审阅复跑命中测试、小窗口适配和顶栏收起，**7 passed**。
4. **待 Windows 11 真机**：悬停最大化按钮弹出 Snap Layouts、分屏贴靠、`125%`/`150%` 多屏拖动坐标——见 Issue #76 验收标准。

---

- **历史基线**：`main` @ `8285509`（PR #41 合并 Phase 2D #40）
- **历史验证**：GitHub Actions `windows-latest` offscreen CI（Run [#45216747073](https://github.com/Ceph-learner/ListenScope/actions/runs/45216747073) 双绿；**非 RTX 5060 Ti 真机**

## 本轮已完成内容

1. **Issue #31（Phase 1，30 条）**：已合并至 `main`（`d3d2edc`，PR #34）。
2. **Issue #32（Phase 2A/2B/2C + `U-B34`）**：已合并至 `main`（`e4c49e8` / `86938ef` / `1601344` / `6fe01c5`）。
3. **Issue #40（Phase 2D，Windows 实测回归修复 W1–W15）**：已合并至 `main`（`8285509`，PR #41，来源分支 `fix/review-p2d-windows` @ `8e1f220`）：
   - **Round 1（W1–W9）**：默认输出设备热切换重连、托盘退出看门狗与 `_ACTIVE_SUBPROCS` 清理（含 `WasapiProcessLoopbackBackend.start()` 重置 `_closing`）、bass MIDI 八度鬼音后处理与 30–400 Hz 约束、系统动画开关同步、频谱自适应纵轴刻度与 `1093×566` `_history_box` 修复、Windows CI 6 项 pytest 失败修复、`windows-latest` offscreen CI 作业、Snap Layouts 延期说明、安全音频测试规格与 `core/version.py` 开发版本号。
   - **Round 2（W10–W15 + W2 关闭按钮行为）**：`handle_ai_result` 枚举修复 + AST 守护 + `_on_ui_tick` 分队列异常隔离（W10）；新增冻结 `tests/bench/realistic_mix.py` 与 `baseline_6fe01c5_realistic.json`，`analysis/tempo.py` 调优后 `realistic_mix` BPM Acc1 `40.0% → 86.67%`、Acc2 `66.67% → 100.0%`、非节奏负样本 `100.0%` 返回 `None`，原有 `A-BENCH` 无退化（W11）；多声部 175 Hz 低通 + ×8 降采样低音回退与静音防误判（W12）；2×2 `ViewBox` 数据区高度 `>= 80 px`、默认精简 A/B、波形自动增益/固定 `±1` 切换按钮与 Chroma 秒轴（W13）；`close_behavior` 全链路持久化 + 设置页入口 + Inno Setup `CloseApplications/AppMutex`（W2）；AI 空闲低内存（2048–3072 MB）显示琥珀色「内存偏低」并留存 `docs/WINDOWS_TEST_REPORT.md`（W14）；水印/顶栏拉伸/SMTC 精简/轨名省略/页脚字距打磨（W15）。
   - **Issue #37 R4-1 备注**：已补充发布时统一 `pyproject.toml`、`scripts/installer.iss` 和 `core/version.py` 的 `_FALLBACK_BASE_VERSION` 为 `1.1.0`。
4. **测试与 CI 基线**：
   - GitHub Actions Run [#45216747073](https://github.com/Ceph-learner/ListenScope/actions/runs/45216747073)（`8e1f220`）：`pytest`（`ubuntu-latest`，4m9s）与 `pytest-windows`（`windows-latest`，7m41s）双绿；
   - `tests/test_review_phase2d.py`：`20 passed`；`tests/bench/` 冻结基准零退化。

## 下一步计划

1. 在目标机（Windows 11 + RTX 5060 Ti 8 GB + 16 GB RAM）按 [`docs/review/WINDOWS_RETEST.md`](review/WINDOWS_RETEST.md) 完成待实测项：**`W1`、`W2`、`W3`、`W5`、`W11`（本机音乐）、`W12`、`W13`（125%/150% 截图）、`W14`**。
2. 真机全部通过后关闭 Issue #40、#31、#32，再按 Issue #37 进入发布准备（含 R4-1 统一 `1.1.0` 版本号）。
