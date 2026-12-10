"""Default Kempt directories and atomic TOML writing."""

from __future__ import annotations

import contextlib
import os
import uuid
from pathlib import Path
from typing import Any

import tomli_w
from pydantic import BaseModel


def get_default_config_dir() -> Path:
    """Returns standard Kempt configuration directory (%APPDATA%/Kempt/config)."""
    if "KEMPT_CONFIG_DIR" in os.environ:
        return Path(os.environ["KEMPT_CONFIG_DIR"]).resolve()
    appdata = os.environ.get("APPDATA")
    return (Path(appdata) / "Kempt" / "config") if appdata else (Path.home() / ".kempt" / "config")


def get_default_data_dir() -> Path:
    """Returns standard Kempt data directory (%APPDATA%/Kempt/data)."""
    if "KEMPT_DATA_DIR" in os.environ:
        return Path(os.environ["KEMPT_DATA_DIR"]).resolve()
    appdata = os.environ.get("APPDATA")
    return (Path(appdata) / "Kempt" / "data") if appdata else (Path.home() / ".kempt" / "data")


class ConfigIO:
    """Atomic writer for configuration files."""

    def __init__(self, config_dir: Path | str | None = None) -> None:
        self.config_dir = Path(config_dir).resolve() if config_dir else get_default_config_dir()

    def atomic_write(self, filename: str, content: dict[str, Any] | BaseModel) -> None:
        """Writes dictionary or BaseModel content to TOML atomically via .tmp and replace."""
        target_path = self.config_dir / filename
        target_path.parent.mkdir(parents=True, exist_ok=True)
        raw_data = content.model_dump(mode="json", exclude_none=True) if isinstance(content, BaseModel) else content

        tmp_path = target_path.parent / f".{target_path.name}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            with tmp_path.open("wb") as f:
                f.write(tomli_w.dumps(raw_data).encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            tmp_path.replace(target_path)
        except Exception:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise
