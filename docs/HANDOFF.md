# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03（Asia/Shanghai）
- **当前分支与基线**：`cursor/p3-arch-3-binary-ipc-8c27`（同步合并 `main` @ `fa10202`；Issue #73 P3-ARCH-3 共享内存 PCM IPC）
- **验证环境**：Linux + `QT_QPA_PLATFORM=offscreen`、GitHub Actions `windows-latest` offscreen CI，以及 **Windows 11 目标机三场景共享内存真实 worker 实测通过**（其余 GPU/完整音频体验仍待常规核对）

## 本轮已完成内容（Issue #73，P3-ARCH-3 共享内存 PCM IPC）

- **变更摘要**：
  - 新增 `core/pcm_transport.py`：`PcmSharedBuffer`、`register` / `release_name` / `release_all`，输入/输出分轨块以短 JSON 控制行 + `multiprocessing.shared_memory` 传输（无 base64、无 PyTorch）。
  - `streaming/live_separator.py` 外部 `.venv-ai` worker 的大块 PCM 改走共享内存；输入段保留到同一 `seq` 的分轨回复被拷贝之后显式关闭并 unlink；显式保存并关闭创建者 `PcmSharedBuffer` 句柄，`_cleanup_worker_only` 在终止/join 外部子进程及读写线程后再调用 `release_all()`。
  - `ai/job_manager.py`：`emergency_stop` 在终止 worker 与 IPC 清理后调用 `release_all()`；新增 `tests/test_p3_arch3_pcm_transport.py`。
- **Windows 11 真机三场景实测**：场景 1（mock 连续 25 块正常停止，`recorded_names=75`、`historical_attach_checks=900`、`registry_left=0`、`leaked=[]`）、场景 2（真实 worker 存活状态下紧急停止，`registry_left=0`、`leaked=[]`）、场景 3（真实 worker 推理中 `taskkill` 强杀，`registry_left=0`、`leaked=[]`）全部通过。场景 1 另发现 `sep.stop()` 后 mock worker 退出码为 `1` 且走了 `terminate` 回退路径，已单开非阻塞 Issue 追踪。

## 本轮已完成内容（Issue #76，P3-WIN Snap Layouts）

- **功能**：新增纯函数模块 `ui/snap_layout.py`（`snap_hit_test` / `logical_rect_to_device`）；`ui/main_window.py` 将最小宽度由 `760` 降至 `500` 以适配 Snap 分屏区域，并在 Windows 无边框模式下覆写 `nativeEvent` 处理最大化按钮区域的 `WM_NCHITTEST`（`HTMAXBUTTON`）及 `WM_NCLBUTTONDOWN`/`WM_NCLBUTTONUP`。悬停 Snap Layouts 菜单与多屏 DPI 拖动待 Windows 11 真机验收。

## 本轮已完成内容（Issue #83，P3-UX-7）

- **功能**：和弦跟弹按实时 12 维色度与目标模板相关度输出绿/琥珀/红拍点反馈；频谱页增加 0–100 音准练习分（无有效音高时不显示假分数）；本地 `settings.json`（保持 `schema_version` 2）记录累计练习秒数与连续练习天数；主窗口上方增加可关闭且记忆状态的首次三步练习引导条。全部新增文案接入四语命名键并收敛异常分支。

## 本轮已完成内容（Issue #79，P3-UX-3）

- **功能**：A/B 循环每完成 M 圈按 N 步从起始倍率线性提升至目标倍率，联动更新 `#124` 的 `0.25x–1.5x` 连续变速滑块与数值读数，并在旁显示训练步骤与循环计数；A/B 书签支持可选段落名与十六进制颜色着色，可选字段写入 `schema_version` 2 且全部新增文案接入 `main.*` 四语命名键。

## 本轮已完成内容（Issue #82，P3-UX-6）

