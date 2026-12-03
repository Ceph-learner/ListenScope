# Phase 3 UI verification log

| ID | Status | Test / evidence | Notes |
| --- | --- | --- | --- |
| P3-UX-4 | `CONFIRMED` (Linux offscreen) | `tests/test_p3_ux4_piano_spectrum.py` | Issue #80. Piano row under FFT (and chroma) highlights per semitone energy; click plays local sine reference tone. History overview A/B and spectrogram `LinearRegionItem` drive ring-buffer averaged FFT display; clearing short selection restores live frame. Optional `fft_freq_scale_mode` (`hz_log` / `midi_log`) in schema 2. Screenshots: `docs/review/screens/p3_ux4_piano_spectrum_light.png`, `p3_ux4_piano_spectrum_dark.png`. Not validated on Windows/GPU/exe. |