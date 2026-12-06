"""Regression tests for P0 safety, crash-recovery, and system-condition fixes."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.models.config import KemptConfig, JobConfig, SystemConditionsConfig
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RunRecord,
    RunStatus,
    TransactionRecord,
    TxStatus,
)
from kempt.core.personal import Inbox, PersonalSettings, build_personal_plan
from kempt.core.planner.policy import PolicyGuard
from kempt.core.runner import ExitCode, KemptRunner
from kempt.core.tx.engine import TransactionEngine
from kempt.core.tx.recovery import CrashRecoveryEngine, RecoveryDecision
from kempt.core.utils.hashing import hash_bytes_blake3
from kempt.platform.base import PowerStatus, ReparsePointError, SharingViolationError
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_runner_check_system_conditions_power_idle_fullscreen(tmp_path: Path) -> None:
    """Verify check_system_conditions invokes real Platform methods instead of silently failing."""
    platform = FakePlatform()
    runner = KemptRunner(
        config=KemptConfig(),
        data_dir=tmp_path / "data",
        platform_inst=platform,
        event_callback=lambda _: None,
    )
    job = JobConfig(
        id="cond-job",
        sources=["Downloads"],
        conditions=SystemConditionsConfig(on_ac=True, idle_minutes=5, skip_fullscreen=True),
    )

    # All clear
    assert runner.check_system_conditions(job) == (True, None)

    # Battery blocks
    platform.simulated_power = PowerStatus(
        is_ac_online=False, battery_percent=42, has_battery=True, is_charging=False
    )
    ok, reason = runner.check_system_conditions(job)
    assert not ok
    assert reason and "42%" in reason
    platform.simulated_power = PowerStatus(
        is_ac_online=True, battery_percent=100, has_battery=True, is_charging=False
    )

    # Active user blocks
    platform.simulated_idle_seconds = 10.0
    ok, reason = runner.check_system_conditions(job)
    assert not ok
    assert reason and "User active" in reason
    platform.simulated_idle_seconds = 600.0

    # Fullscreen blocks
    platform.simulated_fullscreen = True
    ok, reason = runner.check_system_conditions(job)
    assert not ok
    assert reason and "Fullscreen" in reason


@pytest.mark.unit
def test_cross_volume_failure_after_published_stays_published_and_recovers(tmp_path: Path) -> None:
    """If quarantining source fails after PUBLISHED, state must stay PUBLISHED so recovery finishes it."""
    platform = FakePlatform()
    src = Path("C:/src/report.pdf")
    dst = Path("D:/dst/report.pdf")
    platform.add_file(src, b"important pdf payload")

    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        repo = JournalRepository(conn)
        engine = TransactionEngine(repository=repo, platform_inst=platform)
        run = engine.begin_run(job_name="test", acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)

        # Fail the second move_file_atomic (which moves src -> quarantine after dst is published)
        calls = {"count": 0}

        def fail_on_quarantine(_args: object) -> None:
            calls["count"] += 1
            if calls["count"] == 2:
                raise SharingViolationError("Source briefly locked during quarantine")

        platform.fault_hooks["move_file_atomic"] = fail_on_quarantine

        with pytest.raises(SharingViolationError):
            engine.execute_move(src, dst, tx.tx_id, run.run_id)

        ops = repo.list_operations_by_tx(tx.tx_id)
        assert len(ops) == 1
        assert ops[0].state == OpState.PUBLISHED.value

        # Clear fault and run crash recovery -> must deterministically commit
        platform.fault_hooks.clear()
        recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
        report = recovery.recover()
        assert report.rolled_forward == 1
        assert repo.get_operation(ops[0].op_id).state == OpState.COMMITTED.value  # type: ignore[union-attr]
        assert platform._normalize_key(dst) in platform.nodes
        assert platform._normalize_key(src) not in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_copied_preserves_user_modified_source(tmp_path: Path) -> None:
    """COPIED/VERIFIED roll-forward must NOT quarantine source if user modified it after crash."""
    platform = FakePlatform()
    original = b"original bytes"
    modified = b"user edited bytes after crash"
    expected_hash = hash_bytes_blake3(original)

    src = Path("C:/src/notes.txt")
    dst = Path("D:/dst/notes.txt")
    staging = Path("D:/dst/.kempt_staging_mod.tmp")
    platform.add_file(src, modified)
    platform.add_file(staging, original)

    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        repo = JournalRepository(conn)
        repo.create_run(RunRecord(run_id="r1", job_name="j", status=RunStatus.RUNNING.value))
        repo.create_transaction(TransactionRecord(tx_id="t1", run_id="r1", status=TxStatus.ACTIVE.value))
        repo.create_operation(
            OperationRecord(
                op_id="op_mod",
                tx_id="t1",
                run_id="r1",
                src_path=str(src),
                dst_path=str(dst),
                staging_path=str(staging),
                file_size=len(original),
                src_mtime=100.0,
                state=OpState.COPIED.value,
                is_cross_volume=True,
                hash_blake3=expected_hash,
            )
        )

        report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()
        assert report.conflicts == 1
        assert report.actions[0].decision == RecoveryDecision.CONFLICT_SRC_CHANGED
        assert platform._normalize_key(src) in platform.nodes
        assert platform._normalize_key(dst) in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_uses_matching_quarantine_root(tmp_path: Path) -> None:
    """CrashRecoveryEngine must honor quarantine_root identically to TransactionEngine."""
    platform = FakePlatform()
    q_root = Path("C:/KemptQuarantine")
    src = Path("C:/src/a.txt")
    dst = Path("D:/dst/a.txt")
    q_path = q_root / "r1" / "op_q_a.txt"
    platform.add_file(dst, b"abc")
    platform.add_file(q_path, b"abc")

    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        repo = JournalRepository(conn)
        repo.create_run(RunRecord(run_id="r1", job_name="j", status=RunStatus.RUNNING.value))
        repo.create_transaction(TransactionRecord(tx_id="t1", run_id="r1", status=TxStatus.ACTIVE.value))
        repo.create_operation(
            OperationRecord(
                op_id="op_q",
                tx_id="t1",
                run_id="r1",
                src_path=str(src),
                dst_path=str(dst),
                file_size=3,
                src_mtime=100.0,
                state=OpState.PUBLISHED.value,
                is_cross_volume=True,
            )
        )

        report = CrashRecoveryEngine(
            repository=repo, platform_inst=platform, quarantine_root=q_root
        ).recover()
        assert report.rolled_forward == 1
        assert repo.get_operation("op_q").state == OpState.COMMITTED.value  # type: ignore[union-attr]
    finally:
        conn.close()


@pytest.mark.unit
def test_execute_move_rejects_reparse_point_before_resolve(tmp_path: Path) -> None:
    """Invariant I11: execute_move must reject reparse point source before resolving."""
    platform = FakePlatform()
    src = Path("C:/src/link.txt")
    dst = Path("C:/dst/link.txt")
    node = platform.add_file(src, b"payload")
    node.is_reparse_point = True

    engine = TransactionEngine(platform_inst=platform)
    with pytest.raises(ReparsePointError):
        engine.execute_move(src, dst, tx_id="t1", run_id="r1")


@pytest.mark.unit
def test_personal_plan_enforces_max_gb_limit(tmp_path: Path) -> None:
    """PersonalSettings.max_gb defers excess files beyond the configured byte budget."""
    inbox_dir = tmp_path / "Downloads"
    inbox_dir.mkdir()
    old = time.time() - 7200
    for name in ("a.txt", "b.txt"):
        p = inbox_dir / name
        p.write_bytes(b"x" * 2048)
        os.utime(p, (old, old))

    settings = PersonalSettings(
        min_age_minutes=0,
        max_gb=1.0 / (1024 * 1024),  # ~1024 bytes budget -> 1st moves, 2nd deferred
        inboxes=[Inbox(name="Downloads", path=str(inbox_dir), routes={"documents": "Documents"})],
    )
    platform = FakePlatform()
    plan, scanned, deferred = build_personal_plan(
        settings, platform, PolicyGuard(platform), "run1", tmp_path / "PAUSE"
    )
    assert scanned == 2
    assert len(plan.planned_moves) == 1
    assert deferred == 1


@pytest.mark.unit
def test_runner_sweeps_orphaned_staging_on_auto_run(tmp_path: Path) -> None:
    """Auto run passes search_roots to CrashRecoveryEngine so old orphaned staging files are swept."""
    inbox_dir = tmp_path / "Downloads"
    docs_dir = inbox_dir / "Documents"
    docs_dir.mkdir(parents=True)
    orphan = docs_dir / ".kempt_staging_orphan.tmp"
    orphan.write_bytes(b"stale")
    old = time.time() - 3600
    os.utime(orphan, (old, old))

    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[Inbox(name="Downloads", path=str(inbox_dir), routes={"documents": "Documents"})],
    )
    runner = KemptRunner(
        config=KemptConfig(),
        data_dir=tmp_path / "data",
        event_callback=lambda _: None,
    )
    code = runner.execute_job("personal-sort", mode="auto", personal=settings)
    assert code == ExitCode.SUCCESS
    assert not orphan.exists()
