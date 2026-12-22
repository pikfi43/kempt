"""Transactional file moves within one volume.

Protocol for every move, shared by sorting, review actions and rollback:
    1. Refuse protected system locations (I4), reparse points (I11), locked files and cloud
       placeholders (I12), filesystems without stable file ids, and existing destinations (I2).
    2. Hold the source open so nobody can change or replace it, and check that it is still
       the expected file.
    3. Write a PREPARED row (paths, size, mtime, NTFS file id). If the journal write fails,
       nothing on disk is touched.
    4. Verify and hold the destination folder, then rename the held file without replacing (I2).
    5. Mark the row COMMITTED. If that write fails, JournalUpdateError is raised and the
       PREPARED row lets CrashRecoveryEngine finish the bookkeeping on the next start.

Moves between volumes are refused: they would have to be copy + delete, which cannot be
made atomic, and Kempt only moves files into subfolders of the folder they came from.
"""

from __future__ import annotations

from pathlib import Path

from kempt.core.db.connection import JournalConnection
from kempt.core.db.repository import JournalRepository
from kempt.core.i18n import t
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
from kempt.core.planner.policy import PolicyGuard
from kempt.core.tx.errors import (
    CrossVolumeMoveError,
    DestinationExistsError,
    JournalUpdateError,
    JournalWriteError,
    MoveOutcomeUnknownError,
    PolicyViolationError,
    TransactionEngineError,
    UnsupportedFilesystemError,
)
from kempt.core.tx.purge import PurgeManager
from kempt.platform import Platform, get_platform
from kempt.platform.base import (
    CloudPlaceholderError,
    MutexLock,
    ReparsePointError,
    SharingViolationError,
)

__all__ = [
    "CrossVolumeMoveError",
    "DestinationExistsError",
    "JournalUpdateError",
    "JournalWriteError",
    "PolicyViolationError",
    "TransactionEngine",
    "TransactionEngineError",
    "UnsupportedFilesystemError",
    "check_no_reparse_points",
]

# Identity across a rename is only proven where file ids are stable.
SUPPORTED_FILESYSTEMS = frozenset({"NTFS"})


def check_no_reparse_points(platform: Platform, *paths: Path) -> None:
    """Raises ReparsePointError if any existing path, or any of its parents, is a link.

    A failure to read the attributes is raised as well: the caller must not move a file
    through a path it could not check.
    """
    for path in paths:
        for component in (path, *path.parents):
            # A missing component is not a link; any other failure to read it propagates.
            if platform.is_reparse_point(component):
                raise ReparsePointError(
                    f"Invariant I11: Path component is reparse point: {component}", path=component
                )


