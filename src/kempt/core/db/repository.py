"""Typed repository for Kempt journal.db operations."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from kempt.core.models.records import (
    OperationRecord,
    OpState,
    QuarantineRecord,
    ReviewItemRecord,
    ReviewStatus,
    RollbackLogRecord,
    RunItemRecord,
    RunRecord,
    TransactionRecord,
    TxStatus,
    utc_now_iso,
)

if TYPE_CHECKING:
    from kempt.core.db.connection import JournalConnection


class JournalRepository:
    """Provides strongly typed CRUD and query interfaces over journal.db."""

    def __init__(self, conn: JournalConnection) -> None:
        self.conn = conn

    # -------------------------------------------------------------------------
    # Runs
    # -------------------------------------------------------------------------
    def create_run(self, run: RunRecord) -> None:
        self.conn.execute(
            """
            INSERT INTO runs (run_id, job_name, mode, started_at, finished_at, status, stats_json, error_msg)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.run_id,
                run.job_name,
                run.mode,
                run.started_at,
                run.finished_at,
                run.status,
                run.stats_json,
                run.error_msg,
            ),
        )

    def update_run(
        self,
        run_id: str,
        status: str,
        finished_at: str | None = None,
        stats_json: str | None = None,
        error_msg: str | None = None,
    ) -> None:
        if stats_json is not None:
            self.conn.execute(
                """
                UPDATE runs
                SET status = ?, finished_at = COALESCE(?, finished_at),
                    stats_json = ?, error_msg = COALESCE(?, error_msg)
                WHERE run_id = ?
                """,
                (status, finished_at, stats_json, error_msg, run_id),
            )
        else:
            self.conn.execute(
                """
                UPDATE runs
                SET status = ?, finished_at = COALESCE(?, finished_at),
                    error_msg = COALESCE(?, error_msg)
                WHERE run_id = ?
                """,
                (status, finished_at, error_msg, run_id),
            )

    def get_run(self, run_id: str) -> RunRecord | None:
        row = self.conn.fetchone("SELECT * FROM runs WHERE run_id = ?", (run_id,))
        return RunRecord.from_row(row) if row else None

    def list_runs(self, limit: int = 100) -> list[RunRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
        )
        return [RunRecord.from_row(r) for r in rows]

    # -------------------------------------------------------------------------
    # Transactions
    # -------------------------------------------------------------------------
    def create_transaction(self, tx: TransactionRecord) -> None:
        self.conn.execute(
            """
            INSERT INTO transactions (tx_id, run_id, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (tx.tx_id, tx.run_id, tx.status, tx.created_at, tx.updated_at),
        )

    def update_transaction_status(self, tx_id: str, status: str | TxStatus) -> None:
        val = status.value if isinstance(status, TxStatus) else status
        self.conn.execute(
            """
            UPDATE transactions
            SET status = ?, updated_at = ?
            WHERE tx_id = ?
            """,
            (val, utc_now_iso(), tx_id),
        )

    def get_transaction(self, tx_id: str) -> TransactionRecord | None:
        row = self.conn.fetchone("SELECT * FROM transactions WHERE tx_id = ?", (tx_id,))
        return TransactionRecord.from_row(row) if row else None

    def list_transactions_by_run(self, run_id: str) -> list[TransactionRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM transactions WHERE run_id = ? ORDER BY created_at ASC",
            (run_id,),
        )
        return [TransactionRecord.from_row(r) for r in rows]

    # -------------------------------------------------------------------------
    # Operations
    # -------------------------------------------------------------------------
    def create_operation(self, op: OperationRecord) -> None:
        state_val = op.state.value if isinstance(op.state, OpState) else op.state
        result = self.conn.execute(
            """
            INSERT INTO operations (
                op_id, tx_id, run_id, src_path, dst_path, staging_path,
                file_size, src_mtime, src_file_id, state, is_cross_volume,
                hash_blake3, error_msg, created_at, updated_at, reverses_op_id
            )
            SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            WHERE EXISTS (SELECT 1 FROM transactions WHERE tx_id = ? AND run_id = ?)
            """,
            (
                op.op_id,
                op.tx_id,
                op.run_id,
                str(op.src_path),
                str(op.dst_path),
                str(op.staging_path) if op.staging_path else None,
                op.file_size,
                op.src_mtime,
                op.src_file_id,
                state_val,
                1 if op.is_cross_volume else 0,
                op.hash_blake3,
                op.error_msg,
                op.created_at,
                op.updated_at,
                op.reverses_op_id,
                op.tx_id,
                op.run_id,
            ),
        )
        if result.rowcount != 1:
            raise sqlite3.IntegrityError("Transaction does not belong to this run")

    def update_operation_state(
        self,
        op_id: str,
        state: str | OpState,
        error_msg: str | None = None,
        hash_blake3: str | None = None,
        staging_path: str | Path | None = None,
    ) -> None:
        state_val = state.value if isinstance(state, OpState) else state
        now = utc_now_iso()
        staging_val = str(staging_path) if staging_path is not None else None

        result = self.conn.execute(
            """
            UPDATE operations
            SET state = ?,
                error_msg = COALESCE(?, error_msg),
                hash_blake3 = COALESCE(?, hash_blake3),
                staging_path = COALESCE(?, staging_path),
                updated_at = ?
            WHERE op_id = ?
            """,
            (state_val, error_msg, hash_blake3, staging_val, now, op_id),
        )
        if result.rowcount != 1:
            raise ValueError("Operation not found")

    def get_operation(self, op_id: str) -> OperationRecord | None:
        row = self.conn.fetchone("SELECT * FROM operations WHERE op_id = ?", (op_id,))
        return OperationRecord.from_row(row) if row else None

    def list_active_operations(self) -> list[OperationRecord]:
        """Scans for non-terminal operations using the partial recovery index."""
        rows = self.conn.fetchall(
            """
            SELECT * FROM operations
            WHERE state IN ('PREPARED', 'COPYING', 'COPIED', 'VERIFIED', 'PUBLISHED')
            ORDER BY created_at ASC
            """
        )
        return [OperationRecord.from_row(r) for r in rows]

    def list_operations_by_tx(self, tx_id: str) -> list[OperationRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM operations WHERE tx_id = ? ORDER BY created_at ASC",
            (tx_id,),
        )
        return [OperationRecord.from_row(r) for r in rows]

    def list_operations_by_run(self, run_id: str) -> list[OperationRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM operations WHERE run_id = ? ORDER BY created_at ASC",
            (run_id,),
        )
        return [OperationRecord.from_row(r) for r in rows]

    def list_committed_operations_for_rollback_tx(self, tx_id: str) -> list[OperationRecord]:
        """Returns operations for rollback in strict reverse chronological (LIFO) order."""
        rows = self.conn.fetchall(
            """
            SELECT * FROM operations
            WHERE tx_id = ? AND state = 'COMMITTED' AND run_id NOT LIKE 'rb_run_%'
            ORDER BY created_at DESC, op_id DESC
            """,
            (tx_id,),
        )
        return [OperationRecord.from_row(r) for r in rows]

    def list_committed_operations_for_rollback_run(self, run_id: str) -> list[OperationRecord]:
        """Returns operations for rollback in strict reverse chronological (LIFO) order."""
        rows = self.conn.fetchall(
            """
            SELECT * FROM operations
            WHERE run_id = ? AND state = 'COMMITTED' AND run_id NOT LIKE 'rb_run_%'
            ORDER BY created_at DESC, op_id DESC
            """,
            (run_id,),
        )
        return [OperationRecord.from_row(r) for r in rows]

    def list_committed_operations_for_rollback_file(self, file_path: str | Path) -> list[OperationRecord]:
        raw = str(file_path)
        fwd = raw.replace("\\", "/")
        bwd = raw.replace("/", "\\")
        rows = self.conn.fetchall(
            """
            SELECT * FROM operations
            WHERE (
                dst_path = ? COLLATE NOCASE
                OR dst_path = ? COLLATE NOCASE
                OR src_path = ? COLLATE NOCASE
                OR src_path = ? COLLATE NOCASE
            ) AND state = 'COMMITTED' AND run_id NOT LIKE 'rb_run_%'
            ORDER BY created_at DESC, op_id DESC
            """,
            (fwd, bwd, fwd, bwd),
        )
        return [OperationRecord.from_row(r) for r in rows]

    def list_committed_operations_since(self, timestamp_iso: str) -> list[OperationRecord]:
        rows = self.conn.fetchall(
            """
            SELECT * FROM operations
            WHERE created_at >= ? AND state = 'COMMITTED' AND run_id NOT LIKE 'rb_run_%'
            ORDER BY created_at DESC, op_id DESC
            """,
            (timestamp_iso,),
        )
        return [OperationRecord.from_row(r) for r in rows]

    # -------------------------------------------------------------------------
    # Run items and plans
    # -------------------------------------------------------------------------
    def set_run_outcome(self, run_id: str, outcome: str) -> None:
        """'stopped', 'partial', 'interrupted' or 'conflict': why a run did less than planned."""
        self.conn.execute("UPDATE runs SET outcome = ? WHERE run_id = ?", (outcome, run_id))

    def add_run_items(self, items: list[RunItemRecord]) -> None:
        columns = RunItemRecord.__slots__
        with self.conn.transaction():
            self.conn.executemany(
                f"INSERT INTO run_items ({','.join(columns)}) "  # nosec B608
                f"VALUES ({','.join('?' * len(columns))})",
                [tuple(getattr(item, column) for column in columns) for item in items],
            )

    def set_run_item(self, run_id: str, seq: int, status: str, detail: str | None = None) -> None:
        self.conn.execute(
            "UPDATE run_items SET status = ?, detail = ? WHERE run_id = ? AND seq = ?",
            (status, detail, run_id, seq),
        )

    def list_run_items(self, run_id: str) -> list[RunItemRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM run_items WHERE run_id = ? ORDER BY seq", (run_id,)
        )
        return [RunItemRecord.from_row(r) for r in rows]

    def create_plan(self, plan_id: str, run_id: str, fingerprint: str) -> None:
        """Stores the newest preview; earlier unapplied previews are no longer offered."""
        with self.conn.transaction():
            self.conn.execute("UPDATE plans SET state = 'superseded' WHERE state = 'ready'")
            self.conn.execute(
                "INSERT INTO plans (plan_id, run_id, created_at, fingerprint, state) "
                "VALUES (?, ?, ?, ?, 'ready')",
                (plan_id, run_id, utc_now_iso(), fingerprint),
            )

    def claim_plan(self, plan_id: str, fingerprint: str) -> tuple[str, str | None]:
        """Marks a ready plan used. Returns (state seen, preview run id if claimed)."""
        with self.conn.transaction():
            row = self.conn.fetchone(
                "SELECT run_id, fingerprint, state FROM plans WHERE plan_id = ?", (plan_id,)
            )
            if row is None:
                return "missing", None
            if row["state"] != "ready":
                return row["state"], None
            if row["fingerprint"] != fingerprint:
                return "changed", None
            self.conn.execute("UPDATE plans SET state = 'used' WHERE plan_id = ?", (plan_id,))
            return "ready", row["run_id"]

    # -------------------------------------------------------------------------
    # Review Queue
    # -------------------------------------------------------------------------
    def create_review_item(self, item: ReviewItemRecord) -> None:
        tier_val = item.tier.value if hasattr(item.tier, "value") else item.tier
        status_val = item.status.value if hasattr(item.status, "value") else item.status
        self.conn.execute(
            """
            INSERT INTO review_queue (
                item_id, op_id, src_path, proposed_dst, tier, reason,
                confidence, status, created_at, resolved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.item_id,
                item.op_id,
                str(item.src_path),
                str(item.proposed_dst) if item.proposed_dst else None,
                tier_val,
                item.reason,
                item.confidence,
                status_val,
                item.created_at,
                item.resolved_at,
            ),
        )

    def get_review_item(self, item_id: str) -> ReviewItemRecord | None:
        row = self.conn.fetchone("SELECT * FROM review_queue WHERE item_id = ?", (item_id,))
        return ReviewItemRecord.from_row(row) if row else None

    def list_pending_reviews(self) -> list[ReviewItemRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM review_queue WHERE status = 'pending' ORDER BY created_at ASC"
        )
        return [ReviewItemRecord.from_row(r) for r in rows]

    def resolve_review_item(
        self, item_id: str, status: str | ReviewStatus, resolved_at: str | None = None
    ) -> None:
        val = status.value if isinstance(status, ReviewStatus) else status
        now = resolved_at or utc_now_iso()
        self.conn.execute(
            """
            UPDATE review_queue
            SET status = ?, resolved_at = ?
            WHERE item_id = ?
            """,
            (val, now, item_id),
        )

    # -------------------------------------------------------------------------
    # Rollback Log
    # -------------------------------------------------------------------------
    def create_rollback_log(self, record: RollbackLogRecord) -> None:
        target_val = record.target_type.value if hasattr(record.target_type, "value") else record.target_type
        self.conn.execute(
            """
            INSERT INTO rollback_log (
                rollback_id, target_type, target_value, executed_at,
                ops_reverted, status, details_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.rollback_id,
                target_val,
                record.target_value,
                record.executed_at,
                record.ops_reverted,
                record.status,
                record.details_json,
            ),
        )

    def get_rollback_log(self, rollback_id: str) -> RollbackLogRecord | None:
        row = self.conn.fetchone(
            "SELECT * FROM rollback_log WHERE rollback_id = ?", (rollback_id,)
        )
        return RollbackLogRecord.from_row(row) if row else None

    def list_rollback_logs(self, limit: int = 50) -> list[RollbackLogRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM rollback_log ORDER BY executed_at DESC LIMIT ?", (limit,)
        )
        return [RollbackLogRecord.from_row(r) for r in rows]

    # -------------------------------------------------------------------------
    # Quarantine
    # -------------------------------------------------------------------------
    def add_quarantine_item(self, record: QuarantineRecord) -> None:
        self.conn.execute(
            """
            INSERT INTO quarantine (
                quarantine_id, op_id, source_path, quarantine_path, target_copy_path,
                source_root, file_size, hash_blake3, created_at, expires_at, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.quarantine_id,
                record.op_id,
                record.source_path,
                record.quarantine_path,
                record.target_copy_path,
                record.source_root,
                record.file_size,
                record.hash_blake3,
                record.created_at,
                record.expires_at,
                record.status,
            ),
        )

    def list_quarantine_items(self, status: str = "active") -> list[QuarantineRecord]:
        rows = self.conn.fetchall(
            "SELECT * FROM quarantine WHERE status = ? ORDER BY created_at DESC",
            (status,),
        )
        return [QuarantineRecord.from_row(r) for r in rows]

    def get_quarantine_item(self, quarantine_id: str) -> QuarantineRecord | None:
        row = self.conn.fetchone(
            "SELECT * FROM quarantine WHERE quarantine_id = ?",
            (quarantine_id,),
        )
        return QuarantineRecord.from_row(row) if row else None

    def get_quarantine_usage_by_source(self) -> dict[str, int]:
        rows = self.conn.fetchall(
            """
            SELECT source_root, SUM(file_size) as total_size
            FROM quarantine
            WHERE status = 'active'
            GROUP BY source_root
            """
        )
        return {r["source_root"]: int(r["total_size"]) for r in rows}

    def update_quarantine_status(self, quarantine_id: str, status: str) -> None:
        self.conn.execute(
            "UPDATE quarantine SET status = ? WHERE quarantine_id = ?",
            (status, quarantine_id),
        )

    def get_expired_quarantine_items(self, current_time_iso: str | None = None) -> list[QuarantineRecord]:
        now = current_time_iso or utc_now_iso()
        rows = self.conn.fetchall(
            "SELECT * FROM quarantine WHERE status = 'active' AND expires_at <= ?",
            (now,),
        )
        return [QuarantineRecord.from_row(r) for r in rows]
