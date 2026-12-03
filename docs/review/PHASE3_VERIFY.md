# Phase 3 Verification

| ID | Scope | Verification | Notes |
| --- | --- | --- | --- |
| P3-ARCH-1-AUDIO | `streaming/live_separator.py`, `streaming/benchmark.py`, `audio/playback.py`, `audio/system_loopback.py`, `audio/process_loopback.py`, `core/logging.py` (#71 audio/streaming slice) | Linux source audit only: AST test `tests/test_p3_arch1_audio_exceptions.py` | `ui/main_window.py` and `main.py` still remain for #71 |