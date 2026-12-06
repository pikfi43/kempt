"""Unit tests for CrashRecoveryEngine: 12-state matrix resolution and orphaned staging cleanup."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from kempt.core.db import JournalRepository, open_journal
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RunRecord,
    TransactionRecord,
)
from kempt.core.tx.recovery import CrashRecoveryEngine, RecoveryDecision
from kempt.core.utils.hashing import hash_bytes_blake3
from kempt.platform.fake import FakePlatform


def _setup_run_and_tx(repo: JournalRepository, run_id: str = "run_1", tx_id: str = "tx_1") -> None:
    repo.create_run(RunRecord(run_id=run_id, job_name="test_job"))
    repo.create_transaction(TransactionRecord(tx_id=tx_id, run_id=run_id))


@pytest.mark.unit
def test_recovery_intra_volume_prepared_never_started(tmp_path: Path) -> None:
    """Row 1: PREPARED intra-volume, src exists & intact, dst absent -> ABORTED."""
    platform = FakePlatform()
    platform.add_file("C:/src/doc.txt", b"Intact Data")

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_1",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/doc.txt",
            dst_path="C:/dst/doc.txt",
            file_size=11,
            src_mtime=100.0,
            state=OpState.PREPARED.value,
            is_cross_volume=False,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.recovered_count == 1
        assert report.rolled_back == 1
        assert report.actions[0].decision == RecoveryDecision.ROLL_BACK
        assert report.actions[0].to_state == "ABORTED"

        updated = engine.repo.get_operation("op_1")
        assert updated is not None
        assert updated.state == "ABORTED"
        # Source file remains safe
        assert "c:\\src\\doc.txt" in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_intra_volume_prepared_completed_on_disk(tmp_path: Path) -> None:
    """Row 2: PREPARED intra-volume, src absent, dst exists with matching file_id -> COMMITTED."""
    platform = FakePlatform()
    node = platform.add_file("C:/dst/doc.txt", b"Moved Content")
    node.file_index = 1234

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_2",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/doc.txt",
            dst_path="C:/dst/doc.txt",
            file_size=len(b"Moved Content"),
            src_mtime=100.0,
            src_file_id=str(platform.get_file_id(Path("C:/dst/doc.txt"))),
            state=OpState.PREPARED.value,
            is_cross_volume=False,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.recovered_count == 1
        assert report.rolled_forward == 1
        assert report.actions[0].to_state == "COMMITTED"

        updated = engine.repo.get_operation("op_2")
        assert updated is not None
        assert updated.state == "COMMITTED"
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_intra_volume_conflict(tmp_path: Path) -> None:
    """Row 3: PREPARED intra-volume, both src and dst exist -> CONFLICT."""
    platform = FakePlatform()
    platform.add_file("C:/src/doc.txt", b"Source File")
    platform.add_file("C:/dst/doc.txt", b"Foreign File")

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_3",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/doc.txt",
            dst_path="C:/dst/doc.txt",
            file_size=len(b"Source File"),
            src_mtime=100.0,
            state=OpState.PREPARED.value,
            is_cross_volume=False,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.conflicts == 1
        assert report.actions[0].decision == RecoveryDecision.CONFLICT

        updated = engine.repo.get_operation("op_3")
        assert updated is not None
        assert updated.state == "CONFLICT"
    finally:
        conn.close()


def test_recovery_does_not_accept_replaced_destination(tmp_path: Path) -> None:
    platform = FakePlatform()
    replacement = platform.add_file("C:/dst/doc.txt", b"same size")
    conn = open_journal(tmp_path / "journal.db")
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo)
        engine.repo.create_operation(OperationRecord(
            op_id="replacement", tx_id="tx_1", run_id="run_1",
            src_path="C:/src/doc.txt", dst_path="C:/dst/doc.txt",
            file_size=len(replacement.content), src_mtime=replacement.mtime_ns / 1e9,
            src_file_id="different file ID", state=OpState.PREPARED.value,
        ))
        report = engine.recover()
        assert report.conflicts == 1
        assert engine.repo.get_operation("replacement").state == OpState.CONFLICT.value
        assert platform.nodes["c:\\dst\\doc.txt"].content == b"same size"
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_cross_volume_copying_interrupted_cleans_staging(tmp_path: Path) -> None:
    """Row 5: COPYING cross-volume, partial staging exists -> clean staging & ABORTED."""
    platform = FakePlatform()
    platform.add_file("C:/src/data.bin", b"Full 100% Content")
    staging_path = Path("D:/dst/.kempt_staging_part.tmp")
    platform.add_file(staging_path, b"Partial 50% Content")

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_copy_crash",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/data.bin",
            dst_path="D:/dst/data.bin",
            staging_path=str(staging_path),
            file_size=len(b"Full 100% Content"),
            src_mtime=100.0,
            state=OpState.COPYING.value,
            is_cross_volume=True,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.rolled_back == 1
        assert report.actions[0].to_state == "ABORTED"

        # Staging must have been cleaned up via PurgeManager
        assert platform._normalize_key(staging_path) not in platform.nodes
        # Source remains safe
        assert "c:\\src\\data.bin" in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_cross_volume_copied_valid_hash_rolls_forward(tmp_path: Path) -> None:
    """Row 6: COPIED cross-volume, staging matches hash -> roll forward to COMMITTED."""
    platform = FakePlatform()
    content = b"Complete Verified Payload"
    expected_hash = hash_bytes_blake3(content)

    platform.add_file("C:/src/payload.dat", content)
    staging_path = Path("D:/dst/.kempt_staging_valid.tmp")
    platform.add_file(staging_path, content)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_copied_ok",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/payload.dat",
            dst_path="D:/dst/payload.dat",
            staging_path=str(staging_path),
            file_size=len(content),
            src_mtime=100.0,
            state=OpState.COPIED.value,
            is_cross_volume=True,
            hash_blake3=expected_hash,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.rolled_forward == 1
        assert report.actions[0].to_state == "COMMITTED"

        # Destination on D: must now exist
        assert "d:\\dst\\payload.dat" in platform.nodes
        assert platform.nodes["d:\\dst\\payload.dat"].content == content

        # Source on C: must be in quarantine
        assert "c:\\src\\payload.dat" not in platform.nodes
        q_file = Path("C:/src/.kempt_quarantine/run_1/op_copied_ok_payload.dat")
        assert platform._normalize_key(q_file) in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_cross_volume_copied_corrupt_staging_aborts(tmp_path: Path) -> None:
    """Row 6: COPIED cross-volume, staging hash corrupt -> clean staging & ABORTED."""
    platform = FakePlatform()
    content = b"Original Payload"
    expected_hash = hash_bytes_blake3(content)

    platform.add_file("C:/src/payload.dat", content)
    staging_path = Path("D:/dst/.kempt_staging_bad.tmp")
    platform.add_file(staging_path, b"Corrupted bytes during copy")

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_copied_corrupt",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/payload.dat",
            dst_path="D:/dst/payload.dat",
            staging_path=str(staging_path),
            file_size=len(content),
            src_mtime=100.0,
            state=OpState.COPIED.value,
            is_cross_volume=True,
            hash_blake3=expected_hash,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.rolled_back == 1
        assert report.actions[0].to_state == "ABORTED"

        # Corrupt staging removed
        assert platform._normalize_key(staging_path) not in platform.nodes
        # Source untouched
        assert "c:\\src\\payload.dat" in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_cross_volume_published_source_modified_conflict(tmp_path: Path) -> None:
    """Row 11: PUBLISHED cross-volume, source modified by user post-publish -> CONFLICT_SRC_CHANGED (both preserved)."""
    platform = FakePlatform()
    orig_content = b"Initial content v1"
    modified_content = b"User edited content v2!"

    platform.add_file("D:/dst/file.txt", orig_content)
    # Source on C: was modified by user!
    platform.add_file("C:/src/file.txt", modified_content)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_pub_mod",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/file.txt",
            dst_path="D:/dst/file.txt",
            file_size=len(orig_content),
            src_mtime=100.0,
            state=OpState.PUBLISHED.value,
            is_cross_volume=True,
            hash_blake3=hash_bytes_blake3(orig_content),
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.conflicts == 1
        assert report.actions[0].to_state == "CONFLICT_SRC_CHANGED"

        # Both files MUST be preserved (never destroy user edits!)
        assert "c:\\src\\file.txt" in platform.nodes
        assert platform.nodes["c:\\src\\file.txt"].content == modified_content
        assert "d:\\dst\\file.txt" in platform.nodes
        assert platform.nodes["d:\\dst\\file.txt"].content == orig_content
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_orphaned_staging_sweep(tmp_path: Path) -> None:
    """Verifies that sweep_orphaned_staging enforces grace period and path normalization."""
    db_file = tmp_path / "journal.db"
    conn = open_journal(db_path=db_file)

    try:
        engine = CrashRecoveryEngine(repository=conn)

        target_dir = tmp_path / "downloads"
        target_dir.mkdir(parents=True, exist_ok=True)

        # 1. Stale orphan file: mtime set to 120 seconds in the past (>60s grace period)
        stale_orphan = target_dir / ".kempt_staging_stale123.tmp"
        stale_orphan.write_text("Stale orphaned staging data", encoding="utf-8")
        past_time = time.time() - 120
        os.utime(stale_orphan, (past_time, past_time))

        # 2. Young orphan file: mtime current (<60s grace period)
        young_orphan = target_dir / ".kempt_staging_young456.tmp"
        young_orphan.write_text("Recently created staging data", encoding="utf-8")

        # 3. Active staging file recorded in DB with normalized/divergent slashes
        active_staging = target_dir / ".kempt_staging_active789.tmp"
        active_staging.write_text("Active in-flight staging data", encoding="utf-8")
        os.utime(active_staging, (past_time, past_time))  # Even if old, it's active!

        _setup_run_and_tx(engine.repo, run_id="run_active", tx_id="tx_active")
        active_op = OperationRecord(
            op_id="op_active",
            tx_id="tx_active",
            run_id="run_active",
            src_path=str(tmp_path / "src.txt"),
            dst_path=str(tmp_path / "dst.txt"),
            # Store staging path with POSIX forward slashes to test normalization
            staging_path=str(active_staging).replace("\\", "/"),
            file_size=active_staging.stat().st_size,
            state=OpState.COPYING.value,
        )
        engine.repo.create_operation(active_op)

        # Run sweep without force: should sweep stale_orphan only
        cleaned_count = engine.sweep_orphaned_staging(search_roots=[target_dir], force=False)
        assert cleaned_count == 1
        assert not stale_orphan.exists()
        assert young_orphan.exists()  # Preserved by grace period!
        assert active_staging.exists()  # Preserved by active staging normalization!

        # Run sweep with force=True: should sweep young_orphan, but still keep active_staging!
        cleaned_force = engine.sweep_orphaned_staging(search_roots=[target_dir], force=True)
        assert cleaned_force == 1
        assert not young_orphan.exists()
        assert active_staging.exists()
    finally:
        conn.close()
