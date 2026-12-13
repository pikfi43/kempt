"""Unit tests for RollbackManager: multi-level rollback scopes, collision avoidance, and file-id and mtime checks."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tx_helpers import forward_move

from kempt.core.db import open_journal
from kempt.core.db.connection import JournalConnection
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RollbackTarget,
    RunRecord,
    TransactionRecord,
    utc_now_iso,
)
from kempt.core.tx.rollback import (
    RollbackCollisionError,
    RollbackManager,
    TransactionError,
)
from kempt.platform import get_platform
from kempt.platform.fake import FakePlatform


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[JournalConnection]:
    conn = open_journal(db_path=tmp_path / "journal.db", auto_migrate=True)
    try:
        yield conn
    finally:
        conn.close()


@pytest.mark.unit
def test_rollback_tx_scope_success(journal: JournalConnection) -> None:
    """Verifies rollback by --tx restores files back to src in reverse order."""
    platform = FakePlatform()
    content1 = b"Payload File 1"
    content2 = b"Payload File 2"
    platform.add_file("C:/src/f1.txt", content1)
    platform.add_file("C:/src/f2.txt", content2)

    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, "C:/src/f1.txt", "C:/dst/f1.txt")
    forward_move(mgr.repo, platform, "C:/src/f2.txt", "C:/dst/f2.txt")
    op_ids = [op.op_id for op in mgr.repo.list_operations_by_tx("tx_1")]

    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")
    assert summary.total_operations == 2
    assert summary.reverted_count == 2
    assert summary.skipped_count == 0

    # Files must be moved back to C:/src/
    assert platform.nodes["c:\\src\\f1.txt"].content == content1
    assert platform.nodes["c:\\src\\f2.txt"].content == content2

    # Destinations must no longer exist
    assert "c:\\dst\\f1.txt" not in platform.nodes
    assert "c:\\dst\\f2.txt" not in platform.nodes

    # Database state updated
    for op_id in op_ids:
        assert mgr.repo.get_operation(op_id).state == "ROLLED_BACK"

    # Rollback log record verified
    logs = mgr.repo.list_rollback_logs()
    assert len(logs) == 1
    assert logs[0].target_value == "tx_1"
    assert logs[0].ops_reverted == 2
    assert logs[0].status == "success"

    # The returns are journaled as new COMMITTED moves under an rb_run_* run
    rb_ops = [o for o in mgr.repo.list_operations_by_run(summary_run_id(journal)) if o.state == "COMMITTED"]
    assert len(rb_ops) == 2


def summary_run_id(journal: JournalConnection) -> str:
    row = journal.fetchone("SELECT run_id FROM runs WHERE run_id LIKE 'rb_run_%'")
    assert row is not None
    return str(row[0])


@pytest.mark.unit
def test_rollback_run_scope_lifo_order(journal: JournalConnection, tmp_path: Path) -> None:
    """Verifies rollback by --run reverses in strict LIFO order (chain A -> B -> C -> D, real files)."""
    content = b"Chained File Content"
    a = tmp_path / "a" / "file.txt"
    a.parent.mkdir()
    a.write_bytes(content)
    b, c, d = (tmp_path / n / "file.txt" for n in "bcd")

    platform = get_platform()
    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, a, b, run_id="run_chain", tx_id="tx_chain")
    forward_move(mgr.repo, platform, b, c, run_id="run_chain", tx_id="tx_chain")
    forward_move(mgr.repo, platform, c, d, run_id="run_chain", tx_id="tx_chain")

    summary = mgr.rollback(scope=RollbackTarget.RUN, target_value="run_chain")
    assert summary.reverted_count == 3
    assert [r.status for r in summary.results] == ["ROLLED_BACK"] * 3

    # d -> c, then c -> b, then b -> a
    assert a.read_bytes() == content
    assert not b.exists() and not c.exists() and not d.exists()


@pytest.mark.unit
def test_rollback_user_modified_collision_protection(journal: JournalConnection) -> None:
    """Verifies that user-modified files at destination are not overwritten without relocate_modified."""
    platform = FakePlatform()
    user_edited = b"User Edited Modifications"
    platform.add_file("C:/src/report.docx", b"Original Content")

    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, "C:/src/report.docx", "C:/dst/report.docx")
    # The user edits the moved file: new size and new mtime.
    node = platform.nodes["c:\\dst\\report.docx"]
    node.content = user_edited
    node.mtime_ns += 5_000_000_000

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
    assert platform.nodes["c:\\src\\report.docx"].content == user_edited
    assert "c:\\dst\\report.docx" not in platform.nodes


@pytest.mark.unit
def test_rollback_same_size_edit_with_new_mtime_counts_as_modified(journal: JournalConnection) -> None:
    """Size alone is not enough: an edit that keeps the size but changes the mtime is detected."""
    platform = FakePlatform()
    platform.add_file("C:/src/a.txt", b"AAAA")
    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, "C:/src/a.txt", "C:/dst/a.txt")
    node = platform.nodes["c:\\dst\\a.txt"]
    node.content = b"BBBB"
    node.mtime_ns += 5_000_000_000

    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")

    assert summary.results[0].status == "SKIPPED_MODIFIED"
    assert platform.nodes["c:\\dst\\a.txt"].content == b"BBBB"


@pytest.mark.unit
def test_rollback_replaced_file_with_different_file_id_counts_as_modified(journal: JournalConnection) -> None:
    """A different file with identical size and mtime at dst is still not the moved file."""
    platform = FakePlatform()
    platform.add_file("C:/src/a.txt", b"AAAA")
    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, "C:/src/a.txt", "C:/dst/a.txt")
    platform.nodes["c:\\dst\\a.txt"].file_index += 777

    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")

    assert summary.results[0].status == "SKIPPED_MODIFIED"
    assert "c:\\src\\a.txt" not in platform.nodes


@pytest.mark.unit
def test_rollback_source_occupied_renames_without_overwrite(journal: JournalConnection) -> None:
    """Invariant I2: If original source path is now occupied, restores to 'name (restored 1).ext'."""
    platform = FakePlatform()
    content_to_restore = b"File being rolled back"
    foreign_file_at_src = b"New file occupying src"
    platform.add_file("C:/src/photo.jpg", content_to_restore)

    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, "C:/src/photo.jpg", "C:/dst/photo.jpg")
    # Original src path is now occupied by a new file!
    platform.add_file("C:/src/photo.jpg", foreign_file_at_src)

    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")
    assert summary.reverted_count == 1
    res = summary.results[0]
    assert res.collision_renamed
    assert res.restored_to.name == "photo (restored 1).jpg"

    # Both the occupying file and restored file must exist with correct content
    assert platform.nodes["c:\\src\\photo.jpg"].content == foreign_file_at_src
    assert platform.nodes[platform._normalize_key(res.restored_to)].content == content_to_restore
    assert "c:\\dst\\photo.jpg" not in platform.nodes


@pytest.mark.unit
def test_rollback_cross_volume_rows_from_older_versions_are_skipped_unsafe(journal: JournalConnection) -> None:
    """Rows of the removed cross-volume protocol are never moved by rollback."""
    platform = FakePlatform()
    content = b"Cross volume payload"
    platform.add_file("D:/dst/archive.zip", content)

    mgr = RollbackManager(repository=journal, platform_inst=platform)
    mgr.repo.create_run(RunRecord(run_id="run_cross"))
    mgr.repo.create_transaction(TransactionRecord(tx_id="tx_cross", run_id="run_cross"))
    mgr.repo.create_operation(
        OperationRecord(
            op_id="op_q",
            tx_id="tx_cross",
            run_id="run_cross",
            src_path="C:/src/archive.zip",
            dst_path="D:/dst/archive.zip",
            file_size=len(content),
            src_mtime=100.0,
            state=OpState.COMMITTED.value,
            is_cross_volume=True,
        )
    )

    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_cross")

    assert summary.reverted_count == 0
    assert summary.results[0].status == "SKIPPED_UNSAFE"
    assert platform.nodes["d:\\dst\\archive.zip"].content == content
    assert "c:\\src\\archive.zip" not in platform.nodes
    assert mgr.repo.get_operation("op_q").state == OpState.COMMITTED.value


@pytest.mark.unit
def test_rollback_fails_closed_when_rollback_run_cannot_be_written(
    journal: JournalConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the rollback run cannot be journaled, nothing is moved and the error propagates."""
    platform = FakePlatform()
    platform.add_file("C:/src/a.txt", b"AAAA")
    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, "C:/src/a.txt", "C:/dst/a.txt")

    def broken(_run: object) -> None:
        raise OSError("journal unavailable")

    monkeypatch.setattr(mgr.repo, "create_run", broken)
    with pytest.raises(OSError, match="journal unavailable"):
        mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")

    assert "c:\\dst\\a.txt" in platform.nodes
    assert "c:\\src\\a.txt" not in platform.nodes


