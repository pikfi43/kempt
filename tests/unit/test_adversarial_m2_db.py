"""Adversarial Concurrency and WAL Stress Test Suite for Milestone M2.

Covers:
1. 20 concurrent writer threads under IMMEDIATE transaction mode with busy_timeout=5000.
2. Contention timeout behavior (busy_timeout expiry raising DatabaseLockedError).
3. 10 parallel reader threads while a heavy writer commits 500 operations (WAL snapshot isolation & dirty-read prevention).
4. Read-only connection enforcement (INSERT/UPDATE/DELETE/DROP/DDL raising OperationalError/ReadOnlyViolationError).
5. Nested savepoints 5 levels deep with partial rollbacks and outer commit integrity.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from kempt.core.db import (
    DatabaseLockedError,
    JournalRepository,
    ReadOnlyViolationError,
    open_journal,
)
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RunRecord,
    TransactionRecord,
    TxStatus,
)


@pytest.mark.unit
def test_wal_20_concurrent_writers_stress(tmp_path: Path) -> None:
    """Stress-test: 20 concurrent writer threads under IMMEDIATE mode with busy_timeout=5000.

    All threads wait on a threading.Barrier to force simultaneous contention.
    Verifies that WAL serialization and busy_timeout handle 20 threads with zero
    data corruption, zero deadlocks, and 100% commit success.
    """
    db_file = tmp_path / "wal_20_writers.db"

    # Initialize schema once
    with open_journal(db_path=db_file, auto_migrate=True) as init_conn:
        repo = JournalRepository(init_conn)
        master_run = RunRecord(run_id="master_run", job_name="concurrent_master")
        repo.create_run(master_run)

    num_threads = 20
    barrier = threading.Barrier(num_threads)
    thread_errors: list[Exception | None] = [None] * num_threads
    inserted_tx_ids: list[str] = [f"tx_thread_{i:02d}" for i in range(num_threads)]

    def writer_worker(tid: int) -> None:
        try:
            conn = open_journal(db_path=db_file, auto_migrate=False, busy_timeout_ms=5000)
            repo = JournalRepository(conn)
            # Force all 20 threads to release and begin simultaneously
            barrier.wait(timeout=10)
            with conn.transaction(mode="IMMEDIATE"):
                tx = TransactionRecord(
                    tx_id=inserted_tx_ids[tid],
                    run_id="master_run",
                    status=TxStatus.ACTIVE,
                )
                repo.create_transaction(tx)
                # Small sleep to keep write lock held for 2ms, forcing queuing
                time.sleep(0.002)
                repo.update_transaction_status(tx.tx_id, TxStatus.COMMITTED)
            conn.close()
        except Exception as e:
            thread_errors[tid] = e

    threads = [threading.Thread(target=writer_worker, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # Assert zero errors across all 20 threads
    failed_threads = [(idx, err) for idx, err in enumerate(thread_errors) if err is not None]
    assert not failed_threads, f"Failed threads: {failed_threads}"

    # Verify all 20 transactions committed in DB
    with open_journal(db_path=db_file, read_only=True) as verify_conn:
        repo = JournalRepository(verify_conn)
        txs = repo.list_transactions_by_run("master_run")
        committed_ids = {t.tx_id for t in txs}
        for tx_id in inserted_tx_ids:
            assert tx_id in committed_ids, f"Transaction {tx_id} missing from database"
        assert len(txs) == num_threads

        # Verify SQLite integrity check
        check_row = verify_conn.fetchone("PRAGMA integrity_check;")
        assert check_row is not None
        assert check_row[0] == "ok"


@pytest.mark.unit
def test_wal_busy_timeout_lock_contention_failure(tmp_path: Path) -> None:
    """Verifies that when a writer holds the lock longer than busy_timeout,

    DatabaseLockedError is cleanly raised without crashing or corrupting the database.
    """
    db_file = tmp_path / "timeout_test.db"

    with open_journal(db_path=db_file, auto_migrate=True) as init_conn:
        repo = JournalRepository(init_conn)
        repo.create_run(RunRecord(run_id="run_1", job_name="lock_test"))

    lock_acquired = threading.Event()
    release_lock = threading.Event()
    holder_errors: list[Exception] = []

    def lock_holder() -> None:
        try:
            conn = open_journal(db_path=db_file, auto_migrate=False, busy_timeout_ms=5000)
            with conn.transaction(mode="IMMEDIATE"):
                lock_acquired.set()
                # Hold write lock until released
                release_lock.wait(timeout=5)
            conn.close()
        except Exception as e:
            holder_errors.append(e)

    holder_thread = threading.Thread(target=lock_holder)
    holder_thread.start()
    assert lock_acquired.wait(timeout=5), "Lock holder failed to acquire lock"

    # Now contender with 50ms timeout attempts to acquire write lock
    contender_caught = False
    contender_conn = open_journal(db_path=db_file, auto_migrate=False, busy_timeout_ms=50)
    try:
        with contender_conn.transaction(mode="IMMEDIATE"):
            pass
    except DatabaseLockedError as e:
        contender_caught = True
        assert "database is locked" in str(e).lower()
    finally:
        contender_conn.close()
        release_lock.set()
        holder_thread.join(timeout=5)

    assert not holder_errors, f"Holder encountered unexpected error: {holder_errors}"
    assert contender_caught, "Expected contender to raise DatabaseLockedError on timeout"

    # Verify database remains healthy
    with open_journal(db_path=db_file, read_only=True) as verify_conn:
        check = verify_conn.fetchone("PRAGMA integrity_check;")[0]
        assert check == "ok"


@pytest.mark.unit
def test_wal_10_parallel_readers_during_500_writer_commits(tmp_path: Path) -> None:
    """Stress-test: 10 parallel reader threads while a heavy writer commits 500 operations.

    Oracle Invariant:
    Each transaction inserts exactly 2 operations (op_a and op_b).
    Therefore, any reader must ALWAYS observe an EVEN number of total operations.
    If an odd count is ever observed, it indicates an uncommitted snapshot dirty-read.
    Readers must never block the writer, and the writer must complete all 500 transactions.
    """
    db_file = tmp_path / "wal_readers_stress.db"

    with open_journal(db_path=db_file, auto_migrate=True) as init_conn:
        repo = JournalRepository(init_conn)
        run = RunRecord(run_id="wal_run", job_name="snapshot_test")
        repo.create_run(run)
        tx = TransactionRecord(tx_id="wal_tx", run_id=run.run_id)
        repo.create_transaction(tx)

    num_readers = 10
    total_tx_to_commit = 500
    writer_finished = threading.Event()
    writer_errors: list[Exception] = []
    reader_errors: list[list[Exception]] = [[] for _ in range(num_readers)]
    odd_counts_observed = [0] * num_readers
    reads_performed = [0] * num_readers

    def writer_worker() -> None:
        try:
            conn = open_journal(db_path=db_file, auto_migrate=False, busy_timeout_ms=5000)
            repo = JournalRepository(conn)
            for i in range(total_tx_to_commit):
                with conn.transaction(mode="IMMEDIATE"):
                    op_a = OperationRecord(
                        tx_id="wal_tx",
                        run_id="wal_run",
                        src_path=f"C:/src/{i:04d}_a.txt",
                        dst_path=f"C:/dst/{i:04d}_a.txt",
                        state=OpState.PREPARED,
                    )
                    op_b = OperationRecord(
                        tx_id="wal_tx",
                        run_id="wal_run",
                        src_path=f"C:/src/{i:04d}_b.txt",
                        dst_path=f"C:/dst/{i:04d}_b.txt",
                        state=OpState.PREPARED,
                    )
                    repo.create_operation(op_a)
                    repo.create_operation(op_b)
            conn.close()
        except Exception as e:
            writer_errors.append(e)
        finally:
            writer_finished.set()

    def reader_worker(rid: int) -> None:
        try:
            conn = open_journal(db_path=db_file, read_only=True, busy_timeout_ms=5000)
            while not writer_finished.is_set():
                row = conn.fetchone("SELECT count(*) FROM operations;")
                count = row[0] if row else 0
                if count % 2 != 0:
                    odd_counts_observed[rid] += 1
                reads_performed[rid] += 1
                time.sleep(0.001)

            # Final check after writer completed
            row = conn.fetchone("SELECT count(*) FROM operations;")
            count = row[0] if row else 0
            if count % 2 != 0:
                odd_counts_observed[rid] += 1
            reads_performed[rid] += 1
            conn.close()
        except Exception as e:
            reader_errors[rid].append(e)

    # Start readers
    readers = [threading.Thread(target=reader_worker, args=(i,)) for i in range(num_readers)]
    for r in readers:
        r.start()

    # Start writer
    writer = threading.Thread(target=writer_worker)
    t0 = time.perf_counter()
    writer.start()
    writer.join(timeout=30)
    elapsed = time.perf_counter() - t0

    # Wait for readers to finish
    for r in readers:
        r.join(timeout=10)

    # 1. Writer must have succeeded without error
    assert not writer_errors, f"Writer failed: {writer_errors}"
    assert elapsed < 15.0, f"Writer took unexpectedly long: {elapsed:.2f}s"

    # 2. Readers must have encountered zero locking or operational errors
    for rid, errs in enumerate(reader_errors):
        assert not errs, f"Reader {rid} encountered errors: {errs}"

    # 3. Readers must have performed a significant number of reads
    total_reads = sum(reads_performed)
    assert total_reads > 100, f"Readers executed insufficient iterations: {total_reads}"

    # 4. Strict snapshot isolation oracle: no odd counts observed!
    total_odd_counts = sum(odd_counts_observed)
    assert total_odd_counts == 0, (
        f"Snapshot isolation breach: {total_odd_counts} reads observed uncommitted odd counts!"
    )

    # 5. Verify final row count is exactly 2 * 500 = 1000
    with open_journal(db_path=db_file, read_only=True) as verify_conn:
        final_count = verify_conn.fetchone("SELECT count(*) FROM operations;")[0]
        assert final_count == total_tx_to_commit * 2
        check = verify_conn.fetchone("PRAGMA integrity_check;")[0]
        assert check == "ok"


@pytest.mark.unit
def test_read_only_connection_strict_enforcement(tmp_path: Path) -> None:
    """Verifies that read-only connection with URI mode=ro and PRAGMA query_only=ON

    strictly rejects all mutating DML and DDL commands, raising sqlite3.OperationalError
    directly on raw connections and ReadOnlyViolationError (wrapping OperationalError)
    on JournalConnection.
    """
    db_file = tmp_path / "ro_enforce.db"

    # Initialize DB with table and row
    with open_journal(db_path=db_file, auto_migrate=True) as init_conn:
        repo = JournalRepository(init_conn)
        repo.create_run(RunRecord(run_id="run_initial", job_name="init"))

    # Verify opening non-existent DB with read_only raises FileNotFoundError
    with pytest.raises(FileNotFoundError):
        open_journal(db_path=tmp_path / "does_not_exist.db", read_only=True)

    with open_journal(db_path=db_file, read_only=True) as ro_conn:
        assert ro_conn.is_read_only

        # 1. transaction() context manager should fail-fast
        with pytest.raises(ReadOnlyViolationError), ro_conn.transaction():
            pass

        # 2. Mutating statements to test
        mutating_statements = [
            "INSERT INTO runs (run_id, job_name, mode, started_at, status) VALUES ('x', 'y', 'auto', 'now', 'running')",
            "UPDATE runs SET job_name = 'corrupted' WHERE run_id = 'run_initial'",
            "DELETE FROM runs WHERE run_id = 'run_initial'",
            "DROP TABLE runs",
            "CREATE TABLE evil (id INT)",
            "CREATE INDEX idx_evil ON runs(status)",
            "ALTER TABLE runs ADD COLUMN extra TEXT",
            "VACUUM",
        ]

        for stmt in mutating_statements:
            # Test direct raw connection execution -> raises sqlite3.OperationalError
            with pytest.raises(sqlite3.OperationalError) as raw_exc_info:
                ro_conn.raw.execute(stmt)
            assert "readonly" in str(raw_exc_info.value).lower()

            # Test wrapped JournalConnection execution -> raises ReadOnlyViolationError
            with pytest.raises(ReadOnlyViolationError) as wrapped_exc_info:
                ro_conn.execute(stmt)
            assert "readonly" in str(wrapped_exc_info.value).lower()
            assert isinstance(wrapped_exc_info.value.__cause__, sqlite3.OperationalError)


@pytest.mark.unit
def test_savepoint_nested_5_levels_rollback_and_commit(tmp_path: Path) -> None:
    """Stress-test: 5 levels deep nested savepoints.

    Level 0 (top-level IMMEDIATE)
      -> Level 1 (savepoint sp_1)
        -> Level 2 (savepoint sp_2)
          -> Level 3 (savepoint sp_3)
            -> Level 4 (savepoint sp_4)
              -> Level 5 (savepoint sp_5 - raises exception!)
    Verifies that Level 5 rolls back cleanly, Level 4 catches exception,
    and Levels 0-4 commit cleanly to the database.
    """
    db_file = tmp_path / "savepoint_5_levels.db"

    with open_journal(db_path=db_file, auto_migrate=True) as conn:
        repo = JournalRepository(conn)
        run = RunRecord(job_name="sp_5_deep")

        with conn.transaction(mode="IMMEDIATE"):
            repo.create_run(run)
            tx0 = TransactionRecord(tx_id="tx_lvl_0", run_id=run.run_id)
            repo.create_transaction(tx0)

            with conn.transaction():
                tx1 = TransactionRecord(tx_id="tx_lvl_1", run_id=run.run_id)
                repo.create_transaction(tx1)

                with conn.transaction():
                    tx2 = TransactionRecord(tx_id="tx_lvl_2", run_id=run.run_id)
                    repo.create_transaction(tx2)

                    with conn.transaction():
                        tx3 = TransactionRecord(tx_id="tx_lvl_3", run_id=run.run_id)
                        repo.create_transaction(tx3)

                        with conn.transaction():
                            tx4 = TransactionRecord(tx_id="tx_lvl_4", run_id=run.run_id)
                            repo.create_transaction(tx4)

                            try:
                                with conn.transaction():
                                    tx5 = TransactionRecord(tx_id="tx_lvl_5", run_id=run.run_id)
                                    repo.create_transaction(tx5)
                                    raise RuntimeError("Level 5 fault injected")
                            except RuntimeError:
                                pass  # Caught at Level 4

        # Connection should have fully committed and reset depth
        assert not conn.in_transaction
        assert conn._savepoint_depth == 0

        # Query committed transactions
        committed_tx_ids = {t.tx_id for t in repo.list_transactions_by_run(run.run_id)}
        assert "tx_lvl_0" in committed_tx_ids
        assert "tx_lvl_1" in committed_tx_ids
        assert "tx_lvl_2" in committed_tx_ids
        assert "tx_lvl_3" in committed_tx_ids
        assert "tx_lvl_4" in committed_tx_ids
        assert "tx_lvl_5" not in committed_tx_ids
        assert len(committed_tx_ids) == 5

        # Check DB integrity
        check = conn.fetchone("PRAGMA integrity_check;")[0]
        assert check == "ok"


@pytest.mark.unit
def test_savepoint_intermediate_level_rollback_cascades_inners(tmp_path: Path) -> None:
    """Stress-test: 5 levels deep nested savepoints where Level 2 catches error from Level 5.

    Levels 3, 4, 5 must be rolled back completely.
    Levels 0, 1, 2 must commit cleanly.
    """
    db_file = tmp_path / "savepoint_mid_rollback.db"

    with open_journal(db_path=db_file, auto_migrate=True) as conn:
        repo = JournalRepository(conn)
        run = RunRecord(job_name="sp_mid_test")

        with conn.transaction(mode="IMMEDIATE"):
            repo.create_run(run)
            tx0 = TransactionRecord(tx_id="tx_0", run_id=run.run_id)
            repo.create_transaction(tx0)

            with conn.transaction():
                tx1 = TransactionRecord(tx_id="tx_1", run_id=run.run_id)
                repo.create_transaction(tx1)

                with conn.transaction():
                    tx2 = TransactionRecord(tx_id="tx_2", run_id=run.run_id)
                    repo.create_transaction(tx2)

                    try:
                        with conn.transaction():
                            tx3 = TransactionRecord(tx_id="tx_3", run_id=run.run_id)
                            repo.create_transaction(tx3)

                            with conn.transaction():
                                tx4 = TransactionRecord(tx_id="tx_4", run_id=run.run_id)
                                repo.create_transaction(tx4)

                                with conn.transaction():
                                    tx5 = TransactionRecord(tx_id="tx_5", run_id=run.run_id)
                                    repo.create_transaction(tx5)
                                    raise RuntimeError("Uncaught error propagating to Level 2")
                    except RuntimeError:
                        pass  # Handled at Level 2

        # Check committed transactions: only 0, 1, 2
        committed_tx_ids = {t.tx_id for t in repo.list_transactions_by_run(run.run_id)}
        assert committed_tx_ids == {"tx_0", "tx_1", "tx_2"}
        assert conn._savepoint_depth == 0


@pytest.mark.unit
def test_savepoint_outer_level_rollback_discards_all(tmp_path: Path) -> None:
    """Stress-test: 5 levels of nested transactions where the outer-most Level 0 fails.

    Verifies that the entire transaction is rolled back and no records leak into DB.
    """
    db_file = tmp_path / "savepoint_outer_rollback.db"

    with open_journal(db_path=db_file, auto_migrate=True) as conn:
        repo = JournalRepository(conn)
        run = RunRecord(run_id="run_outer", job_name="sp_outer_fail")

        with (
            pytest.raises(RuntimeError, match="Top-level catastrophe"),
            conn.transaction(mode="IMMEDIATE"),
        ):
            repo.create_run(run)
            with conn.transaction():
                tx1 = TransactionRecord(tx_id="tx_nested_1", run_id=run.run_id)
                repo.create_transaction(tx1)
                with conn.transaction():
                    tx2 = TransactionRecord(tx_id="tx_nested_2", run_id=run.run_id)
                    repo.create_transaction(tx2)
                    with conn.transaction():
                        tx3 = TransactionRecord(tx_id="tx_nested_3", run_id=run.run_id)
                        repo.create_transaction(tx3)
            raise RuntimeError("Top-level catastrophe")

        # Database should be empty of this run and transactions
        assert repo.get_run("run_outer") is None
        assert len(repo.list_transactions_by_run("run_outer")) == 0
        assert not conn.in_transaction
        assert conn._savepoint_depth == 0


@pytest.mark.unit
def test_read_only_executemany_and_script_rejection(tmp_path: Path) -> None:
    """Verifies that an attacker cannot bypass read-only enforcement using

    executemany() or executescript().
    """
    db_file = tmp_path / "ro_bypass.db"

    with open_journal(db_path=db_file, auto_migrate=True) as init_conn:
        init_conn.execute("CREATE TABLE bypass_test (id INT, val TEXT);")

    with open_journal(db_path=db_file, read_only=True) as ro_conn:
        # Attempt bypass via executemany
        with pytest.raises(ReadOnlyViolationError):
            ro_conn.executemany(
                "INSERT INTO bypass_test VALUES (?, ?)",
                [(1, "a"), (2, "b")],
            )

        # Attempt bypass via executescript
        with pytest.raises(ReadOnlyViolationError):
            ro_conn.executescript(
                "INSERT INTO bypass_test VALUES (3, 'c'); DROP TABLE bypass_test;"
            )


@pytest.mark.unit
def test_closed_connection_access_rejection(tmp_path: Path) -> None:
    """Verifies that accessing a closed JournalConnection raises DatabaseError."""
    from kempt.core.db import DatabaseError

    db_file = tmp_path / "closed_test.db"
    conn = open_journal(db_path=db_file)
    conn.close()

    with pytest.raises(DatabaseError, match="closed database connection"):
        _ = conn.raw

    with pytest.raises(DatabaseError, match="closed database connection"):
        conn.execute("SELECT 1;")
