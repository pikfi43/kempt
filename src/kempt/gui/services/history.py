"""Views of the journal for the history screen, its export and backup.

They only read, except that a journal of an older version is upgraded first.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path, PureWindowsPath
from typing import Any

from kempt.core.db.connection import open_journal
from kempt.core.db.schema import backup_database
from kempt.platform import get_platform

PAGE_SIZE = 30
RUN_FILE_LIMIT = 1000
PROBLEM_STATES = "('blocked', 'failed', 'conflict')"
# Every fragment below is a constant of this module; user input is only ever a parameter.
KINDS = {
    "all": "1 = 1",
    "moves": "r.mode IN ('auto', 'manual') AND r.job_name = 'personal-sort'",
    "previews": "r.mode = 'dry-run'",
    "returns": "(r.job_name LIKE 'rollback_%' OR r.job_name IN ('review-return', 'review-move', 'review-trash'))",
    "problems": (
        "(r.status IN ('aborted', 'recovered') OR r.outcome IN ('partial', 'conflict', 'interrupted')"
        f" OR EXISTS (SELECT 1 FROM run_items i WHERE i.run_id = r.run_id AND i.status IN {PROBLEM_STATES}))"  # nosec B608
    ),
}


def _upgrade_if_old(journal: Path) -> None:
    """Upgrades an older version's journal, so its history shows before the first cleanup."""
    with closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=2)) as conn:
        if upgraded(conn):
            return
    try:
        mutex = get_platform().acquire_runner_mutex(timeout_ms=500)
    except Exception:
        return  # a running worker holds the journal and upgrades it itself
    try:
        open_journal(journal).close()
    finally:
        mutex.release()


@contextmanager
def read_journal(data_dir: Path) -> Iterator[sqlite3.Connection | None]:
    """A read-only connection, or None when there is no journal yet."""
    journal = data_dir / "journal.db"
    if not journal.is_file():
        yield None
        return
    _upgrade_if_old(journal)
    with closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        yield conn


