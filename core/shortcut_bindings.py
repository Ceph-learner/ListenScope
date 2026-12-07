"""Keyboard shortcut action ids, defaults, merge, and conflict detection for P3-UX-1."""

from __future__ import annotations

from typing import Any, Iterable

# Stable action ids persisted in settings.json["shortcut_bindings"] (optional).
DEFAULT_SHORTCUT_BINDINGS: dict[str, str] = {
    "play_ctrl_space": "Ctrl+Space",
    "play_space": "Space",
    "estop": "Ctrl+Shift+E",
    "help_f1": "F1",
    "cheatsheet": "Ctrl+/",
    "fullscreen": "F11",
    "loop": "L",
    "ab_mark_a": "[",
    "ab_mark_b": "]",
    "nudge_a_minus": "Alt+Left",
    "nudge_a_plus": "Alt+Right",
    "nudge_b_minus": "Shift+Alt+Left",
    "nudge_b_plus": "Shift+Alt+Right",
    "speed_down": "-",
    "speed_up": "=",
    "speed_down_fine": "Ctrl+-",
    "speed_up_fine": "Ctrl+=",
    "speed_reset": "0",
    "tap_bpm": "T",
    "metronome": "M",
    "freeze": "F",
    "bookmark_save": "Ctrl+B",
    "bookmark_jump_1": "1",
    "bookmark_jump_2": "2",
    "bookmark_jump_3": "3",
    "bookmark_jump_4": "4",
    "bookmark_jump_5": "5",
    "bookmark_jump_6": "6",
    "bookmark_jump_7": "7",
    "bookmark_jump_8": "8",
    "bookmark_jump_9": "9",
}

SHORTCUT_ACTION_IDS: frozenset[str] = frozenset(DEFAULT_SHORTCUT_BINDINGS)

# User-facing labels (zh); translated via i18n catalog like other SettingsDialog strings.
SHORTCUT_ACTION_LABELS: dict[str, str] = {
    "play_ctrl_space": "播放/暂停 (Ctrl)",
    "play_space": "播放/暂停",
    "estop": "紧急停止 AI",
    "help_f1": "焦点控件帮助",
    "cheatsheet": "快捷键速查",
    "fullscreen": "切换全屏",
    "loop": "A/B 循环",
    "ab_mark_a": "播放位置标记 A 点",
    "ab_mark_b": "播放位置标记 B 点",
    "nudge_a_minus": "A 点后退 (按步长)",
    "nudge_a_plus": "A 点前进 (按步长)",
    "nudge_b_minus": "B 点后退 (按步长)",
    "nudge_b_plus": "B 点前进 (按步长)",
    "speed_down": "减速 (-5%)",
    "speed_up": "加速 (+5%)",
    "speed_down_fine": "精细减速 (-1%)",
    "speed_up_fine": "精细加速 (+1%)",
    "speed_reset": "恢复正常速度",
    "tap_bpm": "Tap BPM",
    "metronome": "节拍器",
    "freeze": "冻结画面",
    "bookmark_save": "保存书签",
    "bookmark_jump_1": "跳转到书签 1",
    "bookmark_jump_2": "跳转到书签 2",
    "bookmark_jump_3": "跳转到书签 3",
    "bookmark_jump_4": "跳转到书签 4",
    "bookmark_jump_5": "跳转到书签 5",
    "bookmark_jump_6": "跳转到书签 6",
    "bookmark_jump_7": "跳转到书签 7",
    "bookmark_jump_8": "跳转到书签 8",
    "bookmark_jump_9": "跳转到书签 9",
}


def _load_qt_key_sequence() -> Any | None:
    try:
        from PySide6 import QtGui  # type: ignore[import-not-found]

        return QtGui.QKeySequence
    except ImportError:
        return None


def normalize_key_sequence_string(raw: Any) -> str:
    """Return portable sequence string, or empty if invalid / no keys."""
    if raw is None:
        return ""
    text = str(raw).strip()
    if not text:
        return ""
    qkeyseq = _load_qt_key_sequence()
    if qkeyseq is None:
        return text
    seq = qkeyseq(text)
    if seq.isEmpty():
        return ""
    portable = seq.toString(qkeyseq.SequenceFormat.PortableText)
    return portable.strip()


