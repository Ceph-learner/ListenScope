"""P3-ARCH-1: streaming/audio silent ``except Exception: pass`` audit (#71 slice)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AUDIO_FILES = (
    ROOT / "streaming" / "live_separator.py",
    ROOT / "streaming" / "benchmark.py",
    ROOT / "audio" / "playback.py",
    ROOT / "audio" / "system_loopback.py",
    ROOT / "audio" / "process_loopback.py",
    ROOT / "core" / "logging.py",
)
FILES_WITH_NON_CLEANUP_LOG = frozenset(
    {
        "live_separator.py",
        "benchmark.py",
        "system_loopback.py",
        "process_loopback.py",
        "logging.py",
    }
)
CLEANUP_MARKER = "intentional cleanup"


def _source_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _iter_exception_handlers(tree: ast.AST) -> list[ast.ExceptHandler]:
    found: list[ast.ExceptHandler] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None:
            found.append(node)
            continue
        if isinstance(node.type, ast.Name) and node.type.id == "Exception":
            found.append(node)
        elif isinstance(node.type, ast.Tuple):
            names = [elt.id for elt in node.type.elts if isinstance(elt, ast.Name)]
            if names == ["Exception"]:
                found.append(node)
    return found


def _handler_is_pass_only(handler: ast.ExceptHandler) -> bool:
    body = handler.body
    return len(body) == 1 and isinstance(body[0], ast.Pass)


def _has_cleanup_comment(lines: list[str], handler: ast.ExceptHandler) -> bool:
    lineno = handler.lineno - 1
    if lineno < len(lines) and CLEANUP_MARKER in lines[lineno].lower():
        return True
    if _handler_is_pass_only(handler):
        pass_lineno = handler.body[0].lineno - 1
        if pass_lineno < len(lines) and CLEANUP_MARKER in lines[pass_lineno].lower():
            return True
    return False


@pytest.mark.parametrize("path", AUDIO_FILES, ids=[p.name for p in AUDIO_FILES])
def test_pass_only_except_exception_has_cleanup_comment(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text, filename=str(path))
    lines = _source_lines(path)
    offenders: list[str] = []
    for handler in _iter_exception_handlers(tree):
        if not _handler_is_pass_only(handler):
            continue
        if not _has_cleanup_comment(lines, handler):
            offenders.append(f"line {handler.lineno}: except Exception with pass only lacks cleanup comment")
    assert not offenders, "\n".join(offenders)


@pytest.mark.parametrize("path", AUDIO_FILES, ids=[p.name for p in AUDIO_FILES])
def test_non_cleanup_excepts_log_with_exc_info(path: Path) -> None:
    if path.name not in FILES_WITH_NON_CLEANUP_LOG:
        pytest.skip(f"{path.name} has no non-cleanup conversions in this slice")
    source = path.read_text(encoding="utf-8")
    assert "exc_info=True" in source, (
        f"{path.name} should log suppressed exceptions with exc_info=True"
    )