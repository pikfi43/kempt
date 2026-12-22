"""The mark that keeps a file the user took back from being sorted again."""

from __future__ import annotations

from typing import TYPE_CHECKING

from kempt.core.models.records import OperationRecord, utc_now_iso
from kempt.core.personal import personal_file_key

if TYPE_CHECKING:
    from kempt.core.db.connection import JournalConnection
    from kempt.platform.base import Platform

RETURNED = "personal:return"


def remember_returned(
    conn: JournalConnection, platform: Platform, compensation: OperationRecord
) -> None:
    """Records the file a compensating move brought back, if it is still that same file.

    Undoing a return is a compensation of a compensation: the file goes back to where it
    had been sorted to. The mark is withdrawn and the first move counts again, so the
    file shows up in the review queue as it did before the return.
    """
    target = compensation.dst
    try:
        if str(platform.get_file_id(target)) != compensation.src_file_id:
            return
        info = target.stat()
        key = personal_file_key(target, info)
    except Exception:
        return  # gone, replaced or unreadable: nothing provable to remember
    undone = conn.fetchone(
        "SELECT reverses_op_id FROM operations WHERE op_id = ?", (compensation.reverses_op_id,)
    )
    if undone and undone["reverses_op_id"]:
        # The review page marks both places the file has been, so both marks go.
        conn.execute(
            "DELETE FROM review_queue WHERE reason = ? AND item_id IN (?, ?)",
            (RETURNED, key, personal_file_key(compensation.src, info)),
        )
        conn.execute(
            "UPDATE operations SET state = 'COMMITTED', updated_at = ?"
            " WHERE op_id = ? AND state = 'ROLLED_BACK'",
            (utc_now_iso(), undone["reverses_op_id"]),
        )
        return
    now = utc_now_iso()
    conn.execute(
        """INSERT INTO review_queue (item_id, src_path, tier, reason, status, created_at, resolved_at)
           VALUES (?, ?, 'L1', ?, 'rejected', ?, ?)
           ON CONFLICT(item_id) DO UPDATE SET reason = excluded.reason,
               status = excluded.status, resolved_at = excluded.resolved_at""",
        (key, str(target), RETURNED, now, now),
    )
