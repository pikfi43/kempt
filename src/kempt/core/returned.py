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
    """Records the file a compensating move brought back, if it is still that same file."""
    target = compensation.dst
    try:
        if str(platform.get_file_id(target)) != compensation.src_file_id:
            return
        key = personal_file_key(target, target.stat())
    except Exception:
        return  # gone, replaced or unreadable: nothing provable to remember
    now = utc_now_iso()
    conn.execute(
        """INSERT INTO review_queue (item_id, src_path, tier, reason, status, created_at, resolved_at)
           VALUES (?, ?, 'L1', ?, 'rejected', ?, ?)
           ON CONFLICT(item_id) DO UPDATE SET reason = excluded.reason,
               status = excluded.status, resolved_at = excluded.resolved_at""",
        (key, str(target), RETURNED, now, now),
    )
