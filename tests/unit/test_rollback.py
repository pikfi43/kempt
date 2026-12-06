"""Unit tests for RollbackManager: multi-level rollback scopes, collision avoidance, and quarantine restoration."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.db import open_journal
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RollbackTarget,
    RunRecord,
    TransactionRecord,
    TxStatus,
)
from kempt.core.tx.rollback import (
    RollbackCollisionError,
    RollbackManager,
    TransactionError,
)
from kempt.core.utils.hashing import hash_bytes_blake3
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_rollback_tx_scope_success(tmp_path: Path) -> None:
    """Verifies rollback by --tx restores files back to src in reverse order."""
    platform = FakePlatform()
    content1 = b"Payload File 1"
    content2 = b"Payload File 2"
    platform.add_file("C:/dst/f1.txt", content1)
    platform.add_file("C:/dst/f2.txt", content2)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_1", job_name="job_1"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_1", run_id="run_1", status=TxStatus.COMMITTED))

        op1 = OperationRecord(
            op_id="op_1",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/f1.txt",
            dst_path="C:/dst/f1.txt",
            file_size=len(content1),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(content1),
            created_at="2026-11-10T01:00:00Z",
        )
        op2 = OperationRecord(
            op_id="op_2",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/f2.txt",
            dst_path="C:/dst/f2.txt",
            file_size=len(content2),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(content2),
            created_at="2026-11-10T01:05:00Z",
        )
        mgr.repo.create_operation(op1)
        mgr.repo.create_operation(op2)

        summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")
        assert summary.total_operations == 2
        assert summary.reverted_count == 2
        assert summary.skipped_count == 0

        # Files must be moved back to C:/src/
        assert "c:\\src\\f1.txt" in platform.nodes
        assert platform.nodes["c:\\src\\f1.txt"].content == content1
        assert "c:\\src\\f2.txt" in platform.nodes
        assert platform.nodes["c:\\src\\f2.txt"].content == content2

        # Destinations must no longer exist
        assert "c:\\dst\\f1.txt" not in platform.nodes
        assert "c:\\dst\\f2.txt" not in platform.nodes

        # Database state updated
        assert mgr.repo.get_operation("op_1").state == "ROLLED_BACK"
        assert mgr.repo.get_operation("op_2").state == "ROLLED_BACK"

        # Rollback log record verified
        logs = mgr.repo.list_rollback_logs()
        assert len(logs) == 1
        assert logs[0].target_value == "tx_1"
        assert logs[0].ops_reverted == 2
        assert logs[0].status == "success"
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_run_scope_lifo_order(tmp_path: Path) -> None:
    """Verifies rollback by --run reverses in strict LIFO order."""
    platform = FakePlatform()
    # Simulate a file chain: f1 moved to f2, then f2 moved to f3!
    # LIFO must revert f2 -> f3 first, then f1 -> f2!
    content = b"Chained File Content"
    platform.add_file("C:/step2/file.txt", content)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_chain", job_name="chain"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_chain", run_id="run_chain"))

        op1 = OperationRecord(
            op_id="op_chain_1",
            tx_id="tx_chain",
            run_id="run_chain",
            src_path="C:/orig/file.txt",
            dst_path="C:/step1/file.txt",
            file_size=len(content),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(content),
            created_at="2026-11-10T01:00:00Z",
        )
        op2 = OperationRecord(
            op_id="op_chain_2",
            tx_id="tx_chain",
            run_id="run_chain",
            src_path="C:/step1/file.txt",
            dst_path="C:/step2/file.txt",
            file_size=len(content),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(content),
            created_at="2026-11-10T01:10:00Z",
        )
        mgr.repo.create_operation(op1)
        mgr.repo.create_operation(op2)

        summary = mgr.rollback(scope=RollbackTarget.RUN, target_value="run_chain")
        assert summary.reverted_count == 2

        # First op2 reverted step2 -> step1, then op1 reverted step1 -> orig!
        assert "c:\\orig\\file.txt" in platform.nodes
        assert platform.nodes["c:\\orig\\file.txt"].content == content
        assert "c:\\step1\\file.txt" not in platform.nodes
        assert "c:\\step2\\file.txt" not in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_user_modified_collision_protection(tmp_path: Path) -> None:
    """Verifies that user-modified files at destination are not overwritten without relocate_modified."""
    platform = FakePlatform()
    orig_content = b"Original Content"
    user_edited = b"User Edited Modifications"
    # Destination has user modified content
    platform.add_file("C:/dst/report.docx", user_edited)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_1"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_1", run_id="run_1"))

        op = OperationRecord(
            op_id="op_mod",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/report.docx",
            dst_path="C:/dst/report.docx",
            file_size=len(orig_content),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(orig_content),
        )
        mgr.repo.create_operation(op)

        # Without relocate_modified: must skip and protect user changes!
        summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1", relocate_modified=False)
        assert summary.skipped_count == 1
        assert summary.reverted_count == 0
        assert summary.results[0].status == "SKIPPED_MODIFIED"

        # Destination must retain user edits untouched!
        assert platform.nodes["c:\\dst\\report.docx"].content == user_edited
        assert "c:\\src\\report.docx" not in platform.nodes

        # Now test with relocate_modified=True: user edited version is relocated
        summary2 = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1", relocate_modified=True)
        assert summary2.reverted_count == 1
        assert "c:\\src\\report.docx" in platform.nodes
        assert platform.nodes["c:\\src\\report.docx"].content == user_edited
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_source_occupied_renames_without_overwrite(tmp_path: Path) -> None:
    """Invariant I2: If original source path is now occupied, restores to 'name (restored 1).ext'."""
    platform = FakePlatform()
    content_to_restore = b"File being rolled back"
    foreign_file_at_src = b"New file occupying src"

    platform.add_file("C:/dst/photo.jpg", content_to_restore)
    # Original src path is now occupied!
    platform.add_file("C:/src/photo.jpg", foreign_file_at_src)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_1"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_1", run_id="run_1"))

        op = OperationRecord(
            op_id="op_coll",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/photo.jpg",
            dst_path="C:/dst/photo.jpg",
            file_size=len(content_to_restore),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(content_to_restore),
        )
        mgr.repo.create_operation(op)

        summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")
        assert summary.reverted_count == 1
        res = summary.results[0]
        assert res.collision_renamed
        assert res.restored_to.name == "photo (restored 1).jpg"

        # Both the occupying file and restored file must exist with correct content
        assert platform.nodes["c:\\src\\photo.jpg"].content == foreign_file_at_src
        restored_key = platform._normalize_key(res.restored_to)
        assert platform.nodes[restored_key].content == content_to_restore
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_cross_volume_fast_quarantine_restore(tmp_path: Path) -> None:
    """Verifies fast cross-volume rollback restores directly from source quarantine."""
    platform = FakePlatform()
    content = b"Cross volume payload"
    platform.add_file("D:/dst/archive.zip", content)

    # Intact source quarantine copy on C:
    q_path = Path("C:/src/.kempt_quarantine/run_cross/op_q_archive.zip")
    platform.add_file(q_path, content)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_cross"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_cross", run_id="run_cross"))

        op = OperationRecord(
            op_id="op_q",
            tx_id="tx_cross",
            run_id="run_cross",
            src_path="C:/src/archive.zip",
            dst_path="D:/dst/archive.zip",
            file_size=len(content),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            is_cross_volume=True,
            hash_blake3=hash_bytes_blake3(content),
        )
        mgr.repo.create_operation(op)

        summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_cross")
        assert summary.reverted_count == 1

        # File restored at C:/src/archive.zip
        assert "c:\\src\\archive.zip" in platform.nodes
        assert platform.nodes["c:\\src\\archive.zip"].content == content

        # Quarantine copy and D: destination copy removed
        assert platform._normalize_key(q_path) not in platform.nodes
        assert "d:\\dst\\archive.zip" not in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_file_and_since_scopes(tmp_path: Path) -> None:
    """Tests --file and --since rollback filtering."""
    platform = FakePlatform()
    content_a = b"File A content"
    content_b = b"File B content"
    platform.add_file("C:/dst/a.txt", content_a)
    platform.add_file("C:/dst/b.txt", content_b)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_1"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_1", run_id="run_1"))

        op_a = OperationRecord(
            op_id="op_a",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/a.txt",
            dst_path="C:/dst/a.txt",
            file_size=len(content_a),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(content_a),
            created_at="2026-11-10T01:00:00Z",
        )
        op_b = OperationRecord(
            op_id="op_b",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/b.txt",
            dst_path="C:/dst/b.txt",
            file_size=len(content_b),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(content_b),
            created_at="2026-11-10T02:00:00Z",
        )
        mgr.repo.create_operation(op_a)
        mgr.repo.create_operation(op_b)

        # 1. Rollback specific file only: C:/dst/a.txt
        summary_file = mgr.rollback(scope=RollbackTarget.FILE, target_value="C:/dst/a.txt")
        assert summary_file.reverted_count == 1
        assert "c:\\src\\a.txt" in platform.nodes
        assert "c:\\dst\\a.txt" not in platform.nodes
        assert "c:\\dst\\b.txt" in platform.nodes  # File B not affected

        # 2. Rollback since timestamp 01:30:00: should target File B only
        summary_since = mgr.rollback(scope=RollbackTarget.SINCE, target_value="2026-11-10T01:30:00Z")
        assert summary_since.reverted_count == 1
        assert summary_since.results[0].op_id == "op_b"
        assert "c:\\src\\b.txt" in platform.nodes
        assert "c:\\dst\\b.txt" not in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_cross_volume_user_modified_relocate_preserves_edits(tmp_path: Path) -> None:
    """Item 2 Regression: Cross-volume rollback with user modifications and relocate_modified=True preserves user edits."""
    platform = FakePlatform()
    orig_content = b"Original Data Snapshot"
    user_edits = b"User External Modifications - MUST NOT BE DESTROYED"

    # Destination on D: holds user modifications
    platform.add_file("D:/dst/report.docx", user_edits)

    # Quarantine on C: holds original pre-move snapshot
    q_path = Path("C:/src/.kempt_quarantine/run_cross/op_cross_report.docx")
    platform.add_file(q_path, orig_content)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_cross", job_name="cross_job"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_cross", run_id="run_cross", status=TxStatus.COMMITTED))

        op = OperationRecord(
            op_id="op_cross",
            tx_id="tx_cross",
            run_id="run_cross",
            src_path="C:/src/report.docx",
            dst_path="D:/dst/report.docx",
            file_size=len(orig_content),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            is_cross_volume=True,
            hash_blake3=hash_bytes_blake3(orig_content),
            created_at="2026-11-10T01:00:00Z",
        )
        mgr.repo.create_operation(op)

        # Execute rollback with relocate_modified=True
        summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_cross", relocate_modified=True)

        assert summary.reverted_count == 1
        assert summary.results[0].status == "ROLLED_BACK"

        # The USER-MODIFIED version from D: must be relocated back to C:/src/report.docx
        assert "c:\\src\\report.docx" in platform.nodes
        assert platform.nodes["c:\\src\\report.docx"].content == user_edits

        # D: copy must have been safely purged
        assert "d:\\dst\\report.docx" not in platform.nodes

        # Quarantine copy on C: must remain intact (not purged)
        q_norm = platform._normalize_key(q_path)
        assert q_norm in platform.nodes
        assert platform.nodes[q_norm].content == orig_content
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_empty_directory_cleanup_spec_8_5(tmp_path: Path) -> None:
    """Item 6 Regression: Spec §8.5 empty created directories removed non-recursively on rollback."""
    # Test on real filesystem
    target_dir = tmp_path / "created_dir"
    target_dir.mkdir(parents=True, exist_ok=True)
    moved_file = target_dir / "item.txt"
    content = b"Rollback empty dir payload"
    moved_file.write_bytes(content)

    src_file = tmp_path / "original_src" / "item.txt"
    src_file.parent.mkdir(parents=True, exist_ok=True)

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        mgr = RollbackManager(repository=conn)
        mgr.repo.create_run(RunRecord(run_id="run_dir", job_name="dir_job"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_dir", run_id="run_dir"))

        op = OperationRecord(
            op_id="op_dir_1",
            tx_id="tx_dir",
            run_id="run_dir",
            src_path=str(src_file),
            dst_path=str(moved_file),
            file_size=len(content),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            is_cross_volume=False,
            hash_blake3=hash_bytes_blake3(content),
            created_at="2026-11-10T01:00:00Z",
        )
        mgr.repo.create_operation(op)

        summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_dir")
        assert summary.reverted_count == 1
        assert src_file.exists()
        assert not moved_file.exists()

        # created_dir is now empty, so it must be cleaned up
        assert not target_dir.exists()
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_windows_case_insensitive_lookup(tmp_path: Path) -> None:
    """Item 4 Regression: Rollback by file matches path regardless of Windows casing (COLLATE NOCASE)."""
    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        platform = FakePlatform()
        platform.add_file("C:/DST/CASE_TEST.txt", b"Data")

        mgr = RollbackManager(repository=conn, platform_inst=platform)
        mgr.repo.create_run(RunRecord(run_id="run_case", job_name="case_job"))
        mgr.repo.create_transaction(TransactionRecord(tx_id="tx_case", run_id="run_case"))

        op = OperationRecord(
            op_id="op_case_1",
            tx_id="tx_case",
            run_id="run_case",
            src_path="C:/SRC/CASE_TEST.txt",
            dst_path="C:/DST/CASE_TEST.txt",
            file_size=4,
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            hash_blake3=hash_bytes_blake3(b"Data"),
            created_at="2026-11-10T01:00:00Z",
        )
        mgr.repo.create_operation(op)

        # Lookup using lowercase path
        ops = mgr.repo.list_committed_operations_for_rollback_file("c:/dst/case_test.txt")
        assert len(ops) == 1
        assert ops[0].op_id == "op_case_1"

        # Lookup using mixed case backslashes
        ops_bs = mgr.repo.list_committed_operations_for_rollback_file(r"C:\dst\case_test.TXT")
        assert len(ops_bs) == 1
        assert ops_bs[0].op_id == "op_case_1"
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_collision_error_hierarchy() -> None:
    """Item 2 & 5 Regression: RollbackCollisionError inherits from TransactionError."""
    assert issubclass(RollbackCollisionError, TransactionError)
    err = RollbackCollisionError("Collision occurred during rollback")
    assert isinstance(err, TransactionError)

