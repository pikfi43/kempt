"""Transaction Engine and File Movement Subsystem for Kempt (Milestone M2).

Enforces:
    I1: Isolated file purges and deletion confinement.
    I2: Non-overwrite moves (MoveFileExW without replace; CREATE_NEW staging).
    I3: Cross-volume quarantine isolation & crash-consistent 6-state progression.
    I4: Bounded destination verification.
    I10: Single-writer mutex protection.
    I11: Reparse point omission.
    I12: In-use and cloud placeholder exclusion.
"""

from __future__ import annotations

import contextlib
import os
import uuid
from pathlib import Path
from typing import Any

from kempt.core.db.connection import JournalConnection
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RunMode,
    RunRecord,
    RunStatus,
    TransactionRecord,
    TxStatus,
    utc_now_iso,
)
from kempt.core.tx.purge import PurgeManager
from kempt.core.tx.rollback import TransactionError
from kempt.core.utils.hashing import get_hasher, hash_bytes_blake3, hash_file_blake3
from kempt.platform import Platform, get_platform
from kempt.platform.base import (
    CloudPlaceholderError,
    MutexLock,
    PlatformFileNotFoundError,
    ReparsePointError,
    SharingViolationError,
)

BUFFER_SIZE_64K = 65536
DISK_SAFETY_MARGIN_BYTES = 50 * 1024 * 1024  # 50 MiB margin


class TransactionEngineError(TransactionError):
    """Base exception for transaction engine errors."""


class JournalUpdateError(TransactionEngineError):
    """A file moved but its committed state could not be written."""


class VerificationError(TransactionEngineError):
    """Raised when checksum or size verification fails."""


class SourceModifiedError(TransactionEngineError):
    """Raised when source file was altered by external process during copy."""


class DestinationExistsError(TransactionEngineError):
    """Raised when destination file already exists (Invariant I2)."""


class InsufficientSpaceError(TransactionEngineError):
    """Raised when target volume has insufficient free space."""


class InMemoryJournalRepository:
    """In-memory fallback repository for unit tests."""

    def __init__(self) -> None:
        self.runs: dict[str, RunRecord] = {}
        self.transactions: dict[str, TransactionRecord] = {}
        self.operations: dict[str, OperationRecord] = {}
        self.rollback_logs: dict[str, Any] = {}

    def create_run(self, run: RunRecord) -> None:
        self.runs[run.run_id] = run

    def update_run(
        self,
        run_id: str,
        status: str,
        finished_at: str | None = None,
        stats_json: str | None = None,
        error_msg: str | None = None,
    ) -> None:
        if run_id in self.runs:
            r = self.runs[run_id]
            r.status = status
            r.finished_at = finished_at
            if stats_json is not None:
                r.stats_json = stats_json
            if error_msg is not None:
                r.error_msg = error_msg

    def get_run(self, run_id: str) -> RunRecord | None:
        return self.runs.get(run_id)

    def create_transaction(self, tx: TransactionRecord) -> None:
        self.transactions[tx.tx_id] = tx

    def update_transaction_status(self, tx_id: str, status: str | TxStatus) -> None:
        if tx_id in self.transactions:
            val = status.value if isinstance(status, TxStatus) else status
            self.transactions[tx_id].status = val
            self.transactions[tx_id].updated_at = utc_now_iso()

    def get_transaction(self, tx_id: str) -> TransactionRecord | None:
        return self.transactions.get(tx_id)

    def create_operation(self, op: OperationRecord) -> None:
        self.operations[op.op_id] = op

    def update_operation_state(
        self,
        op_id: str,
        state: str | OpState,
        error_msg: str | None = None,
        hash_blake3: str | None = None,
        staging_path: str | Path | None = None,
    ) -> None:
        if op_id in self.operations:
            op = self.operations[op_id]
            val = state.value if isinstance(state, OpState) else state
            op.state = val
            if error_msg is not None:
                op.error_msg = error_msg
            if hash_blake3 is not None:
                op.hash_blake3 = hash_blake3
            if staging_path is not None:
                op.staging_path = str(staging_path)
            op.updated_at = utc_now_iso()

    def get_operation(self, op_id: str) -> OperationRecord | None:
        return self.operations.get(op_id)

    def list_active_operations(self) -> list[OperationRecord]:
        return [
            op for op in self.operations.values()
            if op.state in ("PREPARED", "COPYING", "COPIED", "VERIFIED", "PUBLISHED")
        ]

    def list_operations_by_tx(self, tx_id: str) -> list[OperationRecord]:
        return [op for op in self.operations.values() if op.tx_id == tx_id]

    def list_operations_by_run(self, run_id: str) -> list[OperationRecord]:
        return [op for op in self.operations.values() if op.run_id == run_id]

    def list_committed_operations_for_rollback_tx(self, tx_id: str) -> list[OperationRecord]:
        ops = [op for op in self.operations.values() if op.tx_id == tx_id and op.state == "COMMITTED"]
        return sorted(ops, key=lambda x: (x.created_at, x.op_id), reverse=True)

    def list_committed_operations_for_rollback_run(self, run_id: str) -> list[OperationRecord]:
        ops = [op for op in self.operations.values() if op.run_id == run_id and op.state == "COMMITTED"]
        return sorted(ops, key=lambda x: (x.created_at, x.op_id), reverse=True)

    def list_committed_operations_for_rollback_file(self, file_path: str | Path) -> list[OperationRecord]:
        raw = str(file_path).replace("\\", "/").lower()
        ops = [
            op for op in self.operations.values()
            if (
                str(op.dst_path).replace("\\", "/").lower() == raw
                or str(op.src_path).replace("\\", "/").lower() == raw
            )
            and op.state == "COMMITTED"
        ]
        return sorted(ops, key=lambda x: (x.created_at, x.op_id), reverse=True)

    def list_committed_operations_since(self, timestamp_iso: str) -> list[OperationRecord]:
        ops = [
            op for op in self.operations.values()
            if op.created_at >= timestamp_iso and op.state == "COMMITTED"
        ]
        return sorted(ops, key=lambda x: (x.created_at, x.op_id), reverse=True)

    def create_rollback_log(self, log_rec: Any) -> None:
        self.rollback_logs[log_rec.rollback_id] = log_rec

    def list_rollback_logs(self) -> list[Any]:
        return list(self.rollback_logs.values())


