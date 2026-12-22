"""Review items backed by the filesystem and Kempt's operation journal."""

from __future__ import annotations

import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

from kempt.core.i18n import t
from kempt.core.personal import Inbox, check_inbox, is_link, personal_file_key
from kempt.core.planner.policy import PolicyGuard
from kempt.core.returned import RETURNED
from kempt.platform import get_platform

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
        raise ValueError(t("review.no_folder"))
    check_inbox(root, PolicyGuard())
    path = root / folder
    if is_link(path) or (path.exists() and not path.is_dir()):
        raise ValueError(t("review.folder_unavailable", path=path))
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
            key, path, None, None, t("review.in_folder"), info.st_size
        )
    row = conn.execute(
        "SELECT status,reason FROM review_queue WHERE item_id = ?", (key,)
    ).fetchone()
    if row and row[0] != "pending":
        return None
    reason = row[1] if row else t("review.in_folder")
    operation = conn.execute(
        """SELECT o.op_id,o.src_path,r.job_name,o.file_size,o.src_mtime,o.src_file_id
           FROM operations o JOIN runs r USING (run_id)
           WHERE o.dst_path = ? AND o.state = 'COMMITTED' AND o.run_id NOT LIKE 'rb_run_%'
           ORDER BY o.created_at DESC LIMIT 1""",
        (str(path),),
    ).fetchone()
    original = None
    op_id = None
    if operation and (operation[3], operation[4]) == (info.st_size, info.st_mtime):
        if not operation[5]:
            # Legacy feedback may still need the operation alias, but no proven return path.
            return PersonalReviewItem(key, path, None, operation[0], reason, info.st_size)
        try:
            current_id = str(get_platform().get_file_id(path))
        except Exception:
            return PersonalReviewItem(key, path, None, None, reason, info.st_size)
        if current_id != operation[5]:
            return PersonalReviewItem(key, path, None, None, reason, info.st_size)
        original = Path(operation[1])
        op_id = operation[0]
        if operation[2] == "restore-old-sorted":
            earlier = conn.execute(
                "SELECT src_path,src_file_id FROM operations "
                "WHERE dst_path = ? AND state = 'COMMITTED' AND run_id NOT LIKE 'rb_run_%' "
                "ORDER BY created_at DESC LIMIT 1",
                (str(original),),
            ).fetchone()
            if not earlier or earlier[1] != current_id:
                return PersonalReviewItem(key, path, None, op_id, reason, info.st_size)
            original = Path(earlier[0])
        root = Path(inbox.path)
        parents = {root}
        if documents := inbox.routes.get("documents"):
            parents.add(root / documents)
        if original.parent not in parents:
            original = None
    return PersonalReviewItem(key, path, original, op_id, reason, info.st_size)
