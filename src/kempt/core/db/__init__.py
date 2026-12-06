"""Database connectors, SQLite WAL management, and repositories."""

from kempt.core.db.connection import (
    ConnectionConfig,
    DatabaseError,
    DatabaseLockedError,
    JournalConnection,
    ReadOnlyViolationError,
    get_default_journal_path,
    open_journal,
)
from kempt.core.db.repository import JournalRepository
from kempt.core.db.schema import (
    CURRENT_SCHEMA_VERSION,
    apply_migrations,
    get_current_user_version,
    set_user_version,
)

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "ConnectionConfig",
    "DatabaseError",
    "DatabaseLockedError",
    "JournalConnection",
    "JournalRepository",
    "ReadOnlyViolationError",
    "apply_migrations",
    "get_current_user_version",
    "get_default_journal_path",
    "open_journal",
    "set_user_version",
]
