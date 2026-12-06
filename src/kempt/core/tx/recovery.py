"""12-State Deterministic Crash Recovery Engine (Spec §8.3/§8.4, Invariant I3).

Reconciles in-flight transactions and orphaned staging files upon runner startup.
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from kempt.core.db.connection import JournalConnection
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import (
    OperationRecord,
    OpState,
)
from kempt.core.tx.purge import PurgeManager
from kempt.core.utils.hashing import hash_bytes_blake3, hash_file_blake3
from kempt.platform import Platform, get_platform


class RecoveryDecision(StrEnum):
    """Resolution decision taken for an operation during crash recovery."""

    ROLL_FORWARD = "ROLL_FORWARD"
    ROLL_BACK = "ROLL_BACK"
    CONFLICT = "CONFLICT"
    CONFLICT_SRC_CHANGED = "CONFLICT_SRC_CHANGED"
    DESYNC = "DESYNC"


@dataclass(frozen=True, slots=True)
class RecoveryAction:
    """Action executed to reconcile a single interrupted operation."""

    op_id: str
    tx_id: str
    from_state: str
    to_state: str
    decision: RecoveryDecision
    details: str
    cleaned_staging: Path | None = None


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """Summary of all crash recovery actions performed during reconciliation."""

    recovered_count: int
    rolled_forward: int
    rolled_back: int
    conflicts: int
    desyncs: int
    orphaned_tmp_cleaned: int
    actions: list[RecoveryAction]


class CrashRecoveryEngine:
    """Reconciles non-terminal operations and orphaned staging files upon startup."""

    def __init__(
        self,
        repository: JournalRepository | JournalConnection | Any,
        platform_inst: Platform | None = None,
        quarantine_root: Path | None = None,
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
        self.quarantine_root = quarantine_root
        # Invariant I1: All file deletions delegate strictly through PurgeManager
        self.purge_manager = PurgeManager(platform_inst=self.platform)

    def recover(self, search_roots: list[Path] | None = None) -> RecoveryReport:
        """Executes full crash reconciliation against journal.db and filesystem."""
        active_ops = self.repo.list_active_operations()

        actions: list[RecoveryAction] = []
        rf_count = 0
        rb_count = 0
        conflict_count = 0
        desync_count = 0

        for op in active_ops:
            action = self._reconcile_operation(op)
            actions.append(action)

            if action.decision == RecoveryDecision.ROLL_FORWARD:
                rf_count += 1
            elif action.decision == RecoveryDecision.ROLL_BACK:
                rb_count += 1
            elif action.decision in (
                RecoveryDecision.CONFLICT,
                RecoveryDecision.CONFLICT_SRC_CHANGED,
            ):
                conflict_count += 1
            elif action.decision == RecoveryDecision.DESYNC:
                desync_count += 1

        orphaned_cleaned = self.sweep_orphaned_staging(search_roots=search_roots)

        return RecoveryReport(
            recovered_count=len(actions),
            rolled_forward=rf_count,
            rolled_back=rb_count,
            conflicts=conflict_count,
            desyncs=desync_count,
            orphaned_tmp_cleaned=orphaned_cleaned,
            actions=actions,
        )

    def _reconcile_operation(self, op: OperationRecord) -> RecoveryAction:
        op_id = op.op_id
        tx_id = op.tx_id
        state = op.state
        is_cross = op.is_cross_volume
        src = op.src
        dst = op.dst
        staging = op.staging
        expected_file_id = op.src_file_id
        expected_hash = op.hash_blake3

        # -------------------------------------------------------------
        # Intra-Volume Recovery Matrix (Spec §8.3, Rows 1-4)
        # -------------------------------------------------------------
        if not is_cross:
            src_exists = self._path_exists(src)
            dst_exists = self._path_exists(dst)

            # Row 1: Move never started
            if src_exists and not dst_exists:
                self.repo.update_operation_state(
                    op_id, OpState.ABORTED, error_msg="Crash recovery: move never started"
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.ABORTED.value,
                    RecoveryDecision.ROLL_BACK, "Move never started; aborted",
                )

            # Row 2: Move completed on disk, DB update interrupted
            if not src_exists and dst_exists:
                dst_fid = self._get_file_id_str(dst)
                if expected_file_id and dst_fid == expected_file_id:
                    self.repo.update_operation_state(op_id, OpState.COMMITTED)
                    return RecoveryAction(
                        op_id, tx_id, state, OpState.COMMITTED.value,
                        RecoveryDecision.ROLL_FORWARD, "Move verified via file_id; committed",
                    )
                if not expected_file_id and self._verify_size_and_mtime(dst, op):
                    self.repo.update_operation_state(op_id, OpState.COMMITTED)
                    return RecoveryAction(
                        op_id, tx_id, state, OpState.COMMITTED.value,
                        RecoveryDecision.ROLL_FORWARD, "Move verified via metadata; committed",
                    )
                self.repo.update_operation_state(
                    op_id, OpState.CONFLICT,
                    error_msg="Crash recovery: destination does not match the original file",
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.CONFLICT.value,
                    RecoveryDecision.CONFLICT, "Destination identity does not match the recorded source",
                )

            # Row 3: Destination occupied by foreign file
            if src_exists and dst_exists:
                self.repo.update_operation_state(
                    op_id, OpState.CONFLICT, error_msg="Crash recovery: destination occupied by foreign file"
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.CONFLICT.value,
                    RecoveryDecision.CONFLICT, "Destination occupied; conflict halt",
                )

            # Row 4: Both missing
            if not src_exists and not dst_exists:
                self.repo.update_operation_state(
                    op_id, OpState.DESYNC, error_msg="Crash recovery: both src and dst absent"
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.DESYNC.value,
                    RecoveryDecision.DESYNC, "Both files absent; desync",
                )

        # -------------------------------------------------------------
        # Cross-Volume Recovery Matrix (Spec §8.3, Rows 5-14)
        # -------------------------------------------------------------
        staging_exists = staging is not None and self._path_exists(staging)
        dst_exists = self._path_exists(dst)
        src_exists = self._path_exists(src)

        # Row 5: PREPARED or COPYING interrupted
        if state in (OpState.PREPARED.value, OpState.COPYING.value):
            cleaned = None
            if staging_exists and staging is not None:
                try:
                    self.purge_manager.purge_file(staging, confirmed=True)
                    cleaned = staging
                except Exception:
                    pass
            self.repo.update_operation_state(
                op_id, OpState.ABORTED, error_msg="Crash recovery: copy interrupted, staging cleaned"
            )
            return RecoveryAction(
                op_id, tx_id, state, OpState.ABORTED.value,
                RecoveryDecision.ROLL_BACK, "Interrupted copy cleaned up", cleaned,
            )

        # Rows 6 & 7: COPIED
        if state == OpState.COPIED.value:
            if staging_exists and staging is not None and not dst_exists:
                # Re-verify staging hash
                if expected_hash and self._verify_hash(staging, expected_hash):
                    self.repo.update_operation_state(op_id, OpState.VERIFIED)
                    self._publish_staging(staging, dst)
                    self.repo.update_operation_state(op_id, OpState.PUBLISHED)
                    return self._finish_published_source(op, state, "Staging hash verified; completed to commit")
                with contextlib.suppress(Exception):
                    self.purge_manager.purge_file(staging, confirmed=True)
                self.repo.update_operation_state(
                    op_id, OpState.ABORTED, error_msg="Crash recovery: staging hash mismatch"
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.ABORTED.value,
                    RecoveryDecision.ROLL_BACK, "Staging hash mismatch; deleted", staging,
                )

            if not staging_exists and dst_exists:
                if expected_hash and self._verify_hash(dst, expected_hash):
                    self.repo.update_operation_state(op_id, OpState.PUBLISHED)
                    return self._finish_published_source(op, state, "Destination verified; completed to commit")
                self.repo.update_operation_state(
                    op_id, OpState.CONFLICT, error_msg="Crash recovery: destination hash mismatch"
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.CONFLICT.value,
                    RecoveryDecision.CONFLICT, "Destination hash mismatch",
                )

        # Rows 8 & 9: VERIFIED
        if state == OpState.VERIFIED.value:
            if staging_exists and staging is not None and not dst_exists:
                self._publish_staging(staging, dst)
                self.repo.update_operation_state(op_id, OpState.PUBLISHED)
                return self._finish_published_source(op, state, "Verified staging published and committed")

            if not staging_exists and dst_exists and (not expected_hash or self._verify_hash(dst, expected_hash)):
                self.repo.update_operation_state(op_id, OpState.PUBLISHED)
                return self._finish_published_source(op, state, "Published target verified; committed")

        # Rows 10, 11, 12, 13: PUBLISHED
        if state == OpState.PUBLISHED.value:
            quarantine_path = self._build_quarantine_path(src, op.run_id, op_id)
            quarantine_exists = self._path_exists(quarantine_path)

            if src_exists:
                if self._verify_source_snapshot(src, op):
                    # Row 10: Source unchanged -> complete quarantine move
                    self._move_to_quarantine_path(src, quarantine_path)
                    self.repo.update_operation_state(op_id, OpState.COMMITTED)
                    return RecoveryAction(
                        op_id, tx_id, state, OpState.COMMITTED.value,
                        RecoveryDecision.ROLL_FORWARD, "Source quarantined; committed",
                    )
                # Row 11: Source modified by user -> keep both
                self.repo.update_operation_state(
                    op_id, OpState.CONFLICT_SRC_CHANGED,
                    error_msg="Crash recovery: source modified by user post-publish",
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.CONFLICT_SRC_CHANGED.value,
                    RecoveryDecision.CONFLICT_SRC_CHANGED, "Source modified; both preserved",
                )

            if not src_exists:
                if quarantine_exists:
                    # Row 12: Source in quarantine already
                    self.repo.update_operation_state(op_id, OpState.COMMITTED)
                    return RecoveryAction(
                        op_id, tx_id, state, OpState.COMMITTED.value,
                        RecoveryDecision.ROLL_FORWARD, "Quarantine item confirmed; committed",
                    )
                # Row 13: Source missing, quarantine missing
                self.repo.update_operation_state(
                    op_id, OpState.DESYNC, error_msg="Crash recovery: source missing and not in quarantine"
                )
                return RecoveryAction(
                    op_id, tx_id, state, OpState.DESYNC.value,
                    RecoveryDecision.DESYNC, "Source absent; desync",
                )

        # Row 14: Fallback
        self.repo.update_operation_state(
            op_id, OpState.DESYNC, error_msg=f"Crash recovery: unhandled state combination {state}"
        )
        return RecoveryAction(
            op_id, tx_id, state, OpState.DESYNC.value,
            RecoveryDecision.DESYNC, "Unhandled state combination",
        )

    def sweep_orphaned_staging(
        self,
        search_roots: list[Path] | None = None,
        grace_seconds: float = 60.0,
        force: bool = False,
    ) -> int:
        """Sweeps orphaned .kempt_staging_*.tmp files older than grace period."""
        if not search_roots:
            return 0

        # Query known active staging paths and normalize them (resolve / lowercase / backslash)
        active_ops = self.repo.list_active_operations()
        active_staging: set[str] = set()
        for op in active_ops:
            if op.staging_path:
                try:
                    norm = str(Path(op.staging_path).resolve()).lower().replace("/", "\\")
                except Exception:
                    norm = str(op.staging_path).lower().replace("/", "\\")
                active_staging.add(norm)

        now = time.time()
        cleaned = 0
        for root in search_roots:
            if not root.exists() or not root.is_dir():
                continue
            for p in root.glob(".kempt_staging_*.tmp"):
                try:
                    norm_p = str(Path(p).resolve()).lower().replace("/", "\\")
                except Exception:
                    norm_p = str(p).lower().replace("/", "\\")

                if norm_p not in active_staging:
                    if not force:
                        try:
                            mtime = p.stat().st_mtime
                            if (now - mtime) < grace_seconds:
                                continue
                        except OSError:
                            continue
                    try:
                        self.purge_manager.purge_file(p, confirmed=True)
                        cleaned += 1
                    except Exception:
                        pass
        return cleaned

    # --- Internal Helpers ---

    def _path_exists(self, path: Path | str | None) -> bool:
        if path is None:
            return False
        p = Path(path)
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(p)
            return k in self.platform.nodes
        return p.exists()

    def _get_file_id_str(self, path: Path) -> str | None:
        try:
            return str(self.platform.get_file_id(path))
        except Exception:
            return None

    def _verify_size_and_mtime(self, path: Path, op: OperationRecord) -> bool:
        stat = self._stat_file(path)
        return stat["size"] == op.file_size and abs(stat["mtime"] - op.src_mtime) < 1.0

    def _verify_source_snapshot(self, path: Path, op: OperationRecord) -> bool:
        stat = self._stat_file(path)
        return stat["size"] == op.file_size and abs(stat["mtime"] - op.src_mtime) < 1e-4

    def _verify_hash(self, path: Path, expected_hash: str) -> bool:
        actual_hash = self._compute_hash(path)
        return actual_hash.lower() == expected_hash.lower()

    def _compute_hash(self, path: Path) -> str:
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(path)
            node = self.platform.nodes.get(k)
            if not node:
                return ""
            return hash_bytes_blake3(node.content)
        try:
            return hash_file_blake3(path)
        except Exception:
            return ""

    def _stat_file(self, path: Path) -> dict[str, Any]:
        if hasattr(self.platform, "nodes"):
            k = self.platform._normalize_key(path)
            node = self.platform.nodes.get(k)
            if not node:
                return {"size": -1, "mtime": 0.0}
            return {"size": len(node.content), "mtime": node.mtime_ns / 1e9}
        try:
            st = path.stat()
            return {"size": st.st_size, "mtime": st.st_mtime}
        except Exception:
            return {"size": -1, "mtime": 0.0}

    def _publish_staging(self, staging: Path, dst: Path) -> None:
        if not hasattr(self.platform, "nodes"):
            dst.parent.mkdir(parents=True, exist_ok=True)
        self.platform.move_file_atomic(staging, dst)

    def _finish_published_source(
        self, op: OperationRecord, from_state: str, success_details: str
    ) -> RecoveryAction:
        """Safely quarantines source after publish, preserving user edits if modified."""
        src = op.src
        if self._path_exists(src):
            unchanged = (
                self._verify_hash(src, op.hash_blake3)
                if op.hash_blake3
                else self._verify_source_snapshot(src, op)
            )
            if not unchanged:
                self.repo.update_operation_state(
                    op.op_id,
                    OpState.CONFLICT_SRC_CHANGED,
                    error_msg="Crash recovery: source modified by user before quarantine",
                )
                return RecoveryAction(
                    op.op_id, op.tx_id, from_state, OpState.CONFLICT_SRC_CHANGED.value,
                    RecoveryDecision.CONFLICT_SRC_CHANGED, "Source modified; both preserved",
                )
            self._quarantine_source(src, op.run_id, op.op_id)
        self.repo.update_operation_state(op.op_id, OpState.COMMITTED)
        return RecoveryAction(
            op.op_id, op.tx_id, from_state, OpState.COMMITTED.value,
            RecoveryDecision.ROLL_FORWARD, success_details,
        )

    def _build_quarantine_path(self, src: Path, run_id: str, op_id: str) -> Path:
        if self.quarantine_root and self.platform.is_same_volume(src, self.quarantine_root):
            q_dir = self.quarantine_root / run_id
        else:
            q_dir = src.parent / ".kempt_quarantine" / run_id
        return q_dir / f"{op_id}_{src.name}"

    def _move_to_quarantine_path(self, src: Path, quarantine_path: Path) -> None:
        if not hasattr(self.platform, "nodes"):
            quarantine_path.parent.mkdir(parents=True, exist_ok=True)
        self.platform.move_file_atomic(src, quarantine_path)

    def _quarantine_source(self, src: Path, run_id: str, op_id: str) -> None:
        if self._path_exists(src):
            q_path = self._build_quarantine_path(src, run_id, op_id)
            self._move_to_quarantine_path(src, q_path)
