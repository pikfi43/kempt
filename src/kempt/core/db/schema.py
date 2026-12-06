"""Database schema definitions and versioned migration runner for journal.db."""

from __future__ import annotations

import contextlib
import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kempt.core.db.connection import JournalConnection

CURRENT_SCHEMA_VERSION = 1

INITIAL_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    checksum TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    job_name TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('auto', 'dry-run', 'manual', 'shadow', 'review')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'aborted', 'recovered')),
    stats_json TEXT NOT NULL DEFAULT '{}',
    error_msg TEXT
);

CREATE TABLE IF NOT EXISTS transactions (
    tx_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('active', 'committed', 'rolled_back', 'failed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operations (
    op_id TEXT PRIMARY KEY,
    tx_id TEXT NOT NULL REFERENCES transactions(tx_id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    src_path TEXT NOT NULL COLLATE NOCASE,
    dst_path TEXT NOT NULL COLLATE NOCASE,
    staging_path TEXT,
    file_size INTEGER NOT NULL CHECK (file_size >= 0),
    src_mtime REAL NOT NULL,
    src_file_id TEXT,
    state TEXT NOT NULL CHECK (state IN ('PREPARED', 'COPYING', 'COPIED', 'VERIFIED', 'PUBLISHED', 'COMMITTED', 'ABORTED', 'ROLLED_BACK', 'CONFLICT', 'DESYNC', 'CONFLICT_SRC_CHANGED')),
    is_cross_volume INTEGER NOT NULL DEFAULT 0 CHECK (is_cross_volume IN (0, 1)),
    hash_blake3 TEXT,
    error_msg TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_queue (
    item_id TEXT PRIMARY KEY,
    op_id TEXT REFERENCES operations(op_id) ON DELETE SET NULL,
    src_path TEXT NOT NULL COLLATE NOCASE,
    proposed_dst TEXT COLLATE NOCASE,
    tier TEXT NOT NULL CHECK (tier IN ('L1', 'L2', 'L3', 'DELETION')),
    reason TEXT NOT NULL,
    confidence REAL CHECK (confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)),
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS rollback_log (
    rollback_id TEXT PRIMARY KEY,
    target_type TEXT NOT NULL CHECK (target_type IN ('tx', 'run', 'file', 'since')),
    target_value TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    ops_reverted INTEGER NOT NULL DEFAULT 0 CHECK (ops_reverted >= 0),
    status TEXT NOT NULL CHECK (status IN ('success', 'partial', 'failed')),
    details_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS quarantine (
    quarantine_id TEXT PRIMARY KEY,
    op_id TEXT REFERENCES operations(op_id) ON DELETE SET NULL,
    source_path TEXT NOT NULL COLLATE NOCASE,
    quarantine_path TEXT NOT NULL COLLATE NOCASE,
    target_copy_path TEXT NOT NULL COLLATE NOCASE,
    source_root TEXT NOT NULL COLLATE NOCASE,
    file_size INTEGER NOT NULL CHECK (file_size >= 0),
    hash_blake3 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'restored', 'purged'))
);

-- Fast Lookups and Invariant Indexing
CREATE INDEX IF NOT EXISTS idx_transactions_run_id ON transactions(run_id);
CREATE INDEX IF NOT EXISTS idx_transactions_status ON transactions(status);

CREATE INDEX IF NOT EXISTS idx_operations_run_id ON operations(run_id);
CREATE INDEX IF NOT EXISTS idx_operations_tx_id ON operations(tx_id);
CREATE INDEX IF NOT EXISTS idx_operations_state ON operations(state);
CREATE INDEX IF NOT EXISTS idx_operations_src_path ON operations(src_path COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_operations_dst_path ON operations(dst_path COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_operations_created_at ON operations(created_at);

-- Partial Index for O(1) Crash Recovery Scan of Non-Terminal Operations
CREATE INDEX IF NOT EXISTS idx_operations_recovery ON operations(state, created_at)
    WHERE state IN ('PREPARED', 'COPYING', 'COPIED', 'VERIFIED', 'PUBLISHED');

CREATE INDEX IF NOT EXISTS idx_review_queue_status ON review_queue(status, created_at);
CREATE INDEX IF NOT EXISTS idx_quarantine_status ON quarantine(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_quarantine_source_root ON quarantine(source_root);
CREATE INDEX IF NOT EXISTS idx_review_queue_src_path ON review_queue(src_path COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_review_queue_op_id ON review_queue(op_id);

CREATE INDEX IF NOT EXISTS idx_rollback_log_target ON rollback_log(target_type, target_value);
CREATE INDEX IF NOT EXISTS idx_rollback_log_executed_at ON rollback_log(executed_at);
"""

MIGRATION_REGISTRY: dict[int, tuple[str, str]] = {
    1: ("001_initial_journal_schema", INITIAL_SCHEMA_SQL),
}


def get_current_user_version(conn: JournalConnection) -> int:
    """Reads PRAGMA user_version scalar."""
    row = conn.fetchone("PRAGMA user_version;")
    return int(row[0]) if row else 0


def set_user_version(conn: JournalConnection, version: int) -> None:
    """Updates PRAGMA user_version scalar."""
    conn.execute(f"PRAGMA user_version = {version};")


def apply_migrations(conn: JournalConnection) -> int:
    """Applies all pending migrations in ascending order within a single transaction.

    Returns:
        Number of newly applied migrations.
    """
    current_ver = get_current_user_version(conn)
    applied_count = 0

    # Ensure schema_migrations table exists
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            checksum TEXT NOT NULL
        );
    """)

    migrations_dir = Path(__file__).parent / "migrations"

    with conn.transaction(mode="IMMEDIATE"):
        for ver in sorted(MIGRATION_REGISTRY.keys()):
            if ver <= current_ver:
                continue

            name, sql_content = MIGRATION_REGISTRY[ver]
            sql_file = migrations_dir / f"{name}.sql"
            if sql_file.is_file():
                with contextlib.suppress(Exception):
                    sql_content = sql_file.read_text(encoding="utf-8")

            for raw_stmt in sql_content.split(";"):
                stmt = raw_stmt.strip()
                if stmt:
                    conn.execute(stmt)

            applied_at = datetime.datetime.now(datetime.UTC).isoformat()
            conn.execute(
                """
                INSERT OR REPLACE INTO schema_migrations (version, name, applied_at, checksum)
                VALUES (?, ?, ?, ?)
                """,
                (ver, name, applied_at, "embedded_v1"),
            )
            set_user_version(conn, ver)
            applied_count += 1

    return applied_count