class TransactionEngine:
    """Orchestrates transactional file moves, journal logging, and crash consistency."""

    def __init__(
        self,
        repository: JournalRepository | JournalConnection | InMemoryJournalRepository | None = None,
        platform_inst: Platform | None = None,
        quarantine_root: Path | None = None,
    ) -> None:
        self.platform = platform_inst or get_platform()
        if isinstance(repository, JournalConnection):
            self.repository: JournalRepository | InMemoryJournalRepository = JournalRepository(repository)
        else:
            self.repository = repository or InMemoryJournalRepository()
        self.purge_manager = PurgeManager(platform_inst=self.platform)
        self.quarantine_root = quarantine_root
        self._active_mutex: MutexLock | None = None

    # --- Run & Transaction Lifecycle ---

    def begin_run(
        self,
        job_name: str = "default",
        mode: str | RunMode = RunMode.MANUAL,
        acquire_mutex: bool = True,
        run_id: str | None = None,
    ) -> RunRecord:
        """Initializes a new execution run under single-writer mutex protection (Invariant I10)."""
        if acquire_mutex and self._active_mutex is None:
            self._active_mutex = self.platform.acquire_runner_mutex()

        mode_val = mode.value if isinstance(mode, RunMode) else mode
        run = RunRecord(
            job_name=job_name,
            mode=mode_val,
            status=RunStatus.RUNNING.value,
        )
        if run_id is not None:
            run.run_id = run_id
        try:
            self.repository.create_run(run)
        except Exception:
            if self._active_mutex is not None:
                self._active_mutex.release()
                self._active_mutex = None
            raise
        return run

    def finish_run(
        self,
        run_id: str,
        status: str | RunStatus = RunStatus.COMPLETED,
        stats_json: str | None = None,
        error_msg: str | None = None,
    ) -> None:
        """Finalizes an execution run and releases the active runner mutex."""
        status_val = status.value if isinstance(status, RunStatus) else status
        try:
            self.repository.update_run(
                run_id=run_id,
                status=status_val,
                finished_at=utc_now_iso(),
                stats_json=stats_json,
                error_msg=error_msg,
            )
        finally:
            if self._active_mutex is not None:
                self._active_mutex.release()
                self._active_mutex = None

    def begin_transaction(self, run_id: str) -> TransactionRecord:
        """Starts a logical transaction grouping operations."""
        tx = TransactionRecord(run_id=run_id, status=TxStatus.ACTIVE.value)
        self.repository.create_transaction(tx)
        return tx

    def commit_transaction(self, tx_id: str) -> None:
        """Marks transaction committed if all enclosed operations succeeded."""
        self.repository.update_transaction_status(tx_id, TxStatus.COMMITTED.value)

    def abort_transaction(self, tx_id: str) -> None:
        """Marks transaction failed/aborted."""
        self.repository.update_transaction_status(tx_id, TxStatus.FAILED.value)

    # --- File Movement Operations ---

    def execute_move(
        self,
        src: Path | str,
        dst: Path | str,
        tx_id: str,
        run_id: str,
    ) -> OperationRecord:
        """Executes a transactional move, choosing intra- or cross-volume protocol."""
        raw_src = Path(src)
        raw_dst = Path(dst)

        # Invariant I11: Check reparse points & symlinks BEFORE resolve() so symlinks
        # cannot be silently dereferenced into moving their target.
        if self.platform.is_reparse_point(raw_src):
            raise ReparsePointError(f"Invariant I11: Source is reparse point: {raw_src}", path=raw_src)
        if not hasattr(self.platform, "nodes"):
            for ancestor in (*raw_src.parents, raw_dst, *raw_dst.parents):
                if ancestor.exists() and self.platform.is_reparse_point(ancestor):
                    raise ReparsePointError(
                        f"Invariant I11: Path component is reparse point: {ancestor}", path=ancestor
                    )

        src_path = raw_src.resolve()
        dst_path = raw_dst.resolve()

        if self.platform.is_reparse_point(src_path):
            raise ReparsePointError(f"Invariant I11: Source is reparse point: {src_path}", path=src_path)

        # Invariant I12: In-use and cloud placeholder exclusion
        if self.platform.is_cloud_placeholder(src_path):
            raise CloudPlaceholderError(f"Invariant I12: Source is cloud offline placeholder: {src_path}", path=src_path)
        if self.platform.is_file_locked(src_path):
            raise SharingViolationError(f"Invariant I12: Source file is locked: {src_path}", path=src_path)

        if self.platform.is_same_volume(src_path, dst_path):
            return self._execute_intra_volume_move(src_path, dst_path, tx_id, run_id)
        return self._execute_cross_volume_move(src_path, dst_path, tx_id, run_id)

    # --- Intra-Volume Atomic Move (Invariants I2 & I4) ---

    def _execute_intra_volume_move(
        self,
        src: Path,
        dst: Path,
        tx_id: str,
        run_id: str,
    ) -> OperationRecord:
        """Executes an atomic same-volume move with zero overwrite guarantee."""
        if self._file_exists(dst):
            op = OperationRecord(
                tx_id=tx_id,
                run_id=run_id,
                src_path=str(src),
                dst_path=str(dst),
                state=OpState.ABORTED.value,
                error_msg=f"Invariant I2: Destination already exists: {dst}",
            )
            self.repository.create_operation(op)
            raise DestinationExistsError(f"Invariant I2: Destination already exists: {dst}")

        src_stat = self._stat_file(src)
        try:
            file_id_str = str(self.platform.get_file_id(src))
        except Exception:
            file_id_str = None

        op = OperationRecord(
            tx_id=tx_id,
            run_id=run_id,
            src_path=str(src),
            dst_path=str(dst),
            file_size=src_stat["size"],
            src_mtime=src_stat["mtime"],
            src_file_id=file_id_str,
            state=OpState.PREPARED.value,
            is_cross_volume=False,
        )
        self.repository.create_operation(op)

        if not hasattr(self.platform, "nodes"):
            dst.parent.mkdir(parents=True, exist_ok=True)

        try:
            self.platform.move_file_atomic(src, dst)
        except Exception as e:
            op.state = OpState.ABORTED.value
            op.error_msg = str(e)
            op.updated_at = utc_now_iso()
            self.repository.update_operation_state(op.op_id, OpState.ABORTED, error_msg=str(e))
            raise
        try:
            self.repository.update_operation_state(op.op_id, OpState.COMMITTED)
        except Exception as exc:
            raise JournalUpdateError(
                f"Файл перемещён, но журнал не обновлён. Нужно восстановление: {dst}"
            ) from exc
        op.state = OpState.COMMITTED.value
        op.updated_at = utc_now_iso()
        return op

    # --- Cross-Volume 6-State Protocol (Invariants I1, I2, I3, I4) ---

    def _execute_cross_volume_move(
        self,
        src: Path,
        dst: Path,
        tx_id: str,
        run_id: str,
    ) -> OperationRecord:
        """Executes a multi-phase cross-volume move with quarantine and BLAKE3 verification."""
        if self._file_exists(dst):
            op = OperationRecord(
                tx_id=tx_id,
                run_id=run_id,
                src_path=str(src),
                dst_path=str(dst),
                state=OpState.ABORTED.value,
                is_cross_volume=True,
                error_msg=f"Invariant I2: Destination already exists: {dst}",
            )
            self.repository.create_operation(op)
            raise DestinationExistsError(f"Invariant I2: Destination already exists: {dst}")

        src_stat = self._stat_file(src)
        file_size = src_stat["size"]
        src_mtime = src_stat["mtime"]
        try:
            file_id_str = str(self.platform.get_file_id(src))
        except Exception:
            file_id_str = None

        # Check destination volume disk space
        check_target = dst.parent if dst.parent.exists() else Path(dst.anchor)
        free_space = self.platform.get_disk_free_space(check_target)
        if free_space.free_user_bytes < (file_size + DISK_SAFETY_MARGIN_BYTES):
            raise InsufficientSpaceError(
                f"Destination volume out of space. Needed {file_size + DISK_SAFETY_MARGIN_BYTES} bytes, "
                f"available {free_space.free_user_bytes} bytes."
            )

        # --- Phase 1: PREPARED ---
        op_id = str(uuid.uuid4())
        staging_path = dst.parent / f".kempt_staging_{op_id}.tmp"
        op = OperationRecord(
            op_id=op_id,
            tx_id=tx_id,
            run_id=run_id,
            src_path=str(src),
            dst_path=str(dst),
            staging_path=str(staging_path),
            file_size=file_size,
            src_mtime=src_mtime,
            src_file_id=file_id_str,
            state=OpState.PREPARED.value,
            is_cross_volume=True,
        )
        self.repository.create_operation(op)

        if not hasattr(self.platform, "nodes"):
            dst.parent.mkdir(parents=True, exist_ok=True)

        published = False
        try:
            # --- Phase 2: COPYING ---
            self.repository.update_operation_state(op.op_id, OpState.COPYING)
            op.state = OpState.COPYING.value

            src_hash, _bytes_copied = self._stream_copy_with_hash(src, staging_path)
            op.hash_blake3 = src_hash

            # Flush OS buffers
            self.platform.flush_file_buffers(staging_path)

            # Preserve Alternate Data Streams (:Zone.Identifier)
            zone_id = self.platform.read_zone_identifier(src)
            if zone_id is not None:
                self.platform.write_zone_identifier(staging_path, zone_id)

            # --- Phase 3: COPIED ---
            self.repository.update_operation_state(
                op.op_id, OpState.COPIED, hash_blake3=src_hash, staging_path=staging_path
            )
            op.state = OpState.COPIED.value

            # --- Phase 4: VERIFIED ---
            staging_stat = self._stat_file(staging_path)
            if staging_stat["size"] != file_size:
                raise VerificationError(
                    f"Staging file size mismatch: expected {file_size}, got {staging_stat['size']}"
                )

            staging_hash = self._compute_hash(staging_path)
            if staging_hash != src_hash:
                raise VerificationError(
                    f"BLAKE3 checksum mismatch! src={src_hash}, staging={staging_hash}"
                )

            current_src_stat = self._stat_file(src)
            if current_src_stat["size"] != file_size or abs(current_src_stat["mtime"] - src_mtime) > 1e-4:
                raise SourceModifiedError(
                    f"Source file {src} was modified during copy; aborting move."
                )

            self.repository.update_operation_state(op.op_id, OpState.VERIFIED)
            op.state = OpState.VERIFIED.value

            # --- Phase 5: PUBLISHED ---
            self.platform.move_file_atomic(staging_path, dst)
            published = True
            self.repository.update_operation_state(op.op_id, OpState.PUBLISHED)
            op.state = OpState.PUBLISHED.value

            # --- Phase 6: COMMITTED ---
            # Move source to quarantine on source volume (or purge if quarantine disabled)
            quarantine_path = self._get_quarantine_path(src, run_id, op.op_id)
            if not hasattr(self.platform, "nodes"):
                quarantine_path.parent.mkdir(parents=True, exist_ok=True)
            self.platform.move_file_atomic(src, quarantine_path)

            try:
                self.repository.update_operation_state(op.op_id, OpState.COMMITTED)
            except Exception as exc:
                raise JournalUpdateError(
                    f"Файл опубликован и исходник в карантине, но журнал не обновлён: {dst}"
                ) from exc
            op.state = OpState.COMMITTED.value
            op.updated_at = utc_now_iso()
            return op

        except Exception as e:
            if published:
                # Destination is ALREADY published on disk; NEVER mark ABORTED so
                # CrashRecoveryEngine can deterministically reconcile src/quarantine.
                op.error_msg = str(e)
                op.updated_at = utc_now_iso()
                with contextlib.suppress(Exception):
                    self.repository.update_operation_state(
                        op.op_id, OpState.PUBLISHED, error_msg=str(e)
                    )
                raise

            # Clean up staging file if present (Invariant I1: delegated to PurgeManager)
            if self._file_exists(staging_path):
                with contextlib.suppress(Exception):
                    self.purge_manager.purge_file(staging_path, confirmed=True)

            op.state = OpState.ABORTED.value
            op.error_msg = str(e)
            op.updated_at = utc_now_iso()
            self.repository.update_operation_state(op.op_id, OpState.ABORTED, error_msg=str(e))
            raise

    # --- Helpers ---

    def _get_quarantine_path(self, src: Path, run_id: str, op_id: str) -> Path:
        """Computes quarantine path residing on the source volume."""
        if self.quarantine_root and self.platform.is_same_volume(src, self.quarantine_root):
            q_dir = self.quarantine_root / run_id
        else:
            q_dir = src.parent / ".kempt_quarantine" / run_id
        return q_dir / f"{op_id}_{src.name}"

    def _stream_copy_with_hash(self, src: Path, dst: Path) -> tuple[str, int]:
        """Streams bytes in chunks, computing BLAKE3 checksum."""
        if hasattr(self.platform, "nodes"):
            k_src = self.platform._normalize_key(src)
            if k_src not in self.platform.nodes:
                raise PlatformFileNotFoundError(f"Source not found: {src}", path=src)
            content = self.platform.nodes[k_src].content
            h = hash_bytes_blake3(content)
            self.platform.copy_file(src, dst, overwrite=False)
            return h, len(content)

        total_bytes = 0
        hasher = get_hasher()
        with src.open("rb") as f_in, dst.open("xb") as f_out:
            while chunk := f_in.read(BUFFER_SIZE_64K):
                hasher.update(chunk)
                f_out.write(chunk)
                total_bytes += len(chunk)
            f_out.flush()
            os.fsync(f_out.fileno())

        src_hash = str(hasher.hexdigest())
        return src_hash, total_bytes

    def _compute_hash(self, path: Path) -> str:
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(path)
            node = self.platform.nodes.get(k)
            if not node:
                raise PlatformFileNotFoundError(f"File not found: {path}", path=path)
            return hash_bytes_blake3(node.content)
        return hash_file_blake3(path)

    def _file_exists(self, path: Path) -> bool:
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(path)
            return k in self.platform.nodes
        return path.exists()

    def _stat_file(self, path: Path) -> dict[str, Any]:
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(path)
            node = self.platform.nodes.get(k)
            if not node:
                raise PlatformFileNotFoundError(f"File not found: {path}", path=path)
            return {
                "size": len(node.content),
                "mtime": node.mtime_ns / 1e9,
            }
        st = path.stat()
        return {
            "size": st.st_size,
            "mtime": st.st_mtime,
        }
