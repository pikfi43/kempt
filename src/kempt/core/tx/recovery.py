"""Crash recovery: brings the journal back in line with the disk (Invariant I3).

Recovery never moves, copies or deletes files. The caller must hold the runner mutex, so no
other writer is active. It works in three steps and a second call changes nothing:

1. Every unfinished move is compared with the disk:

       source  destination  -> decision
       yes     no           -> ABORTED    (the move never happened)
       no      yes          -> COMMITTED  only if the destination has the recorded NTFS file id;
                                otherwise CONFLICT (size and mtime do not prove identity)
       yes     yes          -> CONFLICT   (destination occupied by another file)
       no      no           -> DESYNC     (the file was moved or deleted by someone else)

   Rows from older versions that used the cross-volume copy protocol (COPYING, COPIED,
   VERIFIED, PUBLISHED) are reported as CONFLICT for the user to resolve.

2. A committed compensating move (rollback or return) marks the move it undid as
   ROLLED_BACK and remembers the returned file, so the next cleanup leaves it in place.

3. Runs and transactions abandoned by a dead process are closed, and every file they were
   going to move gets its own result.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from kempt.core.db.connection import JournalConnection
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import OperationRecord, OpState, RunStatus, TxStatus, utc_now_iso
from kempt.core.returned import remember_returned
from kempt.platform import Platform, get_platform

CONFLICT_STATES = (OpState.CONFLICT.value, OpState.DESYNC.value, OpState.CONFLICT_SRC_CHANGED.value)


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
    compensations: int = 0
    runs_closed: list[str] = field(default_factory=list)


class CrashRecoveryEngine:
    """Reconciles non-terminal operations, compensations and abandoned runs."""

    def __init__(
        self,
        repository: JournalRepository | JournalConnection,
        platform_inst: Platform | None = None,
    ) -> None:
        self.repo = JournalRepository(repository) if isinstance(repository, JournalConnection) else repository
        self.platform = platform_inst or get_platform()

    def recover(self) -> RecoveryReport:
        """Reconciles everything an interrupted process left behind. Idempotent."""
        actions = [self._reconcile_operation(op) for op in self.repo.list_active_operations()]
        compensations = self._apply_compensations()
        runs_closed = self._close_abandoned_runs()
        self.finish_items()
        decisions = [action.decision for action in actions]
        return RecoveryReport(
            recovered_count=len(actions),
            rolled_forward=decisions.count(RecoveryDecision.ROLL_FORWARD),
            rolled_back=decisions.count(RecoveryDecision.ROLL_BACK),
            conflicts=decisions.count(RecoveryDecision.CONFLICT),
            desyncs=decisions.count(RecoveryDecision.DESYNC),
            actions=actions,
            compensations=compensations,
            runs_closed=runs_closed,
        )

    def _decide(
        self, op: OperationRecord, to_state: OpState, decision: RecoveryDecision, details: str
    ) -> RecoveryAction:
        error = None if to_state == OpState.COMMITTED else f"Crash recovery: {details}"
        self.repo.update_operation_state(op.op_id, to_state, error_msg=error)
        if to_state.value in CONFLICT_STATES:
            self.repo.conn.execute(
                "UPDATE runs SET outcome = 'conflict' WHERE run_id = ?", (op.run_id,)
            )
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

    def _apply_compensations(self) -> int:
        rows = self.repo.conn.fetchall(
            """SELECT c.op_id AS comp, o.op_id AS original
               FROM operations c JOIN operations o ON o.op_id = c.reverses_op_id
               WHERE c.state = 'COMMITTED' AND o.state = 'COMMITTED'
               ORDER BY c.created_at"""
        )
        for row in rows:
            compensation = self.repo.get_operation(row["comp"])
            if compensation is None:
                continue
            with self.repo.conn.transaction():
                self.repo.update_operation_state(row["original"], OpState.ROLLED_BACK)
                remember_returned(self.repo.conn, self.platform, compensation)
        return len(rows)

    def _close_abandoned_runs(self) -> list[str]:
        """Runs still marked running belong to a process that is gone: we hold the mutex."""
        runs = self.repo.conn.fetchall(
            "SELECT run_id, stats_json FROM runs WHERE status = ?", (RunStatus.RUNNING.value,)
        )
        for run in runs:
            run_id = run["run_id"]
            states = [
                row["state"] for row in self.repo.conn.fetchall(
                    "SELECT state FROM operations WHERE run_id = ?", (run_id,)
                )
            ]
            conflicts = any(state in CONFLICT_STATES for state in states)
            moved = sum(state in (OpState.COMMITTED.value, OpState.ROLLED_BACK.value) for state in states)
            try:
                stats = json.loads(run["stats_json"] or "{}")
            except ValueError:
                stats = {}
            stats["moves"] = moved
            with self.repo.conn.transaction():
                self.finish_items(run_id)
                self.repo.conn.execute(
                    """UPDATE runs SET status = ?, finished_at = COALESCE(finished_at, ?),
                           stats_json = ?, outcome = ? WHERE run_id = ?""",
                    (
                        RunStatus.RECOVERED.value, utc_now_iso(), json.dumps(stats),
                        "conflict" if conflicts else "interrupted", run_id,
                    ),
                )
                self.repo.conn.execute(
                    "UPDATE transactions SET status = ?, updated_at = ? WHERE run_id = ? AND status = ?",
                    (
                        TxStatus.FAILED.value if conflicts else TxStatus.COMMITTED.value,
                        utc_now_iso(), run_id, TxStatus.ACTIVE.value,
                    ),
                )
        return [run["run_id"] for run in runs]

    def finish_items(self, run_id: str | None = None) -> None:
        """Gives every item still 'planned' its real result, read from the operation log.

        Without ``run_id`` this covers all runs that are no longer running.
        """
        rows = self.repo.conn.fetchall(
            """SELECT i.run_id, i.seq, i.status, i.src_path,
                      (SELECT o.state FROM operations o
                       WHERE o.run_id = i.run_id AND o.src_path = i.src_path
                       ORDER BY o.created_at DESC LIMIT 1) AS state
               FROM run_items i JOIN runs r USING (run_id)
               WHERE i.status IN ('planned', 'recycling')
                 AND (i.run_id = ? OR (? IS NULL AND r.status != 'running'))""",
            (run_id, run_id),
        )
        for row in rows:
            if row["state"] is not None and not OpState(row["state"]).is_terminal:
                continue  # the move is unsettled: the next recovery decides it
            if row["status"] == "recycling":
                # The Recycle Bin call has no journal of its own: report what the disk shows.
                gone = not self.platform.path_exists(Path(row["src_path"]))
                status, detail = ("recycled", "unconfirmed") if gone else ("failed", None)
            else:
                status, detail = {
                    OpState.COMMITTED.value: ("moved", None),
                    OpState.ROLLED_BACK.value: ("moved", None),
                    OpState.ABORTED.value: ("failed", None),
                    OpState.CONFLICT.value: ("conflict", None),
                    OpState.DESYNC.value: ("conflict", None),
                    OpState.CONFLICT_SRC_CHANGED.value: ("conflict", None),
                    None: ("cancelled", None),
                }.get(row["state"], ("conflict", None))
            try:
                self.repo.set_run_item(row["run_id"], row["seq"], status, detail)
            except Exception as exc:  # one odd row must not block recovery of the rest
                logging.getLogger(__name__).warning("Item result not stored: %s", type(exc).__name__)

    def _file_id(self, path: Path) -> str | None:
        try:
            return str(self.platform.get_file_id(path))
        except Exception:
            return None
