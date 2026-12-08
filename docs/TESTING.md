# 测试与基准指南（Testing Guide）

## 一、测试分层

1. **Core 自动化回归测试（`tests/test_*.py`）**
   - 在无 GPU、无真实声卡的 Core 环境中运行：
     ```bash
     QT_QPA_PLATFORM=offscreen python -m pytest -q --tb=short
     ```
   - 覆盖配置迁移（schema 2）、i18n 四语完整性、分析算法正确性、UI 布局与无障碍/遥测回归、子进程 Worker 协议与内存护栏模拟等。
   - **禁止放宽既有测试断言**。

2. **算法基准测试（`tests/bench/`）**
   - `tests/bench/algo_benchmark.py`（A-BENCH）：合成标准信号评估频谱、音准、和弦、调性、BPM 精度与延迟。
   - `tests/bench/realistic_mix.py`：贴近真实编曲混音的多轨合成基准。
   - 运行方式：
     ```bash
     python tests/bench/algo_benchmark.py --json
     PYTHONPATH=. python tests/bench/realistic_mix.py --json
     ```
   - **冻结规则**：`tests/bench/` 为只读冻结基准，任何开发任务不得修改基准用例以迎合算法改动；修改 `analysis/` 时必须对比改动前后两套基准输出，确保无退步。

3. **无硬件冒烟与真机 Windows 验收**
   - 无声卡冒烟：`python main.py --simulate --headless-smoke`。
   - 真实 Windows 11 + 声卡 + GPU 分轨 + Cubase 导入验收需在目标机手动执行，结果记录在 [WINDOWS_TEST_REPORT.md](WINDOWS_TEST_REPORT.md)（Linux/offscreen 结果不得写成 Windows 实机已验证）。

## 二、如何编写回归测试

- UI 测试须兼容 `QT_QPA_PLATFORM=offscreen`，避免依赖真实音频设备或系统弹窗阻塞。
- 涉及 `settings` 的测试须使用临时目录（`tmp_path`），不读写仓库根目录配置。
- 涉及 AI/MIDI 子进程的测试可使用 `tests/conftest.py` 中的轻量模拟环境或 mock，不依赖下载外部模型权重。

## 三、调试环境变量与诊断命令

- `LISTENSCOPE_DEBUG_RESTART_AFTER_S=<秒>`：仅在显式设置时生效（默认未启用）。主窗口显示后在指定秒数后调用一次 `restart_application()` 并记录 warning 日志，用于真机验证无需先完成一键配置即可触发「立即重启」；启动新实例前会自动从子进程环境中移除该变量，避免无限重启。
- 默认播放设备热切换诊断（Windows）：
  ```bash
  python -m audio.system_loopback --probe-default [--seconds 15]
  ```
  每秒通过 `IMMDeviceEnumerator::GetDefaultAudioEndpoint` 打印一次当前时间、`HRESULT`、默认渲染端点 ID 与设备名，用于在目标机独立验证默认设备切换检测是否工作（不依赖捕获流）。

## 四、在 Windows 本机运行全量测试

### 1. 与 CI 一致的环境变量与 PowerShell 启动命令

GitHub Actions 的 `pytest-windows`（见 [`.github/workflows/tests.yml`](../.github/workflows/tests.yml)）固定设置三个环境变量：

| 变量 | 值 | 作用 |
| --- | --- | --- |
| `QT_QPA_PLATFORM` | `offscreen` | 无头运行 PySide6/PyQtGraph 界面测试，避免弹窗阻塞 |
| `QT_QPA_FONTDIR` | `C:\Windows\Fonts` | 让 Qt `offscreen` 平台找到系统字体；未设置时 Qt 会报 `QFontDatabase: Cannot find font directory .../PySide6/lib/fonts`，导致文字宽度/截断度量失真 |
| `PYTHONUTF8` | `1` | 强制 Python I/O 使用 UTF-8（避免 Windows 默认 cp936 读取源码/日志/JSON 报编码异常） |

在本机 PowerShell 中推荐命令：

```powershell
# 运行前排查是否存在残留的自定义环境覆盖（如 LISTENSCOPE_AI_PYTHON 等）
Get-ChildItem Env: | Where-Object { $_.Name -match '^(LISTENSCOPE|QT|PYTHON)' } | Sort-Object Name

$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
$env:PYTHONUTF8 = "1"
.\.venv-core\Scripts\python.exe -m pytest -v -m "not perf" --tb=short -o faulthandler_timeout=180
```

### 2. `tests/conftest.py` 自动补字体目录行为

[`tests/conftest.py`](../tests/conftest.py) 会在任何测试导入 `PySide6` 或创建 `QApplication` 之前执行 `_ensure_windows_qt_fontdir()`：仅当 `sys.platform == "win32"`、环境变量 `QT_QPA_FONTDIR` 尚未设置、且 `C:\Windows\Fonts` 目录存在时，自动调用 `os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")`；若用户或 CI 已显式设置该变量则绝不覆盖。

