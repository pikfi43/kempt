"""Multi-Level Transactional Rollback Subsystem (Spec §8.4/§8.5, Invariants I2, I5).

Reverts committed file moves in strict reverse chronological order (LIFO).
"""

from __future__ import annotations

import contextlib
import json
import stat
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
    RunRecord,
    RunStatus,
    TransactionRecord,
    TxStatus,
    utc_now_iso,
)
from kempt.core.tx.purge import PurgeManager
from kempt.core.utils.hashing import hash_bytes_blake3, hash_file_blake3
from kempt.platform import Platform, get_platform


class TransactionError(Exception):
    """Base exception for all transactional engine and rollback errors."""


class RollbackCollisionError(TransactionError):
    """Raised when rollback collides or target was modified without relocate flag."""


@dataclass(frozen=True, slots=True)
class OperationRollbackResult:
    """Outcome of rolling back a single operation."""

    op_id: str
    original_src: Path
    original_dst: Path
    restored_to: Path
    status: str  # "ROLLED_BACK", "SKIPPED_NOT_FOUND", "SKIPPED_MODIFIED", "FAILED"
    collision_renamed: bool = False
    warning: str | None = None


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
    """Reverts committed file moves in reverse chronological order (LIFO)."""

    def __init__(
        self,
        repository: JournalRepository | JournalConnection | Any,
        platform_inst: Platform | None = None,
    ) -> None:
        if isinstance(repository, JournalConnection):
            self.conn = repository
            self.repo = JournalRepository(repository)
        elif isinstance(repository, JournalRepository):
            self.repo = repository
            self.conn = repository.conn
        else:
            self.repo = repository
            self.conn = getattr(repository, "conn", None)

        self.platform = platform_inst or get_platform()
        # Invariant I1: All deletions strictly confined through PurgeManager
        self.purge_manager = PurgeManager(platform_inst=self.platform)

    def rollback(
        self,
        scope: str | RollbackTarget,
        target_value: str,
        relocate_modified: bool = False,
    ) -> RollbackSummary:
        """Executes rollback for the specified target scope."""
        scope_str = scope.value if isinstance(scope, RollbackTarget) else scope
        ops = self._fetch_operations_to_rollback(scope_str, target_value)

        results: list[OperationRollbackResult] = []
        reverted = 0
        skipped = 0

        # Log rollback run and transaction in journal
        rb_run_id = f"rb_run_{uuid.uuid4().hex[:12]}"
        rb_tx_id = f"rb_tx_{uuid.uuid4().hex[:12]}"
        with contextlib.suppress(Exception):
            self.repo.create_run(
                RunRecord(
                    run_id=rb_run_id,
                    job_name=f"rollback_{scope_str}",
                    status=RunStatus.RUNNING.value,
                )
            )
            self.repo.create_transaction(
                TransactionRecord(
                    tx_id=rb_tx_id,
                    run_id=rb_run_id,
                    status=TxStatus.ACTIVE.value,
                )
            )

        # Process in strict LIFO order
        for op in ops:
            # One locked or vanished file must not stop the rest of the rollback.
            try:
                res = self._rollback_single_op(
                    op,
                    relocate_modified=relocate_modified,
                    rb_tx_id=rb_tx_id,
                    rb_run_id=rb_run_id,
                )
            except Exception as exc:
                res = OperationRollbackResult(
                    op_id=op.op_id,
                    original_src=op.src,
                    original_dst=op.dst,
                    restored_to=op.dst,
                    status="FAILED",
                    warning=f"{type(exc).__name__}: {exc}",
                )
            results.append(res)
            if res.status == "ROLLED_BACK":
                reverted += 1
            else:
                skipped += 1

        status_str = "success" if skipped == 0 else ("partial" if reverted > 0 else "failed")
        details = [
            {
                "op_id": r.op_id,
                "src": str(r.original_src),
                "dst": str(r.original_dst),
                "restored_to": str(r.restored_to),
                "status": r.status,
                "collision_renamed": r.collision_renamed,
                "warning": r.warning,
            }
            for r in results
        ]

        with contextlib.suppress(Exception):
            self.repo.update_transaction_status(
                rb_tx_id,
                TxStatus.COMMITTED if status_str == "success" else TxStatus.FAILED,
            )
            self.repo.update_run(
                rb_run_id,
                status=RunStatus.COMPLETED if status_str == "success" else RunStatus.ABORTED,
                finished_at=utc_now_iso(),
            )

        log_rec = RollbackLogRecord(
            target_type=scope_str,
            target_value=target_value,
            executed_at=utc_now_iso(),
            ops_reverted=reverted,
            status=status_str,
            details_json=json.dumps(details),
        )
        self.repo.create_rollback_log(log_rec)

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
        relocate_modified: bool = False,
        rb_tx_id: str | None = None,
        rb_run_id: str | None = None,
    ) -> OperationRollbackResult:
        op_id = op.op_id
        src = op.src
        dst = op.dst
        expected_hash = op.hash_blake3
        is_cross = op.is_cross_volume

        # 1. Inspect current state at dst
        if not self._path_exists(dst):
            return OperationRollbackResult(
                op_id=op_id,
                original_src=src,
                original_dst=dst,
                restored_to=src,
                status="SKIPPED_NOT_FOUND",
                collision_renamed=False,
                warning="Destination file does not exist on disk",
            )

        if not hasattr(self.platform, "nodes"):
            try:
                for path in (dst, *dst.parents, *src.parents):
                    if not path.exists():
                        continue
                    info = path.lstat()
                    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        raise OSError(f"Путь является ссылкой: {path}")
            except OSError as exc:
                return OperationRollbackResult(
                    op_id=op_id, original_src=src, original_dst=dst, restored_to=dst,
                    status="SKIPPED_UNSAFE", warning=str(exc),
                )

        # Verify the recorded identity as well as content metadata before moving back.
        is_modified = False
        if expected_hash:
            current_hash = self._compute_hash(dst)
            is_modified = not current_hash or current_hash.lower() != expected_hash.lower()
        elif not is_cross and not hasattr(self.platform, "nodes"):
            try:
                info = dst.stat()
                is_modified = info.st_size != op.file_size or info.st_mtime != op.src_mtime
                if op.src_file_id:
                    is_modified |= str(self.platform.get_file_id(dst)) != op.src_file_id
            except (OSError, ValueError):
                is_modified = True
        if is_modified and not relocate_modified:
            return OperationRollbackResult(
                op_id=op_id,
                original_src=src,
                original_dst=dst,
                restored_to=dst,
                status="SKIPPED_MODIFIED",
                collision_renamed=False,
                warning="Destination was modified by user post-move; skipping without relocate_modified",
            )

        # 3. Collision Resolution at Original Source (Invariant I2: Never overwrite!)
        target_restore_path = src
        collision_renamed = False
        if self._path_exists(target_restore_path):
            target_restore_path = self._generate_restored_name(src)
            collision_renamed = True

        if not hasattr(self.platform, "nodes"):
            target_restore_path.parent.mkdir(parents=True, exist_ok=True)

        # Record journal rollback operation if transaction provided
        rb_op: OperationRecord | None = None
        if rb_tx_id and rb_run_id:
            rb_op = OperationRecord(
                tx_id=rb_tx_id,
                run_id=rb_run_id,
                src_path=str(dst),
                dst_path=str(target_restore_path),
                file_size=op.file_size,
                src_mtime=op.src_mtime,
                state=OpState.PREPARED.value,
                is_cross_volume=is_cross,
            )
            with contextlib.suppress(Exception):
                self.repo.create_operation(rb_op)

        # 4. Perform Reversal Move
        try:
            quarantine_path = src.parent / ".kempt_quarantine" / op.run_id / f"{op.op_id}_{src.name}"
            if is_cross and self._path_exists(quarantine_path) and not is_modified:
                # Fast rollback: destination unmodified, quarantine file is already on source volume! Atomic intra-volume move!
                self.platform.move_file_atomic(quarantine_path, target_restore_path)
                # Remove dst copy via PurgeManager
                with contextlib.suppress(Exception):
                    self.purge_manager.purge_file(dst, confirmed=True)
            elif is_cross and is_modified and relocate_modified:
                # User modified dst: MUST relocate user-modified dst back to source volume!
                # NEVER purge user-modified files without relocating them; leave old snapshot in quarantine!
                self.platform.copy_file(dst, target_restore_path, overwrite=False)
                with contextlib.suppress(Exception):
                    self.purge_manager.purge_file(dst, confirmed=True)
            else:
                # Move file back from dst to target_restore_path
                if self.platform.is_same_volume(dst, target_restore_path):
                    self.platform.move_file_atomic(dst, target_restore_path)
                else:
                    self.platform.copy_file(dst, target_restore_path, overwrite=False)
                    with contextlib.suppress(Exception):
                        self.purge_manager.purge_file(dst, confirmed=True)

            # 5. Update DB State to ROLLED_BACK
            self.repo.update_operation_state(op_id, OpState.ROLLED_BACK)
            if rb_op:
                with contextlib.suppress(Exception):
                    self.repo.update_operation_state(rb_op.op_id, OpState.COMMITTED)

            # 6. Spec §8.5: Clean up created destination directory only if empty and non-recursively
            with contextlib.suppress(Exception):
                self.purge_manager.purge_empty_directory(dst.parent, confirmed=True)

            return OperationRollbackResult(
                op_id=op_id,
                original_src=src,
                original_dst=dst,
                restored_to=target_restore_path,
                status="ROLLED_BACK",
                collision_renamed=collision_renamed,
            )
        except Exception as exc:
            if rb_op:
                with contextlib.suppress(Exception):
                    self.repo.update_operation_state(rb_op.op_id, OpState.ABORTED, error_msg=str(exc))
            raise

    def _generate_restored_name(self, original_src: Path) -> Path:
        """Generates 'name (restored 1).ext' avoiding collisions (Invariant I2)."""
        parent = original_src.parent
        stem = original_src.stem
        suffix = original_src.suffix
        i = 1
        while True:
            candidate = parent / f"{stem} (restored {i}){suffix}"
            if not self._path_exists(candidate):
                return candidate
            i += 1

    def _path_exists(self, path: Path | str | None) -> bool:
        if path is None:
            return False
        p = Path(path)
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(p)
            return k in self.platform.nodes
        return p.exists()

    def _compute_hash(self, path: Path | str) -> str:
        p = Path(path)
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(p)
            node = self.platform.nodes.get(k)
            if not node:
                return ""
            return hash_bytes_blake3(node.content)
        try:
            return hash_file_blake3(p)
        except Exception:
            return ""