def sequence_portable_key(seq_text: str) -> str:
    """Canonical portable key for conflict checks."""
    norm = normalize_key_sequence_string(seq_text)
    if not norm:
        return ""
    qkeyseq = _load_qt_key_sequence()
    if qkeyseq is None:
        return norm.lower()
    return qkeyseq(norm).toString(qkeyseq.SequenceFormat.PortableText)


def effective_bindings(overrides: dict[str, str] | None) -> dict[str, str]:
    """Merge persisted overrides with built-in defaults; invalid values fall back per action."""
    out = dict(DEFAULT_SHORTCUT_BINDINGS)
    if not overrides:
        return out
    for action_id, raw in overrides.items():
        if action_id not in out:
            continue
        norm = normalize_key_sequence_string(raw)
        if norm:
            out[action_id] = norm
    return out


def resolve_binding_overrides(overrides: dict[str, str] | None) -> dict[str, str]:
    """Keep non-conflicting overrides; drop later candidates that collide (first wins in default order)."""
    if not overrides:
        return {}

    candidates: dict[str, str] = {}
    for action_id in DEFAULT_SHORTCUT_BINDINGS:
        raw = overrides.get(action_id)
        if raw is None:
            continue
        norm = normalize_key_sequence_string(raw)
        default_norm = normalize_key_sequence_string(DEFAULT_SHORTCUT_BINDINGS[action_id])
        if not norm or norm == default_norm:
            continue
        candidates[action_id] = norm

    used_keys: dict[str, str] = {}
    for action_id, default_seq in DEFAULT_SHORTCUT_BINDINGS.items():
        if action_id in candidates:
            continue
        key = sequence_portable_key(default_seq)
        if key:
            used_keys[key] = action_id

    cleaned: dict[str, str] = {}
    for action_id in DEFAULT_SHORTCUT_BINDINGS:
        if action_id not in candidates:
            continue
        norm = candidates[action_id]
        key = sequence_portable_key(norm)
        if not key:
            continue
        if key in used_keys:
            continue
        cleaned[action_id] = norm
        used_keys[key] = action_id
    return cleaned


def overrides_for_persist(overrides: dict[str, str] | None) -> dict[str, str]:
    """Store only non-conflicting entries that differ from defaults (empty dict = all defaults)."""
    return resolve_binding_overrides(overrides)


def sanitize_persisted_overrides(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    filtered: dict[str, str] = {}
    for key, val in raw.items():
        if key not in SHORTCUT_ACTION_IDS:
            continue
        if not isinstance(val, str):
            continue
        filtered[key] = val
    return resolve_binding_overrides(filtered)


def find_binding_conflicts(bindings: dict[str, str]) -> list[tuple[str, str, str]]:
    """Return (action_a, action_b, portable_key) for each duplicate sequence."""
    seen: dict[str, str] = {}
    conflicts: list[tuple[str, str, str]] = []
    for action_id, seq in bindings.items():
        if action_id not in SHORTCUT_ACTION_IDS:
            continue
        key = sequence_portable_key(seq)
        if not key:
            continue
        if key in seen:
            conflicts.append((seen[key], action_id, key))
        else:
            seen[key] = action_id
    return conflicts


def defaults_are_conflict_free() -> bool:
    return not find_binding_conflicts(DEFAULT_SHORTCUT_BINDINGS)


def bindings_for_shortcut_install(bindings: dict[str, str]) -> dict[str, str]:
    """Return conflict-free map for QShortcut install (defaults backfill, skip if still blocked)."""
    out: dict[str, str] = {}
    used_keys: dict[str, str] = {}
    for action_id in DEFAULT_SHORTCUT_BINDINGS:
        seq = bindings.get(action_id, DEFAULT_SHORTCUT_BINDINGS[action_id])
        key = sequence_portable_key(seq)
        if not key:
            continue
        if key in used_keys:
            default_seq = DEFAULT_SHORTCUT_BINDINGS[action_id]
            dkey = sequence_portable_key(default_seq)
            if dkey and dkey not in used_keys:
                seq = default_seq
                key = dkey
            else:
                continue
        used_keys[key] = action_id
        out[action_id] = seq
    return out


def iter_actions_for_ui() -> Iterable[tuple[str, str, str]]:
    """Yield (action_id, label, default_seq) in stable display order."""
    for action_id in DEFAULT_SHORTCUT_BINDINGS:
        yield action_id, SHORTCUT_ACTION_LABELS.get(action_id, action_id), DEFAULT_SHORTCUT_BINDINGS[action_id]