该机制解决了 Windows 本机未手动设置 `QT_QPA_FONTDIR` 时以下字体度量类回归的误报：
- `tests/test_phase10_gui_smoke.py::test_desktop_gui_headless_smoke_capture_settings_and_emergency_stop`
- `tests/test_review_phase2e.py::test_er_3_estop_never_truncated_and_resource_capsule_adaptive`
- `tests/test_review_phase2h.py::test_h2_chroma_narrow_125_with_banner_and_ab_dock_shows_chroma_bars_and_tempo_buttons`
- `tests/test_review_phase2h.py::test_h4_status_bar_device_name_elided_with_tooltip_and_actual_device`
- `tests/test_topbar_capsule_overflow.py::test_debounced_relayout_triggers_on_capsule_widening_only`

### 3. 仓库旁存在真实 `.venv-ai` 时的测试隔离

当本地工作树或 `.venv-core` 上级目录旁存在真实 `.venv-ai` 时，产品代码中的 `_discover_ai_python_executable()` 会沿 `ROOT`、`Path.home() / ".listenscope"` 及 `sys.executable` 及其上级目录自动发现该环境，并在控制器启动时拉起 `ListenScope-ExtAIProbe` 后台探测线程。

为此，[`tests/conftest.py`](../tests/conftest.py) 提供了显式 fixture **`isolate_ai_python_discovery`**（刻意不设为全局 `autouse`，以免掩盖专门验证自动发现逻辑的用例），通过将 `main.ROOT`、`Path.home()`、`sys.executable` 重定向至 `tmp_path` 并清理 `LISTENSCOPE_AI_PYTHON` / `LISTENSCOPE_MIDI_PYTHON`，使快速/全量扫描范围完全落在临时目录内。目前已显式接入以下隔离用例：
- [`tests/test_startup_help_bootstrap_fixes.py`](../tests/test_startup_help_bootstrap_fixes.py)（含 `test_nonblocking_startup_pytorch_scan_and_ui_tick_drain`、`test_help_badge_parentless_hidden_and_zero_stray_toplevel_flashes`、`test_tooltip_guard_strictly_allows_help_badges_only`）
- [`tests/test_phase10_gui_smoke.py`](../tests/test_phase10_gui_smoke.py)（全部 5 个 GUI 冒烟与弱引用即刻回收检查，含 `test_gui_smoke_tests_leave_no_uncollected_controller_or_window_cycle`）
- [`tests/test_review_phase2d.py`](../tests/test_review_phase2d.py)（`test_w2_force_quit_from_hidden_tray_quits_app_hides_tray_and_has_exit_watchdog`、`test_w10_ui_tick_isolates_queue_handler_exceptions`）
- [`tests/test_windows_defaults_and_midi_routing.py`](../tests/test_windows_defaults_and_midi_routing.py)（`test_p0_ram_guardrail_refusal_shows_available_ram_and_reason`）

### 4. `git` PATH 要求与低空闲内存资源隔离

- **`git` 须在 `PATH` 上**：[`tests/test_review_phase2d.py`](../tests/test_review_phase2d.py) 中的 `test_w9_dev_build_displays_real_version_with_git_short_sha` 会调用 `git` 获取未打 tag 开发版的短 SHA（如 `1.1.1-dev+ad81196`），Windows 本机运行全量测试前需确认 `git --version` 在当前终端 `PATH` 可用。
- **低空闲内存时的资源隔离**：AI 分轨启动门槛默认要求可用 RAM ≥ 3072 MiB。为避免本机剩余内存紧张时（如仅余 0.5–1.2 GB）误触发非内存门槛测试失败，[`tests/conftest.py`](../tests/conftest.py) 提供了显式 fixture **`fake_ample_resources`**（刻意不设为全局 `autouse`，不掩盖 `test_resource_manager.py`、`test_resource_leaks.py`、`test_review_phase2f.py::test_f11`、`test_windows_defaults_and_midi_routing.py::test_p0` 等内存门槛回归），子进程用例亦显式注入了 `SimulationOverrides`。目前已隔离以下 AI 提交与流程用例：
  - `tests/test_p3_5_ab_absolute_frame_lock.py::test_append_a_nudge_during_live_capture_does_not_shift_locked_selection`
  - `tests/test_p3_5_mixer_empty_selection_ux.py::test_p3_5_idle_hides_zero_progress_and_separates_selected_vs_recent30_and_4lang_i18n`
  - `tests/test_p3_5_mixer_empty_selection_ux.py::test_p3_5_narrow_1093x566_at_125_scale_both_flows_visible_and_actionable`（子进程脚本内显式设置 `SimulationOverrides`）
  - `tests/test_p3_arch3_pcm_transport.py::test_ai_job_manager_emergency_stop_clears_pcm_registry`
  - `tests/test_audit3_regressions.py::test_ab_player_rejects_rolled_out_range_and_controller_syncs_stems`



