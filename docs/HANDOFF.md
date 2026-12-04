# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **当前分支与基线**：`cursor/p3-arch-4-storage-threads-8c27` @ `e765c1fa26f60f886aca17fbae914c78812f6a02`（Issue #74：统一后台线程生命周期与磁盘预算；已包含 `main` 与 #71 全部四个静默异常切片 #129/#130/#131/#132）
- **验证环境**：Linux Ubuntu 24.04 + `QT_QPA_PLATFORM=offscreen`（**非 Windows 11 RTX 5060 Ti 真机实测**；线程 join 与磁盘清扫行为未在 Windows 上复测）

## Issue #74（P3-ARCH-4）

1. **`core/worker_lifecycle.BackgroundThreadLifecycle`**：每次 `begin_run` 新建 stop event 并递增 generation；不在重启时 `clear()` 旧 event；提供 `request_stop` / `join_async` / 同步 `stop`。
2. **接入**：`analysis/worker.AnalysisWorker`、`audio/system_loopback.WasapiSystemLoopbackBackend`、`audio/process_loopback.WasapiProcessLoopbackBackend` 主循环/看门狗、`streaming/live_separator` feed 协调线程。
3. **`core/storage_janitor.StorageJanitor`**：`stems/` ≤ 2 GiB（1 h 内目录不删）、`exports/` > 4 GiB 时删最旧文件（24 h 内不删）、`ai_perf_*.jsonl` ≤ 14 天且 ≤ 32 MiB；启动时 daemon 清扫 + `PerformanceLogger.log_job` 后轻量 perf 清扫。
4. **CI**：`.github/workflows/tests.yml` 新增独立 `arch4-gates` 作业（A-BENCH、i18n AST、`pip install . --dry-run`）。
5. **测试**：`tests/test_p3_arch4_lifecycle_storage.py`。

聚焦复测（Linux/offscreen）：

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short \
  tests/test_p3_arch4_lifecycle_storage.py \
  tests/test_review_phase2d.py::test_w1_system_loopback_follows_default_device_change_without_stream_error \
  tests/test_review_phase1.py::test_e5_system_loopback_retries_up_to_max_device_reconnects \
  tests/test_review_phase2a.py::test_e15_live_separator_does_not_reuse_cleared_stop_event \
  tests/test_phase2_ring_buffer.py::test_performance_logger_writes_bounded_jsonl
```

---

## 已完成切片（#71）

1. **AI 模块切片（PR #129，`main` @ `b76e572`）**：
   - 证据提交：`3a37909d980841cf0a48ae89183816c1fd23abce`
   - 结果：`ai/job_manager.py`、`ai/worker.py`、`ai/resource_guard.py` 里非清理类 `except Exception: pass` 改为 debug 日志。close/unload/drain 仍是 pass，并注明是清理。
   - 测试：`tests/test_p3_arch1_ai_exceptions.py`：`6 passed in 0.03s`（源码扫描，非 Windows/GPU 实测）。
2. **分轨与音频切片（PR #130，`main` @ `a0f9658`）**：
   - 证据提交：`c40fc182d31c8c3796a4566e910281bcbeba0b07`
   - 结果：`live_separator`、`benchmark`、`playback`、两路 loopback、`core/logging.py` 里非清理类 `except Exception: pass` 改为 debug 日志。关闭/终止仍是 pass 并注明清理。
   - 测试：`tests/test_p3_arch1_audio_exceptions.py`：`11 passed, 1 skipped in 0.06s`（源码扫描，非 Windows/GPU 实测）。
3. **界面入口切片（`cursor/p3-arch-1-ui-exceptions-8c27`）**：
   - 结果：`ui/main_window.py` 14 处、`main.py` 12 处、`ui/acid_style.py` 8 处非清理异常改为 debug 日志。关闭和拆卸仍是 pass 并注明清理。
   - 测试：`tests/test_p3_arch1_ui_exceptions.py`：`6 passed in 0.11s`（源码扫描，非 Windows/GPU 实测）。
4. **其余产品模块切片（`cursor/p3-arch-1-rest-exceptions-8c27`）**：
   - 证据提交：`d4ca026306215eeb6258fdabd8831804f4341293`
   - 结果：core、separation、部分 ui、脚本和打包 spec 里 26 处非清理类 `except Exception: pass` 改为 debug 日志，15 处清理仍是 pass 并注明清理。没动 #129/#130/#131 已覆盖的文件。
   - 测试：`tests/test_p3_arch1_rest_exceptions.py`：`36 passed in 0.39s`（源码扫描，非 Windows/GPU 实测）。

---

- **历史基线**：`main` @ `8285509`（PR #41）
- **历史验证环境**：GitHub Actions `windows-latest` offscreen CI（Run [#45216747073](https://github.com/Ceph-learner/ListenScope/actions/runs/45216747073) 双绿）
