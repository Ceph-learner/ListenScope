"""Issue #75 batch-1 i18n gate: tr_key catalog, tr_status, and AST Han coverage."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HAN = re.compile(r"[\u4e00-\u9fff]")
ALLOWED_CALLEES = frozenset(
    {"tr", "tr_key", "tr_telemetry", "tr_status", "bind_tr", "bind_tab", "bind_combo_item", "bind_header"}
)


def test_main_imports_tr_key() -> None:
    src = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    assert "from core.i18n import tr_key" in src


def test_named_tr_keys_have_four_languages() -> None:
    from core.i18n import _NAMED_TR_KEYS

    for key, entry in _NAMED_TR_KEYS.items():
        for lang in ("zh", "en", "ko", "ja"):
            assert lang in entry, f"{key} missing {lang}"
            assert str(entry[lang]).strip(), f"{key}.{lang} is empty"


def test_en_ko_values_have_no_han() -> None:
    from core.i18n import _NAMED_TR_KEYS

    for key, entry in _NAMED_TR_KEYS.items():
        for lang in ("en", "ko"):
            val = entry.get(lang, "")
            assert not HAN.search(val), f"{key}.{lang} contains Han: {val!r}"


def test_tr_status_tokens() -> None:
    from core.i18n import get_current_language, set_current_language, tr_status

    for token in ("High", "Medium", "Low", "Unknown", "Silent", "Insufficient"):
        set_current_language("en")
        assert tr_status(token) == token
        set_current_language("zh")
        out = tr_status(token)
        assert out != token, f"zh should localize {token}, got {out!r}"
        set_current_language("en")
    set_current_language("zh")
    assert tr_status("NotAStatus") == "NotAStatus"


def _ast_han_uncovered(path: Path) -> list[str]:
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(path))
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    def under_i18n_call(node: ast.AST) -> bool:
        cur: ast.AST | None = node
        while cur is not None:
            if isinstance(cur, ast.Call):
                fn = cur.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if name in ALLOWED_CALLEES:
                    return True
            cur = parents.get(cur)
        return False

    def inside_joined_constant(node: ast.AST) -> bool:
        cur = parents.get(node)
        while cur is not None:
            if isinstance(cur, ast.JoinedStr):
                return True
            cur = parents.get(cur)
        return False

    issues: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and HAN.search(node.value):
            if inside_joined_constant(node) or under_i18n_call(node):
                continue
            issues.append(f"{path.name}:{node.lineno} constant {node.value[:60]!r}")
        if isinstance(node, ast.JoinedStr):
            seg = ast.get_source_segment(src, node) or ""
            if HAN.search(seg) and not under_i18n_call(node):
                issues.append(f"{path.name}:{node.lineno} joined {seg[:60]!r}")
    return issues


def test_tr_key_text_can_switch_away_from_japanese() -> None:
    """A label built while the language is Japanese must still become English later."""
    from PySide6 import QtWidgets

    from core.i18n import set_current_language, tr_key, translate_widget_tree

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    set_current_language("ja")
    label = QtWidgets.QLabel(tr_key("tab_spectrum"))
    assert "スペクトル" in label.text()
    translate_widget_tree(label, "en")
    assert label.text() == "Spectrum · Waveform"
    set_current_language("zh")
    label.deleteLater()
    app.processEvents()


def test_bind_tr_reapplies_on_language_change() -> None:
    from PySide6 import QtWidgets

    from core.i18n import bind_tr, set_current_language, translate_widget_tree

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    set_current_language("zh")
    label = QtWidgets.QLabel()
    bind_tr(label, "title_workbench")
    assert "频谱" in label.text()
    set_current_language("en")
    translate_widget_tree(label, "en")
    assert label.text() == "Realtime Spectrum · 120s Stem Separation · Practice Workbench"
    set_current_language("zh")
    translate_widget_tree(label, "zh")
    assert "频谱" in label.text()
    tabs = QtWidgets.QTabWidget()
    page = QtWidgets.QWidget()
    tabs.addTab(page, "temp")
    from core.i18n import bind_tab

    bind_tab(tabs, 0, "tab_spectrum")
    set_current_language("en")
    translate_widget_tree(tabs, "en")
    assert tabs.tabText(0) == "Spectrum · Waveform"
    set_current_language("zh")
    translate_widget_tree(tabs, "zh")
    assert tabs.tabText(0) == "实时频谱与波形"
    tabs.deleteLater()
    label.deleteLater()
    app.processEvents()


@pytest.mark.parametrize(
    "rel",
    [
        "main.py",
        "ui/chord_practice.py",
        "ui/spectrum_widget.py",
        "ui/chroma_widget.py",
        "ui/resource_widget.py",
        "ui/main_window.py",
        "ui/settings_dialog.py",
        "ui/mixer_widget.py",
    ],
)
def test_ast_chinese_only_in_tr_calls(rel: str) -> None:
    path = REPO_ROOT / rel
    issues = _ast_han_uncovered(path)
    assert not issues, f"Uncovered Han literals in {rel}:\n" + "\n".join(issues[:20])