- **功能**：BPM 卡片按拍号（1–12）显示 `MetronomeBeatLights`（强拍强调色、运行态点亮当前拍、停止熄灭）；Tap 状态在 4 个以上间隔后显示最大最小间隔离散度（ms）；点「同步检测BPM」时按 `TempoEstimate.downbeat_offset_sec` 调用 `PracticeMetronome.align_downbeat()` 对齐下拍相位（保留 `#133` DP 节拍追踪与 `downbeat_offset_sec` 计算为主路径，`_estimate_downbeat_offset_sec` 保留作单元测试与兜底）。拍灯与 Tap 离散度文案接入 `chroma.*` 四语命名键，`schema_version` 保持 2。
- **关键路径**：`analysis/tempo.py`、`audio/metronome.py`、`ui/chroma_widget.py`、`main.py`、`core/i18n_named_keys_batch3.py`、`tests/test_p3_ux6_beat_lights.py`

## 本轮已完成内容（Issue #84，P3-UX-8）

- **功能**：混音页钢琴卷帘支持叠加贝斯 YIN `f0_track`（保留 `#136` pYIN 离线分析，无声帧断开，视口联合包裹 MIDI/时间范围）；色度页音准条增加「频闪」模式；频谱页增加显示用「8192 FFT」开关（捕获分析保持 4096）。新增可选 `schema_version` 2 字段及四语命名键。

## 本轮已完成内容（Issue #81，P3-UX-5）

- **功能**：混音页和弦时间轴支持双击行内修正，修正结果用于和弦 MIDI 与扒谱报告导出；色度与和弦页新增调性锁定、实时和弦跑道（当前/下一和弦及可选开放和弦指法图）与 256 步可滚动和弦轨迹导出（CSV/TXT），新增设置字段写入 `schema_version` 2；同时保留并验证与 `#126` 色度单行钢琴键盘并存的非重叠布局。

## 本轮已完成内容（Issue #80，P3-UX-4）

- **功能**：FFT 下方与色度图下方接入单行 `PianoSpectrumKeyboard`（按半音能量着色，点击播放本地正弦参考音）；时频图与总览 `LinearRegionItem` 联动驱动环形缓冲选区平均 FFT；新增可持久化设置项 `fft_freq_scale_mode`（`hz_log` / `midi_log`，保持 `schema_version` 2）及四语命名键接入。

## 本轮已完成内容（Issue #78，P3-UX-2）

- **功能**：连续变速滑块（`0.25x–1.5x`）；三档微调步长（`10 ms` / `50 ms` / `1 拍`）；播放中 `[`/`]` 在播放头标记 A/B；`Shift` 拖动边界吸附到更近的起音或拍点；WSOLA 下限扩展至 `0.25x`。
- **与 #121 快捷键体系集成**：将 `ab_mark_a`（`[`）、`ab_mark_b`（`]`）、`nudge_*`（`Alt+←/→`、`Shift+Alt+←/→` 按当前步长）、`speed_down` / `speed_up`（`-`/`=` ±5%）、新增 `speed_down_fine` / `speed_up_fine`（`Ctrl+-`/`Ctrl+=` ±1%）和 `speed_reset`（`0`）全部接入 `core/shortcut_bindings.py`、`apply_shortcut_bindings()` 与设置页快捷键面板，支持查看、修改、冲突检测与持久化。

## 本轮已完成内容（Issue #77，P3-UX-1）

- **目标**：设置页可编辑窗口快捷键并立即生效；新增 `1`–`9` 跳转 A/B 书签、保留 `F1` 焦点帮助、`Ctrl+/` 速查、`F11` 切换全屏。覆盖项写入 `settings.json` 的可选字段 `shortcut_bindings`，`schema_version` 仍为 2。对话框在冲突时拒绝保存；写入和加载只保留不冲突的覆盖，默认键被改走后可被其他动作占用。
- **关键路径**：`core/shortcut_bindings.py`、`core/settings_store.py`、`ui/main_window.py`、`ui/settings_dialog.py`、`ui/shortcut_cheatsheet.py`、`main.py`、`tests/test_p3_ux1_shortcuts.py`、`docs/review/PHASE3_VERIFY.md`、`docs/review/screens/p3_ux1_shortcuts_light.png`、`docs/review/screens/p3_ux1_shortcuts_dark.png`
- **已知限制**：F11 在 Windows 无边框窗口上未实测。

## 本轮已完成内容（Issue #90）

