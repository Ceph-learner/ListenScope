# Phase 3 Verification

| ID | Scope | Verification | Notes |
| --- | --- | --- | --- |
| P3-ARCH-1-AI | `ai/job_manager.py`, `ai/worker.py`, `ai/resource_guard.py` (#71 AI slice) | Linux/offscreen: AST test `tests/test_p3_arch1_ai_exceptions.py` + source audit of `except Exception: pass` | Not Windows/GPU runtime validation; remaining #71 modules (streaming, UI, audio, `main.py`, etc.) are out of this slice |