"""Recovery settles the operation, the return mark, the transaction and the run together."""

from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner

from kempt.cli.app import cli
from kempt.core.db import CURRENT_SCHEMA_VERSION, JournalRepository, open_journal
from kempt.core.db.schema import load_migration, split_statements
from kempt.core.models.records import OpState, RunItemRecord
from kempt.core.personal import Inbox, PersonalSettings, save_personal
from kempt.core.personal_review import pending_review
from kempt.core.runner import KemptRunner
from kempt.core.tx import CrashRecoveryEngine, RollbackManager, TransactionEngine
from kempt.platform import get_platform
from kempt.platform.base import PlatformError

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs NTFS and Win32 APIs")


class Crash(BaseException):
    """Stands in for a killed process: ordinary error handling must not see it."""


def _settings(inbox: Path) -> PersonalSettings:
    return PersonalSettings(
        min_age_minutes=0,
        inboxes=[Inbox(name="Inbox", path=str(inbox), routes={"documents": "Documents"})],
    )


def _inbox(tmp_path: Path, *names: str) -> Path:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for name in names:
        (inbox / name).write_text(name, encoding="utf-8")
    return inbox


def test_abandoned_run_and_transaction_are_closed(tmp_path: Path, monkeypatch) -> None:
    conn = open_journal(tmp_path / "journal.db")
    try:
        engine = TransactionEngine(conn, get_platform())
        repo = JournalRepository(conn)
        inbox = _inbox(tmp_path, "a.txt", "b.txt")
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        repo.add_run_items([
            RunItemRecord(run.run_id, seq, str(inbox / name), str(inbox / "Documents" / name))
            for seq, name in enumerate(("a.txt", "b.txt"))
        ])
        engine.execute_move(inbox / "a.txt", inbox / "Documents" / "a.txt", tx.tx_id, run.run_id)

        report = CrashRecoveryEngine(conn).recover()
        assert report.runs_closed == [run.run_id]
        row = conn.fetchone("SELECT status, outcome, finished_at FROM runs")
        assert (row["status"], row["outcome"]) == ("recovered", "interrupted") and row["finished_at"]
        assert conn.fetchone("SELECT status FROM transactions")["status"] == "committed"
        assert [item.status for item in repo.list_run_items(run.run_id)] == ["moved", "cancelled"]
        assert CrashRecoveryEngine(conn).recover().runs_closed == []
    finally:
        conn.close()


def test_return_interrupted_after_the_move_keeps_the_file_at_home(tmp_path: Path, monkeypatch) -> None:
    inbox = _inbox(tmp_path, "note.txt")
    data = tmp_path / "data"
    runner = KemptRunner(data, event_callback=lambda _: None)
    runner.execute(_settings(inbox))
    run_id = runner.journal_conn.fetchone("SELECT run_id FROM runs")["run_id"]
    platform = get_platform()
    real_move = platform.move_file_atomic

    def move_then_die(src: Path, dst: Path) -> None:
        real_move(src, dst)
        raise Crash

    monkeypatch.setattr(platform, "move_file_atomic", move_then_die)
    with pytest.raises(Crash):
        RollbackManager(runner.journal_conn, platform).rollback("run", run_id)
    monkeypatch.undo()
    runner.journal_conn.close()
    assert (inbox / "note.txt").is_file()

    # The next ordinary cleanup recovers first and must not take the returned file again.
    again = KemptRunner(data, event_callback=lambda _: None)
    try:
        again.execute(_settings(inbox))
        assert (inbox / "note.txt").is_file()
        assert again.journal_conn.fetchone(
            "SELECT count(*) FROM runs WHERE status = 'running'")[0] == 0
        assert again.journal_conn.fetchone(
            "SELECT count(*) FROM transactions WHERE status = 'active'")[0] == 0
        states = sorted(row["state"] for row in again.journal_conn.fetchall("SELECT state FROM operations"))
        assert states == ["COMMITTED", "ROLLED_BACK"]
    finally:
        again.journal_conn.close()


def test_undoing_a_return_puts_the_file_back_in_the_queue(tmp_path: Path) -> None:
    inbox, data, config = tmp_path / "inbox", tmp_path / "data", tmp_path / "config"
    held = inbox / "_Review" / "sample.abc"
    held.parent.mkdir(parents=True)
    home = inbox / "sample.abc"
    home.write_bytes(b"sample")
    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[Inbox(name="Inbox", path=str(inbox), routes={"review": "_Review"})],
    )
    save_personal(config, settings)
    with closing(open_journal(data / "journal.db")) as conn:
        engine = TransactionEngine(conn, get_platform())
        sorting = engine.begin_run(job_name="personal-sort", acquire_mutex=False)
        tx = engine.begin_transaction(sorting.run_id)
        original = engine.execute_move(home, held, tx.tx_id, sorting.run_id)
        key = pending_review(conn.raw, settings.inboxes[0], held).key

    result = CliRunner().invoke(cli, [
        "review", "personal-action", "return", "--source-root", str(inbox), "--file", str(held),
        "--key", key, "--config-dir", str(config), "--data-dir", str(data),
    ])
    assert result.exit_code == 0, result.output and home.is_file()

    with closing(open_journal(data / "journal.db")) as conn:
        returned = conn.fetchone("SELECT run_id FROM runs WHERE job_name = 'review-return'")
        undo = RollbackManager(conn, get_platform()).rollback("run", returned["run_id"])

        assert undo.reverted_count == 1 and held.is_file()
        assert conn.fetchone(
            "SELECT count(*) FROM review_queue WHERE reason = 'personal:return'")[0] == 0
        item = pending_review(conn.raw, settings.inboxes[0], held)
        assert item is not None and (item.original, item.op_id) == (home, original.op_id)


