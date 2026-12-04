# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **当前分支与基线**：`cursor/p3-arch-3-binary-ipc-8c27`（基于 `main` @ `d4fb121`，含 #71 四个异常切片与 #74 生命周期/磁盘预算）
- **验证环境**：Linux Ubuntu 24.04 + `QT_QPA_PLATFORM=offscreen`（**非 Windows 11 RTX 5060 Ti 真机实测**）

## Issue #73（P3-ARCH-3 共享内存 PCM IPC）

- **变更摘要**：
  - 新增 `core/pcm_transport.py`：`PcmSharedBuffer`、`register` / `release_name` / `release_all`，输入/输出分轨块以短 JSON 控制行 + `multiprocessing.shared_memory` 传输（无 base64、无 PyTorch）。
  - `streaming/live_separator.py` 外部 `.venv-ai` worker 的大块 PCM 改走共享内存；输入段保留到同一 `seq` 的分轨回复被拷贝之后显式关闭并 unlink。Worker 先保留上一轮输出句柄并在下一轮读取或退出前关闭。保留 `os.dup`/`os.dup2` 与 `ready`/`stop`/`error` JSON 行。`_cleanup_worker_only` 在终止/join 外部子进程及读写线程后再调用 `release_all()`。
  - `ai/job_manager.py`：`emergency_stop` 在终止 worker 与 IPC 清理后调用 `release_all()`。
  - 新增 `tests/test_p3_arch3_pcm_transport.py`。
- **Windows 备注**：共享内存急停/残留段清理需在 Windows 11 目标机使用真实 `.venv-ai` 外部 worker 实测确认。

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
