"""Chord runway model, timeline corrections, key lock helpers, and bounded progression history."""

from __future__ import annotations

import csv
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, Optional, Sequence

from core.models import ChordTimelineSegment

from .chord_practice import chord_midi_notes
from .midi_common import write_cubase_note_spans

CHORD_HISTORY_MAX = 256

# Strings 6 (low E) .. 1 (high E); fret -1 = muted, 0 = open, positive = fret number.
_GUITAR_FINGERINGS: dict[str, list[tuple[int, int]]] = {
    "C": [(6, -1), (5, 3), (4, 2), (3, 0), (2, 1), (1, 0)],
    "G": [(6, 3), (5, 2), (4, 0), (3, 0), (2, 0), (1, 3)],
    "D": [(6, -1), (5, -1), (4, 0), (3, 2), (2, 3), (1, 2)],
    "A": [(6, -1), (5, 0), (4, 2), (3, 2), (2, 2), (1, 0)],
    "E": [(6, 0), (5, 2), (4, 2), (3, 1), (2, 0), (1, 0)],
    "Am": [(6, -1), (5, 0), (4, 2), (3, 2), (2, 1), (1, 0)],
    "Em": [(6, 0), (5, 2), (4, 2), (3, 0), (2, 0), (1, 0)],
    "Dm": [(6, -1), (5, -1), (4, 0), (3, 2), (2, 3), (1, 1)],
    "Cmaj7": [(6, -1), (5, 3), (4, 2), (3, 0), (2, 0), (1, 0)],
    "CM7": [(6, -1), (5, 3), (4, 2), (3, 0), (2, 0), (1, 0)],
    "G7": [(6, 3), (5, 2), (4, 0), (3, 0), (2, 0), (1, 1)],
    "Am7": [(6, -1), (5, 0), (4, 2), (3, 0), (2, 0), (1, 0)],
    "Dm7": [(6, -1), (5, -1), (4, 0), (3, 2), (2, 1), (1, 1)],
    "Em7": [(6, 0), (5, 2), (4, 0), (3, 0), (2, 0), (1, 0)],
    "D7": [(6, -1), (5, -1), (4, 0), (3, 2), (2, 1), (1, 2)],
    "A7": [(6, -1), (5, 0), (4, 2), (3, 0), (2, 2), (1, 0)],
    "E7": [(6, 0), (5, 2), (4, 0), (3, 1), (2, 0), (1, 0)],
    "Fmaj7": [(6, 1), (5, 3), (4, 3), (3, 2), (2, 1), (1, 0)],
    "Fm7": [(6, 1), (5, 3), (4, 1), (3, 1), (2, 1), (1, 1)],
}


def _normalize_chord_lookup(chord: str) -> str:
    raw = (chord or "").strip().split("/", 1)[0].strip()
    if not raw:
        return ""
    if raw in _GUITAR_FINGERINGS:
        return raw
    low = raw.lower()
    for key in _GUITAR_FINGERINGS:
        if key.lower() == low:
            return key
    return raw


def guitar_fingering_for_chord(chord: str) -> Optional[list[tuple[int, int]]]:
    """Return 6-string fret pattern for known open chords, or None when unknown."""
    key = _normalize_chord_lookup(chord)
    fingering = _GUITAR_FINGERINGS.get(key)
    if fingering is None:
        return None
    return list(fingering)


@dataclass
class ChordRunwayModel:
    """Live runway pair: large current chord and dimmer upcoming chord."""

    current: str = "-"
    next: str = ""

    def update(self, current: str, next_chord: str = "") -> None:
        self.current = (current or "-").strip() or "-"
        nxt = (next_chord or "").strip()
        self.next = "" if nxt in ("", "-", "Unknown", "N (静音)") else nxt


@dataclass
class KeyLockState:
    """Optional user lock that pins displayed/detected key until unlocked."""

    enabled: bool = False
    locked_primary: str = ""

    def resolve_primary(self, estimate_primary: str) -> str:
        if self.enabled and self.locked_primary.strip():
            return self.locked_primary.strip()
        return (estimate_primary or "").strip() or "Unknown"

    def arm(self, estimate_primary: str) -> None:
        clean = (estimate_primary or "").strip()
        if clean and clean not in ("Unknown", "Insufficient", "-"):
            self.locked_primary = clean

    def clear(self) -> None:
        self.locked_primary = ""


@dataclass(frozen=True)
class ChordHistoryEntry:
    time_sec: float
    chord: str
    corrected: bool = False


