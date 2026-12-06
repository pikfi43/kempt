"""Windows Toast notification helper (strictly offline, optional best-effort)."""

from __future__ import annotations

import sys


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
            parts.append(f"Разложено файлов: {moved}")
        if to_review:
            parts.append(f"На проверку: {to_review}")
        if errors:
            parts.append(f"Ошибок: {errors}")

        toast = Notification(
            app_id="Kempt",
            title="Kempt — уборка завершена" if not errors else "Kempt — уборка завершена с ошибками",
            msg=" · ".join(parts),
        )
        toast.show()
        return True
    except Exception:
        return False