@pytest.mark.unit
def test_rollback_file_and_since_scopes(journal: JournalConnection) -> None:
    """Tests --file and --since rollback filtering."""
    platform = FakePlatform()
    content_a = b"File A content"
    content_b = b"File B content"
    platform.add_file("C:/src/a.txt", content_a)
    platform.add_file("C:/src/b.txt", content_b)

    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, "C:/src/a.txt", "C:/dst/a.txt")
    boundary = utc_now_iso()
    forward_move(mgr.repo, platform, "C:/src/b.txt", "C:/dst/b.txt")

    # 1. Rollback specific file only: C:/dst/a.txt
    summary_file = mgr.rollback(scope=RollbackTarget.FILE, target_value="C:/dst/a.txt")
    assert summary_file.reverted_count == 1
    assert platform.nodes["c:\\src\\a.txt"].content == content_a
    assert "c:\\dst\\a.txt" not in platform.nodes
    assert "c:\\dst\\b.txt" in platform.nodes  # File B not affected

    # 2. Rollback since the boundary timestamp: should target File B only
    summary_since = mgr.rollback(scope=RollbackTarget.SINCE, target_value=boundary)
    assert summary_since.reverted_count == 1
    assert summary_since.results[0].original_dst == Path("C:/dst/b.txt")
    assert platform.nodes["c:\\src\\b.txt"].content == content_b
    assert "c:\\dst\\b.txt" not in platform.nodes


