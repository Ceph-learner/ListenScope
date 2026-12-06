# Phase 3 Verification

| ID | Scope | Verification | Notes |
| --- | --- | --- | --- |
| P3-UX-4 | Piano row, selection-averaged FFT, MIDI-log axis (`#80`) | `tests/test_p3_ux4_piano_spectrum.py` | Keyboard under FFT and chroma plots highlights by semitone energy; click plays local sine reference tone; time selection averages FFT over ring buffer; `fft_freq_scale_mode` (`hz_log` / `midi_log`) in schema 2. Screenshots `docs/review/screens/p3_ux4_piano_spectrum_light.png`, `p3_ux4_piano_spectrum_dark.png`. Not validated on Windows/GPU/exe. |
| P3-UX-2 | A/B 三档微调、播放中 `[`/`]` 设点、0.25x–1.5x 连续滑块、`Ctrl+-`/`Ctrl+=` 细调、Shift 拍点吸附与 #121 快捷键体系集成（`#78`） | `tests/test_p3_ux2_ab_speed.py`（含 `#121 + #124` 设置页重绑定验收） | 截图 `docs/review/screens/p3_ux2_ab_speed_light.png` / `_dark.png`；Linux/offscreen only |
| P3-UX-1 | Shortcuts & cheatsheet (`#77`) | `tests/test_p3_ux1_shortcuts.py` (12 tests) | Settings page edits window shortcuts. Optional `settings.json` field `shortcut_bindings`; `schema_version` stays 2. Screenshots `docs/review/screens/p3_ux1_shortcuts_light.png` and `p3_ux1_shortcuts_dark.png`. Not validated on Windows/GPU/exe. F11 on a frameless window is unverified on Windows 11. |
| P3-ARCH-1-AI | `ai/job_manager.py`, `ai/worker.py`, `ai/resource_guard.py` (#71 AI slice) | Linux/offscreen: AST test `tests/test_p3_arch1_ai_exceptions.py` + source audit of `except Exception: pass` | Not Windows/GPU runtime validation; remaining #71 modules (streaming, UI, audio, `main.py`, etc.) are out of this slice |
| P3-ARCH-1-AUDIO | `streaming/live_separator.py`, `streaming/benchmark.py`, `audio/playback.py`, `audio/system_loopback.py`, `audio/process_loopback.py`, `core/logging.py` (#71 audio/streaming slice) | Linux source audit only: AST test `tests/test_p3_arch1_audio_exceptions.py` | `ui/main_window.py` and `main.py` still remain for #71 |
| P3-ARCH-1-UI | `ui/main_window.py`, `main.py`, `ui/acid_style.py` (#71 UI/shell slice) | Linux source audit only: AST test `tests/test_p3_arch1_ui_exceptions.py` | Non-cleanup `except Exception: pass` → `logger.debug(..., exc_info=True)`; cleanup paths keep `pass` with `intentional cleanup`. Remaining core/separation/scripts modules follow in #132. Not validated on Windows/GPU/exe. |
| P3-ARCH-1-REST | Remaining in-scope modules (`core/`, `separation/`, UI widgets, scripts, packaging spec) (#71 remaining slice) | Linux source audit only: AST test `tests/test_p3_arch1_rest_exceptions.py` | Excludes AI/audio/streaming/UI entry/logging slices covered in #129–#131. Non-cleanup `except Exception: pass` → `logger.debug(..., exc_info=True)`; cleanup paths keep `pass` with `intentional cleanup`. Not validated on Windows/GPU/exe. |

## 算法（`cursor/p3-alg-1-beat-track-8c27`）

- **验证者**：Cloud Agent（Linux/offscreen，`QT_QPA_PLATFORM=offscreen`）；Windows 实机音频/GPU 未测。

| ID | 状态 | 测试 / 证据 | 备注 |
| --- | --- | --- | --- |
| P3-ALG-1 | `CONFIRMED` | `tests/test_p3_alg1_beat_track.py`（4 例）；`tests/test_phase3_analysis.py::test_tempo_estimator_tracks_120_bpm_pulses`、`test_tempo_detects_beats_with_silent_gaps`；`tests/test_review_phase2b.py::test_ah2_realtime_bpm_140_bpm_rock_within_1_percent` | `analysis/tempo.py`：在 hop 同步 onset 包络上新增 Ellis 2007 风格 DP 节拍路径、`T`/`2T` 候选与 IOI 先验消歧；`TempoEstimate.downbeat_offset_sec`。`QT_QPA_PLATFORM=offscreen python3 -m pytest -q --tb=short tests/test_p3_alg1_beat_track.py` → 4 passed。`A-BENCH`（`python3 -m tests.bench.algo_benchmark --json`）`rt_tempo` 三组 `acc1/acc2` 均为 90.91%，相对 `baseline_e4c49e8` 无退化。未改 `tests/bench/`。 |
