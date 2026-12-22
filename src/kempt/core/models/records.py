"""Shared database records and enums for Kempt transactional core.

Invariants:
    I1: Isolated file purges and deletion confinement.
    I2: Non-overwrite atomic moves.
    I3: Multi-phase crash consistency.
    I5: Strict rollback reversibility.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(UTC).isoformat()


class OpState(StrEnum):
    """Lifecycle states of a filesystem operation record.

    State Progression (Cross-Volume):
        PREPARED -> COPYING -> COPIED -> VERIFIED -> PUBLISHED -> COMMITTED
        Failure at any intermediate stage transitions to ABORTED.
    State Progression (Intra-Volume):
        PREPARED -> COMMITTED (or ABORTED on collision/error)
    Rollback:
        COMMITTED -> ROLLED_BACK
    Recovery Out-of-band states:
        CONFLICT, DESYNC, CONFLICT_SRC_CHANGED
    """

    PREPARED = "PREPARED"
    COPYING = "COPYING"
    COPIED = "COPIED"
    VERIFIED = "VERIFIED"
    PUBLISHED = "PUBLISHED"
    COMMITTED = "COMMITTED"
    ABORTED = "ABORTED"
    ROLLED_BACK = "ROLLED_BACK"
    CONFLICT = "CONFLICT"
    DESYNC = "DESYNC"
    CONFLICT_SRC_CHANGED = "CONFLICT_SRC_CHANGED"

    @property
    def is_terminal(self) -> bool:
        """Returns True if the state represents a finalized outcome."""
        return self in (
            OpState.COMMITTED,
            OpState.ABORTED,
            OpState.ROLLED_BACK,
            OpState.CONFLICT,
            OpState.DESYNC,
            OpState.CONFLICT_SRC_CHANGED,
        )

    @property
    def is_active(self) -> bool:
        """Returns True if the operation is in-flight and needs recovery on startup."""
        return not self.is_terminal


class TxStatus(StrEnum):
    """Status of a logical transaction grouping operations."""

    ACTIVE = "active"
    COMMITTED = "committed"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


class RunMode(StrEnum):
    """Execution mode of a Kempt run."""

    AUTO = "auto"
    DRY_RUN = "dry-run"
    MANUAL = "manual"
    SHADOW = "shadow"
    REVIEW = "review"


class RunStatus(StrEnum):
    """Execution status of a Kempt run."""

    RUNNING = "running"
    COMPLETED = "completed"
    ABORTED = "aborted"
    RECOVERED = "recovered"


class RollbackTarget(StrEnum):
    """Scope target for rollback operations."""

    TX = "tx"
    RUN = "run"
    FILE = "file"
    SINCE = "since"


class ReviewTier(StrEnum):
    """Tier for human review queue items."""

    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    DELETION = "DELETION"


class ReviewStatus(StrEnum):
    """Resolution status of review items."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(slots=True)
