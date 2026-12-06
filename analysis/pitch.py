"""CPU-only spectral peak & harmonic pitch estimator."""

from __future__ import annotations

from typing import Optional

import numpy as np

from core.models import PitchEstimate

from .chroma import ChromaExtractor, PITCH_CLASSES
from .yin import yin_frame_f0


def freq_to_note_and_cents(freq_hz: float) -> tuple[str, float]:
    if not np.isfinite(freq_hz) or freq_hz <= 0.0:
        return "-", 0.0
    midi = 69.0 + 12.0 * np.log2(freq_hz / 440.0)
    if not np.isfinite(midi):
        return "-", 0.0
    nearest_raw = int(round(midi))
    nearest = max(0, min(127, nearest_raw))
    cents = float((midi - nearest_raw) * 100.0)
    note_name = f"{PITCH_CLASSES[nearest % 12]}{(nearest // 12) - 1}"
    return note_name, cents


class PitchEstimator:
    """YIN + spectral peak fundamental frequency estimator with tonality & length gates (CPU-only)."""

    def __init__(self, sample_rate: int = 48000, fft_size: int = 4096) -> None:
        self.sample_rate = sample_rate
        self.fft_size = fft_size
        self._freqs = np.fft.rfftfreq(fft_size, d=1.0 / sample_rate)
        self._bin_hz = sample_rate / float(fft_size)
        self._sfm_mask = (self._freqs >= 40.0) & (self._freqs <= 3000.0)
        self._bass_sos = None
        try:
            from scipy.signal import butter

            self._bass_sos = butter(6, 175.0, btype="low", fs=float(self.sample_rate), output="sos")
        except Exception:
            self._bass_sos = None

    def _estimate_lowpass_bass(self, seg: np.ndarray) -> Optional[PitchEstimate]:
        """Lowpass ~175-330 Hz + 8x decimation YIN for polyphonic mixes (<= 1 ms CPU)."""
        if seg.size < 512 or self.sample_rate < 16000:
            return None
        if self._bass_sos is not None:
            from scipy.signal import sosfilt

            lp = sosfilt(self._bass_sos, seg).astype(np.float32, copy=False)
        else:
            # Fast O(N) 2-pass boxcar lowpass fallback
            m = max(8, int(round(0.44 * self.sample_rate / 180.0)))
            k = np.ones(m, dtype=np.float32) / float(m)
            lp = np.convolve(np.convolve(seg, k, mode="same"), k, mode="same").astype(np.float32, copy=False)
        skip = min(256, lp.size // 8)
        dec = lp[skip::8]
        if dec.size < 128:
            return None
        seg_rms = float(np.sqrt(np.mean(np.square(seg)))) + 1e-12
        bass_rms = float(np.sqrt(np.mean(np.square(dec))))
        if bass_rms < 0.20 * seg_rms:
            return None
        sub_sr = float(self.sample_rate) / 8.0
        sub_mag = np.abs(np.fft.rfft(dec * np.hanning(dec.size).astype(np.float32))).astype(np.float32)
        freq, conf = yin_frame_f0(
            dec,
            mag=sub_mag,
            sample_rate=int(round(sub_sr)),
            bin_hz=sub_sr / float(dec.size),
            min_hz=35.0,
            max_hz=200.0,
        )
        if freq <= 0.0:
            return None
        note_name, cents = freq_to_note_and_cents(freq)
        return PitchEstimate(
            frequency_hz=round(freq, 2),
            note_name=note_name,
            cents_offset=round(cents, 1),
            confidence=round(min(1.0, max(0.0, float(conf))), 3),
            is_polyphonic=True,
            source_band="bass",
        )

    def estimate_from_pcm(self, mono: np.ndarray, *, is_silent: bool = False) -> PitchEstimate:
        if is_silent or mono is None or mono.size == 0 or not np.all(np.isfinite(mono)):
            return PitchEstimate(frequency_hz=None, note_name="-", cents_offset=0.0, confidence=0.0)

        x = np.asarray(mono, dtype=np.float32).ravel()
        min_samples = max(self.fft_size // 2, 2 * int(self.sample_rate / 40.0))
        if x.size < min_samples:
            return PitchEstimate(frequency_hz=None, note_name="Unknown", cents_offset=0.0, confidence=0.0)

        win_n = min(x.size, 7200)
        seg = x[-win_n:]
        win = np.hanning(win_n).astype(np.float32)
        mag = np.abs(np.fft.rfft(seg * win)).astype(np.float32)
        freqs = np.fft.rfftfreq(win_n, d=1.0 / float(self.sample_rate))
        sfm_mask = (freqs >= 40.0) & (freqs <= 3000.0)
        tonality = ChromaExtractor._compute_tonality(mag, sfm_mask)
        if tonality < 0.2:
            return PitchEstimate(frequency_hz=None, note_name="Unknown", cents_offset=0.0, confidence=round(tonality, 3))

        freq, conf = yin_frame_f0(
            seg,
            mag=mag,
            sample_rate=self.sample_rate,
            bin_hz=float(self.sample_rate) / float(win_n),
            min_hz=38.0,
            max_hz=1600.0,
        )
        if freq <= 0.0 or (conf < 0.78 and freq < 220.0):
            bass_est = self._estimate_lowpass_bass(seg)
            if bass_est is not None:
                return bass_est
            return PitchEstimate(
                frequency_hz=None,
                note_name=None,
                cents_offset=0.0,
                confidence=round(float(conf), 3),
                is_polyphonic=True,
                source_band="full",
            )

        note_name, cents = freq_to_note_and_cents(freq)
        return PitchEstimate(
            frequency_hz=round(freq, 2),
            note_name=note_name,
            cents_offset=round(cents, 1),
            confidence=round(min(1.0, max(0.0, float(conf))), 3),
        )

    def estimate_from_magnitude(
        self,
        fft_mag: np.ndarray,
        *,
        is_silent: bool,
        valid_len: Optional[int] = None,
    ) -> PitchEstimate:
        if is_silent or fft_mag.size == 0 or not np.all(np.isfinite(fft_mag)):
            return PitchEstimate(frequency_hz=None, note_name="-", cents_offset=0.0, confidence=0.0)

        if valid_len is not None and valid_len < self.fft_size // 2:
            return PitchEstimate(frequency_hz=None, note_name="Unknown", cents_offset=0.0, confidence=0.0)

        if fft_mag.shape[0] == self._sfm_mask.shape[0]:
            tonality = ChromaExtractor._compute_tonality(fft_mag, self._sfm_mask)
            if tonality < 0.2:
                return PitchEstimate(frequency_hz=None, note_name="Unknown", cents_offset=0.0, confidence=round(tonality, 3))

        min_bin = max(1, int(round(40.0 / self._bin_hz)))
        max_bin = min(fft_mag.shape[0] - 2, int(round(1600.0 / self._bin_hz)))
        if max_bin <= min_bin:
            return PitchEstimate(frequency_hz=None, note_name="-", cents_offset=0.0, confidence=0.0)

        # Harmonic sum across 1st, 2nd, and 3rd harmonics to prefer f0 over overtones
        # Keep one real neighbor on each side for interpolation. Only search the interior.
        cand_bins = np.arange(min_bin - 1, max_bin + 2)
        h1 = fft_mag[cand_bins]
        h2_idx = np.minimum(cand_bins * 2, fft_mag.shape[0] - 1)
        h3_idx = np.minimum(cand_bins * 3, fft_mag.shape[0] - 1)
        score = h1 + 0.5 * fft_mag[h2_idx] + 0.25 * fft_mag[h3_idx]

        candidates = score[1:-1]
        rel_idx = int(np.argmax(candidates)) + 1
        peak_bin = min_bin + rel_idx - 1
        peak_val = float(score[rel_idx])
        median_val = float(np.median(candidates)) + 1e-9
        prominence = min(1.0, max(0.0, (peak_val / median_val - 1.0) / 15.0))

        if prominence < 0.15:
            return PitchEstimate(frequency_hz=None, note_name="Unknown", cents_offset=0.0, confidence=prominence)

        # Locate local fundamental peak and interpolate log-magnitude around it
        lo = max(0, peak_bin - 1)
        hi = min(fft_mag.shape[0], peak_bin + 2)
        k = lo + int(np.argmax(fft_mag[lo:hi]))
        if 1 <= k < fft_mag.shape[0] - 1:
            a, b, c = np.log(np.maximum(fft_mag[k - 1 : k + 2], 1e-12))
            denom = float(a - 2.0 * b + c)
            raw_delta = 0.5 * float(a - c) / denom if abs(denom) > 1e-9 else 0.0
            delta = max(-0.5, min(0.5, raw_delta))
        else:
            delta = 0.0
        freq = float((k + delta) * self._bin_hz)
        if not np.isfinite(freq) or freq <= 0.0:
            return PitchEstimate(frequency_hz=None, note_name="-", cents_offset=0.0, confidence=0.0)

        note_name, cents = freq_to_note_and_cents(freq)
        return PitchEstimate(
            frequency_hz=round(freq, 2),
            note_name=note_name,
            cents_offset=round(cents, 1),
            confidence=round(prominence, 3),
        )


def pitch_practice_score(
    cents_offset: float | None,
    frequency_hz: float | None,
    *,
    is_polyphonic: bool = False,
) -> int | None:
    """Score intonation practice 0–100; returns None when no usable monophonic pitch."""
    if is_polyphonic:
        return None
    freq = frequency_hz
    if freq is None or not np.isfinite(freq) or float(freq) <= 0.0:
        return None
    cents = cents_offset
    if cents is None or not np.isfinite(cents):
        return None
    ac = abs(float(cents))
    if ac <= 10.0:
        return 100
    # Linear falloff: 10 cents -> 100, 50 cents -> ~20, cap at 0.
    score = int(round(max(0.0, min(100.0, 100.0 - (ac - 10.0) * (80.0 / 40.0)))))
    return score
