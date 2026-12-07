# AI 协同报告

记录多 AI 协同的验证、修改、复审过程、建议采纳情况、测试结果与下轮调度调整（仅保留脱敏工程结论，不含凭据与会话标识）。

## 2026-12-03｜Issue #73 P3-ARCH-3（共享内存 PCM IPC）

- **任务范围**：Issue #73 — 实时分轨外部 worker 大块 PCM 由 JSON+base64 改为 `multiprocessing.shared_memory` + 短 JSON 控制头；急停清理注册表。
- **模型**：`composer-2.5`
- **协同分工**：Composer 实现传输层与接线。审阅后补了一处时序：输入共享内存要等到同一序号的分轨回复拷贝完成再 unlink，避免下一块到来时提前释放。后续补充修复创建者 `PcmSharedBuffer` 句柄显式保存关闭及 `_cleanup_worker_only()` 在子进程与读写线程退出后再调用 `release_all()`。
- **测试结果**：
  - Linux/offscreen：`tests/test_p3_arch3_pcm_transport.py` 传输测试、急停清理、live separator 取消/畸形包/worker 退出、句柄生命周期回归通过；
  - Windows 11 真机三场景实测全部通过（场景 1：mock 连续 25 块正常停止，`recorded_names=75`、`historical_attach_checks=900`、`registry_left=0`、`leaked=[]`；场景 2：真实 worker 运行中紧急停止，`alive=True`、`recorded=1`、`registry_left=0`、`leaked=[]`；场景 3：真实 worker 推理中 `taskkill` 强杀，`registry_left=0`、`leaked=[]`）。场景 1 另发现 `sep.stop()` 后 mock worker 退出码为 `1`（走了 `terminate` 回退路径），已单开后续 Issue 追踪、不阻塞合并。

## 2026-12-03｜Issue #88 P3 算法（音分 / 转调 HMM / diatonic 轮廓）

- **任务范围**：GitHub Issue #88——全局调律音分估计、chroma 滤波器组偏移、24 态转调 HMM 分段、`"diatonic"` 轮廓与回归测试；未改 `tests/bench/*`。
- **模型 ID**：`composer-2.5`
- **测试结果（Linux offscreen）**：
  - `QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short tests/test_p3_alg4_key_tune.py tests/test_key_detection_accuracy.py tests/test_phase3_analysis.py::test_krumhansl_schmuckler_key_detection_and_modulation` → **11 passed**
- **Windows 目标机**：未验证（仅 Linux/offscreen）。
- **备注**：`KeyDetector.estimate()` 保留原相关性胜者与既有 `modulation_hint` 半窗逻辑；HMM 分段供 `track_key_modulations` 与新增单测使用。

## 2026-12-03｜Issue #89 Phase 3 可选深度后端（拒绝集成）

- **模型**：`composer-2.5`
- **任务范围**：评估并登记 madmom、CREPE、BeatNet 的拒绝原因；worker 预检；PROVENANCE/HANDOFF 结论；不添加新依赖或权重。
- **测试结果（Linux/offscreen）**：`tests/test_p3_alg5_deep_backends.py`（见当轮 pytest 汇总行）。
- **未验证**：Windows 11 + RTX 5060 Ti GPU/音频真机。
- **建议采纳**：Issue #89 以书面结论结案（不集成）；Demucs/MDX 既有 `model_id` 行为不变。

## 2026-12-03｜Issue #74 P3-ARCH-4（线程生命周期 + 磁盘 janitor）

- **模型**：`composer-2.5`（Cloud Agent）
- **任务**：Issue #74 — `BackgroundThreadLifecycle`、`StorageJanitor`、worker/loopback/live feed 接入、CI `arch4-gates`、测试与文档。
- **测试结果（Linux/offscreen）**：
  - 全量 `python -m pytest -q --tb=line -m "not perf"`：**478 passed**，12 skipped。
  - `test_w1_system_loopback_follows_default_device_change_without_stream_error` 曾因 `_capture_loop` 定义被拆行而失败，签名改回单行后复测通过。
  - `test_benchmark_cancel_event_and_chunk_stem_alignment` 在本机失败：隔离子进程 `PYTHONNOUSERSITE=1`，scipy 只装在用户目录。CI 安装 `requirements-core.txt` 后应可导入。
- **审阅**：主代理复核了 per-run stop event 绑定，以及性能日志不删除最新一天的文件。未记录 token 用量。Windows 线程与磁盘清扫未在目标机验证。

## 2026-11-22｜Issue #31 Phase 1（验证 → 修改 → 复审）

