"""GUI state reader connecting to journal.db in strictly read-only mode.

Invariants:
    I1: GUI never performs direct file writes or mutations.
    I9: Offline core.
    Pragma: PRAGMA query_only = ON;
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class DashboardStats:
    """Summary statistics for Screen 1 (Сегодня)."""

    total_scanned_files: int = 0
    total_moves_executed: int = 0
    pending_reviews_count: int = 0
    total_runs_count: int = 0
    quarantine_files_count: int = 0
    last_run_time: str | None = None
    last_run_status: str | None = None


class GUIStateObserver:
    """Read-only SQLite query engine for PySide6 GUI."""

    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir)
        self.journal_path = self.data_dir / "journal.db"

    def _get_read_only_conn(self) -> sqlite3.Connection | None:
        if not self.journal_path.exists():
            return None
        try:
            conn = sqlite3.connect(f"file:{self.journal_path}?mode=ro", uri=True, timeout=5.0)
            conn.execute("PRAGMA query_only = ON;")
            conn.row_factory = sqlite3.Row
            return conn
        except Exception:
            return None

    def get_dashboard_stats(self) -> DashboardStats:
        """Computes live stats for the Today dashboard screen."""
        conn = self._get_read_only_conn()
        if not conn:
            return DashboardStats()

        try:
            with conn:
                # 1. Total moves executed
                row_moves = conn.execute(
                    "SELECT COUNT(*) as cnt FROM operations WHERE state = 'COMMITTED'"
                ).fetchone()
                moves_count = row_moves["cnt"] if row_moves else 0

                # 2. Pending reviews
                row_rev = conn.execute(
                    "SELECT COUNT(*) as cnt FROM review_queue WHERE status = 'pending'"
                ).fetchone()
                pending_count = row_rev["cnt"] if row_rev else 0

                # 3. Last run
                row_run = conn.execute(
                    "SELECT run_id, started_at, status FROM runs ORDER BY started_at DESC LIMIT 1"
                ).fetchone()
                last_time = row_run["started_at"] if row_run else None
                last_status = row_run["status"] if row_run else None

                # 4. Total runs
                row_total_runs = conn.execute("SELECT COUNT(*) as cnt FROM runs").fetchone()
                total_runs = row_total_runs["cnt"] if row_total_runs else 0

                return DashboardStats(
                    total_moves_executed=moves_count,
                    pending_reviews_count=pending_count,
                    total_runs_count=total_runs,
                    last_run_time=last_time,
                    last_run_status=last_status,
                )
        except Exception:
            return DashboardStats()

    def get_pending_review_items(self) -> list[dict[str, Any]]:
        """Retrieves items awaiting human review."""
        conn = self._get_read_only_conn()
        if not conn:
            return []

        try:
            with conn:
                rows = conn.execute(
                    """
                    SELECT item_id, op_id, src_path, proposed_dst, tier, reason, confidence, created_at
                    FROM review_queue
                    WHERE status = 'pending'
                    ORDER BY created_at DESC
                    """
                ).fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []

    def get_recent_transactions(self, limit: int = 50) -> list[dict[str, Any]]:
        """Retrieves recent operations for Screen 7 (История)."""
        conn = self._get_read_only_conn()
        if not conn:
            return []

        try:
            with conn:
                rows = conn.execute(
                    """
                    SELECT op_id, tx_id, run_id, src_path, dst_path, file_size, state, created_at
                    FROM operations
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []
