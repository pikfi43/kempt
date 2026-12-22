"""Versioned migration runner for journal.db.

The SQL files in ``migrations/`` are the only source of the schema. Before an existing journal
is upgraded, a consistent copy is written next to it with the SQLite backup API, so the old
version of Kempt can still open the old data.
"""

from __future__ import annotations

import contextlib
import datetime
import sqlite3
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kempt.core.db.connection import JournalConnection

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
MIGRATION_REGISTRY: dict[int, str] = {
    1: "001_initial_journal_schema",
    2: "002_plans_items_and_compensation",
}
CURRENT_SCHEMA_VERSION = max(MIGRATION_REGISTRY)
BACKUP_DIR_NAME = "backups"


def get_current_user_version(conn: JournalConnection) -> int:
    """Reads PRAGMA user_version scalar."""
    row = conn.fetchone("PRAGMA user_version;")
    return int(row[0]) if row else 0


def set_user_version(conn: JournalConnection, version: int) -> None:
    """Updates PRAGMA user_version scalar."""
    conn.execute(f"PRAGMA user_version = {int(version)};")


def split_statements(script: str) -> list[str]:
    """Splits a migration script into statements, respecting quotes and comments."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        if line.lstrip().startswith("--"):
            continue
        buffer += line
        if sqlite3.complete_statement(buffer):
            if stripped := buffer.strip():
                statements.append(stripped)
            buffer = ""
    if buffer.strip():
        statements.append(buffer.strip())
    return statements


def load_migration(version: int) -> tuple[str, str]:
    name = MIGRATION_REGISTRY[version]
    return name, (MIGRATIONS_DIR / f"{name}.sql").read_text(encoding="utf-8")


def backup_database(conn: JournalConnection, target: Path) -> Path:
    """Consistent copy of a live WAL database, verified with integrity_check."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Backup already exists: {target}")
    try:
        with contextlib.closing(sqlite3.connect(str(target))) as copy:
            conn.raw.backup(copy)
            verdict = copy.execute("PRAGMA integrity_check").fetchone()[0]
        if verdict != "ok":
            raise sqlite3.DatabaseError(f"Backup failed the integrity check: {verdict}")
    except BaseException:
        # An unverified copy must not look like a usable backup.
        with contextlib.suppress(OSError):
            target.replace(target.with_suffix(".broken"))
        raise
    return target


def journal_path_of(conn: JournalConnection) -> Path | None:
    row = conn.fetchone("PRAGMA database_list;")
    return Path(row[2]) if row and row[2] else None


def _backup_before_upgrade(conn: JournalConnection, version: int) -> None:
    path = journal_path_of(conn)
    if path is None:
        return
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup_database(conn, path.parent / BACKUP_DIR_NAME / f"journal-v{version}-{stamp}.db")


def apply_migrations(conn: JournalConnection) -> int:
    """Applies all pending migrations in ascending order within a single transaction.

    Returns:
        Number of newly applied migrations.
    """
    before = get_current_user_version(conn)
    if before > CURRENT_SCHEMA_VERSION:
        raise ValueError(f"Unsupported journal schema version: {before}")
    if 0 < before < CURRENT_SCHEMA_VERSION:
        _backup_before_upgrade(conn, before)

    applied_count = 0
    with conn.transaction(mode="IMMEDIATE"):
        current_ver = get_current_user_version(conn)
        if current_ver > CURRENT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported journal schema version: {current_ver}")
        for ver in sorted(MIGRATION_REGISTRY):
            if ver <= current_ver:
                continue

            name, script = load_migration(ver)
            for statement in split_statements(script):
                conn.execute(statement)

            conn.execute(
                """
                INSERT OR REPLACE INTO schema_migrations (version, name, applied_at, checksum)
                VALUES (?, ?, ?, ?)
                """,
                (ver, name, datetime.datetime.now(datetime.UTC).isoformat(),
                 sha256(script.replace("\r\n", "\n").encode("utf-8")).hexdigest()),
            )
            set_user_version(conn, ver)
            applied_count += 1

    return applied_count
