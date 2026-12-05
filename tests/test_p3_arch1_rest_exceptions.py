"""P3-ARCH-1: remaining modules silent ``except Exception: pass`` audit (#71 slice)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

EXCLUDE_RELPATHS = frozenset(
    {
        "tests",
        "ai/job_manager.py",
        "ai/worker.py",
        "ai/resource_guard.py",
        "streaming/live_separator.py",
        "streaming/benchmark.py",
        "audio/playback.py",
        "audio/system_loopback.py",
        "audio/process_loopback.py",
        "core/logging.py",
        "ui/main_window.py",
        "main.py",
        "ui/acid_style.py",
    }
)

REST_SLICE_FILES = (
    ROOT / "analysis" / "stem_analyzer.py",
    ROOT / "audio" / "metronome.py",
    ROOT / "audio" / "process_enum.py",
    ROOT / "capture_test.py",
    ROOT / "core" / "bootstrap_manager.py",
    ROOT / "core" / "diagnostics.py",
    ROOT / "core" / "media_session.py",
    ROOT / "core" / "paths.py",
    ROOT / "core" / "resource_manager.py",
    ROOT / "core" / "system_probe.py",
    ROOT / "core" / "version.py",
    ROOT / "scripts" / "check_env.py",
    ROOT / "separation" / "demucs_backend.py",
    ROOT / "separation" / "mdx_backend.py",
    ROOT / "ui" / "appearance.py",
    ROOT / "ui" / "chroma_widget.py",
    ROOT / "ui" / "help_badge.py",
    ROOT / "ui" / "mixer_widget.py",
    ROOT / "ui" / "spectrum_widget.py",
    ROOT / "packaging" / "listenscope_core.spec",
)

FILES_WITH_NON_CLEANUP_LOG = frozenset(
    p.name for p in REST_SLICE_FILES if p.name
    not in {
        "stem_analyzer.py",
        "metronome.py",
        "process_enum.py",
        "bootstrap_manager.py",
        "paths.py",
    }
)

CLEANUP_MARKER = "intentional cleanup"


def _rel_path(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def _is_excluded(rel: str) -> bool:
    if rel.startswith("tests/"):
        return True
  # exact file or directory prefix
    for ex in EXCLUDE_RELPATHS:
        if rel == ex or rel.startswith(ex.rstrip("/") + "/"):
            return True
    return False


def _source_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _iter_exception_handlers(tree: ast.AST) -> list[ast.ExceptHandler]:
    found: list[ast.ExceptHandler] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None:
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


def _pass_only_offenders(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text, filename=str(path))
    lines = _source_lines(path)
    offenders: list[str] = []
    for handler in _iter_exception_handlers(tree):
        if not _handler_is_pass_only(handler):
            continue
        if not _has_cleanup_comment(lines, handler):
            offenders.append(
                f"{_rel_path(path)} line {handler.lineno}: except Exception with pass only lacks cleanup comment"
            )
    return offenders


def _iter_in_scope_source_files() -> list[Path]:
    out: list[Path] = []
    for path in sorted(ROOT.rglob("*")):
        if path.suffix not in (".py", ".spec"):
            continue
        rel = _rel_path(path)
        if _is_excluded(rel):
            continue
        out.append(path)
    return out


@pytest.mark.parametrize("path", REST_SLICE_FILES, ids=[p.name for p in REST_SLICE_FILES])
def test_rest_slice_pass_only_except_exception_has_cleanup_comment(path: Path) -> None:
    offenders = _pass_only_offenders(path)
    assert not offenders, "\n".join(offenders)


def test_repo_pass_only_except_exception_audit() -> None:
    offenders: list[str] = []
    for path in _iter_in_scope_source_files():
        offenders.extend(_pass_only_offenders(path))
    assert not offenders, "\n".join(offenders)


@pytest.mark.parametrize(
    "filename",
    sorted(FILES_WITH_NON_CLEANUP_LOG),
)
def test_non_cleanup_excepts_log_with_exc_info(filename: str) -> None:
    path = next(p for p in REST_SLICE_FILES if p.name == filename)
    source = path.read_text(encoding="utf-8")
    assert "exc_info=True" in source, (
        f"{filename} should log suppressed exceptions with exc_info=True"
    )