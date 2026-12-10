"""Windows Toast notification helper (offline, best-effort)."""

from __future__ import annotations

import sys

from kempt.core.i18n import t


def notify_run_completed(moved: int, to_review: int, errors: int = 0) -> bool:
    """Shows a native Windows toast notification after a scheduled cleanup run."""
    if sys.platform != "win32":
        return False
    if moved == 0 and to_review == 0 and errors == 0:
        return False
    try:
        from winotify import Notification

        parts: list[str] = []
        if moved:
            parts.append(t("notify.moved", count=moved))
        if to_review:
            parts.append(t("notify.to_review", count=to_review))
        if errors:
            parts.append(t("notify.errors", count=errors))

        toast = Notification(
            app_id="Kempt",
            title=t("notify.title_errors") if errors else t("notify.title_ok"),
            msg=" · ".join(parts),
        )
        toast.show()
        return True
    except Exception:
        return False
