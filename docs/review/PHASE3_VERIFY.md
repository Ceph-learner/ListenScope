# Phase 3 UI verification log

| ID | Status | Test / evidence | Notes |
| --- | --- | --- | --- |
| P3-UX-5 | `CONFIRMED` (Linux offscreen) | `tests/test_p3_ux5_chord_runway.py` | Issue #81. Mixer chord timeline column is editable; chord MIDI export and report export use corrected labels. Realtime page adds key lock (optional schema v2 fields), chord runway (current/next + optional open-chord fingering), scrollable 256-step history with CSV/TXT export. Screenshots: `docs/review/screens/p3_ux5_chord_runway_light.png`, `p3_ux5_chord_runway_dark.png`. Not validated on Windows/GPU/exe. |