- **任务范围**：Issue #31 全部 30 条（引擎/打包 7 条、算法 7 条、UI/i18n 16 条）。
- **协同分工**：
  - **审查输入**：只读审计生成 Issue #31 待验证清单。
  - **验证者 / 复审者（Neon）**：在 `fix/review-phase1` 编写 30 条严格 `xfail` 复现测试（[test_review_phase1.py](../tests/test_review_phase1.py)）与交接表（[PHASE1_VERIFY.md](review/PHASE1_VERIFY.md)）；复审全部 6 个提交并补充 `E1` `TypeError` 回退容错与测试。
  - **修改者（Hydrogen）**：按 5 个批次顺序完成 30 条修复并更新交接表 SHA。
- **建议采纳与误报统计**：
  - `CONFIRMED`：27 条（全部采纳并修复）；
  - `NEEDS_TARGET`：3 条（`E1`、`U-B04`、`U-B21`，已做云端契约测试并沉淀至 [WINDOWS_RETEST.md](review/WINDOWS_RETEST.md)）；
  - `FALSE_POSITIVE`：0 条。
- **测试结果（Linux/offscreen 验证）**：
  - `tests/test_review_phase1.py`：`31 passed`；
  - 全量 `QT_QPA_PLATFORM=offscreen python -m pytest -q --tb=short`：`250 passed, 6 skipped`（0 failed）。
- **下轮调度调整**：
  - Phase 2（Issue #32）拆分为 `2A 引擎` → `2B 算法` → `2C UI` 三批串行合并，避免跨模块改动（如 `analysis/worker.py` 与后台采样 `E6`→`U-B07`）冲突。

## 2026-11-22｜Issue #32 Phase 2A 引擎（验证 → 修改 → 复审 → 返修复审）

- **任务范围**：Issue #32 引擎 13 条（`E2, E3, E4, E6, E7, E8, E11, E12, E14, E15, E16, E17, E18`）。
- **协同分工**：
  - **验证者 / 复审者（Neon）**：在 `fix/review-p2a-engine` 编写 13 条严格 `xfail` 复现测试（[test_review_phase2a.py](../tests/test_review_phase2a.py)）与交接表（[PHASE2A_VERIFY.md](review/PHASE2A_VERIFY.md)）；首轮复审检出 `E2` 冻结态 `-m`/`cwd` 路径污染并退回；二次复审全量通过。
  - **修改者（Hydrogen）**：按 4 组顺序逐条提交修复（`dbf7f94..7393615`），返修 `E2`（`d4ad1a5`）抽出共用 `_prepare_external_launch` 并补全冻结态 mock 单测。
- **建议采纳与误报统计**：
  - `CONFIRMED`：12 条（全部采纳并修复）；
  - `NEEDS_TARGET`：1 条（`E2`，已做冻结态 mock 契约测试并沉淀至 [WINDOWS_RETEST.md](review/WINDOWS_RETEST.md)）；
  - `FALSE_POSITIVE`：0 条。
- **测试结果（Linux/offscreen 验证）**：
  - `tests/test_review_phase2a.py`：`14 passed`；
  - 全量 `QT_QPA_PLATFORM=offscreen python -m pytest -q --tb=short`：`264 passed, 6 skipped`（0 failed）。
- **下轮调度调整**：
  - 进入 `2B 算法`（`fix/review-p2b-algo`），由验证者先建 `A-BENCH` 合成基准并锁定修改前基线指标，再验证其余 18 条算法项。

## 2026-11-22｜Issue #32 Phase 2B 算法（冻结基准 → 验证 → 修改 → 复审）

- **任务范围**：Issue #32 算法 19 条（`A-BENCH` + 18 条算法缺陷：`A-H1, A-H2, A-M6, A-H3, A-M2, A-L9, A-H4, A-L6, A-H5, A-L7, A-L3, A-M4, A-L10, A-M5, A-L2, A-L4, A-L5, A-PERF`）。
- **协同分工**：
  - **验证者 / 复审者（Neon）**：建立并冻结全黑盒公开入口基准 [algo_benchmark.py](../tests/bench/algo_benchmark.py) 与 [baseline_e4c49e8.json](../tests/bench/baseline_e4c49e8.json)，编写 19 条复现测试（[test_review_phase2b.py](../tests/test_review_phase2b.py)）；复审确认 `tests/bench/` 0 字节改动、独立三方对比零退化、slash 和弦与 `A-H1` 游标/追帧上限/CPU 耗时全部达标。
  - **修改者（Hydrogen）**：按 5 组顺序完成全部 19 条修复并记录前后基准对比（[bench_after_p2b.json](review/bench_after_p2b.json)）。
- **建议采纳与误报统计**：
  - `CONFIRMED`：19 条（全部采纳并修复；`A-M6` UI `×2/÷2` 按钮并入 2C，`A-H1` Windows 真机定时周期分布保留在 [WINDOWS_RETEST.md](review/WINDOWS_RETEST.md)）；
  - `FALSE_POSITIVE`：0 条。