class ChordProgressionHistory:
    """Bounded chronological chord trail for scrolling UI and export."""

    def __init__(self, maxlen: int = CHORD_HISTORY_MAX) -> None:
        self._maxlen = max(12, int(maxlen))
        self._entries: list[ChordHistoryEntry] = []

    @property
    def entries(self) -> list[ChordHistoryEntry]:
        return list(self._entries)

    @property
    def maxlen(self) -> int:
        return self._maxlen

    def clear(self) -> None:
        self._entries.clear()

    def append(self, time_sec: float, chord: str, *, corrected: bool = False) -> None:
        clean = (chord or "").strip()
        if not clean or clean in ("-", "Unknown", "N (静音)"):
            return
        if self._entries and self._entries[-1].chord == clean and not corrected:
            return
        self._entries.append(ChordHistoryEntry(float(time_sec), clean, bool(corrected)))
        if len(self._entries) > self._maxlen:
            del self._entries[: len(self._entries) - self._maxlen]

    def recent_chords(self) -> list[str]:
        return [e.chord for e in self._entries]

    def extend(self, chords: Iterable[str]) -> None:
        """Append a sequence of chord symbols with monotonic synthetic timestamps."""
        t = float(self._entries[-1].time_sec) + 1.0 if self._entries else 0.0
        for chord in chords:
            self.append(t, str(chord))
            t += 1.0

    def export_plain_text(self) -> str:
        lines = ["time_sec\tchord\tcorrected"]
        for e in self._entries:
            lines.append(f"{e.time_sec:.3f}\t{e.chord}\t{int(e.corrected)}")
        return "\n".join(lines) + ("\n" if self._entries else "")

    def export_csv(self, destination: Path | str) -> Path:
        out = Path(destination)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["time_sec", "chord", "corrected"])
            for e in self._entries:
                writer.writerow([f"{e.time_sec:.3f}", e.chord, int(e.corrected)])
        return out


def apply_timeline_corrections(
    segments: Sequence[ChordTimelineSegment],
    corrections: dict[float, str] | dict[int, str],
) -> list[ChordTimelineSegment]:
    """Return segments with user-edited primary chord labels applied."""
    if not segments:
        return []
    out: list[ChordTimelineSegment] = []
    for idx, seg in enumerate(segments):
        label: Optional[str] = None
        if isinstance(corrections, dict):
            if idx in corrections:
                label = str(corrections[idx])
            elif float(seg.start_sec) in corrections:
                label = str(corrections[float(seg.start_sec)])
            else:
                for key, val in corrections.items():
                    try:
                        if abs(float(key) - float(seg.start_sec)) < 1e-4:
                            label = str(val)
                            break
                    except (TypeError, ValueError):
                        continue
        new_chord = (label or seg.chord).strip() or seg.chord
        if new_chord == seg.chord:
            out.append(seg)
        else:
            out.append(
                replace(
                    seg,
                    chord=new_chord,
                )
            )
    return out


def segment_chord_labels(segments: Sequence[ChordTimelineSegment]) -> list[str]:
    return [s.chord for s in segments]


def export_timeline_chords_midi(
    segments: Sequence[ChordTimelineSegment],
    destination: Path | str,
    *,
    bpm: float = 120.0,
    key_signature: Optional[str] = None,
    velocity: int = 76,
) -> int:
    """Export timeline segment chords as block chords in Cubase-compliant SMF."""
    if not segments:
        raise ValueError("empty_chord_timeline")
    valid_bpm = max(20.0, min(300.0, float(bpm)))
    ticks_per_beat = 480
    beats_per_sec = valid_bpm / 60.0
    spans: list[tuple[int, int, int, int, int]] = []
    for seg in segments:
        dur_sec = max(0.05, float(seg.end_sec) - float(seg.start_sec))
        beats = max(0.25, dur_sec * beats_per_sec)
        st = max(0, int(round(float(seg.start_sec) * beats_per_sec * ticks_per_beat)))
        et = max(st + 1, int(round(float(seg.end_sec) * beats_per_sec * ticks_per_beat)))
        try:
            notes = chord_midi_notes(seg.chord)
        except Exception:
            continue
        vel = max(1, min(127, int(velocity)))
        for pitch in notes:
            spans.append((st, et, 0, int(pitch), vel))
    write_cubase_note_spans(
        spans,
        destination,
        track_name="ListenScope Chord Timeline",
        tempo_bpm=valid_bpm,
        channel=0,
        program=25,
        key_signature=key_signature,
        ticks_per_beat=ticks_per_beat,
    )
    return len(segments)


def export_timeline_with_corrections(
    segments: Sequence[ChordTimelineSegment],
    corrections: dict[float, str] | dict[int, str],
    destination: Path | str,
    *,
    bpm: float = 120.0,
    key_signature: Optional[str] = None,
    velocity: int = 76,
) -> tuple[list[ChordTimelineSegment], Path, int]:
    effective = apply_timeline_corrections(segments, corrections)
    count = export_timeline_chords_midi(
        effective,
        destination,
        bpm=bpm,
        key_signature=key_signature,
        velocity=velocity,
    )
    return effective, Path(destination), count