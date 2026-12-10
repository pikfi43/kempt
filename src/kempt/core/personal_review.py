"""Review items backed by the filesystem and Kempt's operation journal."""

from __future__ import annotations

import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

from kempt.core.personal import Inbox, check_inbox, is_link, personal_file_key
from kempt.core.planner.policy import PolicyGuard

RETURNED = "personal:return"
CONFIRMED = "personal:confirmed"
RECYCLED = "personal:recycled"


@dataclass(frozen=True)
class PersonalReviewItem:
    key: str
    path: Path
    original: Path | None
    op_id: str | None
    reason: str
    size: int


def checked_review_folder(inbox: Inbox) -> Path:
    root = Path(inbox.path)
    folder = inbox.routes.get("review")
    if not folder:
        raise ValueError("Для этого источника не задана папка на проверку.")
    check_inbox(root, PolicyGuard())
    path = root / folder
    if is_link(path) or (path.exists() and not path.is_dir()):
        raise ValueError(f"Папка на проверку недоступна: {path}")
    return path


def pending_review(
    conn: sqlite3.Connection | None, inbox: Inbox, path: Path
) -> PersonalReviewItem | None:
    if path.parent != checked_review_folder(inbox) or is_link(path):
        return None
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    key = personal_file_key(path, info)
    if conn is None:
        return PersonalReviewItem(
            key, path, None, None, "Файл находится в папке на проверку.", info.st_size
        )
    row = conn.execute(
        "SELECT status,reason FROM review_queue WHERE item_id = ?", (key,)
    ).fetchone()
    if row and row[0] != "pending":
        return None
    reason = row[1] if row else "Файл находится в папке на проверку."
    operation = conn.execute(
        """SELECT o.op_id,o.src_path,r.job_name,o.file_size,o.src_mtime
           FROM operations o JOIN runs r USING (run_id)
           WHERE o.dst_path = ? AND o.state = 'COMMITTED' AND o.run_id NOT LIKE 'rb_run_%'
           ORDER BY o.created_at DESC LIMIT 1""",
        (str(path),),
    ).fetchone()
    original = None
    op_id = None
    if operation and (operation[3], operation[4]) == (info.st_size, info.st_mtime):
        original = Path(operation[1])
        op_id = operation[0]
        if operation[2] == "restore-old-sorted":
            earlier = conn.execute(
                "SELECT src_path FROM operations WHERE dst_path = ? AND state = 'COMMITTED' AND run_id NOT LIKE 'rb_run_%' ORDER BY created_at DESC LIMIT 1",
                (str(original),),
            ).fetchone()
            if earlier:
                original = Path(earlier[0])
        root = Path(inbox.path)
        parents = {root}
        if documents := inbox.routes.get("documents"):
            parents.add(root / documents)
        if original.parent not in parents:
            original = None
    return PersonalReviewItem(key, path, original, op_id, reason, info.st_size)
