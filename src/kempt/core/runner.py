"""Core execution runner: pre-checks, mutex, crash recovery, planning and transactional moves.

Invariants:
    I3: SQLite journal crash consistency.
    I10: Single writer mutex (Global\\Kempt.Run).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Any

from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.extraction import DocumentReader
from kempt.core.i18n import t
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.models.records import (
    ReviewItemRecord,
    RunItemRecord,
    RunMode,
    RunRecord,
    RunStatus,
    utc_now_iso,
)
from kempt.core.personal import (
    PERSONAL_JOB,
    PersonalSettings,
    build_personal_plan,
    is_link,
    personal_file_key,
    plan_fingerprint,
)
from kempt.core.personal_review import RETURNED
from kempt.core.planner import PolicyGuard
from kempt.core.planner.planner import ExecutionPlan, PlannedMove
from kempt.core.tx import CrashRecoveryEngine, JournalUpdateError, TransactionEngine
from kempt.platform import get_platform
from kempt.platform.base import Platform

MAX_ERRORS = 5


class ExitCode(IntEnum):
    """Kempt CLI process exit codes."""

    SUCCESS = 0  # All operations completed
    REVIEW_PENDING = 10  # Completed, some files were sent to the review folder
    WARNING_SKIP = 20  # Run skipped: paused, conditions not met or another run holds the mutex
    ERROR = 30  # Operational or configuration error


class PlanRejectedError(Exception):
    """The confirmed plan can no longer be applied; nothing was moved."""


def _plan_from_items(run_id: str, items: list[RunItemRecord]) -> ExecutionPlan:
    moves = [
        PlannedMove(
            Path(item.src_path), Path(item.dst_path or ""), item.file_size,
            (item.mtime_ns or 0) / 1e9, item.file_id, item.rule_id,
            review_reason=item.review_reason, explanation=item.explanation,
            l2_profile_id=item.l2_profile_id, mtime_ns=item.mtime_ns,
        )
        for item in items
    ]
    return ExecutionPlan(run_id, moves, total_bytes=sum(move.file_size for move in moves))


def _run_items(run_id: str, plan: ExecutionPlan, status: str) -> list[RunItemRecord]:
    return [
        RunItemRecord(
            run_id, seq, str(move.src), str(move.dst), move.file_size, move.mtime_ns,
            move.file_id, move.rule_id, move.review_reason, move.explanation,
            move.l2_profile_id, status,
        )
        for seq, move in enumerate(plan.planned_moves)
    ]


@dataclass(slots=True)
class RunEvent:
    """IPC JSONL event streamed to the CLI and GUI."""

    type: str
    v: int = 1
    data: dict[str, Any] | None = None

    def to_jsonl(self) -> str:
        d: dict[str, Any] = {"v": self.v, "type": self.type}
        if self.data:
            d.update(self.data)
        return json.dumps(d, ensure_ascii=False)


class KemptRunner:
    """Single-writer runner for the personal sorting job."""

    def __init__(
        self,
        data_dir: Path | str,
        platform_inst: Platform | None = None,
        event_callback: Callable[[RunEvent], None] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.platform = platform_inst or get_platform()
        self.event_callback = event_callback
        self._output_failed = False

        self.journal_path = self.data_dir / "journal.db"
        self.journal_conn = open_journal(self.journal_path, auto_migrate=True)
        self.repo = JournalRepository(self.journal_conn)

        self.tx_engine = TransactionEngine(repository=self.repo, platform_inst=self.platform)
        self.recovery_engine = CrashRecoveryEngine(
            repository=self.repo,
            platform_inst=self.platform,
        )
        self.policy_guard = PolicyGuard(platform_inst=self.platform)

    def emit_event(self, event_type: str, **kwargs: Any) -> None:
        """Dispatches a JSONL event to the callback or stdout."""
        if self._output_failed:
            return
        evt = RunEvent(type=event_type, data=kwargs)
        try:
            if self.event_callback:
                self.event_callback(evt)
            else:
                print(evt.to_jsonl(), flush=True)
        except Exception as exc:
            # Observer failure cannot change the result of an already committed move.
            self._output_failed = True
            logging.getLogger(__name__).warning("Event sink failed: %s", type(exc).__name__)

    def check_system_conditions(self, settings: PersonalSettings) -> tuple[bool, str | None]:
        """Checks power, idle time and fullscreen status according to the settings."""
        if settings.on_ac_only:
            try:
                power = self.platform.get_power_status()
                if not power.is_ac_online:
                    return (
                        False,
                        t("runner.battery", percent=power.battery_percent),
                    )
            except Exception as exc:
                return False, t("runner.power_check_failed", error=exc)

        idle_sec = settings.idle_minutes * 60
        if idle_sec > 0:
            try:
                idle = self.platform.get_idle_seconds()
                if idle < idle_sec:
                    return False, t("runner.user_active", idle=f"{idle:.0f}", limit=idle_sec)
            except Exception as exc:
                return False, t("runner.idle_check_failed", error=exc)

        if settings.skip_fullscreen:
            try:
                if self.platform.is_fullscreen_active():
                    return False, t("runner.fullscreen")
            except Exception as exc:
                return False, t("runner.fullscreen_check_failed", error=exc)

        return True, None

    def execute(
        self,
        settings: PersonalSettings,
        mode: str = "auto",
        cancel_token: str | None = None,
        plan_id: str | None = None,
    ) -> ExitCode:
        """Executes one personal sorting run in ``auto`` or ``dry-run`` mode.

        ``dry-run`` stores its list as a plan. ``auto`` with ``plan_id`` moves only the files
        on that list, to exactly those destinations; without it the run plans for itself.
        """
        if mode not in ("auto", "dry-run"):
            raise ValueError(f"Unsupported mode: {mode}")
        if plan_id and mode != "auto":
            raise ValueError("A plan can only be applied in auto mode")
        self._output_failed = False
        job_name = PERSONAL_JOB
        pause_file = self.data_dir.parent / "PAUSE"
        cancel_file = self.data_dir.parent / f"CANCEL-{cancel_token}" if cancel_token else None
        if pause_file.exists():
            self.emit_event("run_skipped", reason=t("runner.paused"))
            return ExitCode.WARNING_SKIP

        # Invariant I10: Acquire named runner mutex Global\Kempt.Run
        try:
            mutex = self.platform.acquire_runner_mutex(timeout_ms=500)
        except Exception as e:
            self.emit_event("warning", code="W_MUTEX_LOCKED", message=t("runner.mutex_locked", error=e))
            return ExitCode.WARNING_SKIP

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        actual_run_id: str | None = None
        tx_id: str | None = None
        finish_attempted = False

        try:
            self.emit_event("run_started", run_id=run_id, job=job_name, mode=mode)
            if self._output_failed:
                return ExitCode.ERROR
            # A confirmed plan is applied while the user is at the keyboard, by definition.
            checked = settings.model_copy(update={"idle_minutes": 0, "skip_fullscreen": False}) if plan_id else settings
            can_run, reason = self.check_system_conditions(checked)
            if not can_run:
                self.emit_event("run_skipped", run_id=run_id, reason=reason)
                return ExitCode.WARNING_SKIP

            def stop_requested() -> bool:
                return pause_file.exists() or (cancel_file is not None and cancel_file.exists())

            def stopped_early() -> ExitCode:
                self.emit_event("run_skipped", reason=t("runner.stopped_early"))
                return ExitCode.WARNING_SKIP

            if stop_requested():
                return stopped_early()
            if mode == "auto":
                self._recover(settings)
                if stop_requested():
                    return stopped_early()
                if self._output_failed:
                    return ExitCode.ERROR

            l2_path = self.data_dir / "l2_profiles.json"
            returned = {row["item_id"] for row in self.journal_conn.fetchall(
                "SELECT item_id FROM review_queue WHERE reason = ? AND status = 'rejected'", (RETURNED,),
            )}
            l2 = L2KNNClassifier.load(l2_path)
            l2_dirty = False
            if plan_id:
                plan = self._claim_plan(plan_id, settings, run_id)
                scanned, deferred = len(plan.planned_moves), 0
            else:
                with DocumentReader(stop_requested=stop_requested) as reader:
                    plan, scanned, deferred = build_personal_plan(
                        settings,
                        self.platform,
                        self.policy_guard,
                        run_id,
                        pause_file,
                        returned,
                        l2_classifier=l2 if l2.projects else None,
                        stop_requested=stop_requested,
                        progress=lambda count: self.emit_event("progress", phase="scanning", done=count),
                        read_document=reader,
                    )
                for unread in reader.failures:
                    self.emit_event("warning", message=t("runner.document_unread", path=unread))
            if stop_requested():
                return stopped_early()
            for block in dict.fromkeys(plan.policy_blocks):
                self.emit_event("warning", message=block)

            for move in plan.planned_moves:
                if self._output_failed:
                    return ExitCode.ERROR
                if stop_requested():
                    return stopped_early()
                self.emit_event(
                    "decision",
                    file=str(move.src),
                    destination=str(move.dst),
                    tier="L2" if move.rule_id == "l2" else "L1",
                    rule=move.rule_id,
                    reason=move.explanation,
                )

            if self._output_failed:
                return ExitCode.ERROR
            if stop_requested():
                return stopped_early()
            cut_short = stopped = False
            moves_executed = 0
            errors = blocked = 0
            # Single source of truth for "sent to review": planned moves into the review folder.
            planned_review = sum(move.rule_id == "review" for move in plan.planned_moves)
            reviewed = 0
            stats: dict[str, Any] = {
                "scanned": scanned, "planned": len(plan.planned_moves),
                "skipped": plan.skipped_count, "deferred": deferred, "bytes": plan.total_bytes,
                "warnings": len(set(plan.policy_blocks)),
            }
            if mode == "auto":
                run_rec = self.tx_engine.begin_run(
                    job_name=job_name, mode=RunMode.AUTO, acquire_mutex=False, run_id=run_id,
                )
                actual_run_id = run_rec.run_id
                total = len(plan.planned_moves)
                if plan.planned_moves:
                    # Every intended file is on record before the first one moves.
                    self.repo.add_run_items(_run_items(actual_run_id, plan, "planned"))
                    tx_id = self.tx_engine.begin_transaction(run_id=actual_run_id).tx_id

                for seq, move in enumerate(plan.planned_moves):
                    if self._output_failed or stop_requested():
                        cut_short = self._output_failed
                        stopped = not cut_short
                        deferred += total - seq
                        break
                    refusal = self._refusal(move, returned)
                    if refusal:
                        blocked += 1
                        self._item_result(actual_run_id, seq, "blocked", refusal)
                        self.emit_event("tx_state", op_id="error", state="FAILED", src=str(move.src), error=refusal)
                        self.emit_event("progress", phase="moving", done=seq + 1, total=total)
                        continue
                    try:
                        assert tx_id is not None
                        op = self.tx_engine.execute_move(
                            src=move.src,
                            dst=move.dst,
                            tx_id=tx_id,
                            run_id=actual_run_id,
                            expected_file_id=move.file_id or None,
                            expected_size=move.file_size,
                            expected_mtime_ns=move.mtime_ns,
                        )
                        moves_executed += 1
                        reviewed += move.rule_id == "review"
                        self._item_result(actual_run_id, seq, "moved")
                        if move.l2_profile_id:
                            try:
                                l2.track_prediction(op.op_id, move.l2_profile_id)
                                l2_dirty = True
                            except Exception as exc:
                                self.emit_event("warning", op_id=op.op_id,
                                                message=t("runner.l2_history_failed", error=exc))
                        if move.review_reason:
                            try:
                                key = personal_file_key(move.dst, move.dst.lstat())
                                if self.repo.get_review_item(key) is None:
                                    self.repo.create_review_item(ReviewItemRecord(
                                        item_id=key, op_id=op.op_id, src_path=str(move.src),
                                        proposed_dst=str(move.dst), reason=move.review_reason,
                                    ))
                            except Exception as exc:
                                # The file has moved: a bookkeeping failure must not report the move as failed.
                                self.emit_event("warning", op_id=op.op_id, message=str(exc))
                        self.emit_event("tx_state", op_id=op.op_id, state="COMMITTED", src=str(move.src), dst=str(move.dst))
                    except JournalUpdateError:
                        raise
                    except Exception as exc:
                        errors += 1
                        self._item_result(actual_run_id, seq, "failed", str(exc))
                        self.emit_event("tx_state", op_id="error", state="FAILED", src=str(move.src), error=str(exc))
                        if errors >= MAX_ERRORS:
                            deferred += total - seq - 1
                            break
                    self.emit_event("progress", phase="moving", done=seq + 1, total=total)

                if tx_id:
                    # A lost acknowledgement is not permission to overwrite a terminal state.
                    closing_tx, tx_id = tx_id, None
                    if errors:
                        self.tx_engine.abort_transaction(closing_tx)
                    else:
                        self.tx_engine.commit_transaction(closing_tx)

                if l2_dirty:
                    try:
                        l2.save(l2_path)
                    except Exception as exc:
                        self.emit_event("warning", message=t("runner.l2_history_failed", error=exc))

                stats.update(
                    moves=moves_executed, to_review=reviewed, errors=errors + blocked, deferred=deferred
                )
                outcome = (
                    "stopped" if stopped else "partial" if errors or blocked or cut_short else None
                )
                try:
                    self.recovery_engine.finish_items(actual_run_id)
                    if outcome:
                        self.repo.set_run_outcome(actual_run_id, outcome)
                except Exception as exc:
                    logging.getLogger(__name__).warning("Item results failed: %s", type(exc).__name__)
                finish_attempted = True
                self.tx_engine.finish_run(
                    run_id=actual_run_id,
                    status=RunStatus.ABORTED if errors or cut_short else RunStatus.COMPLETED,
                    stats_json=json.dumps(stats),
                )
            else:
                moves_executed = len(plan.planned_moves)
                reviewed = planned_review
                stats.update(moves=moves_executed, to_review=reviewed)
                new_plan_id = None
                try:
                    new_plan_id = self._save_preview(run_id, mode, settings, plan, stats)
                except sqlite3.Error as exc:
                    self.emit_event("warning", message=t("runner.review_history_failed", error=exc))
                self.emit_event(
                    "dry_run_summary",
                    moves=moves_executed,
                    to_review=reviewed,
                    skipped=plan.skipped_count,
                    bytes=plan.total_bytes,
                    deferred=deferred,
                    plan_id=new_plan_id,
                )

            failures = errors + blocked
            self.emit_event(
                "run_finished",
                run_id=actual_run_id or run_id,
                status="PARTIAL" if failures or cut_short else "STOPPED" if stopped else "COMPLETED",
                moves=moves_executed,
                skipped=plan.skipped_count,
                scanned=scanned,
                to_review=reviewed,
                errors=failures,
                deferred=deferred,
                warnings=len(set(plan.policy_blocks)),
                paused=pause_file.exists() or bool(cancel_file and cancel_file.exists()),
            )

            if failures or self._output_failed:
                return ExitCode.ERROR
            if mode == "auto" and reviewed:
                return ExitCode.REVIEW_PENDING
            return ExitCode.SUCCESS

        except PlanRejectedError as exc:
            self.emit_event("plan_rejected", run_id=run_id, message=str(exc))
            return ExitCode.ERROR
        except Exception as e:
            if tx_id:
                try:
                    self.tx_engine.abort_transaction(tx_id)
                except Exception as secondary:
                    logging.getLogger(__name__).warning("Abort failed: %s", type(secondary).__name__)
            try:
                if not actual_run_id:
                    self.repo.create_run(RunRecord(
                        run_id=run_id, job_name=job_name, mode=mode,
                        finished_at=utc_now_iso(), status=RunStatus.ABORTED.value, error_msg=str(e),
                    ))
                elif not finish_attempted:
                    self.tx_engine.finish_run(actual_run_id, RunStatus.ABORTED, error_msg=str(e))
                    self.recovery_engine.finish_items(actual_run_id)
            except Exception as secondary:
                logging.getLogger(__name__).warning("Error record failed: %s", type(secondary).__name__)
            self.emit_event("error", message=t("runner.aborted", error=e))
            return ExitCode.ERROR
        finally:
            try:
                if cancel_file and cancel_file.exists():
                    self.tx_engine.purge_manager.purge_file(cancel_file, confirmed=True)
            except Exception as exc:
                logging.getLogger(__name__).warning("Cancel cleanup failed: %s", type(exc).__name__)
            finally:
                try:
                    mutex.release()
                except Exception as exc:
                    logging.getLogger(__name__).warning("Mutex release failed: %s", type(exc).__name__)

    def _claim_plan(self, plan_id: str, settings: PersonalSettings, run_id: str) -> ExecutionPlan:
        """Takes the confirmed plan. A plan can be applied once and only under the same rules."""
        state, preview_run = self.repo.claim_plan(plan_id, plan_fingerprint(settings))
        if state != "ready" or preview_run is None:
            raise PlanRejectedError(t(f"runner.plan_{state}"))
        return _plan_from_items(run_id, self.repo.list_run_items(preview_run))

    def _save_preview(
        self, run_id: str, mode: str, settings: PersonalSettings, plan: ExecutionPlan,
        stats: dict[str, Any],
    ) -> str:
        plan_id = uuid.uuid4().hex
        self.repo.create_run(RunRecord(
            run_id=run_id,
            job_name=PERSONAL_JOB,
            mode=mode,
            started_at=utc_now_iso(),
            finished_at=utc_now_iso(),
            status=RunStatus.COMPLETED.value,
            stats_json=json.dumps(stats),
        ))
        self.repo.add_run_items(_run_items(run_id, plan, "proposed"))
        self.repo.create_plan(plan_id, run_id, plan_fingerprint(settings))
        return plan_id

    def _refusal(self, move: PlannedMove, returned: set[str]) -> str | None:
        """Why a planned file must be left where it is, or None if it is still as planned."""
        try:
            info = move.src.lstat()
            if (
                not move.src.is_file()
                or (move.mtime_ns is None and info.st_mtime != move.src_mtime)
                or (move.mtime_ns is not None and info.st_mtime_ns != move.mtime_ns)
                or info.st_size != move.file_size
                or any(is_link(path) for path in (move.src, *move.src.parents, *move.dst.parents))
            ):
                return t("runner.changed_after_check", path=move.src)
            if move.file_id and move.file_id != str(self.platform.get_file_id(move.src)):
                return t("runner.source_replaced", path=move.src)
            # The confirmed destination is never swapped for another name.
            if self.platform.path_exists(move.dst):
                return t("runner.destination_taken", path=move.dst)
            if returned and personal_file_key(move.src, info) in returned:
                return t("runner.returned_since", path=move.src)
        except FileNotFoundError:
            return t("runner.source_gone", path=move.src)
        except OSError as exc:
            return str(exc)
        return None

    def _item_result(self, run_id: str, seq: int, status: str, detail: str | None = None) -> None:
        try:
            self.repo.set_run_item(run_id, seq, status, detail)
        except Exception as exc:
            # The file operation already has its own journal row; finish_items fills the gap.
            logging.getLogger(__name__).warning("Item result failed: %s", type(exc).__name__)

    def _recover(self, settings: PersonalSettings) -> None:
        """Reconciles moves interrupted by a crash before planning new ones."""
        report = self.recovery_engine.recover()
        if report and report.recovered_count > 0:
            self.emit_event("crash_recovery", count=report.recovered_count)
        if report.conflicts or report.desyncs:
            raise RuntimeError(t("runner.recovery_failed"))
        unresolved = self.journal_conn.fetchone(
            "SELECT COUNT(*) FROM operations WHERE state IN ('CONFLICT','DESYNC','CONFLICT_SRC_CHANGED')"
        )
        if unresolved and unresolved[0]:
            raise RuntimeError(t("runner.recovery_unresolved", count=unresolved[0]))
