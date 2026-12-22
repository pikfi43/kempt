"""Exceptions raised by the transaction engine, rollback and recovery."""

from __future__ import annotations


class TransactionError(Exception):
    """Base exception for all transactional engine and rollback errors."""


class TransactionEngineError(TransactionError):
    """Base exception for transaction engine errors."""


class JournalUpdateError(TransactionEngineError):
    """A file moved but its committed state could not be written."""


class MoveOutcomeUnknownError(JournalUpdateError):
    """The platform did not confirm the rename; reconcile PREPARED before retrying."""


class JournalWriteError(TransactionEngineError):
    """The journal could not record an operation, so no file was touched."""


class DestinationExistsError(TransactionEngineError):
    """Raised when destination file already exists (Invariant I2)."""


class PolicyViolationError(TransactionEngineError):
    """The move would cross a protected location or a link."""


class UnsupportedFilesystemError(TransactionEngineError):
    """The volume has no stable file ids, so the moved file could not be proven later."""


class CrossVolumeMoveError(TransactionEngineError):
    """Moves between volumes are not supported: they would need copy and delete."""


class RollbackCollisionError(TransactionError):
    """Raised when rollback collides or target was modified without relocate flag."""
