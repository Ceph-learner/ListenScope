# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03
- **当前分支与基线**：`cursor/p3-arch-4-storage-threads-8c27` @ `e765c1fa26f60f886aca17fbae914c78812f6a02`（Issue #74：统一后台线程生命周期与磁盘预算）
- **验证环境**：Linux Ubuntu 24.04 + `QT_QPA_PLATFORM=offscreen`（**非 Windows 11 RTX 5060 Ti 真机实测**；线程 join 与磁盘清扫行为未在 Windows 上复测）

## Issue #74（P3-ARCH-4）

1. **`core/worker_lifecycle.BackgroundThreadLifecycle`**：每次 `begin_run` 新建 stop event 并递增 generation；不在重启时 `clear()` 旧 event；提供 `request_stop` / `join_async` / 同步 `stop`。
2. **接入**：`analysis/worker.AnalysisWorker`、`audio/system_loopback.WasapiSystemLoopbackBackend`、`audio/process_loopback.WasapiProcessLoopbackBackend` 主循环/看门狗、`streaming/live_separator` feed 协调线程。
3. **`core/storage_janitor.StorageJanitor`**：`stems/` ≤ 2 GiB（1 h 内目录不删）、`exports/` > 4 GiB 时删最旧文件（24 h 内不删）、`ai_perf_*.jsonl` ≤ 14 天且 ≤ 32 MiB；启动时 daemon 清扫 + `PerformanceLogger.log_job` 后轻量 perf 清扫。
4. **CI**：`.github/workflows/tests.yml` 新增独立 `arch4-gates` 作业（A-BENCH、i18n AST、`pip install . --dry-run`）。
5. **测试**：`tests/test_p3_arch4_lifecycle_storage.py`。

**Linux 测试命令（本环境已跑）**：

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=line -m "not perf"
```

结果：`478 passed, 12 skipped, 1 deselected`，另有 2 条失败。`test_w1_system_loopback_follows_default_device_change_without_stream_error` 因 `_capture_loop` 签名被拆行而扫不到函数体，已把 `self` 放回定义行后复测通过。`test_benchmark_cancel_event_and_chunk_stem_alignment` 的子进程设置了 `PYTHONNOUSERSITE=1`，本机 scipy 只在用户目录，子进程报 `No module named scipy`；这不是本次线程改动引入的，CI 把 scipy 装进环境后应能导入。

聚焦复测：

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short \
  tests/test_p3_arch4_lifecycle_storage.py \
  tests/test_review_phase2d.py::test_w1_system_loopback_follows_default_device_change_without_stream_error \
  tests/test_review_phase1.py::test_e5_system_loopback_retries_up_to_max_device_reconnects \
  tests/test_review_phase2a.py::test_e15_live_separator_does_not_reuse_cleared_stop_event \
  tests/test_phase2_ring_buffer.py::test_performance_logger_writes_bounded_jsonl
```

---

- **历史基线**：`main` @ `8285509`（PR #41）
- **历史验证环境**：GitHub Actions `windows-latest` offscreen CI（Run [#45216747073](https://github.com/Ceph-learner/ListenScope/actions/runs/45216747073) 双绿）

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