def upgraded(conn: sqlite3.Connection) -> bool:
    """False for a journal written by an older version that is not upgraded yet."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0]) >= 2


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def history_page(data_dir: Path, query: dict[str, Any] | None = None) -> dict[str, Any]:
    """One page of runs, newest first. The cursor is stable while new runs are added."""
    query = query or {}
    with read_journal(data_dir) as conn:
        if conn is None or not upgraded(conn):
            return {"items": [], "next_cursor": None}
        where = [KINDS.get(str(query.get("kind")), KINDS["all"])]
        parameters: list[Any] = []
        if cursor := str(query.get("cursor") or ""):
            started, _, run_id = cursor.partition("|")
            where.append("(r.started_at, r.run_id) < (?, ?)")
            parameters += [started, run_id]
        if text := str(query.get("search") or "").strip():
            # SQLite folds case for ASCII only, so other alphabets are matched as typed or lowered.
            variants = list(dict.fromkeys((text, text.lower(), text.capitalize())))
            clause = " OR ".join(
                ["(o.src_path LIKE ? ESCAPE '\\' OR o.dst_path LIKE ? ESCAPE '\\')"] * len(variants)
            )
            item_clause = clause.replace("o.src_path", "i.src_path").replace("o.dst_path", "i.dst_path")
            where.append(
                f"(EXISTS (SELECT 1 FROM operations o WHERE o.run_id = r.run_id AND ({clause}))"  # nosec B608
                f" OR EXISTS (SELECT 1 FROM run_items i WHERE i.run_id = r.run_id AND ({item_clause})))"
            )
            patterns = [_like(variant) for variant in variants for _ in range(2)]
            parameters += patterns + patterns
        rows = conn.execute(
            f"""SELECT r.run_id, r.job_name, r.mode, r.started_at, r.status, r.outcome, r.stats_json,
                       r.error_msg,
                       (SELECT COUNT(*) FROM operations o
                         WHERE o.run_id = r.run_id AND o.state = 'COMMITTED') AS committed,
                       (SELECT COUNT(*) FROM operations o
                         WHERE o.run_id = r.run_id AND o.state = 'COMMITTED'
                           AND o.run_id NOT LIKE 'rb_run_%') AS returnable,
                       (SELECT COUNT(*) FROM operations o WHERE o.run_id = r.run_id) AS operations,
                       (SELECT COUNT(*) FROM run_items i WHERE i.run_id = r.run_id) AS files
                FROM runs r WHERE {" AND ".join(where)}
                ORDER BY r.started_at DESC, r.run_id DESC LIMIT {PAGE_SIZE + 1}""",  # nosec B608
            parameters,
        ).fetchall()
    items = []
    for row in rows[:PAGE_SIZE]:
        item = dict(row)
        raw = item.pop("stats_json", None)
        item["stats"] = {}
        with suppress(ValueError, TypeError):
            item["stats"] = json.loads(raw) if raw else {}
        items.append(item)
    cursor_next = f"{items[-1]['started_at']}|{items[-1]['run_id']}" if len(rows) > PAGE_SIZE else None
    return {"items": items, "next_cursor": cursor_next}


def run_files(data_dir: Path, run_id: str) -> list[dict[str, Any]]:
    """Every file of one run with its own result, including the ones that did not move."""
    with read_journal(data_dir) as conn:
        if conn is None or not upgraded(conn):
            return []
        operations = [dict(row) for row in conn.execute(
            """SELECT op_id, src_path, dst_path, file_size, state, created_at, error_msg
               FROM operations WHERE run_id = ? ORDER BY created_at ASC, rowid ASC LIMIT ?""",
            (run_id, RUN_FILE_LIMIT),
        )]
        items = [dict(row) for row in conn.execute(
            """SELECT src_path, dst_path, file_size, status, detail FROM run_items
               WHERE run_id = ? ORDER BY seq LIMIT ?""",
            (run_id, RUN_FILE_LIMIT),
        )]
    returnable = not run_id.startswith("rb_run_")
    moved = {op["src_path"].casefold(): op for op in operations}
    rows = []
    for item in items:
        op = moved.pop(item["src_path"].casefold(), None)
        rows.append({
            "src_path": item["src_path"], "dst_path": item["dst_path"], "file_size": item["file_size"],
            "status": item["status"], "detail": item["detail"],
            "op_id": op["op_id"] if op else None, "state": op["state"] if op else None,
        })
    rows += [
        {
            "src_path": op["src_path"], "dst_path": op["dst_path"], "file_size": op["file_size"],
            "status": None, "detail": op["error_msg"], "op_id": op["op_id"], "state": op["state"],
        }
        for op in moved.values()
    ]
    for row in rows:
        row["returnable"] = returnable and row["state"] == "COMMITTED"
    return rows


def export_journal(data_dir: Path, sources: list[str], target: Path) -> int:
    """Writes runs and results without personal paths or file names. Returns the run count."""
    roots = [(PureWindowsPath(root), f"source-{index + 1}") for index, root in enumerate(sources)]

    def place(path: str | None) -> str | None:
        if not path:
            return None
        folder = PureWindowsPath(path).parent
        for root, alias in roots:
            if folder == root:
                return alias
            if root in folder.parents:
                return f"{alias}/{'/'.join('folder' for _ in folder.relative_to(root).parts)}"
        return "elsewhere"

    runs = []
    with read_journal(data_dir) as conn:
        if conn is not None and upgraded(conn):
            for run in conn.execute(
                "SELECT run_id, job_name, mode, started_at, finished_at, status, outcome, stats_json "
                "FROM runs ORDER BY started_at"
            ):
                record = dict(run)
                record["stats"] = {}
                with suppress(ValueError, TypeError):
                    record["stats"] = json.loads(record.pop("stats_json") or "{}")
                record.pop("stats_json", None)
                record["files"] = [
                    {
                        "state": op["state"], "bytes": op["file_size"],
                        "extension": PureWindowsPath(op["src_path"]).suffix.lower(),
                        "from": place(op["src_path"]), "to": place(op["dst_path"]),
                    }
                    for op in conn.execute(
                        "SELECT src_path, dst_path, file_size, state FROM operations "
                        "WHERE run_id = ? ORDER BY created_at",
                        (run["run_id"],),
                    )
                ]
                runs.append(record)
    target.write_text(json.dumps({"runs": runs}, indent=2), encoding="utf-8")
    return len(runs)


def backup_journal(data_dir: Path, target: Path) -> None:
    """A complete, consistent copy of the journal (safe while WAL is in use)."""
    with open_journal(data_dir / "journal.db", read_only=True) as conn:
        backup_database(conn, target)
