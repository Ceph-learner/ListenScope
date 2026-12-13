"""Regression gate auditing all HelpBadge i18n keys across zh/en/ja/ko."""

from __future__ import annotations

import ast
from pathlib import Path
import re

from PySide6 import QtWidgets

from core.config import AIConfig, ResourceLimits
from core.i18n import tr_key_lang
from core.i18n_catalog import HELP_TRANSLATIONS
from core.system_probe import probe_system
from ui.help_badge import HelpBadge
from ui.settings_dialog import SettingsDialog


REPO_ROOT = Path(__file__).resolve().parents[1]
_PLACEHOLDER_MARKERS = ("帮助正文", "占位", "todo", "tbd", "placeholder", "fixme")
_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_SIMPLIFIED_CHINESE_ONLY = frozenset(
    "练说习调这们步对时为动过开关进选显键发导备设测质频轨乐码载错窗栏标级类项页组线环块层"
)


def _extract_key_name(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Call):
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
        if (
            name in ("tr_key", "tr_key_lang")
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            return node.args[0].value
    return None


def _collect_ui_help_badge_i18n_pairs() -> list[tuple[str, str, str]]:
    """Collect ``(location, title_key, body_key)`` pairs referenced by UI HelpBadges."""
    pairs: list[tuple[str, str, str]] = []
    ui_dir = REPO_ROOT / "ui"
    for path in sorted(ui_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            tk: str | None = None
            bk: str | None = None
            if name == "HelpBadge":
                if "title_key" in kw or "explanation_key" in kw:
                    tk_node = kw.get("title_key")
                    bk_node = kw.get("explanation_key")
                    if isinstance(tk_node, ast.Constant) and isinstance(tk_node.value, str):
                        tk = tk_node.value
                    if isinstance(bk_node, ast.Constant) and isinstance(bk_node.value, str):
                        bk = bk_node.value
                else:
                    tk = _extract_key_name(node.args[0] if len(node.args) >= 1 else kw.get("title"))
                    bk = _extract_key_name(node.args[1] if len(node.args) >= 2 else kw.get("explanation"))
            elif name == "wrap_with_help":
                tk = _extract_key_name(node.args[1] if len(node.args) >= 2 else kw.get("title"))
                bk = _extract_key_name(node.args[2] if len(node.args) >= 3 else kw.get("explanation"))
            if tk and bk:
                pairs.append((f"{path.name}:{node.lineno}", tk, bk))

    # Dynamic HelpBadge helper in ui/spectrum_widget.py metric cards
    spec_path = ui_dir / "spectrum_widget.py"
    spec_tree = ast.parse(spec_path.read_text(encoding="utf-8"), filename=str(spec_path))
    for node in ast.walk(spec_tree):
        if (
            isinstance(node, ast.Tuple)
            and len(node.elts) == 7
            and isinstance(node.elts[1], ast.Constant)
            and isinstance(node.elts[1].value, str)
            and isinstance(node.elts[6], ast.Constant)
            and isinstance(node.elts[6].value, str)
            and node.elts[6].value.startswith("spectrum.")
        ):
            pairs.append((f"spectrum_widget.py:{node.lineno}", node.elts[1].value, node.elts[6].value))

    # Dynamic HelpBadge runtime groups in ui/settings_dialog.py
    pairs.append(
        (
            "settings_dialog.py:ai_env",
            "settings.isolated_ai_environment",
            "settings.why_isolate_keeping_multi-gb_pytorch_cuda_in_an_exte",
        )
    )
    pairs.append(
        (
            "settings_dialog.py:midi_env",
            "settings.isolated_cpu_midi_environment",
            "settings.spotify_basic_pitch_requires_tensorflow_2_15_python_",
        )
    )
    return pairs


def test_all_help_badge_i18n_keys_complete_and_non_placeholder() -> None:
    """Every HelpBadge i18n key pair has non-empty, non-title, non-placeholder body in zh/en/ja/ko."""
    pairs = _collect_ui_help_badge_i18n_pairs()
    assert len(pairs) >= 45, f"Unexpectedly few HelpBadge key pairs collected: {len(pairs)}"

    for loc, title_key, body_key in pairs:
        for lang in ("zh", "en", "ja", "ko"):
            title = tr_key_lang(title_key, lang).strip()
            body = tr_key_lang(body_key, lang).strip()
            assert title, f"{loc} [{lang}] empty title for {title_key}"
            assert body, f"{loc} [{lang}] empty body for {body_key}"
            assert body != title, f"{loc} [{lang}] body duplicates title ({title_key}): {body!r}"
            assert title != "Notice", f"{loc} [{lang}] uses generic title 'Notice' ({title_key})"
            lower_body = body.lower()
            for marker in _PLACEHOLDER_MARKERS:
                assert marker not in lower_body, f"{loc} [{lang}] contains placeholder {marker!r}: {body!r}"


def test_fixed_help_badges_content_and_redundant_repo_badge_removed() -> None:
    """Verify the 5 audited HelpBadge fixes (chord_practice, chroma metronome range, settings repo badge)."""
    # 1. chord_practice.help.snapshot_body (zh full 4-step guide)
    snap_zh = tr_key_lang("chord_practice.help.snapshot_body", "zh")
    for step in ("1）", "2）", "3）", "4）"):
        assert step in snap_zh, f"Missing step {step} in zh snapshot_body: {snap_zh!r}"
    assert "帮助正文" not in snap_zh

    # 2. chord_practice.help.bpm_body (zh substantive explanation)
    bpm_title_zh = tr_key_lang("chord_practice.help.bpm_title", "zh").strip()
    bpm_body_zh = tr_key_lang("chord_practice.help.bpm_body", "zh").strip()
    assert bpm_body_zh != bpm_title_zh
    assert "BPM" in bpm_body_zh and "匹配步数" in bpm_body_zh and len(bpm_body_zh) >= 40

    # 3. chord_practice.help.key_title (specific localized titles across 4 languages)
    for lang in ("zh", "en", "ja", "ko"):
        key_title = tr_key_lang("chord_practice.help.key_title", lang).strip()
        assert key_title and key_title != "Notice"
    assert tr_key_lang("chord_practice.help.key_title", "ja") != tr_key_lang("chord_practice.help.key_title", "zh")

    # 4. chroma.help.metronome_body matches 0.25x-1.5x speed range across all 4 languages
    for lang in ("zh", "en", "ja", "ko"):
        met_body = tr_key_lang("chroma.help.metronome_body", lang)
        assert "0.25" in met_body and "1.5" in met_body, f"[{lang}] wrong speed range: {met_body!r}"
        assert "0.5x–1.25x" not in met_body and "0.5×–1.25×" not in met_body
    catalog_entry = HELP_TRANSLATIONS["Tap 定速与纯 CPU 节拍器"]
    for lang in ("en", "ko", "ja"):
        _t, cat_body = catalog_entry[lang]
        assert "0.25x–1.5x" in cat_body and "0.5x–1.25x" not in cat_body

    # 5. Redundant repository HelpBadge removed from SettingsDialog
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dlg = SettingsDialog(probe_system(), ResourceLimits(), AIConfig(), shortcut_bindings={})
    try:
        titles = [b.title for b in dlg.findChildren(HelpBadge)]
        bodies = [b.explanation for b in dlg.findChildren(HelpBadge)]
        for forbidden_title in (
            tr_key_lang("settings.57442e", "zh"),
            tr_key_lang("settings.57442e", "en"),
        ):
            assert forbidden_title not in titles
        for forbidden_body in (
            tr_key_lang("settings.723b88", "zh"),
            tr_key_lang("settings.723b88", "en"),
        ):
            assert forbidden_body not in bodies
    finally:
        dlg.close()
        app.processEvents()


def _non_cp932_han(text: str) -> str:
    """Return sorted unique CJK unified ideographs absent from JIS X 0208 (cp932)."""
    bad: set[str] = set()
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff":
            try:
                ch.encode("cp932")
            except UnicodeEncodeError:
                bad.add(ch)
    return "".join(sorted(bad))


def _assert_ja_ko_clean(loc: str, zh_text: str, ja_text: str, ko_text: str) -> None:
    assert not _HAN_RE.search(ko_text), f"{loc} [ko] contains Han characters: {ko_text!r}"
    non_jis = _non_cp932_han(ja_text)
    assert not non_jis, f"{loc} [ja] contains non-JIS simplified Han {non_jis!r}: {ja_text!r}"
    simp = "".join(sorted(set(ja_text) & _SIMPLIFIED_CHINESE_ONLY))
    assert not simp, f"{loc} [ja] contains simplified Chinese chars {simp!r}: {ja_text!r}"
    if _HAN_RE.search(zh_text):
        assert ja_text.strip() != zh_text.strip(), f"{loc} [ja] copied Chinese verbatim: {ja_text!r}"


def test_help_badge_ja_ko_have_no_simplified_chinese_chars() -> None:
    """Ensure no HelpBadge ja/ko title or body leaks Simplified Chinese characters."""
    assert tr_key_lang("chord_practice.help.bpm_title", "ja") == "練習テンポ(BPM)と一致ステップ数の説明"

    pairs = _collect_ui_help_badge_i18n_pairs()
    assert len(pairs) >= 45
    for loc, title_key, body_key in pairs:
        for role, key in (("title", title_key), ("body", body_key)):
            zh_text = tr_key_lang(key, "zh")
            ja_text = tr_key_lang(key, "ja")
            ko_text = tr_key_lang(key, "ko")
            _assert_ja_ko_clean(f"{loc}:{role}({key})", zh_text, ja_text, ko_text)

    # Also verify literal HelpBadge titles (e.g. ui/appearance.py) and HELP_TRANSLATIONS catalog entries
    ui_dir = REPO_ROOT / "ui"
    literal_titles: list[tuple[str, str]] = []
    for path in sorted(ui_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if name == "HelpBadge" and len(node.args) >= 2 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    literal_titles.append((f"{path.name}:{node.lineno}", node.args[0].value.strip()))

    assert len(literal_titles) >= 5
    for loc, zh_title in literal_titles:
        assert zh_title in HELP_TRANSLATIONS, f"{loc} missing HELP_TRANSLATIONS entry for {zh_title!r}"

    for zh_title, langs in HELP_TRANSLATIONS.items():
        if "ja" in langs and "ko" in langs:
            ja_t, ja_b = langs["ja"]
            ko_t, ko_b = langs["ko"]
            _assert_ja_ko_clean(f"HELP_TRANSLATIONS[{zh_title!r}]:title", zh_title, ja_t, ko_t)
            _assert_ja_ko_clean(f"HELP_TRANSLATIONS[{zh_title!r}]:body", "", ja_b, ko_b)
