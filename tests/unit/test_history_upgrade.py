"""History written by an older version is visible as soon as it is read."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from kempt.core.db.schema import load_migration, split_statements
from kempt.gui.services.history import history_page
from kempt.platform import get_platform

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Win32 APIs")


def _version_one_journal(data: Path) -> Path:
    data.mkdir()
    path = data / "journal.db"
    _, script = load_migration(1)
    with closing(sqlite3.connect(path)) as raw:
        for statement in split_statements(script):
            raw.execute(statement)
        raw.execute("PRAGMA user_version = 1")
        raw.execute(
            "INSERT INTO runs (run_id, job_name, mode, started_at, status)"
            " VALUES ('run_a', 'personal-sort', 'auto', '2026-01-01T00:00:00+00:00', 'completed')"
        )
        raw.commit()
    return path


def _version(path: Path) -> int:
    with closing(sqlite3.connect(path)) as raw:
        return int(raw.execute("PRAGMA user_version").fetchone()[0])


def test_old_history_is_shown_without_waiting_for_a_cleanup(tmp_path: Path) -> None:
    path = _version_one_journal(tmp_path / "data")

    page = history_page(path.parent)

    assert [run["run_id"] for run in page["items"]] == ["run_a"]
    assert _version(path) >= 2
    assert list((path.parent / "backups").glob("journal-v1-*.db"))


def test_old_journal_is_left_alone_while_a_run_holds_the_lock(tmp_path: Path) -> None:
    path = _version_one_journal(tmp_path / "data")
    holder = subprocess.Popen(
        [
            sys.executable, "-c",
            "import sys; from kempt.platform import get_platform;"
            "m = get_platform().acquire_runner_mutex(); print('held', flush=True); sys.stdin.read()",
        ],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        assert history_page(path.parent)["items"] == []
        assert _version(path) == 1
    finally:
        holder.communicate(timeout=30)
    get_platform().acquire_runner_mutex(timeout_ms=5000).release()
    assert history_page(path.parent)["items"]
