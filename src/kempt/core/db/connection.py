"""SQLite WAL connection manager and transaction engine for Kempt journal.db.

Enforces Invariant I3 (Crash Consistency), Invariant I10 (Single Writer Mutex),
and ADR-002/ADR-003 (Read-Only GUI / Safe SQLite WAL pragmas).
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_BUSY_TIMEOUT_MS = 5000
# FULL: the journal row describing a move must survive a power cut that happens right after
# MoveFileEx, otherwise the file would be moved with no record to roll back from.
DEFAULT_SYNCHRONOUS = "FULL"


class DatabaseError(Exception):
    """Base exception for Kempt database operations."""


class DatabaseLockedError(DatabaseError):
    """Raised when SQLite busy_timeout expires due to lock contention."""


class ReadOnlyViolationError(DatabaseError):
    """Raised when a write is attempted on a read-only database connection."""


@dataclass(frozen=True, slots=True)
class ConnectionConfig:
    """Configuration options for SQLite connection factory."""

    db_path: Path
    read_only: bool = False
    synchronous: str = DEFAULT_SYNCHRONOUS  # "NORMAL" or "FULL"
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS
    auto_migrate: bool = True


class JournalConnection:
    """Thread-confined wrapper around sqlite3.Connection with transaction management."""

    def __init__(self, raw_conn: sqlite3.Connection, config: ConnectionConfig) -> None:
        self._raw_conn = raw_conn
        self._config = config
        self._savepoint_depth = 0
        self._lock = threading.RLock()
        self._closed = False

    @property
    def raw(self) -> sqlite3.Connection:
        """Access underlying sqlite3.Connection."""
        if self._closed:
            raise DatabaseError("Attempted to access closed database connection.")
        return self._raw_conn

    @property
    def is_read_only(self) -> bool:
        return self._config.read_only

    @property
    def in_transaction(self) -> bool:
        return bool(self._raw_conn.in_transaction or self._savepoint_depth > 0)

    def cursor(self) -> sqlite3.Cursor:
        """Returns a cursor from the underlying connection."""
        return self.raw.cursor()

    def execute(
        self, sql: str, parameters: Sequence[Any] | dict[str, Any] = ()
    ) -> sqlite3.Cursor:
        """Executes a single SQL statement."""
        with self._lock:
            try:
                return self.raw.execute(sql, parameters)
            except sqlite3.OperationalError as e:
                err_msg = str(e).lower()
                if "locked" in err_msg or "busy" in err_msg:
                    raise DatabaseLockedError(
                        f"Database locked while executing: {sql[:60]}... ({e})"
                    ) from e
                if "readonly" in err_msg:
                    raise ReadOnlyViolationError(
                        f"Write attempted on read-only connection: {e}"
                    ) from e
                raise

    def executemany(
        self, sql: str, seq_of_parameters: Sequence[Sequence[Any] | dict[str, Any]]
    ) -> sqlite3.Cursor:
        """Executes a SQL statement against multiple parameter tuples."""
        with self._lock:
            try:
                return self.raw.executemany(sql, seq_of_parameters)
            except sqlite3.OperationalError as e:
                err_msg = str(e).lower()
                if "locked" in err_msg or "busy" in err_msg:
                    raise DatabaseLockedError(
                        f"Database locked during executemany: {e}"
                    ) from e
                if "readonly" in err_msg:
                    raise ReadOnlyViolationError(
                        f"Write attempted on read-only connection: {e}"
                    ) from e
                raise

    def executescript(self, sql_script: str) -> sqlite3.Cursor:
        """Executes multiple SQL statements separated by semicolons."""
        with self._lock:
            try:
                if self.in_transaction:
                    raise DatabaseError("executescript cannot preserve an active transaction")
                return self.raw.executescript(sql_script)
            except sqlite3.OperationalError as e:
                err_msg = str(e).lower()
                if "locked" in err_msg or "busy" in err_msg:
                    raise DatabaseLockedError(
                        f"Database locked during script: {e}"
                    ) from e
                if "readonly" in err_msg:
                    raise ReadOnlyViolationError(
                        f"Write attempted on read-only connection: {e}"
                    ) from e
                raise

    def fetchone(
        self, sql: str, parameters: Sequence[Any] | dict[str, Any] = ()
    ) -> sqlite3.Row | None:
        """Executes a query and returns a single row."""
        row: sqlite3.Row | None = self.execute(sql, parameters).fetchone()
        return row

    def fetchall(
        self, sql: str, parameters: Sequence[Any] | dict[str, Any] = ()
    ) -> list[sqlite3.Row]:
        """Executes a query and returns all matching rows."""
        cur = self.execute(sql, parameters)
        return cur.fetchall()

    @contextmanager
    def transaction(self, mode: str = "IMMEDIATE") -> Generator[JournalConnection, None, None]:
        """Context manager for ACID transactions with automatic savepoint nesting.

        Args:
            mode: Transaction mode ('IMMEDIATE', 'EXCLUSIVE', or 'DEFERRED').
                  'IMMEDIATE' is default and required to prevent lock upgrade deadlocks.
        """
        if self._config.read_only:
            raise ReadOnlyViolationError("Cannot start write transaction on read-only connection.")

        with self._lock:
            if self._savepoint_depth == 0 and not self.raw.in_transaction:
                self.execute(f"BEGIN {mode}")
                self._savepoint_depth = 1
                try:
                    yield self
                    if self.raw.in_transaction:
                        self.execute("COMMIT")
                except BaseException:
                    with contextlib.suppress(Exception):
                        if self.raw.in_transaction:
                            self.execute("ROLLBACK")
                    raise
                finally:
                    self._savepoint_depth = 0
            else:
                # Nested transaction -> Use Savepoint
                sp_name = f"sp_{self._savepoint_depth}"
                self.execute(f"SAVEPOINT {sp_name}")
                self._savepoint_depth += 1
                try:
                    yield self
                    self.execute(f"RELEASE SAVEPOINT {sp_name}")
                except BaseException:
                    with contextlib.suppress(Exception):
                        self.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                        self.execute(f"RELEASE SAVEPOINT {sp_name}")
                    raise
                finally:
                    self._savepoint_depth -= 1

    def close(self) -> None:
        """Closes connection and releases all OS file handles."""
        with self._lock:
            if not self._closed:
                try:
                    self._raw_conn.close()
                finally:
                    self._closed = True

    def __enter__(self) -> JournalConnection:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def get_default_journal_path() -> Path:
    """Returns standard path to journal.db in Kempt app data."""
    app_data = os.environ.get("KEMPT_DATA_DIR")
    if app_data:
        base = Path(app_data)
    else:
        win_appdata = os.environ.get("APPDATA")
        base = Path(win_appdata) / "Kempt" if win_appdata else Path.home() / ".kempt"
    return base / "store" / "journal.db"


def open_journal(
    db_path: Path | str | None = None,
    read_only: bool = False,
    synchronous: str = DEFAULT_SYNCHRONOUS,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    auto_migrate: bool = True,
) -> JournalConnection:
    """Factory creating configured JournalConnection with required WAL pragmas.

    Args:
        db_path: Target database path. If None, uses default APPDATA location.
        read_only: If True, opens connection with URI ?mode=ro and PRAGMA query_only=ON.
        synchronous: 'FULL' (default, power-loss safe) or 'NORMAL' (crash-safe only).
        busy_timeout_ms: Lock wait timeout in milliseconds (default 5000).
        auto_migrate: If True and not read_only, applies pending schema migrations.
    """
    path = Path(db_path) if db_path is not None else get_default_journal_path()

    if read_only:
        if not path.exists():
            raise FileNotFoundError(f"Cannot open read-only database; file does not exist: {path}")
        uri_path = path.resolve().as_uri() + "?mode=ro"
        raw_conn = sqlite3.connect(
            uri_path,
            uri=True,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        raw_conn.row_factory = sqlite3.Row
        raw_conn.execute("PRAGMA query_only = ON;")
        raw_conn.execute(f"PRAGMA busy_timeout = {busy_timeout_ms};")
        raw_conn.execute("PRAGMA foreign_keys = ON;")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        raw_conn = sqlite3.connect(
            str(path.resolve()),
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,  # Driver-level autocommit for explicit manual transactions
            check_same_thread=False,
        )
        raw_conn.row_factory = sqlite3.Row
        raw_conn.execute("PRAGMA journal_mode = WAL;")
        raw_conn.execute(f"PRAGMA synchronous = {synchronous};")
        raw_conn.execute(f"PRAGMA busy_timeout = {busy_timeout_ms};")
        raw_conn.execute("PRAGMA foreign_keys = ON;")
        raw_conn.execute("PRAGMA temp_store = MEMORY;")

    cfg = ConnectionConfig(
        db_path=path,
        read_only=read_only,
        synchronous=synchronous,
        busy_timeout_ms=busy_timeout_ms,
        auto_migrate=auto_migrate,
    )
    conn = JournalConnection(raw_conn, cfg)

    if auto_migrate and not read_only:
        from kempt.core.db.schema import apply_migrations

        try:
            apply_migrations(conn)
        except BaseException:
            conn.close()
            raise

    return conn