- **测试结果（Linux/offscreen 验证）**：
  - `tests/test_review_phase2b.py`：`19 passed`；
  - 全量 `QT_QPA_PLATFORM=offscreen python -m pytest -q --tb=short`：`283 passed, 6 skipped`（0 failed）；
  - 冻结 `A-BENCH`：`REGRESSIONS: NONE`。
- **下轮调度调整**：
  - 进入 `2C UI`（`fix/review-p2c-ui`），并入 `A-M6` 的 `×2/÷2` 按钮、`U-B07` 基于 2A `E6` 后台采样实现，并补充 offscreen 合成数据 `QWidget.grab()` 截图留证。

## 2026-11-22｜Issue #32 Phase 2C UI（验证 + 截图 → 修改 → 复审 → 返修复审）

- **任务范围**：Issue #32 UI 17 条 + `A-M6-UI` + 截图审查新增的 `U-B31`、`U-B32`、`P2C-PERF`（共 21 条）。
- **协同分工**：
  - **验证者 / 复审者（Neon）**：在 `fix/review-p2c-ui` 编写 21 条严格 `xfail` 测试（[test_review_phase2c.py](../tests/test_review_phase2c.py)）并留存 4 张修改前 offscreen 截图；首轮复审通过 19 条，通过视觉核对 `p2c_after_*.png` 检出 `U-B08`（英文残留 5 处中文）与 `U-B03`（暗色底部面板浅灰底与频谱副标题微裁切）并退回；二次复审全量通过，并整理全流程 Windows 实测清单 [WINDOWS_RETEST.md](review/WINDOWS_RETEST.md)（9 项，约 38 分钟）。
  - **修改者（Hydrogen）**：分 3 组完成全部 21 条修复并提交 6 张 `p2c_after_*.png`；返修（`e6b0bd8`）补齐四语翻译与零残留遍历测试、修复暗色 Dock 与高对比度坐标轴及 1093 布局并重拍全部 6 张截图。
- **建议采纳与误报统计**：
  - `CONFIRMED`：19 条（全部采纳并修复）；
  - `NEEDS_TARGET`：2 条（`U-FX3`、`U-B22`；另 `U-B03` 真机 DPI/Snap 保留于实测清单）；
  - `FALSE_POSITIVE`：0 条。
- **测试结果（Linux/offscreen 验证）**：
  - `tests/test_review_phase2c.py`：`23 passed`；
  - 全量 `QT_QPA_PLATFORM=offscreen python -m pytest -q --tb=short`：`306 passed, 6 skipped`（0 failed）；
  - 冻结 `A-BENCH`（`tests/bench/` 0 字节改动）：对照 `bench_after_p2b.json` `REGRESSIONS: NONE`。
- **下轮调度调整**：
  - Phase 2 全部云端开发与复审收官，暂停推进 Phase 3，转入目标机 Windows 11 统一实测 [WINDOWS_RETEST.md](review/WINDOWS_RETEST.md)。

## 2026-12-03｜Issue #75 P3-I18N 第三批（主窗口、设置、混音器）

- **任务范围**：`ui/main_window.py`、`ui/settings_dialog.py`、`ui/mixer_widget.py` 改为 `bind_tr` / `tr_key`。新增 `core/i18n_named_keys_batch3.py`（465 条）。
- **模型**：`composer-2.5`
- **复审**：界面若在日文状态下创建，再切到英文，一次取词的标签会留着日文。给渲染结果记下键，语言切换时能找回。GPU 勾选和频谱帮助标题改回以中文原文为源。
- **测试结果（Linux/offscreen）**：键表门禁、f6 漏译、主窗口英文/韩文漏译、设置对话框，**18 passed**。
- **Windows 目标机**：未验证。

## 2026-12-03｜Issue #75 P3-I18N 第二批 UI（`bind_tr` / `tr_key`）

- **任务范围**：Issue #75 第二批：`ui/spectrum_widget.py`、`ui/chroma_widget.py`、`ui/resource_widget.py` 迁移至 `bind_tr`（静态）+ `tr_key`（动态刷新）；新增 `core/i18n_named_keys_batch2.py`（**194** 条）；合并至 `_NAMED_TR_KEYS`；扩展 `tests/test_p3_i18n_tr_keys.py` AST 覆盖；`test_review_phase2g` 跳过 batch2 数据文件。
- **模型**：`composer-2.5`
- **测试结果（Linux/offscreen）**：上述测试加上主窗口英文/韩文漏译检查 → **16 passed**。
- **复审**：补上缺失的 `chroma.sep.mid`；改掉英文被抽空的低内存提示，以及几条日文仍是中文的句子。色度动态标签重新经过 `translate_text`，否则分析器给出的中文关系说明会在英文界面漏出。
- **Windows 目标机**：未验证。

## 2026-12-03｜Issue #75 P3-I18N 第一批（`tr_key` / `tr_status`）

