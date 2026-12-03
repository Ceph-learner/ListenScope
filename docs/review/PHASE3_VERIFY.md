# Phase 3 UI verification log

| ID | Status | Test / evidence | Notes |
| --- | --- | --- | --- |
| P3-UX-8 | `CONFIRMED` (Linux offscreen) | `tests/test_p3_ux8_visuals.py` (11 tests) | Issue #84. Mixer piano roll overlays Bass YIN `f0_track` and unions that MIDI/time range into the view. Chroma strobe scrolls left when flat and right when sharp, still inside ±5 cents; stripe grid starts one period left of the shift so wrap does not jump. Spectrum 「8192 FFT」 is display-only; capture analysis stays 4096. Optional schema v2 fields, default off: `fft_hi_res_display`, `pitch_strobe_mode`, `mixer_bass_f0_overlay`. Screenshots: `docs/review/screens/p3_ux8_visuals_light.png`, `p3_ux8_visuals_dark.png`. Not validated on Windows/GPU/exe. |