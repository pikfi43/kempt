"""Regression tests for rollback self-reversal, partial rollback failure and the temp policy bypass."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from kempt.core.db.connection import JournalConnection, open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.planner.policy import PolicyGuard
from kempt.core.tx import RollbackManager, TransactionEngine
from kempt.platform import get_platform


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[JournalConnection]:
    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        yield conn
    finally:
        conn.close()


def _move(engine: TransactionEngine, pairs: list[tuple[Path, Path]]) -> str:
    run = engine.begin_run(acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)
    for src, dst in pairs:
        engine.execute_move(src, dst, tx.tx_id, run.run_id)
    engine.commit_transaction(tx.tx_id)
    engine.finish_run(run.run_id)
    return run.run_id


@pytest.mark.unit
@pytest.mark.parametrize("lookup", ["destination", "source"])
def test_second_file_rollback_does_not_undo_the_first(
    tmp_path: Path, journal: JournalConnection, lookup: str
) -> None:
    """Return file, let Kempt move it again, return it again: it must end up at the source."""
    repo = JournalRepository(journal)
    platform = get_platform()
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    rollback = RollbackManager(repository=repo, platform_inst=platform)
    (tmp_path / "inbox").mkdir()
    (tmp_path / "dest").mkdir()
    src = tmp_path / "inbox" / "report.pdf"
    dst = tmp_path / "dest" / "report.pdf"
    src.write_bytes(b"v1")

    _move(engine, [(src, dst)])
    first = rollback.rollback("file", str(dst))
    assert [r.status for r in first.results] == ["ROLLED_BACK"]
    assert src.exists() and not dst.exists()

    _move(engine, [(src, dst)])
    second = rollback.rollback("file", str(dst if lookup == "destination" else src))

    assert [r.status for r in second.results] == ["ROLLED_BACK"]
    assert src.read_bytes() == b"v1"
    assert not dst.exists()


@pytest.mark.unit
def test_locked_file_does_not_abort_the_rest_of_the_rollback(
    tmp_path: Path, journal: JournalConnection
) -> None:
    repo = JournalRepository(journal)
    platform = get_platform()
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    for name in ("a.txt", "b.txt"):
        (tmp_path / "in" / name).write_text(name)
    run_id = _move(
        engine,
        [(tmp_path / "in" / n, tmp_path / "out" / n) for n in ("a.txt", "b.txt")],
    )

    # b.txt is open in an editor: Python opens files without FILE_SHARE_DELETE, so the move fails.
    with (tmp_path / "out" / "b.txt").open("rb"):
        summary = RollbackManager(repository=repo, platform_inst=platform).rollback("run", run_id)

    statuses = {r.original_dst.name: r.status for r in summary.results}
    assert statuses == {"a.txt": "ROLLED_BACK", "b.txt": "FAILED"}
    assert (tmp_path / "in" / "a.txt").exists()
    assert (tmp_path / "out" / "b.txt").exists()
    assert journal.fetchone("SELECT COUNT(*) FROM rollback_log")[0] == 1
    assert journal.fetchall(
        "SELECT status FROM runs WHERE run_id LIKE 'rb_run_%' AND status = 'running'"
    ) == []

    # Once the file is closed, a second rollback finishes the job.
    retry = RollbackManager(repository=repo, platform_inst=platform).rollback("run", run_id)
    assert [r.status for r in retry.results] == ["ROLLED_BACK"]
    assert (tmp_path / "in" / "b.txt").exists()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (r"D:\Inbox\x.dll", r"C:\Windows\System32\Temp\x.dll"),
        (r"D:\Inbox\a.txt", r"C:\Program Files\Temp\a.txt"),
        (r"C:\Program Files\App\temp\cfg.ini", r"D:\Sorted\cfg.ini"),
        (r"D:\Inbox\a.txt", r"C:\Users\someone\AppData\Roaming\Temp\a.txt"),
    ],
)
def test_temp_folder_name_does_not_bypass_system_path_protection(src: str, dst: str) -> None:
    allowed, reason = PolicyGuard().check_operation(Path(src), Path(dst), "move")
    assert not allowed
    assert reason and "Invariant I4" in reason


@pytest.mark.unit
def test_user_temp_directory_is_still_allowed(tmp_path: Path) -> None:
    allowed, reason = PolicyGuard().check_operation(tmp_path / "a.txt", tmp_path / "b" / "a.txt", "move")
    assert allowed, reason
