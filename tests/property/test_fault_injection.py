"""Fault injection and crash recovery property tests across transaction boundaries B0-B6 (Invariant I3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.db import JournalRepository, open_journal
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RollbackTarget,
    RunRecord,
    TransactionRecord,
    TxStatus,
)
from kempt.core.tx.recovery import CrashRecoveryEngine, RecoveryDecision
from kempt.core.tx.rollback import RollbackManager
from kempt.core.utils.hashing import hash_bytes_blake3
from kempt.platform.fake import FakePlatform


def _init_journal_and_tx(db_path: Path, run_id: str = "run_crash", tx_id: str = "tx_crash") -> JournalRepository:
    conn = open_journal(db_path=db_path, auto_migrate=True)
    repo = JournalRepository(conn)
    repo.create_run(RunRecord(run_id=run_id, job_name="crash_test"))
    repo.create_transaction(TransactionRecord(tx_id=tx_id, run_id=run_id, status=TxStatus.ACTIVE))
    return repo


@pytest.mark.property
def test_boundary_b0_crash_after_prepared_before_filesystem_mutation(tmp_path: Path) -> None:
    """Boundary B0: Crash after PREPARED logged in journal; zero filesystem mutation occurred."""
    platform = FakePlatform()
    content = b"Boundary B0 Content"
    platform.add_file("C:/files/document.docx", content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    op = OperationRecord(
        op_id="op_b0",
        tx_id="tx_crash",
        run_id="run_crash",
        src_path="C:/files/document.docx",
        dst_path="D:/archive/document.docx",
        staging_path="D:/archive/.kempt_staging_b0.tmp",
        file_size=len(content),
        src_mtime=100.0,
        state=OpState.PREPARED.value,
        is_cross_volume=True,
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    assert report.recovered_count == 1
    assert report.actions[0].decision == RecoveryDecision.ROLL_BACK
    assert report.actions[0].to_state == "ABORTED"

    # Invariant I3: Source file intact, no staging, no dst
    assert "c:\\files\\document.docx" in platform.nodes
    assert platform.nodes["c:\\files\\document.docx"].content == content
    assert "d:\\archive\\document.docx" not in platform.nodes
    assert "d:\\archive\\.kempt_staging_b0.tmp" not in platform.nodes
    assert len(repo.list_active_operations()) == 0


@pytest.mark.property
def test_boundary_b1_crash_during_copying_partial_staging(tmp_path: Path) -> None:
    """Boundary B1: Crash during streaming copy; partial staging file left on destination volume."""
    platform = FakePlatform()
    content = b"Complete original data"
    platform.add_file("C:/src/video.mp4", content)
    # Partial staging file
    staging = Path("D:/dst/.kempt_staging_b1.tmp")
    platform.add_file(staging, b"Partial 25% data")

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    op = OperationRecord(
        op_id="op_b1",
        tx_id="tx_crash",
        run_id="run_crash",
        src_path="C:/src/video.mp4",
        dst_path="D:/dst/video.mp4",
        staging_path=str(staging),
        file_size=len(content),
        src_mtime=100.0,
        state=OpState.COPYING.value,
        is_cross_volume=True,
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    assert report.recovered_count == 1
    assert report.actions[0].decision == RecoveryDecision.ROLL_BACK
    assert report.actions[0].to_state == "ABORTED"

    # Staging deleted via PurgeManager, source completely intact
    assert platform._normalize_key(staging) not in platform.nodes
    assert platform.nodes["c:\\src\\video.mp4"].content == content
    assert len(repo.list_active_operations()) == 0


@pytest.mark.property
def test_boundary_b2_crash_after_copy_complete_before_copied_logged(tmp_path: Path) -> None:
    """Boundary B2: Staging file fully copied on disk, but process crashed before state updated from COPYING to COPIED."""
    platform = FakePlatform()
    content = b"Full Data Payload"
    platform.add_file("C:/src/data.bin", content)
    staging = Path("D:/dst/.kempt_staging_b2.tmp")
    platform.add_file(staging, content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    # State recorded as COPYING because crash occurred before DB update
    op = OperationRecord(
        op_id="op_b2",
        tx_id="tx_crash",
        run_id="run_crash",
        src_path="C:/src/data.bin",
        dst_path="D:/dst/data.bin",
        staging_path=str(staging),
        file_size=len(content),
        src_mtime=100.0,
        state=OpState.COPYING.value,
        is_cross_volume=True,
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    # Fail-closed: uncommitted copy state is cleanly rolled back and cleaned up
    assert report.actions[0].decision == RecoveryDecision.ROLL_BACK
    assert report.actions[0].to_state == "ABORTED"
    assert platform._normalize_key(staging) not in platform.nodes
    assert platform.nodes["c:\\src\\data.bin"].content == content


@pytest.mark.property
def test_boundary_b3_crash_after_copied_logged_valid_staging_rolls_forward(tmp_path: Path) -> None:
    """Boundary B3: COPIED logged with BLAKE3 hash; crash occurred before verification finished."""
    platform = FakePlatform()
    content = b"Golden Byte Payload"
    expected_hash = hash_bytes_blake3(content)

    platform.add_file("C:/src/golden.tar", content)
    staging = Path("D:/dst/.kempt_staging_b3.tmp")
    platform.add_file(staging, content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    op = OperationRecord(
        op_id="op_b3",
        tx_id="tx_crash",
        run_id="run_crash",
        src_path="C:/src/golden.tar",
        dst_path="D:/dst/golden.tar",
        staging_path=str(staging),
        file_size=len(content),
        src_mtime=100.0,
        state=OpState.COPIED.value,
        is_cross_volume=True,
        hash_blake3=expected_hash,
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    # Roll-forward: staging verified and published to dst, source quarantined
    assert report.actions[0].decision == RecoveryDecision.ROLL_FORWARD
    assert report.actions[0].to_state == "COMMITTED"
    assert "d:\\dst\\golden.tar" in platform.nodes
    assert platform.nodes["d:\\dst\\golden.tar"].content == content

    # Verify reversibility via RollbackManager (Invariant I5)
    rollback_mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = rollback_mgr.rollback(scope=RollbackTarget.TX, target_value="tx_crash")
    assert summary.reverted_count == 1
    assert "c:\\src\\golden.tar" in platform.nodes
    assert platform.nodes["c:\\src\\golden.tar"].content == content


@pytest.mark.property
def test_boundary_b4_staging_corruption_during_verification(tmp_path: Path) -> None:
    """Boundary B4: Staging file suffered bit-flip/corruption; recovery must detect hash mismatch, purge, and abort."""
    platform = FakePlatform()
    orig_content = b"Good original content"
    corrupt_content = b"Good original cXntent"  # 1-byte corruption
    expected_hash = hash_bytes_blake3(orig_content)

    platform.add_file("C:/src/secure.doc", orig_content)
    staging = Path("D:/dst/.kempt_staging_b4.tmp")
    platform.add_file(staging, corrupt_content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    op = OperationRecord(
        op_id="op_b4",
        tx_id="tx_crash",
        run_id="run_crash",
        src_path="C:/src/secure.doc",
        dst_path="D:/dst/secure.doc",
        staging_path=str(staging),
        file_size=len(orig_content),
        src_mtime=100.0,
        state=OpState.COPIED.value,
        is_cross_volume=True,
        hash_blake3=expected_hash,
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    assert report.actions[0].decision == RecoveryDecision.ROLL_BACK
    assert report.actions[0].to_state == "ABORTED"
    assert platform._normalize_key(staging) not in platform.nodes
    assert platform.nodes["c:\\src\\secure.doc"].content == orig_content


@pytest.mark.property
def test_boundary_b5_crash_after_verified_before_atomic_rename(tmp_path: Path) -> None:
    """Boundary B5: VERIFIED state committed; crash happened right before MoveFileExW to dst."""
    platform = FakePlatform()
    content = b"Verified content waiting for rename"
    platform.add_file("C:/src/ready.txt", content)
    staging = Path("D:/dst/.kempt_staging_b5.tmp")
    platform.add_file(staging, content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    op = OperationRecord(
        op_id="op_b5",
        tx_id="tx_crash",
        run_id="run_crash",
        src_path="C:/src/ready.txt",
        dst_path="D:/dst/ready.txt",
        staging_path=str(staging),
        file_size=len(content),
        src_mtime=100.0,
        state=OpState.VERIFIED.value,
        is_cross_volume=True,
        hash_blake3=hash_bytes_blake3(content),
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    # Roll-forward: publish rename succeeds, source moves to quarantine
    assert report.actions[0].decision == RecoveryDecision.ROLL_FORWARD
    assert report.actions[0].to_state == "COMMITTED"
    assert "d:\\dst\\ready.txt" in platform.nodes
    assert platform.nodes["d:\\dst\\ready.txt"].content == content
    assert "c:\\src\\ready.txt" not in platform.nodes


@pytest.mark.property
def test_boundary_b6_crash_after_rename_before_published_logged(tmp_path: Path) -> None:
    """Boundary B6: MoveFileExW renamed staging to dst; crash occurred before DB updated from VERIFIED to PUBLISHED."""
    platform = FakePlatform()
    content = b"Published on disk but DB lags"
    platform.add_file("C:/src/lag.txt", content)
    # Staging has already been renamed to dst on disk!
    platform.add_file("D:/dst/lag.txt", content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    op = OperationRecord(
        op_id="op_b6",
        tx_id="tx_crash",
        run_id="run_crash",
        src_path="C:/src/lag.txt",
        dst_path="D:/dst/lag.txt",
        staging_path="D:/dst/.kempt_staging_b6.tmp",  # no longer on disk
        file_size=len(content),
        src_mtime=100.0,
        state=OpState.VERIFIED.value,
        is_cross_volume=True,
        hash_blake3=hash_bytes_blake3(content),
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    # Recovery detects dst matches hash -> advances to PUBLISHED and quarantines source
    assert report.actions[0].decision == RecoveryDecision.ROLL_FORWARD
    assert report.actions[0].to_state == "COMMITTED"
    assert "d:\\dst\\lag.txt" in platform.nodes
    assert "c:\\src\\lag.txt" not in platform.nodes
    q_file = Path("C:/src/.kempt_quarantine/run_crash/op_b6_lag.txt")
    assert platform._normalize_key(q_file) in platform.nodes