- **任务范围**：Issue #75 第一批：`main.py` 横幅/状态文案与 `ui/chord_practice.py` 迁移至 `tr_key()`；新增 `tr_status()` 与 `core/i18n_named_keys_batch1.py`（251 条四语文案）。
- **模型**：`composer-2.5`
- **测试结果（Linux/offscreen）**：`tests/test_p3_i18n_tr_keys.py` + `test_g1_ast_static_chinese_strings_covered_by_i18n` + `test_f6_no_chinese_leak_in_en_ja_ko` → **7 passed**。
- **复审**：`main.py` 调用了 `tr_key` 但没有导入，练习预览关闭时 `NameError`。已补 `from core.i18n import tr_key`。补测后 `tests/test_chord_practice.py`、练习对话框和英文/韩文漏译检查 **13 passed**。
- **Windows 目标机**：未验证。

## 2026-11-23｜Issue #40 Phase 2D Windows 实测回归修复（Round 1 W1–W9 → Round 2 W10–W15）

- **任务范围**：Issue #40 共 15 项（Round 1 `W1–W9` + Round 2 真实 QQ 音乐/高 DPI 实测追加的 `W10–W15` 与降级更新后的 `W2` 关闭按钮行为），合并于 `main` @ `8285509`（PR #41）。
- **协同分工**：
  - **验证者 / 复审者（Neon）**：
    - 在 `.github/workflows/tests.yml` 新增 `windows-latest` offscreen pytest 作业并定位 W6 6 项失败根因（3 项在 Windows CI 直接复现）；完成 W2 全量 33 处线程与子进程审计；新增并冻结 W11 [realistic_mix.py](../tests/bench/realistic_mix.py) 与 [baseline_6fe01c5_realistic.json](../tests/bench/baseline_6fe01c5_realistic.json)；编写 20 条回归测试（[test_review_phase2d.py](../tests/test_review_phase2d.py)）与交接文档（[PHASE2D_VERIFY.md](review/PHASE2D_VERIFY.md)）。
    - Round 1 复审（`5a740a6`）检出 P1 真 bug（`WasapiProcessLoopbackBackend.start()` 漏 `self._closing.clear()` 导致重启丢帧）与 P2/P3 缺漏，返修（`a77397c`）后通过。
    - Round 2 复审（`3a031fc`）检出 2 项 P1 漏接（W14 在 2048–3072 MB 返回 `ResourceStatus.CRITICAL` 导致空闲仍显红 `Critical`；W2 `close_behavior` 未接 `main.py` 持久化与设置页）及 W12 静音误判 / W13 自动增益按钮 / W15 水印与轨名省略，返修（`8e1f220`）后终审 PASS。
  - **修改者（Hydrogen）**：分 Round 1（`7ef60c7..a77397c`）与 Round 2（`3a031fc..8e1f220`）完成全部 W1–W15 修复与返工，保持 `tests/bench/` 与 `pyproject.toml` 0 字节改动，驱动双平台 CI 全绿。
- **建议采纳与误报统计**：
  - `CONFIRMED` + `NEEDS_TARGET`（云端契约/mock 复现）：15 条全部采纳并修复（其中 `W1, W2, W3, W5, W11, W12, W13, W14` 真机部分留待 Windows 11 实测）；
  - 复审检出并拦截的真实回归：3 处（`process_loopback` 重启丢帧、W14 `CRITICAL` 徽章漏判、W2 `close_behavior` 未持久化）；`FALSE_POSITIVE`：0 条。
