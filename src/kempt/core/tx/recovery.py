"""Crash recovery: reconciles journal rows left PREPARED by an interrupted run (Invariant I3).

Recovery never moves, copies or deletes files. It compares each unfinished row with the
disk and only updates the journal:

    source  destination  -> decision
    yes     no           -> ABORTED    (the move never happened)
    no      yes          -> COMMITTED  only if the destination has the recorded NTFS file id;
                            otherwise CONFLICT (size and mtime do not prove identity)
    yes     yes          -> CONFLICT   (destination occupied by another file)
    no      no           -> DESYNC     (the file was moved or deleted by someone else)

Rows from older versions that used the cross-volume copy protocol (COPYING, COPIED,
VERIFIED, PUBLISHED) are reported as CONFLICT for the user to resolve; their files are
left untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from kempt.core.db.connection import JournalConnection
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import OperationRecord, OpState
from kempt.platform import Platform, get_platform


class RecoveryDecision(StrEnum):
    """Resolution decision taken for an operation during crash recovery."""

    ROLL_FORWARD = "ROLL_FORWARD"
    ROLL_BACK = "ROLL_BACK"
    CONFLICT = "CONFLICT"
    DESYNC = "DESYNC"


@dataclass(frozen=True, slots=True)
class RecoveryAction:
    """Journal update made for a single interrupted operation."""

    op_id: str
    tx_id: str
    from_state: str
    to_state: str
    decision: RecoveryDecision
    details: str


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """Summary of all crash recovery actions."""

    recovered_count: int
    rolled_forward: int
    rolled_back: int
    conflicts: int
    desyncs: int
    actions: list[RecoveryAction]


class CrashRecoveryEngine:
    """Reconciles non-terminal operations with the filesystem on startup."""

    def __init__(
        self,
        repository: JournalRepository | JournalConnection,
        platform_inst: Platform | None = None,
    ) -> None:
        self.repo = JournalRepository(repository) if isinstance(repository, JournalConnection) else repository
        self.platform = platform_inst or get_platform()

    def recover(self) -> RecoveryReport:
        """Reconciles every unfinished operation. Idempotent: a second call finds nothing to do."""
        actions = [self._reconcile_operation(op) for op in self.repo.list_active_operations()]
        decisions = [action.decision for action in actions]
        return RecoveryReport(
            recovered_count=len(actions),
            rolled_forward=decisions.count(RecoveryDecision.ROLL_FORWARD),
            rolled_back=decisions.count(RecoveryDecision.ROLL_BACK),
            conflicts=decisions.count(RecoveryDecision.CONFLICT),
            desyncs=decisions.count(RecoveryDecision.DESYNC),
            actions=actions,
        )

    def _decide(
        self, op: OperationRecord, to_state: OpState, decision: RecoveryDecision, details: str
    ) -> RecoveryAction:
        error = None if to_state == OpState.COMMITTED else f"Crash recovery: {details}"
        self.repo.update_operation_state(op.op_id, to_state, error_msg=error)
        return RecoveryAction(op.op_id, op.tx_id, op.state, to_state.value, decision, details)

    def _reconcile_operation(self, op: OperationRecord) -> RecoveryAction:
        if op.is_cross_volume or op.state != OpState.PREPARED.value:
            return self._decide(
                op, OpState.CONFLICT, RecoveryDecision.CONFLICT,
                "interrupted cross-volume copy from an older version; files left as they are",
            )

        src_exists = self.platform.path_exists(op.src)
        dst_exists = self.platform.path_exists(op.dst)

        if src_exists and not dst_exists:
            return self._decide(op, OpState.ABORTED, RecoveryDecision.ROLL_BACK, "move never started")
        if src_exists and dst_exists:
            return self._decide(op, OpState.CONFLICT, RecoveryDecision.CONFLICT, "destination occupied by another file")
        if not src_exists and not dst_exists:
            return self._decide(op, OpState.DESYNC, RecoveryDecision.DESYNC, "source and destination both absent")

        if op.src_file_id and self._file_id(op.dst) == op.src_file_id:
            return self._decide(op, OpState.COMMITTED, RecoveryDecision.ROLL_FORWARD, "move verified via file id")
        return self._decide(
            op, OpState.CONFLICT, RecoveryDecision.CONFLICT,
            "destination identity cannot be proven to be the moved file",
        )

    def _file_id(self, path: Path) -> str | None:
        try:
            return str(self.platform.get_file_id(path))
        except Exception:
            return None
