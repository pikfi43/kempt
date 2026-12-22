"""Rollback: returns moved files through the same journaled engine that moved them.

Each returned file is a new compensating move (dst -> original place) recorded under a
dedicated ``rb_run_*`` run, so it gets the same PREPARED/COMMITTED protocol, reparse-point
checks and crash recovery as a normal move. Fail-closed rules:

* if the rollback run or transaction cannot be written, nothing is moved;
* a file whose compensating move cannot be journaled is left in place (FAILED);
* a file changed after the move (different NTFS file id, size or mtime) is left in place
  unless ``relocate_modified`` is set;
* an existing file at the original place is never overwritten: the file comes back as
  ``name (restored N).ext``.

Each compensating row points at the row it undoes (``reverses_op_id``), so recovery can
finish the pair after a crash.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kempt.core.db.connection import JournalConnection
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RollbackLogRecord,
    RollbackTarget,
    RunStatus,
    utc_now_iso,
)
from kempt.core.returned import remember_returned
from kempt.core.tx.engine import TransactionEngine
from kempt.core.tx.errors import JournalUpdateError, RollbackCollisionError, TransactionError
from kempt.core.tx.purge import PurgeManager
from kempt.platform import Platform, get_platform
from kempt.platform.base import PlatformFileNotFoundError

__all__ = [
    "OperationRollbackResult",
    "RollbackCollisionError",
    "RollbackManager",
    "RollbackSummary",
    "TransactionError",
]


@dataclass(frozen=True, slots=True)
class OperationRollbackResult:
    """Outcome of rolling back a single operation."""

    op_id: str
    original_src: Path
    original_dst: Path
    restored_to: Path
    status: str  # "ROLLED_BACK", "SKIPPED_NOT_FOUND", "SKIPPED_MODIFIED", "SKIPPED_UNSAFE", "FAILED"
    collision_renamed: bool = False
    warning: str | None = None
    file_returned: bool = False  # the file is back although status is not ROLLED_BACK


@dataclass(frozen=True, slots=True)
class RollbackSummary:
    """Summary of multi-level rollback execution."""

    scope: str
    target_value: str
    total_operations: int
    reverted_count: int
    skipped_count: int
    results: list[OperationRollbackResult] = field(default_factory=list)


class RollbackManager:
    """Reverts committed moves in reverse chronological order (LIFO)."""

    def __init__(
        self,
        repository: JournalRepository | JournalConnection,
        platform_inst: Platform | None = None,
    ) -> None:
        self.repo = JournalRepository(repository) if isinstance(repository, JournalConnection) else repository
        self.platform = platform_inst or get_platform()
        self.engine = TransactionEngine(repository=self.repo, platform_inst=self.platform)
        self.purge_manager = PurgeManager(platform_inst=self.platform)

    def rollback(
        self,
        scope: str | RollbackTarget,
        target_value: str,
        relocate_modified: bool = False,
        only_op_id: str | None = None,
    ) -> RollbackSummary:
        """Returns the files of the given scope. Journal failures before a move abort it."""
        scope_str = scope.value if isinstance(scope, RollbackTarget) else scope
        ops = self._fetch_operations_to_rollback(scope_str, target_value)
        if only_op_id is not None:
            ops = [op for op in ops if op.op_id == only_op_id]

        if not ops:
            return RollbackSummary(
                scope=scope_str, target_value=target_value, total_operations=0,
                reverted_count=0, skipped_count=0, results=[],
            )

        # Fail-closed: without a rollback run and transaction there is nowhere to record intent.
        run = self.engine.begin_run(
            job_name=f"rollback_{scope_str}", acquire_mutex=False, run_id=f"rb_run_{uuid.uuid4().hex[:12]}"
        )
        tx = self.engine.begin_transaction(run.run_id)

        results: list[OperationRollbackResult] = []
        interrupted = False
        for index, op in enumerate(ops):
            try:
                result = self._rollback_single_op(op, relocate_modified, tx.tx_id, run.run_id)
            except JournalUpdateError as exc:
                # A compensating move may already have reached disk: stop the LIFO chain, but
                # still report what was returned so those files are not sorted again.
                interrupted = True
                results.append(self._result(op, op.dst, "FAILED", warning=str(exc)))
                results.extend(
                    self._result(rest, rest.dst, "FAILED", warning="Not attempted: recovery is needed first")
                    for rest in ops[index + 1 :]
                )
                break
            except Exception as exc:
                result = self._result(op, op.dst, "FAILED", warning=f"{type(exc).__name__}: {exc}")
            results.append(result)

        reverted = sum(r.status == "ROLLED_BACK" for r in results)
        skipped = len(results) - reverted
        status_str = "success" if skipped == 0 else ("partial" if reverted else "failed")

        # Errors here propagate: the moves are already journaled, but the caller must know
        # that the run summary is incomplete.
        try:
            if skipped:
                self.engine.abort_transaction(tx.tx_id)
            else:
                self.engine.commit_transaction(tx.tx_id)
            self.engine.finish_run(run.run_id, RunStatus.COMPLETED if not skipped else RunStatus.ABORTED)
            self.repo.create_rollback_log(
                RollbackLogRecord(
                    target_type=scope_str,
                    target_value=target_value,
                    executed_at=utc_now_iso(),
                    ops_reverted=reverted,
                    status=status_str,
                    details_json=json.dumps([self._detail(r) for r in results]),
                )
            )
        except Exception:
            if not interrupted:
                raise
        return RollbackSummary(
            scope=scope_str,
            target_value=target_value,
            total_operations=len(ops),
            reverted_count=reverted,
            skipped_count=skipped,
            results=results,
        )

    def _fetch_operations_to_rollback(self, scope: str, target_value: str) -> list[OperationRecord]:
        if scope == RollbackTarget.TX.value:
            return self.repo.list_committed_operations_for_rollback_tx(target_value)
        if scope == RollbackTarget.RUN.value:
            return self.repo.list_committed_operations_for_rollback_run(target_value)
        if scope == RollbackTarget.FILE.value:
            return self.repo.list_committed_operations_for_rollback_file(target_value)
        if scope == RollbackTarget.SINCE.value:
            return self.repo.list_committed_operations_since(target_value)
        raise ValueError(f"Unsupported rollback scope: {scope}")

    def _rollback_single_op(
        self,
        op: OperationRecord,
        relocate_modified: bool,
        rb_tx_id: str,
        rb_run_id: str,
    ) -> OperationRollbackResult:
        src, dst = op.src, op.dst

        if op.is_cross_volume:
            return self._result(
                op, dst, "SKIPPED_UNSAFE",
                warning="Cross-volume move from an older version; return this file manually",
            )
        if not self.platform.path_exists(dst):
            return self._result(op, src, "SKIPPED_NOT_FOUND", warning="Destination file does not exist on disk")

        current_id = self._current_id(dst)
        if not relocate_modified and self._is_modified(op, current_id):
            return self._result(
                op, dst, "SKIPPED_MODIFIED",
                warning="Destination is not provably the moved file, unchanged; skipping without relocate_modified",
            )

        target = src
        collision_renamed = False
        if self.platform.path_exists(target):
            target = self._generate_restored_name(src)
            collision_renamed = True

        # Same protocol as a forward move: PREPARED row first, then the move, then COMMITTED.
        compensation = self.engine.execute_move(
            dst, target, rb_tx_id, rb_run_id, expected_file_id=current_id, reverses_op_id=op.op_id
        )
        # The original row and the "returned" mark are written together. If this fails after the
        # move, recovery applies both from the committed compensating row.
        try:
            with self.repo.conn.transaction():
                self.repo.update_operation_state(op.op_id, OpState.ROLLED_BACK)
                remember_returned(self.repo.conn, self.platform, compensation)
        except Exception as exc:
            return self._result(
                op, target, "FAILED", collision_renamed=collision_renamed, file_returned=True,
                warning=f"File restored; original journal not updated: {type(exc).__name__}: {exc}",
            )

        try:
            self.purge_manager.purge_empty_directory(dst.parent, confirmed=True)
        except OSError:
            pass  # an emptied category folder that stays behind is harmless
        return self._result(op, target, "ROLLED_BACK", collision_renamed=collision_renamed)

    def _current_id(self, path: Path) -> str | None:
        try:
            return str(self.platform.get_file_id(path))
        except Exception:
            return None

    def _is_modified(self, op: OperationRecord, current_id: str | None) -> bool:
        """True unless the file at dst is provably the one that was moved, unchanged.

        A missing id on either side proves nothing, so it counts as modified.
        """
        if not op.src_file_id or current_id != op.src_file_id:
            return True
        try:
            stat = self.platform.stat_file(op.dst)
        except PlatformFileNotFoundError:
            return True
        return stat.size != op.file_size or stat.mtime != op.src_mtime

    def _generate_restored_name(self, original_src: Path) -> Path:
        """Generates 'name (restored 1).ext' avoiding collisions (Invariant I2)."""
        i = 1
        while True:
            candidate = original_src.parent / f"{original_src.stem} (restored {i}){original_src.suffix}"
            if not self.platform.path_exists(candidate):
                return candidate
            i += 1

    @staticmethod
    def _result(
        op: OperationRecord,
        restored_to: Path,
        status: str,
        *,
        collision_renamed: bool = False,
        warning: str | None = None,
        file_returned: bool = False,
    ) -> OperationRollbackResult:
        return OperationRollbackResult(
            op_id=op.op_id,
            original_src=op.src,
            original_dst=op.dst,
            restored_to=restored_to,
            status=status,
            collision_renamed=collision_renamed,
            warning=warning,
            file_returned=file_returned,
        )

    @staticmethod
    def _detail(result: OperationRollbackResult) -> dict[str, Any]:
        return {
            "op_id": result.op_id,
            "src": str(result.original_src),
            "dst": str(result.original_dst),
            "restored_to": str(result.restored_to),
            "status": result.status,
            "collision_renamed": result.collision_renamed,
            "warning": result.warning,
        }