class TransactionEngine:
    """Runs journaled, non-overwriting moves inside one volume."""

    def __init__(
        self,
        repository: JournalRepository | JournalConnection,
        platform_inst: Platform | None = None,
    ) -> None:
        self.platform = platform_inst or get_platform()
        self.repository = (
            JournalRepository(repository) if isinstance(repository, JournalConnection) else repository
        )
        self.purge_manager = PurgeManager(platform_inst=self.platform)
        self.policy = PolicyGuard(platform_inst=self.platform)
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
        run = RunRecord(job_name=job_name, mode=mode_val, status=RunStatus.RUNNING.value)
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
        self.repository.update_transaction_status(tx_id, TxStatus.COMMITTED.value)

    def abort_transaction(self, tx_id: str) -> None:
        self.repository.update_transaction_status(tx_id, TxStatus.FAILED.value)

    # --- File Movement ---

    def execute_move(
        self,
        src: Path | str,
        dst: Path | str,
        tx_id: str,
        run_id: str,
        *,
        expected_file_id: str | None = None,
        expected_size: int | None = None,
        expected_mtime_ns: int | None = None,
        reverses_op_id: str | None = None,
    ) -> OperationRecord:
        """Moves src to dst inside one volume, journaling intent before touching the disk."""
        if isinstance(self.repository, JournalRepository) and self.repository.conn.in_transaction:
            raise JournalWriteError("A file move requires an independently committed PREPARED row")
        raw_src, raw_dst = Path(src), Path(dst)

        # Invariant I11: check every component BEFORE resolve(), so a link is never followed.
        check_no_reparse_points(self.platform, raw_src, raw_dst)
        src_path, dst_path = raw_src.resolve(), raw_dst.resolve()
        check_no_reparse_points(self.platform, src_path, dst_path)

        allowed, reason = self.policy.check_operation(src_path, dst_path, "move")
        if not allowed:
            raise PolicyViolationError(reason or "Operation is not allowed")

        # Invariant I12: In-use and cloud placeholder exclusion
        if self.platform.is_cloud_placeholder(src_path):
            raise CloudPlaceholderError(
                f"Invariant I12: Source is cloud offline placeholder: {src_path}", path=src_path
            )
        if self.platform.is_file_locked(src_path):
            raise SharingViolationError(f"Invariant I12: Source file is locked: {src_path}", path=src_path)

        if not self.platform.is_same_volume(src_path, dst_path):
            raise CrossVolumeMoveError(f"Source and destination are on different volumes: {src_path} -> {dst_path}")
        filesystem = self.platform.get_volume_info(src_path).filesystem_name.upper()
        if filesystem not in SUPPORTED_FILESYSTEMS:
            raise UnsupportedFilesystemError(t("tx.filesystem_unsupported", filesystem=filesystem))

        # Invariant I2: never overwrite.
        if self.platform.path_exists(dst_path):
            raise DestinationExistsError(f"Invariant I2: Destination already exists: {dst_path}")

        with self.platform.pin_move(src_path) as pin:
            src_stat = self.platform.stat_file(src_path)
            file_id = self._file_id(src_path)
            if expected_file_id is not None and file_id != expected_file_id:
                raise TransactionEngineError(t("runner.source_replaced", path=src_path))
            if (expected_size is not None and src_stat.size != expected_size) or (
                expected_mtime_ns is not None and self._mtime_ns(src_path) != expected_mtime_ns
            ):
                raise TransactionEngineError(t("runner.changed_after_check", path=src_path))
            op = OperationRecord(
                tx_id=tx_id,
                run_id=run_id,
                src_path=str(src_path),
                dst_path=str(dst_path),
                file_size=src_stat.size,
                src_mtime=src_stat.mtime,
                src_file_id=file_id,
                state=OpState.PREPARED.value,
                is_cross_volume=False,
                reverses_op_id=reverses_op_id,
            )
            try:
                self.repository.create_operation(op)
            except Exception as exc:
                raise JournalWriteError(f"Could not record the move of {src_path}; nothing was moved") from exc

            try:
                self.platform.make_dirs(dst_path.parent)
                pin.bind_destination(dst_path.parent)
                if file_id is not None and self._file_id(src_path) != file_id:
                    raise TransactionEngineError(t("runner.source_replaced", path=src_path))
            except Exception as exc:
                self.repository.update_operation_state(op.op_id, OpState.ABORTED, error_msg=str(exc))
                raise

            try:
                self.platform.move_file_atomic(src_path, dst_path)
            except Exception as exc:
                # Keep PREPARED for reconciliation unless the original source is confirmed.
                if not self._still_at_source(op.src_file_id, src_path, dst_path):
                    raise MoveOutcomeUnknownError(t("tx.move_unknown", path=src_path)) from exc
                self.repository.update_operation_state(op.op_id, OpState.ABORTED, error_msg=str(exc))
                raise

        try:
            self.repository.update_operation_state(op.op_id, OpState.COMMITTED)
        except Exception as exc:
            raise JournalUpdateError(t("tx.journal_stale_move", path=dst_path)) from exc
        op.state = OpState.COMMITTED.value
        op.updated_at = utc_now_iso()
        return op

    def _still_at_source(self, file_id: str | None, src: Path, dst: Path) -> bool:
        """True when a failed move provably left the file where it was."""
        try:
            if file_id is not None:
                return self._file_id(src) == file_id
            # No file ids on this volume: fall back to what recovery would see.
            return self.platform.path_exists(src) and not self.platform.path_exists(dst)
        except Exception:
            return False

    def _mtime_ns(self, path: Path) -> int | None:
        stat = self.platform.stat_file(path)
        return stat.mtime_ns

    def _file_id(self, path: Path) -> str | None:
        """NTFS file id, or None where the filesystem has none (FAT32, exFAT).

        Without it, crash recovery cannot prove identity and reports a conflict instead.
        """
        try:
            return str(self.platform.get_file_id(path))
        except Exception:
            return None