1. **许可证结论**：Rubber Band R3 为 GPL-2.0+ / 商业双许可，与 MIT 发行不兼容；**不**添加依赖、**不** vendor、**不**调用。已写入 [`docs/PROVENANCE.md`](PROVENANCE.md) 与 [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) §5。
2. **实现**：新增 [`audio/phase_vocoder.py`](../audio/phase_vocoder.py) — `phase_locked_stretch(pcm, sample_rate, speed)`，纯 NumPy STFT、identity phase locking（Laroche & Dolson 思想）、时轴重采样 + 瞬时频率相位传播；长输入按块分析（`_MAX_ANALYSIS_FRAMES`），避免无界光谱列表。
3. **播放路径未变**：[`audio/playback.py`](../audio/playback.py) 仍默认 `StreamingTimeStretcher`（WSOLA），仅注释标注可选 phase vocoder 离线路径。
4. **测试**：[`tests/test_p3_alg6_phase_vocoder.py`](../tests/test_p3_alg6_phase_vocoder.py) — 440 Hz 单音 0.5/1.0/1.25×、220+554 Hz 多音 0.5×、立体声噪 0.75× 耗时、生产树无 `rubberband`。

## 测试命令与结果（Linux/offscreen）

```text
QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short tests/test_p3_alg6_phase_vocoder.py
6 passed in ~3.3s
```

立体声 2 s @ 0.75× 在本机约 1.5 s（断言上限 8 s）。审阅复跑 **6 passed**。

## 目标机复测（Windows，待用户）

1. 同上 pytest 命令（可选全量 `pytest -q`）。
2. 确认未安装 `rubberband` 时应用与测试仍通过。
3. **未**验证 Windows 实时播放是否切换为 phase vocoder（设计为不切换，仍 WSOLA）。

## Issue #88（P3 算法：全局音分 + 转调 HMM + diatonic 轮廓）

- **实现摘要**：
  - `analysis/chroma.py`：`estimate_global_tuning_cents`；`set_tuning_cents` 按 `-cents/100` 半音平移 MIDI 网格，并重建主色度、低音色度和两套高分辨率滤波器组。默认 0 时与原来的滤波器组一致。
  - `analysis/key_detection.py`：24 态 Viterbi `track_key_modulations`；新增自写 `"diatonic"` 轮廓；`KeyEstimate.tuning_cents` 可选字段。`estimate()` 的主调判定不变。
  - `analysis/worker.py`：大约每 8 帧在取色度之前更新调音偏移，并把音分传给 `estimate()`。实时路径不跑转调 HMM。
  - `tests/test_p3_alg4_key_tune.py`：音分估计、+30 cent 滤波器组、C→G 两段转调与稳定 C 单段、shaath/diatonic 合成 C 大调对照；Windows 11 + RTX 5060 Ti 未实测。

## Issue #85（P3-ALG-1）

- **结果**：实时 onset 包络上用 DP 选节拍，并在周期 T 与 2T 里选对齐更好的。`TempoEstimate` 增加可选 `downbeat_offset_sec`。离线 stem 的 ACF 路径没换。
- **测试**（Linux）：新测试加既有 tempo 用例；Windows 目标机未验证。

## Issue #86（P3-ALG-2）

- **内容**：`ChordDetector` 用 6 帧缓冲区上的对数域 Viterbi 替代色度 EMA，输出最新一帧的最优路径状态。`ema_alpha` 仍保留并影响自环强度。低音根音仍用原来的滑动平均。新增 `beat_synchronous_chroma`，`analyze_harmony_and_chords(beat_times_sec=...)` 在传入节拍时按拍平均色度。默认不传节拍时窗口行为不变。
- **验证**：`tests/test_p3_alg2_chord_hmm.py`、`tests/test_key_detection_accuracy.py`、`tests/test_phase3_analysis.py`；Windows 目标机未验证。

### Issue #87（pYIN / A-ALG3）本轮摘要

- **改动**：`analysis/yin.py` — CMNDF 分解、`pyin_frame_observation` / `pyin_viterbi_track`；`analyze_bass_stem` 先 Viterbi 再保留 `len(nbrs) == 3` 中值；`yin_frame_f0` 与 `PitchEstimator` 实时路径未改。高置信单帧 YIN 与 pYIN 冲突时仍用原来的 YIN。
- **测试**：`tests/test_p3_alg3_pyin.py`、贝斯中值扫描、W12、贝斯八度回归、`test_phase3_analysis.py` 与 `test_review_phase2b.py` 里的 bass/pitch/yin；Windows 目标机未验证。

