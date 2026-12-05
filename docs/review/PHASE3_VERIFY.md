# Phase 3 Verification

| ID | Scope | Verification | Notes |
| --- | --- | --- | --- |
| P3-ARCH-1-AI | `ai/job_manager.py`, `ai/worker.py`, `ai/resource_guard.py` (#71 AI slice) | Linux/offscreen: AST test `tests/test_p3_arch1_ai_exceptions.py` + source audit of `except Exception: pass` | Not Windows/GPU runtime validation; remaining #71 modules (streaming, UI, audio, `main.py`, etc.) are out of this slice |
| P3-ARCH-1-AUDIO | `streaming/live_separator.py`, `streaming/benchmark.py`, `audio/playback.py`, `audio/system_loopback.py`, `audio/process_loopback.py`, `core/logging.py` (#71 audio/streaming slice) | Linux source audit only: AST test `tests/test_p3_arch1_audio_exceptions.py` | `ui/main_window.py` and `main.py` still remain for #71 |
| P3-ARCH-1-UI | `ui/main_window.py`, `main.py`, `ui/acid_style.py` (#71 UI/shell slice) | Linux source audit only: AST test `tests/test_p3_arch1_ui_exceptions.py` | Non-cleanup `except Exception: pass` → `logger.debug(..., exc_info=True)`; cleanup paths keep `pass` with `intentional cleanup`. Remaining core/separation/scripts modules follow in #132. Not validated on Windows/GPU/exe. |
| P3-ARCH-1-REST | Remaining in-scope modules (`core/`, `separation/`, UI widgets, scripts, packaging spec) (#71 remaining slice) | Linux source audit only: AST test `tests/test_p3_arch1_rest_exceptions.py` | Excludes AI/audio/streaming/UI entry/logging slices covered in #129–#131. Non-cleanup `except Exception: pass` → `logger.debug(..., exc_info=True)`; cleanup paths keep `pass` with `intentional cleanup`. Not validated on Windows/GPU/exe. |
