"""Unit tests for SQLite WAL connection manager, schema migrations, and JournalRepository."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from kempt.core.db import (
    CURRENT_SCHEMA_VERSION,
    JournalRepository,
    ReadOnlyViolationError,
    get_current_user_version,
    open_journal,
)
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    ReviewItemRecord,
    ReviewStatus,
    ReviewTier,
    RollbackLogRecord,
    RollbackTarget,
    RunMode,
    RunRecord,
    RunStatus,
    TransactionRecord,
    TxStatus,
)


@pytest.mark.unit
def test_wal_pragmas_and_schema_initialization(tmp_path: Path) -> None:
    """Verifies that open_journal configures WAL, pragmas, and applies migrations."""
    db_file = tmp_path / "test_journal.db"
    conn = open_journal(db_path=db_file)

    try:
        # Check WAL mode
        mode = conn.fetchone("PRAGMA journal_mode;")[0]
        assert str(mode).lower() == "wal"

        # Check synchronous
        sync = conn.fetchone("PRAGMA synchronous;")[0]
        # 2 corresponds to FULL in SQLite: journal rows survive power loss
        assert sync in (2, "FULL", "full")

        # Check busy_timeout
        timeout = conn.fetchone("PRAGMA busy_timeout;")[0]
        assert timeout == 5000

        # Check foreign_keys
        fk = conn.fetchone("PRAGMA foreign_keys;")[0]
        assert fk == 1

        # Check schema version
        ver = get_current_user_version(conn)
        assert ver == CURRENT_SCHEMA_VERSION

        # Check partial index exists
        row = conn.fetchone(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_operations_recovery';"
        )
        assert row is not None
        assert row[0] == "idx_operations_recovery"
    finally:
        conn.close()


@pytest.mark.unit
def test_transaction_commit_and_rollback(tmp_path: Path) -> None:
    """Tests manual transaction context manager commits and rollbacks."""
    db_file = tmp_path / "tx_test.db"
    conn = open_journal(db_path=db_file)
    repo = JournalRepository(conn)

    try:
        run = RunRecord(job_name="commit_test", mode=RunMode.MANUAL)
        with conn.transaction(mode="IMMEDIATE"):
            repo.create_run(run)

        # Committed row should be visible
        saved_run = repo.get_run(run.run_id)
        assert saved_run is not None
        assert saved_run.job_name == "commit_test"

        # Test rollback on exception
        with pytest.raises(ValueError, match="Simulated Error"), conn.transaction(mode="IMMEDIATE"):
            tx = TransactionRecord(run_id=run.run_id, status=TxStatus.ACTIVE)
            repo.create_transaction(tx)
            raise ValueError("Simulated Error")

        # Transaction record should have been rolled back
        tx_check = conn.fetchone("SELECT * FROM transactions WHERE run_id = ?", (run.run_id,))
        assert tx_check is None
    finally:
        conn.close()


@pytest.mark.unit
def test_nested_transaction_savepoints(tmp_path: Path) -> None:
    """Verifies that nested transaction context managers use SQLite savepoints."""
    db_file = tmp_path / "savepoint_test.db"
    conn = open_journal(db_path=db_file)
    repo = JournalRepository(conn)

    try:
        run = RunRecord(job_name="outer_run")
        with conn.transaction():
            repo.create_run(run)
            tx1 = TransactionRecord(run_id=run.run_id)
            repo.create_transaction(tx1)

            # Nested savepoint fails and rolls back inner work only
            try:
                with conn.transaction():
                    tx2 = TransactionRecord(run_id=run.run_id)
                    repo.create_transaction(tx2)
                    raise RuntimeError("Inner failure")
            except RuntimeError:
                pass

        # Outer transaction committed; tx1 exists, tx2 does not
        assert repo.get_run(run.run_id) is not None
        assert repo.get_transaction(tx1.tx_id) is not None
        all_txs = repo.list_transactions_by_run(run.run_id)
        assert len(all_txs) == 1
    finally:
        conn.close()


@pytest.mark.unit
def test_read_only_connection(tmp_path: Path) -> None:
    """Verifies read-only connection rejects write operations."""
    db_file = tmp_path / "ro_test.db"
    # Create DB first
    with open_journal(db_path=db_file) as write_conn:
        repo = JournalRepository(write_conn)
        repo.create_run(RunRecord(job_name="init_run"))

    # Open read-only connection
    with open_journal(db_path=db_file, read_only=True) as ro_conn:
        assert ro_conn.is_read_only
        ro_repo = JournalRepository(ro_conn)
        runs = ro_repo.list_runs()
        assert len(runs) == 1

        # Attempt to write should fail
        with pytest.raises((ReadOnlyViolationError, sqlite3.OperationalError)):
            ro_conn.execute("INSERT INTO runs (run_id, job_name, mode, started_at, status) VALUES ('x', 'y', 'auto', 'z', 'running')")

        with pytest.raises(ReadOnlyViolationError), ro_conn.transaction():
            pass


@pytest.mark.unit
def test_concurrent_wal_reader_non_blocking(tmp_path: Path) -> None:
    """Verifies reader can read snapshot while writer has active uncommitted transaction."""
    db_file = tmp_path / "concurrent.db"
    with open_journal(db_path=db_file) as init_conn:
        repo = JournalRepository(init_conn)
        repo.create_run(RunRecord(run_id="run_1", job_name="initial"))

    writer = open_journal(db_path=db_file)
    reader = open_journal(db_path=db_file, read_only=True)

    try:
        # Writer begins transaction and inserts row 2 without commit
        writer.execute("BEGIN IMMEDIATE")
        writer.execute(
            "INSERT INTO runs (run_id, job_name, mode, started_at, status) VALUES ('run_2', 'second', 'manual', 'now', 'running')"
        )

        # Reader reads snapshot: should see 1 row, not 2, and not be blocked!
        r_repo = JournalRepository(reader)
        runs_before = r_repo.list_runs()
        assert len(runs_before) == 1
        assert runs_before[0].run_id == "run_1"

        # Writer commits
        writer.execute("COMMIT")

        # Reader now sees updated rows
        runs_after = r_repo.list_runs()
        assert len(runs_after) == 2
    finally:
        reader.close()
        writer.close()


@pytest.mark.unit
def test_journal_repository_full_lifecycle(tmp_path: Path) -> None:
    """Test of JournalRepository methods across all 5 tables."""
    db_file = tmp_path / "full_repo.db"
    with open_journal(db_path=db_file) as conn:
        repo = JournalRepository(conn)

        # 1. Runs
        run = RunRecord(job_name="main_job", mode=RunMode.AUTO, status=RunStatus.RUNNING)
        repo.create_run(run)
        repo.update_run(run.run_id, status=RunStatus.COMPLETED, finished_at="2026-11-10T00:00:00Z", stats_json='{"ops": 10}')
        fetched_run = repo.get_run(run.run_id)
        assert fetched_run is not None
        assert fetched_run.status == "completed"
        assert fetched_run.finished_at == "2026-11-10T00:00:00Z"
        assert fetched_run.stats_json == '{"ops": 10}'

        # 2. Transactions
        tx = TransactionRecord(run_id=run.run_id, status=TxStatus.ACTIVE)
        repo.create_transaction(tx)
        repo.update_transaction_status(tx.tx_id, TxStatus.COMMITTED)
        fetched_tx = repo.get_transaction(tx.tx_id)
        assert fetched_tx is not None
        assert fetched_tx.status == "committed"

        # 3. Operations & Recovery Index
        op1 = OperationRecord(
            tx_id=tx.tx_id,
            run_id=run.run_id,
            src_path="C:/src/doc.txt",
            dst_path="C:/dst/doc.txt",
            file_size=1024,
            src_mtime=1234567.8,
            state=OpState.PREPARED,
        )
        op2 = OperationRecord(
            tx_id=tx.tx_id,
            run_id=run.run_id,
            src_path="C:/src/pic.png",
            dst_path="D:/dst/pic.png",
            file_size=2048,
            src_mtime=1234567.8,
            state=OpState.COPYING,
            is_cross_volume=True,
        )
        op3 = OperationRecord(
            tx_id=tx.tx_id,
            run_id=run.run_id,
            src_path="C:/src/done.txt",
            dst_path="C:/dst/done.txt",
            file_size=512,
            src_mtime=1234567.8,
            state=OpState.COMMITTED,
        )
        repo.create_operation(op1)
        repo.create_operation(op2)
        repo.create_operation(op3)

        # Active operations query should return only op1 and op2 (non-terminal)
        active_ops = repo.list_active_operations()
        active_ids = {o.op_id for o in active_ops}
        assert op1.op_id in active_ids
        assert op2.op_id in active_ids
        assert op3.op_id not in active_ids

        # Update state with hash and staging
        repo.update_operation_state(op2.op_id, OpState.COPIED, hash_blake3="abcdef123456", staging_path="D:/dst/.tmp")
        updated_op2 = repo.get_operation(op2.op_id)
        assert updated_op2 is not None
        assert updated_op2.state == "COPIED"
        assert updated_op2.hash_blake3 == "abcdef123456"
        assert updated_op2.staging_path == "D:/dst/.tmp"

        # 4. Review Queue
        review = ReviewItemRecord(
            op_id=op1.op_id,
            src_path="C:/src/doc.txt",
            tier=ReviewTier.L2,
            reason="Uncertain classification",
            confidence=0.65,
            status=ReviewStatus.PENDING,
        )
        repo.create_review_item(review)
        pending = repo.list_pending_reviews()
        assert len(pending) == 1
        assert pending[0].confidence == 0.65

        repo.resolve_review_item(review.item_id, ReviewStatus.APPROVED)
        assert len(repo.list_pending_reviews()) == 0
        resolved = repo.get_review_item(review.item_id)
        assert resolved is not None
        assert resolved.status == "approved"

        # 5. Rollback Log
        rb_log = RollbackLogRecord(
            target_type=RollbackTarget.TX,
            target_value=tx.tx_id,
            ops_reverted=1,
            status="success",
            details_json='[{"op_id": "op1"}]',
        )
        repo.create_rollback_log(rb_log)
        logs = repo.list_rollback_logs()
        assert len(logs) == 1
        assert logs[0].target_value == tx.tx_id
        assert logs[0].ops_reverted == 1
