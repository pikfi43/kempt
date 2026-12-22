"""Crash-consistency tests on a real SQLite journal and the real Windows filesystem.

Each crash is a child process that dies with os._exit() at a chosen point, so no except,
finally or context manager runs. The parent then runs recovery and checks that every user
file still exists with its original content, nothing was overwritten, the journal matches
the disk, and a second recovery changes nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from kempt.core.db import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import OpState
from kempt.core.planner.policy import PolicyGuard
from kempt.core.tx import (
    CrashRecoveryEngine,
    JournalWriteError,
    RecoveryDecision,
    RollbackManager,
    TransactionEngine,
)
from kempt.platform import get_platform
from kempt.platform.base import ReparsePointError

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs NTFS and Win32 APIs")

CHILD_PRELUDE = """
import os, sys
from pathlib import Path
from kempt.core.db import open_journal
from kempt.core.tx import TransactionEngine, RollbackManager
from kempt.platform import get_platform

base = Path(sys.argv[1])
conn = open_journal(base / "journal.db", auto_migrate=True)
platform = get_platform()
real_move = platform.move_file_atomic
"""


def run_child(base: Path, body: str) -> int:
    script = base / "child.py"
    script.write_text(CHILD_PRELUDE + textwrap.dedent(body), encoding="utf-8")
    result = subprocess.run([sys.executable, str(script), str(base)], capture_output=True, text=True, timeout=60)
    assert "Traceback" not in result.stderr, result.stderr
    return result.returncode


def setup_files(base: Path) -> tuple[Path, Path, bytes]:
    (base / "inbox").mkdir(parents=True)
    src = base / "inbox" / "report.pdf"
    dst = base / "inbox" / "Documents" / "report.pdf"
    content = os.urandom(4096)
    src.write_bytes(content)
    return src, dst, content


def recover_twice(base: Path) -> list[RecoveryDecision]:
    conn = open_journal(base / "journal.db", auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(JournalRepository(conn))
        first = engine.recover()
        second = engine.recover()
        assert second.recovered_count == 0, "recovery must be idempotent"
        return [action.decision for action in first.actions]
    finally:
        conn.close()


def op_states(base: Path) -> list[str]:
    conn = open_journal(base / "journal.db", auto_migrate=True)
    try:
        return [row["state"] for row in conn.fetchall("SELECT state FROM operations ORDER BY created_at")]
    finally:
        conn.close()


@pytest.mark.unit
def test_kill_after_prepared_before_move(tmp_path: Path) -> None:
    src, dst, content = setup_files(tmp_path)
    code = run_child(tmp_path, f"""
        def die(*args):
            os._exit(9)          # PREPARED is in the journal, the file has not moved
        platform.move_file_atomic = die
        engine = TransactionEngine(conn, platform)
        run = engine.begin_run(acquire_mutex=False); tx = engine.begin_transaction(run.run_id)
        engine.execute_move(Path(r"{src}"), Path(r"{dst}"), tx.tx_id, run.run_id)
    """)
    assert code == 9
    assert op_states(tmp_path) == ["PREPARED"]

    assert recover_twice(tmp_path) == [RecoveryDecision.ROLL_BACK]
    assert src.read_bytes() == content and not dst.exists()
    assert op_states(tmp_path) == [OpState.ABORTED.value]


@pytest.mark.unit
def test_kill_after_move_before_committed(tmp_path: Path) -> None:
    src, dst, content = setup_files(tmp_path)
    code = run_child(tmp_path, f"""
        def move_then_die(a, b):
            real_move(a, b)
            os._exit(9)          # the file moved, COMMITTED was never written
        platform.move_file_atomic = move_then_die
        engine = TransactionEngine(conn, platform)
        run = engine.begin_run(acquire_mutex=False); tx = engine.begin_transaction(run.run_id)
        engine.execute_move(Path(r"{src}"), Path(r"{dst}"), tx.tx_id, run.run_id)
    """)
    assert code == 9
    assert op_states(tmp_path) == ["PREPARED"]

    assert recover_twice(tmp_path) == [RecoveryDecision.ROLL_FORWARD]
    assert dst.read_bytes() == content and not src.exists()
    assert op_states(tmp_path) == [OpState.COMMITTED.value]


@pytest.mark.unit
def test_kill_after_move_with_replaced_destination_is_a_conflict(tmp_path: Path) -> None:
    """Same size and mtime but a different file at dst: identity is not proven, nothing is confirmed."""
    src, dst, content = setup_files(tmp_path)
    run_child(tmp_path, f"""
        def move_then_die(a, b):
            real_move(a, b)
            os._exit(9)
        platform.move_file_atomic = move_then_die
        engine = TransactionEngine(conn, platform)
        run = engine.begin_run(acquire_mutex=False); tx = engine.begin_transaction(run.run_id)
        engine.execute_move(Path(r"{src}"), Path(r"{dst}"), tx.tx_id, run.run_id)
    """)
    stat = dst.stat()
    replacement = dst.with_name("other.bin")
    replacement.write_bytes(b"x" * len(content))
    os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    dst.rename(tmp_path / "moved_away.pdf")
    replacement.rename(dst)

    assert recover_twice(tmp_path) == [RecoveryDecision.CONFLICT]
    assert (tmp_path / "moved_away.pdf").read_bytes() == content


@pytest.mark.unit
def test_kill_during_rollback_after_return_move(tmp_path: Path) -> None:
    src, dst, content = setup_files(tmp_path)
    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    engine = TransactionEngine(conn, get_platform())
    run = engine.begin_run(acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)
    engine.execute_move(src, dst, tx.tx_id, run.run_id)
    engine.commit_transaction(tx.tx_id)
    engine.finish_run(run.run_id)
    conn.close()

    code = run_child(tmp_path, f"""
        def move_then_die(a, b):
            real_move(a, b)
            os._exit(9)          # the file is back, neither row was updated
        platform.move_file_atomic = move_then_die
        RollbackManager(conn, platform).rollback("run", {json.dumps(run.run_id)})
    """)
    assert code == 9
    assert src.read_bytes() == content and not dst.exists()

    # Recovery confirms the compensating move and closes the pair; there is nothing left to return.
    assert recover_twice(tmp_path) == [RecoveryDecision.ROLL_FORWARD]
    assert sorted(op_states(tmp_path)) == [OpState.COMMITTED.value, OpState.ROLLED_BACK.value]
    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        again = RollbackManager(conn, get_platform()).rollback("run", run.run_id)
    finally:
        conn.close()
    assert again.results == []
    assert src.read_bytes() == content


@pytest.mark.unit
def test_journal_failure_before_move_leaves_file_in_place(tmp_path: Path, monkeypatch) -> None:
    src, dst, content = setup_files(tmp_path)
    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        repo = JournalRepository(conn)
        engine = TransactionEngine(repo, get_platform())
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)

        def disk_full(*_args, **_kwargs):
            raise OSError("database or disk is full")

        monkeypatch.setattr(repo, "create_operation", disk_full)
        with pytest.raises(JournalWriteError):
            engine.execute_move(src, dst, tx.tx_id, run.run_id)
    finally:
        conn.close()
    assert src.read_bytes() == content and not dst.exists()


@pytest.mark.unit
def test_rollback_refuses_to_start_without_a_journal_run(tmp_path: Path, monkeypatch) -> None:
    src, dst, content = setup_files(tmp_path)
    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        engine = TransactionEngine(conn, get_platform())
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        engine.execute_move(src, dst, tx.tx_id, run.run_id)
        manager = RollbackManager(conn, get_platform())

        def broken(*_args, **_kwargs):
            raise OSError("journal is read-only")

        monkeypatch.setattr(manager.repo, "create_run", broken)
        with pytest.raises(OSError, match="read-only"):
            manager.rollback("run", run.run_id)
    finally:
        conn.close()
    assert dst.read_bytes() == content and not src.exists()


def _make_junction(link: Path, target: Path) -> None:
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True
    )
    if result.returncode != 0:
        pytest.skip(f"cannot create a junction here: {result.stdout} {result.stderr}")


@pytest.mark.unit
def test_destination_below_a_junction_is_refused(tmp_path: Path) -> None:
    src, _, content = setup_files(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    _make_junction(tmp_path / "inbox" / "Documents", outside)
    dst = tmp_path / "inbox" / "Documents" / "report.pdf"

    allowed, reason = PolicyGuard(platform_inst=get_platform()).check_operation(src, dst, "move")
    assert not allowed and "I11" in (reason or "")

    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        engine = TransactionEngine(conn, get_platform())
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        with pytest.raises(ReparsePointError):
            engine.execute_move(src, dst, tx.tx_id, run.run_id)
        assert conn.fetchone("SELECT COUNT(*) FROM operations")[0] == 0
    finally:
        conn.close()
    assert src.read_bytes() == content and not any(outside.iterdir())


@pytest.mark.unit
def test_user_file_named_like_old_staging_file_survives_a_run(tmp_path: Path) -> None:
    """Older versions deleted any '.kempt_staging_*.tmp' older than 60 s during recovery."""
    from kempt.core.personal import Inbox, PersonalSettings
    from kempt.core.runner import KemptRunner

    inbox = tmp_path / "inbox"
    (inbox / "Documents").mkdir(parents=True)
    notes = inbox / "Documents" / ".kempt_staging_my_notes.tmp"
    notes.write_bytes(b"precious")
    os.utime(notes, (0, 0))
    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[Inbox(name="Inbox", path=str(inbox), routes={"documents": "Documents"})],
    )
    KemptRunner(data_dir=tmp_path / "data", event_callback=lambda _e: None).execute(settings, mode="auto")
    assert notes.read_bytes() == b"precious"


@pytest.mark.unit
def test_source_replaced_after_planning_is_not_moved(tmp_path: Path) -> None:
    """The runner re-checks the NTFS file id right before moving; a swapped file stays put."""
    from kempt.core.personal import Inbox, PersonalSettings
    from kempt.core.runner import KemptRunner

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    original = inbox / "report.pdf"
    original.write_bytes(b"A" * 100)
    os.utime(original, (1_700_000_000, 1_700_000_000))
    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[Inbox(name="Inbox", path=str(inbox), routes={"documents": "Documents"})],
    )

    def swap_on_plan(event) -> None:
        if event.type == "decision":
            original.rename(tmp_path / "kept_aside.pdf")
            original.write_bytes(b"B" * 100)  # same size, same mtime, different file
            os.utime(original, (1_700_000_000, 1_700_000_000))

    KemptRunner(data_dir=tmp_path / "data", event_callback=swap_on_plan).execute(settings, mode="auto")
    assert original.read_bytes() == b"B" * 100
    assert not (inbox / "Documents" / "report.pdf").exists()
