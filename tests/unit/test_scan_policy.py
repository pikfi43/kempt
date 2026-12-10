"""Unit tests for the scanner, Win32 name sanitization and the Policy Guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.planner import PolicyGuard
from kempt.core.scan import FileScanner
from kempt.core.utils.naming import sanitize_filename_component
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_scanner_traversal_and_skips(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "report.pdf").write_bytes(b"%PDF-1.4\nsome content")

    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("git config", encoding="utf-8")

    (tmp_path / ".hidden_file.txt").write_text("hidden", encoding="utf-8")

    scanner = FileScanner(platform=FakePlatform(), skip_hidden=True, min_age_seconds=0.0)

    results = list(scanner.scan_path(tmp_path))
    assert len(results) == 1
    assert results[0].name == "report.pdf"
    assert results[0].extension == ".pdf"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CON.txt", "_CON.txt"),
        ("nul.log", "_nul.log"),
        ("aux", "_aux"),
        ("CONIN$", "_CONIN$"),
        ("COM¹.txt", "_COM¹.txt"),
        ("my_folder. ", "my_folder"),
        ("a\x01b", "a_b"),
        ("a:b?c", "a_b_c"),
        ("...", "unnamed"),
    ],
)
def test_sanitize_filename_component(raw: str, expected: str) -> None:
    assert sanitize_filename_component(raw) == expected


@pytest.mark.unit
def test_policy_guard_blocks_system_paths_and_unapproved_deletion() -> None:
    guard = PolicyGuard()

    allowed, violation = guard.check_operation(
        src=Path("C:/Users/user/Downloads/file.txt"),
        dst=Path("C:/Windows/System32/file.txt"),
        action="move",
    )
    assert allowed is False
    assert "Invariant I4" in str(violation)

    allowed_del, violation_del = guard.check_operation(
        src=Path("C:/Users/user/Downloads/junk.tmp"),
        dst=None,
        action="delete",
        is_review_approved=False,
    )
    assert allowed_del is False
    assert "Invariant I1" in str(violation_del)
