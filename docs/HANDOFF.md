# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **当前分支与基线**：`cursor/p3-arch-2-split-services-8c27`（已合并 `main` @ `d4fb121`；Issue #72 服务拆分 + 方案 1 恢复 `submit_job` 单一资源准入来源；**未在 Windows 11 真机验证**）
- **验证环境**：Linux + `QT_QPA_PLATFORM=offscreen` 与 GitHub Actions `windows-latest` offscreen CI（**非 Windows 11 RTX 5060 Ti 真机实测**）

## Issue #72（P3-ARCH-2）本轮

- 新增 Qt-free 模块：`core/export_service.py`（`plan_ab_export`）、`core/track_monitor_service.py`、`core/ai_job_orchestrator.py`（`decide_ai_launch` 负责 `live_separator_active` 互斥编排）；`ListenScopeController` 移除 `_on_start_ai_separation` 中的重复 `can_start_ai_job` 前置检查，恢复 `AIJobManager.submit_job()` 作为唯一资源准入判断源头。
- `ui/main_window.py`：窗口最小化/最大化/关闭按钮提取为 `_build_window_controls()`。
- `ui/settings_dialog.py`：AI/MIDI 环境页提取为 `_build_ai_environment_section()`。
- `ui/acid_style.py`：`_acid_controls_qss` 拆为 `_qss_buttons` / `_qss_inputs` / `_qss_tables` 拼接，输出字节不变。
- **测试**：`tests/test_p3_arch2_services.py` 补全 controller 级拒批测试（单横幅、`task_dir` 清理、UI 重置及准入顺序保持）。

---

## Issue #74（P3-ARCH-4）

1. **`core/worker_lifecycle.BackgroundThreadLifecycle`**：每次 `begin_run` 新建 stop event 并递增 generation；不在重启时 `clear()` 旧 event；提供 `request_stop` / `join_async` / 同步 `stop`。
2. **接入**：`analysis/worker.AnalysisWorker`、`audio/system_loopback.WasapiSystemLoopbackBackend`、`audio/process_loopback.WasapiProcessLoopbackBackend` 主循环/看门狗、`streaming/live_separator` feed 协调线程。
3. **`core/storage_janitor.StorageJanitor`**：`stems/` ≤ 2 GiB（1 h 内目录不删）、`exports/` > 4 GiB 时删最旧文件（24 h 内不删）、`ai_perf_*.jsonl` ≤ 14 天且 ≤ 32 MiB；启动时 daemon 清扫 + `PerformanceLogger.log_job` 后轻量 perf 清扫。
4. **CI**：`.github/workflows/tests.yml` 新增独立 `arch4-gates` 作业（A-BENCH、i18n AST、`pip install . --dry-run`）。
5. **测试**：`tests/test_p3_arch4_lifecycle_storage.py`。

## 已完成切片（#71）

1. **AI 模块切片（PR #129，`main` @ `b76e572`）**：`tests/test_p3_arch1_ai_exceptions.py` `6 passed`。
2. **分轨与音频切片（PR #130，`main` @ `a0f9658`）**：`tests/test_p3_arch1_audio_exceptions.py` `11 passed, 1 skipped`。
3. **界面入口切片（PR #131，`main` @ `2b05139`）**：`tests/test_p3_arch1_ui_exceptions.py` `6 passed`。
4. **其余产品模块切片（PR #132，`main` @ `d342ef6`）**：`tests/test_p3_arch1_rest_exceptions.py` `36 passed`。

---

- **历史基线**：`main` @ `8285509`（PR #41）
- **历史验证环境**：GitHub Actions `windows-latest` offscreen CI（Run [#45216747073](https://github.com/Ceph-learner/ListenScope/actions/runs/45216747073) 双绿）