@pytest.mark.unit
def test_rollback_empty_directory_cleanup_spec_8_5(journal: JournalConnection, tmp_path: Path) -> None:
    """Regression: empty created directories removed non-recursively on rollback (real filesystem)."""
    src_file = tmp_path / "original_src" / "item.txt"
    src_file.parent.mkdir(parents=True)
    content = b"Rollback empty dir payload"
    src_file.write_bytes(content)
    moved_file = tmp_path / "created_dir" / "item.txt"

    platform = get_platform()
    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, src_file, moved_file, run_id="run_dir", tx_id="tx_dir")
    assert moved_file.exists()

    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_dir")
    assert summary.reverted_count == 1
    assert src_file.read_bytes() == content
    assert not moved_file.exists()

    # created_dir is now empty, so it must be cleaned up
    assert not moved_file.parent.exists()


@pytest.mark.unit
def test_rollback_keeps_directory_that_still_holds_files(journal: JournalConnection, tmp_path: Path) -> None:
    """The cleanup after a rollback never removes a folder that still contains something."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "a.txt").write_bytes(b"a")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "other.txt").write_bytes(b"not moved by kempt")

    platform = get_platform()
    mgr = RollbackManager(repository=journal, platform_inst=platform)
    forward_move(mgr.repo, platform, src_dir / "a.txt", out_dir / "a.txt")

    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_1")

    assert summary.reverted_count == 1
    assert (out_dir / "other.txt").read_bytes() == b"not moved by kempt"
    assert (src_dir / "a.txt").exists()


@pytest.mark.unit
def test_rollback_windows_case_insensitive_lookup(tmp_path: Path) -> None:
    """Regression: Rollback by file matches path regardless of Windows casing (COLLATE NOCASE)."""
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
    """Regression: RollbackCollisionError inherits from TransactionError."""
    assert issubclass(RollbackCollisionError, TransactionError)
    err = RollbackCollisionError("Collision occurred during rollback")
    assert isinstance(err, TransactionError)

