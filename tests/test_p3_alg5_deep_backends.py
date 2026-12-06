"""Issue #89: optional deep backends refused without integrating madmom/CREPE/BeatNet."""

from __future__ import annotations

import ast
from pathlib import Path

from ai.optional_deep_backends import describe_optional_backend, refuse_if_optional_deep_model

REPO_ROOT = Path(__file__).resolve().parent.parent

_FORBIDDEN_TOP_LEVEL = frozenset({"madmom", "crepe", "BeatNet", "beatnet", "tensorflow"})


def test_madmom_crepe_beatnet_refused_with_madmom_license_note() -> None:
    for name in ("madmom", "crepe", "beatnet"):
        info = describe_optional_backend(name)
        assert info["status"] == "refused", name
        assert info["reason"]
        assert refuse_if_optional_deep_model(name) == info["reason"]

    assert "CC BY-NC-SA" in describe_optional_backend("madmom")["reason"]


def test_existing_mdx_model_not_refused() -> None:
    assert refuse_if_optional_deep_model("mdx_low_vram_2stem") is None
    assert describe_optional_backend("mdx_low_vram_2stem")["status"] == "unknown"


def _collect_imported_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_ast_no_forbidden_deep_imports_in_core_paths() -> None:
    targets: list[Path] = [REPO_ROOT / "main.py"]
    for folder in ("core", "analysis", "audio", "ui"):
        targets.extend(sorted((REPO_ROOT / folder).rglob("*.py")))

    offenders: list[str] = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bad = _FORBIDDEN_TOP_LEVEL & _collect_imported_roots(tree)
        if bad:
            offenders.append(f"{path.relative_to(REPO_ROOT)}: {sorted(bad)}")

    assert offenders == [], f"Forbidden deep-backend imports: {offenders}"


def test_ast_optional_deep_backends_module_stdlib_only() -> None:
    path = REPO_ROOT / "ai" / "optional_deep_backends.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    banned = frozenset({"torch", "tensorflow", "madmom", "crepe", "beatnet", "BeatNet"})
    bad = banned & _collect_imported_roots(tree)
    assert bad == set(), f"optional_deep_backends.py must not import {bad}"