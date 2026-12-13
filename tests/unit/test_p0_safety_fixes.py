"""Regression tests for P0 safety, crash-recovery, and system-condition fixes."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from kempt.core.db.connection import open_journal
from kempt.core.personal import Inbox, PersonalSettings, build_personal_plan
from kempt.core.planner.policy import PolicyGuard
from kempt.core.runner import KemptRunner
from kempt.core.tx.engine import TransactionEngine
from kempt.platform.base import PowerStatus, ReparsePointError
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_runner_check_system_conditions_power_idle_fullscreen(tmp_path: Path) -> None:
    """Verify check_system_conditions invokes real Platform methods instead of silently failing."""
    platform = FakePlatform()
    runner = KemptRunner(
        data_dir=tmp_path / "data",
        platform_inst=platform,
        event_callback=lambda _: None,
    )
    job = PersonalSettings(on_ac_only=True, idle_minutes=5, skip_fullscreen=True)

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
    assert reason and "The user is active" in reason
    platform.simulated_idle_seconds = 600.0

    # Fullscreen blocks
    platform.simulated_fullscreen = True
    ok, reason = runner.check_system_conditions(job)
    assert not ok
    assert reason and "full-screen" in reason


@pytest.mark.unit
def test_execute_move_rejects_reparse_point_before_resolve(tmp_path: Path) -> None:
    """Invariant I11: execute_move must reject reparse point source before resolving."""
    platform = FakePlatform()
    src = Path("C:/src/link.txt")
    dst = Path("C:/dst/link.txt")
    node = platform.add_file(src, b"payload")
    node.is_reparse_point = True

    with open_journal(tmp_path / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn, platform_inst=platform)
        run = engine.begin_run(job_name="reparse", acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        with pytest.raises(ReparsePointError):
            engine.execute_move(src, dst, tx_id=tx.tx_id, run_id=run.run_id)
        assert conn.fetchall("SELECT 1 FROM operations") == []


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