class RunRecord:
    """Record representing an engine execution run."""

    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    job_name: str = "default"
    mode: str = RunMode.MANUAL.value
    started_at: str = field(default_factory=utc_now_iso)
    finished_at: str | None = None
    status: str = RunStatus.RUNNING.value
    stats_json: str = "{}"
    error_msg: str | None = None
    outcome: str | None = None  # 'stopped', 'interrupted', 'conflict' or 'partial'

    @classmethod
    def from_row(cls, row: Any) -> RunRecord:
        return cls(
            run_id=row["run_id"],
            job_name=row["job_name"],
            mode=row["mode"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            status=row["status"],
            stats_json=row["stats_json"],
            error_msg=row["error_msg"],
            outcome=row["outcome"] if "outcome" in row.keys() else None,  # noqa: SIM118
        )


@dataclass(slots=True)
class TransactionRecord:
    """Record representing a logical transaction grouping operations."""

    tx_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    run_id: str = ""
    status: str = TxStatus.ACTIVE.value
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    @classmethod
    def from_row(cls, row: Any) -> TransactionRecord:
        return cls(
            tx_id=row["tx_id"],
            run_id=row["run_id"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


@dataclass(slots=True)
class OperationRecord:
    """Record representing an individual file move or state transition."""

    op_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    tx_id: str = ""
    run_id: str = ""
    src_path: str = ""
    dst_path: str = ""
    staging_path: str | None = None
    file_size: int = 0
    src_mtime: float = 0.0
    src_file_id: str | None = None
    state: str = OpState.PREPARED.value
    is_cross_volume: bool = False
    hash_blake3: str | None = None
    error_msg: str | None = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    reverses_op_id: str | None = None  # set on a compensating move

    @property
    def src(self) -> Path:
        return Path(self.src_path)

    @property
    def dst(self) -> Path:
        return Path(self.dst_path)

    @property
    def staging(self) -> Path | None:
        return Path(self.staging_path) if self.staging_path else None

    @property
    def op_state(self) -> OpState:
        return OpState(self.state)

    @classmethod
    def from_row(cls, row: Any) -> OperationRecord:
        return cls(
            op_id=row["op_id"],
            tx_id=row["tx_id"],
            run_id=row["run_id"],
            src_path=row["src_path"],
            dst_path=row["dst_path"],
            staging_path=row["staging_path"],
            file_size=int(row["file_size"]),
            src_mtime=float(row["src_mtime"]),
            src_file_id=row["src_file_id"],
            state=row["state"],
            is_cross_volume=bool(row["is_cross_volume"]),
            hash_blake3=row["hash_blake3"],
            error_msg=row["error_msg"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            reverses_op_id=(
                row["reverses_op_id"] if "reverses_op_id" in row.keys() else None  # noqa: SIM118
            ),
        )


@dataclass(slots=True)
class RunItemRecord:
    """One file a run proposed or tried to move."""

    run_id: str
    seq: int
    src_path: str
    dst_path: str | None
    file_size: int = 0
    mtime_ns: int | None = None
    file_id: str | None = None
    rule_id: str = ""
    review_reason: str | None = None
    explanation: str = ""
    l2_profile_id: str | None = None
    status: str = "planned"
    detail: str | None = None

    @classmethod
    def from_row(cls, row: Any) -> RunItemRecord:
        return cls(**{key: row[key] for key in cls.__slots__})


@dataclass(slots=True)
class ReviewItemRecord:
    """Record representing an item submitted to the human review queue."""

    item_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    op_id: str | None = None
    src_path: str = ""
    proposed_dst: str | None = None
    tier: str = ReviewTier.L1.value
    reason: str = ""
    confidence: float | None = None
    status: str = ReviewStatus.PENDING.value
    created_at: str = field(default_factory=utc_now_iso)
    resolved_at: str | None = None

    @classmethod
    def from_row(cls, row: Any) -> ReviewItemRecord:
        return cls(
            item_id=row["item_id"],
            op_id=row["op_id"],
            src_path=row["src_path"],
            proposed_dst=row["proposed_dst"],
            tier=row["tier"],
            reason=row["reason"],
            confidence=float(row["confidence"]) if row["confidence"] is not None else None,
            status=row["status"],
            created_at=row["created_at"],
            resolved_at=row["resolved_at"],
        )


@dataclass(slots=True)
class RollbackLogRecord:
    """Record representing an executed rollback operation."""

    rollback_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    target_type: str = RollbackTarget.TX.value
    target_value: str = ""
    executed_at: str = field(default_factory=utc_now_iso)
    ops_reverted: int = 0
    status: str = "success"
    details_json: str = "[]"

    @classmethod
    def from_row(cls, row: Any) -> RollbackLogRecord:
        return cls(
            rollback_id=row["rollback_id"],
            target_type=row["target_type"],
            target_value=row["target_value"],
            executed_at=row["executed_at"],
            ops_reverted=int(row["ops_reverted"]),
            status=row["status"],
            details_json=row["details_json"],
        )


@dataclass(slots=True)
class QuarantineRecord:
    """Record representing a staged quarantine item during cross-volume moves or project archiving."""

    quarantine_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    op_id: str | None = None
    source_path: str = ""
    quarantine_path: str = ""
    target_copy_path: str = ""
    source_root: str = ""
    file_size: int = 0
    hash_blake3: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    expires_at: str = field(default_factory=utc_now_iso)
    status: str = "active"  # 'active', 'restored', 'purged'

    @classmethod
    def from_row(cls, row: Any) -> QuarantineRecord:
        return cls(
            quarantine_id=row["quarantine_id"],
            op_id=row["op_id"],
            source_path=row["source_path"],
            quarantine_path=row["quarantine_path"],
            target_copy_path=row["target_copy_path"],
            source_root=row["source_root"],
            file_size=int(row["file_size"]),
            hash_blake3=row["hash_blake3"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            status=row["status"],
        )
