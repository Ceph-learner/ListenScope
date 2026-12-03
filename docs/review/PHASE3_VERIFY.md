# Phase 3 UI verification log

| ID | Status | Test / evidence | Notes |
| --- | --- | --- | --- |
| P3-UX-7 | `CONFIRMED` (Linux offscreen) | `tests/test_p3_ux7_practice_coach.py` (5 tests) | Issue #83. Chord follow beat color from live 12-bin chroma vs target template (green/amber/red). Spectrum pitch practice score 0–100 with no pitch unset. Local practice seconds + streak in settings schema v2 optional fields. Dismissible 3-step first-run coach. Screenshots: `docs/review/screens/p3_ux7_practice_coach_light.png`, `p3_ux7_practice_coach_dark.png`. Not validated on Windows/GPU/exe. |