- **测试与基准结果（Linux + Windows CI offscreen 验证）**：
  - GitHub Actions Run [#45216747073](https://github.com/Ceph-learner/ListenScope/actions/runs/45216747073)（`8e1f220`）：`pytest`（`ubuntu-latest`，4m9s）与 `pytest-windows`（`windows-latest`，7m41s）双绿；
  - `tests/test_review_phase2d.py`：`20 passed`；
  - W11 `realistic_mix`：BPM Acc1 `40.0% → 86.67%`，Acc2 `66.67% → 100.0%`，非节奏负样本 `100.0%` 返回 `None`；冻结 `A-BENCH` 零退化。
- **下轮调度调整**：
  - 实机复测 `W1, W2, W3, W5, W11, W12, W13, W14` 通过后再关闭 #31/#32/#40 并进入 #37 发布准备；已在 #37 `R4-1` 备注同步修改 `pyproject.toml`、`scripts/installer.iss` 与 `core/version.py` 的 `_FALLBACK_BASE_VERSION` 为 `1.1.0`。

## 2026-12-03｜Issue #76 P3-WIN Snap Layouts（offscreen）

- **任务范围**：无边框主窗口 `WM_NCHITTEST` 返回 `HTMAXBUTTON`、最小宽度 ≤500、`nativeEvent` 非客户区点击与 pure `ui/snap_layout.py` 命中逻辑。
- **模型 ID**：`composer-2.5`
- **测试结果（Linux/offscreen）**：
  - `QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short tests/test_p3_win_snap_layout.py tests/test_review_phase2c.py::test_ub03_main_window_fits_small_screens_1093x566_and_1024x528 tests/test_ux_polish_bootstrap_tray_marquee.py::test_mainwindow_ux_polish_marquee_dismiss_hide_a_resize_tray_and_4lang`：`7 passed in 2.65s`
- **未验证**：Windows 11 悬停最大化 Snap Layouts 菜单、多显示器 DPI 拖动（无 Windows 11 真机）。
- **下轮调度**：目标机 Win11 按 Issue #76 验收标准补测 Snap 悬停与分屏贴靠。

## 2026-12-03｜Issue #83 P3-UX-7 练习反馈与首次引导（实现 → 复审）

- **任务范围**：GitHub Issue #83 — 和弦跟弹反馈颜色、音准练习分、本地练习统计、首次三步引导；合入 `main` 后保留 `#138` 和弦 HMM、`#123` 节拍器接口、`#126+#127` 色度页布局、`#151` 全局事件过滤器修复与 `schema_version` 2，收敛 6 处异常分支日志，并将新增练习反馈与引导文案接入四语命名键。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：跟弹颜色、音准分、本地时长/连续天数、三步引导。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：核对截图含引导条、绿点和练习统计。证据提交 `3eed4838eef45fd5f2a52ea6216590b46e467be2`。
- **建议采纳与误报**：未再退回。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`tests/test_p3_ux7_practice_coach.py`、`test_p3_alg2_chord_hmm.py`、布局/i18n/arch1 回归及 `A-BENCH` 均通过（Windows 真机音频/GPU/exe 未实测）。

## 2026-12-03｜Issue #79 P3-UX-3 渐进提速与段落标记（实现 → 复审）

- **任务范围**：GitHub Issue #79 — `GradualSpeedTrainer`、书签颜色与段落名；合入 `main` 后适配至 `#124` 的 `0.25x–1.5x` 连续变速滑块与 `_set_ab_speed_value`，补全 `audio/speed_trainer.py` 与 `ui/main_window.py` `arch1` 异常处理并将全部新增界面文案接入四语命名键。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：`GradualSpeedTrainer`、书签颜色与段落名。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：未直接改功能代码。证据提交 `4c55ad49259a87ded2ce1686d6d571867fb53237`。
- **建议采纳与误报**：
  - 采纳：截图用子控件 `geometry()` 去 `win.grab`，坐标不在窗口上，浅色图没对准训练控件。已改为 `mapTo`。
  - `FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`tests/test_p3_ux3_speed_steps.py`、`test_p3_ux2_ab_speed.py`、`test_p3_ux1_shortcuts.py`、布局/i18n/arch1 及 `A-BENCH` 均通过（Windows 声卡/GPU/exe 未实测）。

## 2026-12-03｜Issue #82 P3-UX-6 节拍器拍灯与下拍相位（实现 → 复审）

- **任务范围**：GitHub Issue #82 — 节拍器拍灯、Tap 四间隔离散度、下拍偏移对齐；合入 `main` 后保留 `#133` DP 节拍追踪与 `TempoEstimate.downbeat_offset_sec` 优先使用（以 `_estimate_downbeat_offset_sec` 作兜底），并将拍灯/Tap 离散度文案接入四语命名键。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：拍灯、Tap 四间隔离散度、下拍偏移对齐。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：未直接改功能代码。证据提交 `60b705e88969f2c13640ae16f5db9b9a0bba8d77`。
- **建议采纳与误报**：
  - 采纳：静态文案 `| 敲击离散度: 需要更多点击` 未进目录，`test_g1` 失败；已迁移至 `chroma.*` 四语命名键。
  - `FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：
  - `tests/test_p3_ux6_beat_lights.py`、`tests/test_p3_alg1_beat_track.py`、布局/i18n/arch1 回归及 `A-BENCH` 均通过（Windows 真机音频/GPU/exe 未实测）。

## 2026-12-03｜Issue #84 P3-UX-8 可视化扩展（实现 → 复审 → 返修）

- **任务范围**：只做 GitHub Issue #84。未改 #77（该改动在另一分支 `cursor/p3-ux-1-shortcuts-8c27`）。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：贝斯 YIN F0 叠加、频闪音准条、8192 点显示用 FFT。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：未直接改功能代码。证据提交 `790361f1aea4f8ce7e881b4356b23bfb371c1e52`。
- **建议采纳与误报**：
  - 采纳：频闪正音分原来往左滚；条纹周期与换行不一致，换行时图案跳动；F0 落在钢琴卷帘 0..1 视口外；截图没露出三个新控件；「8192 FFT」提示未进文案表，英文界面测试失败。
  - `FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：
  - 补上提示文案之前的全量 `QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=line`：`4 failed, 483 passed, 12 skipped in 783.37s`。
  - 其中 3 条是上述未翻译提示。补文案后这 3 条加 `tests/test_p3_ux8_visuals.py`：`14 passed in 4.53s`。
  - 另一条失败仍是 `test_benchmark_cancel_event_and_chunk_stem_alignment` 的隔离子进程缺少 `scipy`，本提交未改该路径。
- **下轮调度调整**：
  - #84 交给审阅。不要和 #77 的快捷键分支同时改 `main.py` / `settings_store.py`。下一项仍选没有人占用的低优先级 Issue。

## 2026-12-03｜Issue #81 P3-UX-5 和弦跑道（实现 → 复审）

- **任务范围**：只做 GitHub Issue #81。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：时间轴修正、调性锁定、跑道、轨迹导出。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：核对修正进 MIDI 导出、截图含当前/下一和弦和指法。证据提交 `fd703c2dab49af16b11f1c190a895ae8c5453adc`。
- **建议采纳与误报**：未再退回。下一和弦靠字号区分，没有单独降透明度。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`tests/test_p3_ux5_chord_runway.py` 与 `test_g1`：`7 passed in 1.31s`。
- **下轮调度调整**：本分支改 `main.py`、`ui/chroma_widget.py`、`ui/mixer_widget.py`、`core/settings_store.py`。

## 2026-12-03｜Issue #80 P3-UX-4 钢琴键盘与 MIDI 对数频谱（实现 → 复审）

- **任务范围**：只做 GitHub Issue #80。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：钢琴键、选区平均谱、MIDI 对数刻度、本地正弦试听。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：核对截图和测试，未再改功能代码。证据提交 `0d1da8122c6c6fc00d260851c5657b47930a5f40`。
- **建议采纳与误报**：截图能看到钢琴键和「MIDI 等距」。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`tests/test_p3_ux4_piano_spectrum.py` 与 `test_g1`：`9 passed, 1 warning in 1.40s`。未重跑全量。
- **下轮调度调整**：本分支改 `main.py`、`ui/spectrum_widget.py`、`core/settings_store.py`，和 #121/#122/#125 合并时会冲突。

## 2026-12-03｜Issue #78 P3-UX-2 A/B 微调与连续变速（实现 → 复审 → 与 #121 语义集成）

- **任务范围**：GitHub Issue #78；合并 `main` @ `9fea5ff` 后将 `#124` 的播放头设点（`[`/`]`）、按步长微调（`Alt+方向键`/`Shift+Alt+方向键`）、连续变速（`-`/`=`、`Ctrl+-`/`Ctrl+=`、`0`）完整接入 `#121` 的 `core/shortcut_bindings.py` 与设置页自定义快捷键体系。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：0.25x–1.5x 滑块、三档微调、`[`/`]` 播放中设点、Shift 吸附。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：未直接改功能代码。证据提交 `9c369a8656630cceefe35fa3399abdf8acd81fcf`。
- **建议采纳与误报**：
  - 采纳：Shift 拖动 A 边界用了未定义的 `start_ago`；有起音时忽略更近的拍点；截图只有状态栏。
  - `FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：
  - `tests/test_p3_ux2_ab_speed.py`、`tests/test_p3_5_ab_absolute_frame_lock.py`、`tests/test_p3_ux1_shortcuts.py` 均通过（含设置页重绑定 `[`/`]`、`Alt+Right`、`Ctrl+-`/`Ctrl+=` 验收用例）。未做 Windows 声卡验证。

## 2026-12-03｜Issue #77 P3-UX-1 可自定义快捷键（实现 → 复审 → 返修）

- **任务范围**：只做 GitHub Issue #77。未改其他未结 Issue。开始时远程只有 `main` 与 Dependabot 分支，没有其他云端代理在改这些 Issue。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：在 `cursor/p3-ux-1-shortcuts-8c27` 实现设置页快捷键编辑、`1`–`9` 书签跳转、`F1`、`Ctrl+/` 速查、`F11` 全屏，以及可选字段 `shortcut_bindings`（`schema_version` 保持 2）。工具未回报用量或 Composer 耗时。
  - **复审者（Grok 4.7）**：未直接改功能代码。复审后退回两轮，Composer 按意见修改。证据提交 `e7bc31f53c0a3ee2149ebebedc823875d7bd431f`。
- **建议采纳与误报**：
  - 采纳：暗色截图实际仍是浅色；冲突文案未走 `translate_text`；冲突测试写成了“冲突会被保存”；`resolve_binding_overrides` 把所有默认键都占住，导致对调按键被静默丢掉。
  - `FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：
  - `tests/test_p3_ux1_shortcuts.py`：`12 passed`。
  - 截图像素：浅色 `(200,300)=(238,242,246)`，暗色 `(200,300)=(11,13,15)`。
- **合并集成说明**：同步合并 `main` @ `8cbd673` 时，将设置页「快捷键」分类与控件/提示接入四语命名键体系，并补充清理路径注释。

## 2026-12-03｜Issue #90 Phase vocoder（许可证审查 + 实现）

- **任务范围**：GitHub Issue #90 — 不变调变速的 phase vocoder 路径；明确拒绝 Rubber Band（GPL）。
- **模型**：`composer-2.5`（Cursor Cloud Agent）。
- **结论采纳**：
  - 不引入 `rubberband` / Rubber Band 二进制；自研 NumPy identity phase-locked vocoder（[`audio/phase_vocoder.py`](../audio/phase_vocoder.py)）。
  - 默认回放仍 WSOLA（[`audio/time_stretch.py`](../audio/time_stretch.py)）。
- **测试结果（Linux/offscreen）**：
  - `QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short tests/test_p3_alg6_phase_vocoder.py` → **6 passed**（约 3.3 s）。
  - Windows 音频 / exe：**未**验证。
- **settings schema**：仍为 **2**；无新增 UI 字符串。

## 2026-12-03｜Issue #85 P3-ALG-1 节拍跟踪（实现 → 复审）

- **任务范围**：只做 GitHub Issue #85 的实时 `analysis/tempo.py` 路径。离线 `stem_analyzer` 的 ACF 估计没有换。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：onset 包络上的 DP 节拍路径，并在 T 与 2T 间选择。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：重跑了新测试和既有 120/140/174 BPM 用例，8 passed。没有亲自重跑 A-BENCH；Composer 报告 `rt_tempo` acc1/acc2 仍是 90.91%，且未改 `tests/bench/`。证据提交 `1e9129822fb24c78bd04116bbbfbf1e65c3f5712`。
- **建议采纳与误报**：未再退回。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`8 passed in 0.71s`。未做 Windows/GPU 实测。

## 2026-12-03｜Issue #86 P3-ALG-2 和弦 HMM / Viterbi

- **任务范围**：替代 `ChordDetector` chroma EMA 为 6 帧因果 Viterbi；节拍同步 `beat_synchronous_chroma`；`tests/test_p3_alg2_chord_hmm.py`。
- **模型**：`composer-2.5`（Cloud Agent）。
- **测试结果（Linux/offscreen）**：`15 passed in 2.97s`（`tests/test_p3_alg2_chord_hmm.py`、`tests/test_key_detection_accuracy.py`、`tests/test_phase3_analysis.py`、`tests/test_audit4_regressions.py::test_dsp_and_stem_analyzers_handle_nan_inf_and_extreme_values`）。**Windows 目标机未验证。**

## 2026-12-03｜Issue #87 Phase 3 pYIN 离线贝斯（A-ALG3）

- **模型**：`composer-2.5`（云端 Cloud Agent，无 token 用量回报）。
- **任务范围**：在 `analysis/yin.py` 抽出共享 CMNDF；保持 `yin_frame_f0` 单阈值 `0.18` 与八度 guard 不变；新增多阈值 Beta 加权观测与 Viterbi 平滑；`analyze_bass_stem` 在既有 3 帧中值前接入 pYIN，并在与高置信单帧 YIN 冲突时回退 legacy 决策。
- **测试结果（Linux/offscreen，未做 Windows/GPU 真机验证）**：
  - `QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short tests/test_p3_alg3_pyin.py tests/test_review_phase2b.py::test_al4_bass_median_filter_does_not_average_two_neighbors_to_1_5f tests/test_review_phase2d.py::test_w12_polyphonic_mix_falls_back_to_lowpass_bass_pitch_or_poly_notice tests/test_turnkey_cubase_bass_theme.py::test_bass_yin_accuracy_octave_guard_modulation_and_mixer_display tests/test_phase3_analysis.py`：**13 passed in 2.99s**。
- **审阅复跑**：同一组再加上 `test_review_phase2b.py -k "bass or pitch or yin"`，**15 passed**。未记录 token 用量。

## 2026-12-03｜Issue #75 第三批 shell i18n（`composer-2.5`）

- **任务范围**：GitHub Issue #75 batch 3 — `ui/main_window.py`、`ui/settings_dialog.py`、`ui/mixer_widget.py`；`core/i18n_named_keys_batch3.py`（464 键）合并 `core/i18n.py`；`bind_tab` / `bind_combo_item` / `bind_header` / `HelpBadge` 键模式；`tests/test_p3_i18n_tr_keys.py` 扩展 AST 覆盖三文件；`test_review_phase2g` 跳过 batch3 数据文件。
- **模型**：`composer-2.5`（Cursor Cloud Agent，本会话）。
- **测试结果（Linux `QT_QPA_PLATFORM=offscreen`）**：
  - `tests/test_p3_i18n_tr_keys.py` + `test_g1_ast_static_chinese_strings_covered_by_i18n` + `test_f6_no_chinese_leak_in_en_ja_ko` → **15 passed, 0 failed**。
  - `test_mixer_ms_alignment_help_mode_toggle_theme_dialog_and_zero_i18n_leaks` → **failed**（`en` 模式下全应用树仍检出大量日文 Help/标签残留；含 batch1/2 已迁 widget，需语言切换全树刷新或单独 Issue）。
- **目标机**：Windows 11 音频/GPU/exe **未验证**。

## 2026-12-03｜Issue #71 P3-ARCH-1 AI 模块静默异常（实现 → 复审）

- **任务范围**：只做 `ai/job_manager.py`、`ai/worker.py`、`ai/resource_guard.py`。不是整份 #71。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：18 处清理类保留 pass，10 处改为 `logger.debug(..., exc_info=True)`。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：核对清理注释和日志没有改控制流。证据提交 `3a37909d980841cf0a48ae89183816c1fd23abce`。
- **建议采纳与误报**：未再退回。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`tests/test_p3_arch1_ai_exceptions.py`：`6 passed in 0.03s`。
- **下轮调度调整**：#71 其余模块（主窗口、分轨、音频）还要单独 PR。

## 2026-12-03｜Issue #71 P3-ARCH-1 音频与分轨静默异常（实现 → 复审）

- **任务范围**：`streaming/live_separator.py`、`streaming/benchmark.py`、`audio/playback.py`、`audio/system_loopback.py`、`audio/process_loopback.py`、`core/logging.py`。不是整份 #71。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：清理类保留 pass，其余改为 debug 日志。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：把测试里 `core/logging.py` 改成按文件名 `logging.py` 断言，否则 `exc_info=True` 会被跳过。证据提交 `c40fc182d31c8c3796a4566e910281bcbeba0b07`。
- **建议采纳与误报**：测试文件名写错会漏检日志，已改。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`11 passed, 1 skipped in 0.06s`。跳过的是 `playback.py`，该文件这一轮全是清理类。
- **下轮调度调整**：#71 还剩 `ui/main_window.py`、`main.py`、`ui/acid_style.py` 等。

## 2026-12-03｜Issue #71 P3-ARCH-1 界面入口静默异常（实现 → 复审）

- **任务范围**：`ui/main_window.py`、`main.py`、`ui/acid_style.py`。不是整份 #71。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：清理类保留 pass，其余改为 debug 日志。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：核对 acid 样式和主窗口没有改控制流。证据见本分支功能提交。
- **建议采纳与误报**：未再退回。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`tests/test_p3_arch1_ui_exceptions.py`：`6 passed in 0.11s`。
- **下轮调度调整**：#71 还剩零散模块（core、separation、scripts）。

## 2026-12-03｜Issue #71 P3-ARCH-1 其余模块静默异常（实现 → 复审）

- **任务范围**：不在 #129/#130/#131 里的产品代码。不含 tests。
- **协同分工**：
  - **修改者（Composer 2.5，模型 ID `composer-2.5`）**：15 处清理保留，26 处改为 debug 日志。工具未回报用量或耗时。
  - **复审者（Grok 4.7）**：确认 `core/version.py` 失败后仍回退版本号；PyInstaller spec 的收集失败只记日志。证据提交 `d4ca026306215eeb6258fdabd8831804f4341293`。
- **建议采纳与误报**：未再退回。`FALSE_POSITIVE`：0。
- **测试结果（Linux/offscreen）**：`tests/test_p3_arch1_rest_exceptions.py`：`36 passed in 0.39s`。
- **下轮调度调整**：#71 的四块合进 main 后，产品代码里的 pass-only `except Exception` 应只剩注明清理的。再做下一条独立 issue。

## 2026-12-03｜Issue #72 P3-ARCH-2（拆分超大类与超长函数）

- **任务范围**：Issue #72 — 从控制层/UI 拆出 Qt-free 服务、`_build_*` 区块方法与 QSS 分段；保持 settings schema、内存阈值、单 Worker 与手动「换歌重置」行为不变；并按核对意见移除 `_on_start_ai_separation` 中重复的 `can_start_ai_job` 前置检查，恢复 `submit_job()` 作为唯一资源准入判断源头。
- **模型**：`composer-2.5`
- **建议采纳**：按计划拆分 `export_service` / `track_monitor_service` / `ai_job_orchestrator`；`_acid_controls_qss` 三段拼接后 offscreen 对照原 QSS 长度一致。
- **测试结果（Linux/offscreen）**：
  - `tests/test_p3_arch2_services.py` + 指定 theme/UX 用例验证通过；
  - **未在 Windows 11 目标机验证本拆分。**
- **下轮**：目标机复测 SMTC 曲目监测与 AI 分轨拒批文案；全量 pytest 视 CI 调度。
