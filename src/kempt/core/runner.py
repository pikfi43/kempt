"""Core execution runner coordinating pre-checks, mutex, scanning, planning, and transactions.

Invariants:
    I3: Dual SQLite crash consistency.
    I6: Emergency limits fuse.
    I10: Single writer mutex (Global\\Kempt.Run).
    I14: Deterministic rule execution.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Any

from kempt.core.db.connection import open_journal
from kempt.core.db.index_db import IndexDatabase
from kempt.core.db.repository import JournalRepository
from kempt.core.inspect import DetectorEngine, FileInspector
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.models.config import (
    KemptConfig,
    JobConfig,
    RuleConfig,
    SystemConditionsConfig,
)
from kempt.core.models.metadata import FileMetadata, InspectionStage
from kempt.core.models.records import (
    ReviewItemRecord,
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
)
from kempt.core.personal_review import RETURNED
from kempt.core.planner import EmergencyFuse, EmergencyFuseTripped, Planner, PolicyGuard
from kempt.core.rules import RulesEngine
from kempt.core.scan import FileScanner
from kempt.core.tx import CrashRecoveryEngine, JournalUpdateError, TransactionEngine
from kempt.platform import get_platform
from kempt.platform.base import Platform


class ExitCode(IntEnum):
    """Standardized Kempt CLI process exit codes (Specification §11.2)."""

    SUCCESS = 0       # All operations completed without pending review
    REVIEW_PENDING = 10 # Completed, but items were staged into Review queue
    WARNING_SKIP = 20  # Run skipped due to system conditions or mutex contention
    ERROR = 30         # Operational or configuration error
    FUSE_TRIPPED = 40  # Emergency fuse circuit breaker tripped


@dataclass(slots=True)
class RunEvent:
    """IPC JSONL event for streaming real-time status to CLI/GUI (Specification §11.3)."""

    type: str
    v: int = 1
    data: dict[str, Any] = None  # type: ignore[assignment]

    def to_jsonl(self) -> str:
        d = {"v": self.v, "type": self.type}
        if self.data:
            d.update(self.data)
        return json.dumps(d, ensure_ascii=False)


class KemptRunner:
    """Single-writer execution runner governing the entire file organization lifecycle."""

    def __init__(
        self,
        config: KemptConfig,
        data_dir: Path | str,
        platform_inst: Platform | None = None,
        event_callback: Callable[[RunEvent], None] | None = None,
    ) -> None:
        self.config = config
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.platform = platform_inst or get_platform()
        self.event_callback = event_callback

        # Initialize databases
        self.journal_path = self.data_dir / "journal.db"
        self.index_path = self.data_dir / "index.db"

        self.journal_conn = open_journal(self.journal_path, auto_migrate=True)
        self.repo = JournalRepository(self.journal_conn)
        self.index_db = IndexDatabase(self.index_path)

        # Core subsystems
        self.tx_engine = TransactionEngine(repository=self.repo, platform_inst=self.platform)
        self.recovery_engine = CrashRecoveryEngine(
            repository=self.repo,
            platform_inst=self.platform,
            quarantine_root=self.tx_engine.quarantine_root,
        )
        self.inspector = FileInspector(index_db=self.index_db, detectors=DetectorEngine())
        self.policy_guard = PolicyGuard(platform_inst=self.platform)

    def emit_event(self, event_type: str, **kwargs: Any) -> None:
        """Dispatches JSONL event to callback or stdout."""
        evt = RunEvent(type=event_type, data=kwargs)
        if self.event_callback:
            self.event_callback(evt)
        else:
            # When stdout JSONL format is active
            print(evt.to_jsonl(), flush=True)

    def check_system_conditions(self, job: JobConfig) -> tuple[bool, str | None]:
        """Checks power, idle time, and fullscreen status according to job settings."""
        conds = getattr(job, "conditions", None) or getattr(job, "system_conditions", None)
        if not conds:
            return True, None

        # 1. AC Power Check
        on_ac = getattr(conds, "on_ac", None)
        if on_ac is None:
            on_ac = getattr(conds, "power_ac_only", False)
        if on_ac:
            try:
                power = self.platform.get_power_status()
                if not power.is_ac_online:
                    return (
                        False,
                        f"System running on battery power ({power.battery_percent}% remaining). AC power required.",
                    )
            except Exception as exc:
                self.emit_event("warning", message=f"Power status check failed: {exc}")

        # 2. User Idle Check
        idle_min = getattr(conds, "idle_minutes", 0)
        idle_sec = getattr(conds, "user_idle_seconds", idle_min * 60)
        if idle_sec > 0:
            try:
                idle = self.platform.get_idle_seconds()
                if idle < idle_sec:
                    return False, f"User active ({idle:.1f}s idle < {idle_sec}s required)."
            except Exception as exc:
                self.emit_event("warning", message=f"Idle status check failed: {exc}")

        # 3. Fullscreen App Check
        skip_fs = getattr(conds, "skip_fullscreen", False) or getattr(conds, "fullscreen_suppress", False)
        if skip_fs:
            try:
                if self.platform.is_fullscreen_active():
                    return False, "Fullscreen application or game active."
            except Exception as exc:
                self.emit_event("warning", message=f"Fullscreen check failed: {exc}")

        return True, None

    def execute_job(
        self,
        job_name: str,
        mode: str = "auto",
        stream_jsonl: bool = True,
        personal: PersonalSettings | None = None,
    ) -> ExitCode:
        """Executes a full run for the specified job."""
        job = next((j for j in self.config.jobs_cfg.jobs if j.id == job_name), None)
        if job_name == PERSONAL_JOB and personal is not None:
            job = JobConfig(
                id=PERSONAL_JOB,
                sources=[PERSONAL_JOB],
                conditions=SystemConditionsConfig(
                    on_ac=personal.on_ac_only,
                    idle_minutes=personal.idle_minutes,
                    skip_fullscreen=personal.skip_fullscreen,
                ),
            )
        elif not job:
            # Fallback to default job definition if not explicitly declared in jobs.toml
            if job_name in ("daily-evening", "daily-sort"):
                job = JobConfig(
                    id=job_name,
                    sources=["Downloads", "Desktop"],
                    rules=["*"],
                    mode="auto" if job_name == "daily-sort" else "shadow",
                )
            else:
                self.emit_event("error", message=f"Job '{job_name}' not found in configuration")
                return ExitCode.ERROR

        pause_file = self.data_dir.parent / "PAUSE"
        cancel_file = self.data_dir.parent / "CANCEL"
        if cancel_file.exists():
            try:
                self.tx_engine.purge_manager.purge_file(cancel_file, confirmed=True)
            except Exception:
                pass
        if not job.enabled or pause_file.exists():
            self.emit_event("run_skipped", reason="Уборка приостановлена или задание отключено.")
            return ExitCode.WARNING_SKIP

        # Invariant I10: Acquire named runner mutex Global\Kempt.Run
        try:
            mutex = self.platform.acquire_runner_mutex(timeout_ms=500)
        except Exception as e:
            self.emit_event("warning", code="W_MUTEX_LOCKED", message=f"Another Kempt instance is running: {e}")
            return ExitCode.WARNING_SKIP

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        actual_run_id: str | None = None
        tx_id: str | None = None

        try:
            self.emit_event("run_started", run_id=run_id, job=job_name, mode=mode)
            # 1. Pre-check system conditions
            can_run, reason = self.check_system_conditions(job)
            if not can_run:
                self.emit_event("run_skipped", run_id=run_id, reason=reason)
                return ExitCode.WARNING_SKIP

            # 2. Crash recovery check on startup
            if mode == "auto":
                search_roots: list[Path] = []
                if personal is not None:
                    for inbox in personal.inboxes:
                        root = Path(inbox.path)
                        search_roots.append(root)
                        for folder in filter(None, inbox.routes.values()):
                            search_roots.append(root / folder)
                else:
                    for dest in self.config.destinations_cfg.destinations:
                        d_path = getattr(dest, "root", None) or getattr(dest, "path", None)
                        if d_path:
                            search_roots.append(Path(d_path))
                report = self.recovery_engine.recover(search_roots=search_roots or None)
                if report and report.recovered_count > 0:
                    self.emit_event("crash_recovery", count=report.recovered_count)
                if report.conflicts or report.desyncs:
                    raise RuntimeError(
                        "Не удалось восстановить предыдущую операцию. Проверьте историю до следующей уборки."
                    )
                unresolved = self.journal_conn.fetchone(
                    "SELECT COUNT(*) FROM operations WHERE state IN ('CONFLICT','DESYNC','CONFLICT_SRC_CHANGED')"
                )
                if unresolved and unresolved[0]:
                    raise RuntimeError(
                        f"Есть неразрешённые проблемы восстановления: {unresolved[0]}. Откройте историю."
                    )

            # 3. Collect active rules
            all_rules: list[RuleConfig] = []
            for r in self.config.rules:
                if "*" in job.rules or r.id in job.rules:
                    all_rules.append(r)

            rules_engine = RulesEngine(all_rules)

            # Determine primary destination root
            dest_root = self.data_dir / "Organized"
            primary_dest = next((dest for dest in self.config.destinations_cfg.destinations if dest.enabled), None)
            if primary_dest:
                d_path = getattr(primary_dest, "root", None) or getattr(primary_dest, "path", None)
                if d_path:
                    dest_root = Path(d_path)

            # 4. Emergency Fuse Setup (Invariant I6)
            max_moves = getattr(job.limits, "max_files", 500)
            max_bytes = int(getattr(job.limits, "max_gb", 10.0) * 1024 * 1024 * 1024)
            max_errors = getattr(job.limits, "max_errors", 5)

            fuse = EmergencyFuse(
                max_moves=max_moves,
                max_bytes=max_bytes,
                max_errors=max_errors,
            )

            planner = Planner(
                rules_engine=rules_engine,
                destination_root=dest_root,
                policy_guard=self.policy_guard,
                fuse=fuse,
            )

            # 5. Scan & Inspect Files
            scanned_files: list[FileMetadata] = []
            scanner = FileScanner(platform=self.platform, min_age_seconds=0.0)

            scanned_bytes = 0
            for src_name in job.sources:
                src_conf = next(
                    (s for s in self.config.sources_cfg.sources if s.id == src_name),
                    None,
                )
                if src_conf and not src_conf.enabled:
                    continue
                if src_conf and src_conf.path:
                    src_path = Path(src_conf.path)
                elif src_name.lower() in ("downloads", "загрузки"):
                    src_path = Path.home() / "Downloads"
                elif src_name.lower() in ("desktop", "рабочий стол"):
                    src_path = Path.home() / "Desktop"
                else:
                    continue

                if not src_path.exists():
                    continue

                is_recursive = src_conf.recursive if src_conf else False
                for meta in scanner.scan_path(src_path, recursive=is_recursive):
                    # Progressively inspect to S2
                    self.inspector.inspect_file(meta, target_stage=InspectionStage.S2)
                    scanned_files.append(meta)
                    scanned_bytes += meta.size_bytes
                    self.emit_event(
                        "scan_progress",
                        scanned=len(scanned_files),
                        latest=str(meta.path),
                        bytes=scanned_bytes,
                    )

            # 6. Build Plan
            deferred = 0
            scanned = len(scanned_files)
            l2: L2KNNClassifier | None = None
            l2_dirty = False
            l2_path = self.data_dir / "l2_profiles.json"
            if personal is not None:
                returned = {row["item_id"] for row in self.journal_conn.fetchall(
                    "SELECT item_id FROM review_queue WHERE reason = ? AND status = 'rejected'", (RETURNED,),
                )}
                l2 = L2KNNClassifier.load(l2_path)
                plan, scanned, deferred = build_personal_plan(
                    personal,
                    self.platform,
                    self.policy_guard,
                    run_id,
                    pause_file,
                    returned,
                    l2_classifier=l2 if l2.projects else None,
                )
            else:
                plan = planner.build_plan(scanned_files, run_id=run_id)
            if pause_file.exists() or cancel_file.exists():
                self.emit_event("run_skipped", reason="Уборка остановлена до перемещения файлов.")
                return ExitCode.WARNING_SKIP
            for reason in dict.fromkeys(plan.policy_blocks):
                self.emit_event("warning", message=reason)

            for move in plan.planned_moves:
                self.emit_event(
                    "decision",
                    file=str(move.src),
                    destination=str(move.dst),
                    tier="L1",
                    rule=move.rule_id,
                    confidence=1.0,
                    reason=move.explanation,
                )

            # 7. Execute according to Mode
            moves_executed = 0
            errors = 0
            to_review = sum(move.rule_id == "review" for move in plan.planned_moves)
            reviewed = 0
            stats: dict[str, Any] = {
                "scanned": scanned, "planned": len(plan.planned_moves), "reviews": len(plan.review_items),
                "skipped": plan.skipped_count, "deferred": deferred, "bytes": plan.total_bytes,
                "warnings": len(set(plan.policy_blocks)),
            }
            if mode == "auto":
                # Start transactional run in journal.db
                run_rec = self.tx_engine.begin_run(job_name=job_name, mode=RunMode.AUTO, acquire_mutex=False)
                actual_run_id = run_rec.run_id
                if plan.planned_moves:
                    tx_id = self.tx_engine.begin_transaction(run_id=actual_run_id).tx_id

                # Execute planned moves
                for move in plan.planned_moves:
                    if pause_file.exists() or cancel_file.exists():
                        deferred += len(plan.planned_moves) - moves_executed - errors
                        break
                    try:
                        if personal is not None:
                            st = move.src.lstat()
                            if (not move.src.is_file() or st.st_mtime != move.src_mtime
                                    or st.st_size != move.file_size
                                    or any(is_link(path) for path in (move.src, *move.src.parents, *move.dst.parents))):
                                raise ValueError(f"Файл или папка изменились после проверки: {move.src}")
                            if move.file_id:
                                current_id = self.platform.get_file_id(move.src)
                                if not current_id or move.file_id != f"{current_id[0]}:{current_id[1]}":
                                    raise ValueError(f"Исходный файл был заменён: {move.src}")
                        assert tx_id is not None
                        op = self.tx_engine.execute_move(
                            src=move.src,
                            dst=move.dst,
                            tx_id=tx_id,
                            run_id=actual_run_id,
                        )
                        moves_executed += 1
                        reviewed += move.rule_id == "review"
                        if l2 is not None and move.l2_profile_id:
                            l2.track_prediction(op.op_id, move.l2_profile_id)
                            l2_dirty = True
                        if move.review_reason:
                            try:
                                key = personal_file_key(move.dst, move.dst.lstat())
                                if self.repo.get_review_item(key) is None:
                                    self.repo.create_review_item(ReviewItemRecord(
                                        item_id=key, op_id=op.op_id, src_path=str(move.src),
                                        proposed_dst=str(move.dst), reason=move.review_reason,
                                    ))
                                if l2 is not None and move.l2_profile_id:
                                    l2.track_prediction(key, move.l2_profile_id)
                                    l2_dirty = True
                            except (OSError, sqlite3.Error) as exc:
                                self.emit_event("warning", message=str(exc))
                        self.emit_event("tx_state", op_id=op.op_id, state="COMMITTED", src=str(move.src), dst=str(move.dst))
                    except JournalUpdateError:
                        raise
                    except Exception as exc:
                        errors += 1
                        self.emit_event("tx_state", op_id="error", state="FAILED", error=str(exc))
                        if errors >= max_errors:
                            deferred += len(plan.planned_moves) - moves_executed - errors
                            break

                if tx_id:
                    if errors:
                        self.tx_engine.abort_transaction(tx_id)
                    else:
                        self.tx_engine.commit_transaction(tx_id)
                    tx_id = None

                if l2 is not None and l2_dirty:
                    try:
                        l2.save(l2_path)
                    except Exception as exc:
                        self.emit_event("warning", message=f"Не удалось сохранить историю прогнозов L2: {exc}")

                # Enqueue review items to journal.db
                for rev in plan.review_items:
                    self.repo.create_review_item(rev)
                    self.emit_event("review_added", item_id=rev.item_id, file=rev.src_path, reason=rev.reason)

                stats.update(moves=moves_executed, to_review=reviewed, errors=errors, deferred=deferred)
                self.tx_engine.finish_run(
                    run_id=actual_run_id,
                    status=RunStatus.ABORTED if errors else RunStatus.COMPLETED,
                    stats_json=json.dumps(stats),
                )

            elif mode in ("dry-run", "shadow", "review"):
                if mode == "dry-run":
                    self.emit_event(
                        "dry_run_summary",
                        moves=len(plan.planned_moves),
                        reviews=len(plan.review_items),
                        skipped=plan.skipped_count,
                        bytes=plan.total_bytes,
                    )

                # Persist non-auto run in journal.db runs table for history & day tracking
                try:
                    stats.update(to_review=to_review)
                    run_record = RunRecord(
                        run_id=run_id,
                        job_name=job_name,
                        mode=mode,
                        started_at=utc_now_iso(),
                        finished_at=utc_now_iso(),
                        status=RunStatus.COMPLETED.value,
                        stats_json=json.dumps(stats),
                    )
                    self.repo.create_run(run_record)
                except Exception:
                    pass

            self.emit_event(
                "run_finished",
                run_id=actual_run_id or run_id,
                status="PARTIAL" if errors else "COMPLETED",
                moves=moves_executed if mode == "auto" else len(plan.planned_moves),
                review=len(plan.review_items),
                skipped=plan.skipped_count,
                scanned=scanned,
                to_review=reviewed if mode == "auto" else to_review,
                errors=errors,
                deferred=deferred,
                warnings=len(set(plan.policy_blocks)),
                paused=pause_file.exists() or cancel_file.exists(),
            )

            if errors:
                return ExitCode.ERROR
            if plan.review_items:
                return ExitCode.REVIEW_PENDING
            return ExitCode.SUCCESS

        except EmergencyFuseTripped as e:
            self.emit_event("fuse_tripped", error=str(e))
            return ExitCode.FUSE_TRIPPED
        except Exception as e:
            if tx_id:
                self.tx_engine.abort_transaction(tx_id)
            if actual_run_id:
                self.tx_engine.finish_run(actual_run_id, RunStatus.ABORTED, error_msg=str(e))
            else:
                self.repo.create_run(RunRecord(
                    run_id=run_id, job_name=job_name, mode=mode,
                    finished_at=utc_now_iso(), status=RunStatus.ABORTED.value, error_msg=str(e),
                ))
            self.emit_event("error", message=f"Run failed: {e}")
            return ExitCode.ERROR
        finally:
            if cancel_file.exists():
                try:
                    self.tx_engine.purge_manager.purge_file(cancel_file, confirmed=True)
                except Exception:
                    pass
            # Release single writer mutex
            try:
                mutex.release()
            except Exception:
                pass
