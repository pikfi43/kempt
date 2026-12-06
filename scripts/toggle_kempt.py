"""Toggle the Kempt pause marker for this Windows profile."""

from __future__ import annotations

from stop_kempt import stop_kempt

from kempt.core.config.loader import get_default_data_dir

if __name__ == "__main__":
    marker = get_default_data_dir().parent / "PAUSE"
    if marker.exists():
        marker.unlink(missing_ok=True)
        print("Kempt возобновлён.")
    else:
        stop_kempt()
