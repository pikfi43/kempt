"""Pause Kempt without terminating its current file operation."""

from __future__ import annotations

import sys

from kempt.core.config.loader import get_default_data_dir


def stop_kempt() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    marker = get_default_data_dir().parent / "PAUSE"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    print("Kempt на паузе. Возобновите работу из главного окна.")


if __name__ == "__main__":
    stop_kempt()
