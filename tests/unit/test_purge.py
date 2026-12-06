"""Unit tests for PurgeManager quarantine isolation and reparse point boundary confinement (Invariants I1 & I11)."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from kempt.core.tx.purge import PurgeManager, PurgeSecurityViolation


@pytest.mark.unit
def test_purge_quarantine_directory_junction_isolation(tmp_path: Path) -> None:
    """Invariant I1 & I11: Directory junctions inside quarantine must NEVER be entered or deleted."""
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("critical secret data", encoding="utf-8")

    # Set old modification time (10 days ago)
    old_time = time.time() - (10 * 86400)
    os.utime(secret, (old_time, old_time))

    quarantine = tmp_path / "quarantine"
    quarantine.mkdir()
    junction_dir = quarantine / "leak_junction"

    # Create directory junction pointing outside quarantine
    res = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction_dir), str(outside)],
        capture_output=True,
    )
    if res.returncode != 0:
        pytest.skip(f"Failed to create junction: {res.stderr.decode()}")

    pm = PurgeManager()
    count = pm.purge_quarantine(quarantine, older_than_days=3, confirmed=True)

    assert count == 0
    # Crucial: Secret file outside quarantine must remain completely intact
    assert secret.exists()
    assert secret.read_text(encoding="utf-8") == "critical secret data"


@pytest.mark.unit
def test_purge_quarantine_is_itself_junction_rejected(tmp_path: Path) -> None:
    """Invariant I1 & I11: PurgeManager must refuse to purge a quarantine folder that is itself a junction."""
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    target_file = outside / "data.txt"
    target_file.write_text("target", encoding="utf-8")

    quarantine_junction = tmp_path / "quarantine_junc"
    res = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(quarantine_junction), str(outside)],
        capture_output=True,
    )
    if res.returncode != 0:
        pytest.skip(f"Failed to create junction: {res.stderr.decode()}")

    pm = PurgeManager()
    with pytest.raises(PurgeSecurityViolation, match="cannot be a reparse point or junction"):
        pm.purge_quarantine(quarantine_junction, confirmed=True)

    assert target_file.exists()


@pytest.mark.unit
def test_purge_quarantine_boundary_confinement_relative_check(tmp_path: Path) -> None:
    """Invariant I1: Deletion strictly confined to files residing relative to resolved quarantine."""
    quarantine = tmp_path / "quarantine"
    quarantine.mkdir()

    # Normal expired file within quarantine is purged
    expired = quarantine / "expired.txt"
    expired.write_text("expired", encoding="utf-8")
    old_time = time.time() - (10 * 86400)
    os.utime(expired, (old_time, old_time))

    pm = PurgeManager()
    count = pm.purge_quarantine(quarantine, older_than_days=3, confirmed=True)
    assert count == 1
    assert not expired.exists()