## Issue #89（`cursor/p3-alg-5-deep-models-8c27`）

- **结论**：madmom / CREPE / BeatNet **不集成**；见 [`docs/PROVENANCE.md`](PROVENANCE.md) 第四节。
- **代码**：`ai/optional_deep_backends.py`；`ai/worker.py` 在加载分轨后端前拒绝上述 `model_id`。
- **测试**：`tests/test_p3_alg5_deep_backends.py` 与 `test_h3_ast_expanded_packages_chinese_strings_covered_by_i18n`。拒绝原因用英文，避免 `ai/` 包里的中文被文案扫描拦住。
- **未验证**：Windows 11 / RTX 5060 Ti 真机与 GPU 分轨。

## Issue #75 第三批（`bind_tr` + `tr_key` shell 三文件）

- **范围**：主窗口、设置和混音器的固定文案用 `bind_tr`、`bind_tab`、`bind_combo_item`、`bind_header`。帮助按钮可以用键。分析刷新仍用 `tr_key`。若控件是在日文状态下创建的，切换语言时能按当时显示过的句子找回键。
- **Linux/offscreen 验证**：键表门禁、f6、主窗口英文/韩文漏译和设置对话框。Windows 11 目标机未验证。

## Issue #75 第二批（`bind_tr` + `tr_key`，spectrum / chroma / resource）

- **范围**：`bind_tr` 会在切换语言时按键重刷静态文案。`core/i18n_named_keys_batch2.py` 有 **195** 条四语键。频谱、色度和资源页的静态文案用 `bind_tr`，分析刷新用 `tr_key`。动态色度标签仍走原来的 `translate_text`，避免分析器里的中文说明在英文界面漏出。
- **Linux/offscreen 验证**：键表门禁、中文覆盖扫描、英文漏译扫描、色度音高显示，以及主窗口四种语言漏译检查。Windows 11 目标机未验证。

## Issue #75 第一批（`tr_key` / `tr_status`）

- **范围**：`core/i18n.py` 新增 `tr_key()`、`tr_status()`；`core/i18n_named_keys_batch1.py`（251 条，含 `main.py` 与 `ui/chord_practice.py` 用户可见文案）；`main.py` 与 `ui/chord_practice.py` 改为 `tr_key` 调用；`tests/test_p3_i18n_tr_keys.py` 门禁；`tests/test_review_phase2g.py` 跳过 `i18n_named_keys_batch1.py`（与 `i18n.py` 同为翻译数据面）。
- **合并**：已保留 `main` @ `e48f0be` 的 `plan_ab_export` 与 `decide_ai_launch` 编排，同时拒绝横幅与状态提示走 `tr_key`。

---

## Issue #72（P3-ARCH-2）

- 新增 Qt-free 模块：`core/export_service.py`（`plan_ab_export`）、`core/track_monitor_service.py`、`core/ai_job_orchestrator.py`（`decide_ai_launch` 负责 `live_separator_active` 互斥编排）；`ListenScopeController` 恢复 `AIJobManager.submit_job()` 作为唯一资源准入判断源头。
- `ui/main_window.py`：`_build_window_controls()`；`ui/settings_dialog.py`：`_build_ai_environment_section()`；`ui/acid_style.py`：`_qss_buttons` / `_qss_inputs` / `_qss_tables`。

## Issue #74（P3-ARCH-4）

- `core/worker_lifecycle.BackgroundThreadLifecycle`、`core/storage_janitor.StorageJanitor`、CI `arch4-gates` 作业（#134 已合入 `main`）。

## 已完成切片（#71）

- `#129`（AI 模块）、`#130`（分轨与音频）、`#131`（UI 入口）、`#132`（其余产品模块）均已合入 `main`。

---

- **历史基线**：`main` @ `8285509`（PR #41）
- **历史验证环境**：GitHub Actions `windows-latest` offscreen CI（Run [#45216747073](https://github.com/Ceph-learner/ListenScope/actions/runs/45216747073) 双绿）