def test_a_move_the_journal_could_not_confirm_is_reported_after_recovery(
    tmp_path: Path, monkeypatch
) -> None:
    inbox = _inbox(tmp_path, "note.txt")
    data = tmp_path / "data"
    real_update = JournalRepository.update_operation_state

    def locked_on_commit(self, op_id, state, *args, **kwargs):
        if state == OpState.COMMITTED:
            raise sqlite3.OperationalError("database is locked")
        return real_update(self, op_id, state, *args, **kwargs)

    monkeypatch.setattr(JournalRepository, "update_operation_state", locked_on_commit)
    runner = KemptRunner(data, event_callback=lambda _: None)
    runner.execute(_settings(inbox))
    monkeypatch.undo()
    conn = runner.journal_conn
    try:
        status = "SELECT status FROM run_items"
        assert (inbox / "Documents" / "note.txt").is_file()
        assert conn.fetchone(status)["status"] == "planned"  # not judged yet

        CrashRecoveryEngine(conn).recover()
        assert conn.fetchone(status)["status"] == "moved"
    finally:
        conn.close()


def _old_journal(path: Path, inbox: Path) -> None:
    """A journal as 0.2.2 left it after a move and a crash-interrupted return."""
    _, script = load_migration(1)
    with closing(sqlite3.connect(path)) as raw:
        for statement in split_statements(script):
            raw.execute(statement)
        raw.execute("PRAGMA user_version = 1")
        stamp = "2026-01-01T00:00:0{}+00:00"
        moved = str(inbox / "Documents" / "note.txt")
        home = str(inbox / "note.txt")
        file_id = str(get_platform().get_file_id(inbox / "note.txt"))
        for index, (run_id, job, src, dst, status) in enumerate((
            ("run_a", "personal-sort", home, moved, "completed"),
            ("rb_run_b", "rollback_run", moved, home, "running"),
        )):
            raw.execute(
                "INSERT INTO runs (run_id, job_name, mode, started_at, status) VALUES (?,?,'auto',?,?)",
                (run_id, job, stamp.format(index), status),
            )
            raw.execute(
                "INSERT INTO transactions VALUES (?,?,'active',?,?)",
                (f"tx{index}", run_id, stamp.format(index), stamp.format(index)),
            )
            raw.execute(
                """INSERT INTO operations (op_id, tx_id, run_id, src_path, dst_path, file_size,
                       src_mtime, src_file_id, state, created_at, updated_at)
                   VALUES (?,?,?,?,?,8,0,?,'COMMITTED',?,?)""",
                (f"op{index}", f"tx{index}", run_id, src, dst, file_id,
                 stamp.format(index), stamp.format(index)),
            )
        raw.commit()


def test_upgrade_backs_up_and_reconciles_an_old_journal(tmp_path: Path) -> None:
    inbox = _inbox(tmp_path, "note.txt")
    journal = tmp_path / "journal.db"
    _old_journal(journal, inbox)

    conn = open_journal(journal)
    try:
        assert conn.fetchone("PRAGMA user_version")[0] == CURRENT_SCHEMA_VERSION
        CrashRecoveryEngine(conn).recover()
        states = dict(conn.fetchall("SELECT op_id, state FROM operations"))
        assert states == {"op0": "ROLLED_BACK", "op1": "COMMITTED"}
        assert conn.fetchone(
            "SELECT count(*) FROM review_queue WHERE reason = 'personal:return'")[0] == 1
        assert conn.fetchone("SELECT count(*) FROM runs WHERE status = 'running'")[0] == 0
    finally:
        conn.close()

    backups = list((tmp_path / "backups").glob("journal-v1-*.db"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as raw:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
        assert raw.execute("SELECT count(*) FROM operations").fetchone()[0] == 2
    open_journal(journal).close()
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_held_source_cannot_be_changed_or_replaced(tmp_path: Path) -> None:
    inbox = _inbox(tmp_path, "note.txt")
    source = inbox / "note.txt"
    target = inbox / "Documents" / "note.txt"
    platform = get_platform()

    with platform.pin_move(source) as pin:
        with pytest.raises(OSError):
            source.write_text("changed", encoding="utf-8")
        with pytest.raises(OSError):
            source.rename(inbox / "moved-away.txt")
        with pytest.raises(OSError):
            source.unlink()
        target.parent.mkdir()
        pin.bind_destination(target.parent)
        with pytest.raises(OSError):
            target.parent.rename(inbox / "Swapped")
        platform.move_file_atomic(source, target)
    assert target.read_text(encoding="utf-8") == "note.txt" and not source.exists()


def test_held_move_never_replaces_an_existing_file(tmp_path: Path) -> None:
    inbox = _inbox(tmp_path, "note.txt")
    target = inbox / "Documents" / "note.txt"
    target.parent.mkdir()
    target.write_text("keep me", encoding="utf-8")
    platform = get_platform()

    with platform.pin_move(inbox / "note.txt"), pytest.raises(PlatformError):
        platform.move_file_atomic(inbox / "note.txt", target)
    assert target.read_text(encoding="utf-8") == "keep me"
    assert (inbox / "note.txt").read_text(encoding="utf-8") == "note.txt"


def test_unicode_names_move_through_the_held_handle(tmp_path: Path) -> None:
    deep = tmp_path / "Мои документы — 2026" / "отчёты ½ №3"
    platform = get_platform()
    platform.make_dirs(deep)
    source = tmp_path / "отчёт — итог.txt"
    source.write_text("данные", encoding="utf-8")
    target = deep / source.name
    with platform.pin_move(source):
        platform.move_file_atomic(source, target)
    assert not source.exists()
    assert target.read_text(encoding="utf-8") == "данные"
