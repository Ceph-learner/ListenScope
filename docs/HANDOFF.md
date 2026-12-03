# ListenScope 最近开发交接（HANDOFF）

- **日期**：2026-12-03
- **当前分支与基线**：`cursor/p3-alg-6-phase-vocoder-8c27` @ `1a51afaed8a745c40fdb012e75c5bce153650858`
- **验证环境**：Linux + `QT_QPA_PLATFORM=offscreen`（**非** Windows 11 RTX 5060 Ti 真机音频实测）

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

## 下一步

- 合并 PR 前在 Windows 目标机按需复测；若需更高多音保真，可再调 `n_fft` / hop 或分轨 WSOLA 与 phase vocoder 切换策略（须保持 MIT、无 GPL 依赖）。