"""Unit tests for PurgeManager: confirmation, empty-directory removal and reparse point safety (Invariants I1 & I11)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from kempt.core.tx.purge import PurgeManager, PurgeSecurityViolation


@pytest.mark.unit
def test_purge_empty_directory_requires_confirmation(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(PurgeSecurityViolation):
        PurgeManager().purge_empty_directory(empty)
    assert empty.exists()


@pytest.mark.unit
def test_purge_empty_directory_removes_only_empty_directories(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    full = tmp_path / "full"
    full.mkdir()
    keep = full / "keep.txt"
    keep.write_text("user data", encoding="utf-8")

    pm = PurgeManager()
    assert pm.purge_empty_directory(empty, confirmed=True) is True
    assert not empty.exists()
    assert pm.purge_empty_directory(full, confirmed=True) is False
    assert keep.read_text(encoding="utf-8") == "user data"


@pytest.mark.unit
def test_purge_empty_directory_ignores_missing_path(tmp_path: Path) -> None:
    assert PurgeManager().purge_empty_directory(tmp_path / "nope", confirmed=True) is False


@pytest.mark.unit
def test_purge_empty_directory_never_removes_a_junction(tmp_path: Path) -> None:
    """Invariant I1 & I11: a junction is not followed and not removed, and its target stays intact."""
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("critical secret data", encoding="utf-8")
    junction = tmp_path / "junction"
    res = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True)
    if res.returncode != 0:
        pytest.skip(f"Failed to create junction: {res.stderr.decode()}")

    assert PurgeManager().purge_empty_directory(junction, confirmed=True) is False

    assert junction.exists()
    assert secret.read_text(encoding="utf-8") == "critical secret data"


@pytest.mark.unit
def test_purge_empty_directory_refuses_drive_root() -> None:
    root = Path(Path.cwd().anchor)
    assert PurgeManager().purge_empty_directory(root, confirmed=True) is False
    assert root.exists()
