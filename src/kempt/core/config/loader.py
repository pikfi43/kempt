"""Atomic loader and saver for Kempt TOML configuration files."""

from __future__ import annotations

import contextlib
import os
import tomllib
import uuid
from pathlib import Path
from typing import Any, TypeVar

import tomli_w
from pydantic import BaseModel

from kempt.core.config.history import ConfigHistoryManager
from kempt.core.models.config import (
    DestinationsConfig,
    DetectorPackConfig,
    KemptConfig,
    GlobalConfig,
    JobsConfig,
    RuleConfig,
    ScenariosConfig,
    SourcesConfig,
)

T = TypeVar("T", bound=BaseModel)


class ConfigLoadError(Exception):
    """Raised when configuration fails to read or parse."""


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
    """Manages reading and atomic writing of configuration files."""

    def __init__(self, config_dir: Path | str | None = None) -> None:
        if config_dir:
            self.config_dir = Path(config_dir).resolve()
        else:
            self.config_dir = get_default_config_dir()

        self.history_manager = ConfigHistoryManager(self.config_dir)

    def ensure_directories(self) -> None:
        """Creates config directories if not present."""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        (self.config_dir / "rules").mkdir(parents=True, exist_ok=True)
        (self.config_dir / "detectors").mkdir(parents=True, exist_ok=True)
        (self.config_dir / ".history").mkdir(parents=True, exist_ok=True)

    def load_all(self) -> KemptConfig:
        """Loads and validates all configuration files into a unified KemptConfig."""
        global_cfg = self._load_file("global.toml", GlobalConfig)
        sources_cfg = self._load_file("sources.toml", SourcesConfig)
        destinations_cfg = self._load_file("destinations.toml", DestinationsConfig)
        jobs_cfg = self._load_file("jobs.toml", JobsConfig)
        scenarios_cfg = self._load_file("scenarios.toml", ScenariosConfig)

        # Load modular rules
        rules: list[RuleConfig] = []
        rules_dir = self.config_dir / "rules"
        if rules_dir.exists():
            for rule_file in sorted(rules_dir.glob("*.toml")):
                try:
                    with rule_file.open("rb") as f:
                        data = tomllib.load(f)
                    rules.append(RuleConfig.model_validate(data))
                except Exception as e:
                    raise ConfigLoadError(f"Error loading rule file '{rule_file.name}': {e}") from e

        # Load modular detectors
        detector_packs: list[DetectorPackConfig] = []
        detectors_dir = self.config_dir / "detectors"
        if detectors_dir.exists():
            for det_file in sorted(detectors_dir.glob("*.toml")):
                try:
                    with det_file.open("rb") as f:
                        data = tomllib.load(f)
                    detector_packs.append(DetectorPackConfig.model_validate(data))
                except Exception as e:
                    raise ConfigLoadError(
                        f"Error loading detector pack '{det_file.name}': {e}"
                    ) from e

        return KemptConfig(
            global_cfg=global_cfg,
            sources_cfg=sources_cfg,
            destinations_cfg=destinations_cfg,
            jobs_cfg=jobs_cfg,
            scenarios_cfg=scenarios_cfg,
            rules=rules,
            detector_packs=detector_packs,
        )

    def _load_file(self, filename: str, model_cls: type[T]) -> T:
        path = self.config_dir / filename
        if not path.exists():
            return model_cls()
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
            return model_cls.model_validate(data)
        except Exception as e:
            raise ConfigLoadError(f"Failed to parse '{filename}': {e}") from e

    def atomic_write(self, filename: str, content: dict[str, Any] | BaseModel) -> None:
        """Writes dictionary or BaseModel content to TOML atomically via .tmp and replace."""
        self.ensure_directories()
        target_path = self.config_dir / filename
        target_path.parent.mkdir(parents=True, exist_ok=True)

        if isinstance(content, BaseModel):
            raw_data = content.model_dump(mode="json", exclude_none=True)
        else:
            raw_data = content

        token = uuid.uuid4().hex[:8]
        tmp_path = target_path.parent / f".{target_path.name}.{token}.tmp"

        try:
            raw_toml = tomli_w.dumps(raw_data)
            with tmp_path.open("wb") as f:
                f.write(raw_toml.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())

            # Atomic swap
            tmp_path.replace(target_path)
        except Exception:
            with contextlib.suppress(Exception):
                tmp_path.unlink(missing_ok=True)
            raise

    def save_all(
        self,
        config: KemptConfig,
        create_snapshot: bool = True,
        snapshot_reason: str = "",
    ) -> None:
        """Atomically saves the complete configuration, snapshotting prior state."""
        self.ensure_directories()
        if create_snapshot:
            self.history_manager.create_snapshot(snapshot_reason or "Snapshot before save_all")

        self.atomic_write("global.toml", config.global_cfg)
        self.atomic_write("sources.toml", config.sources_cfg)
        self.atomic_write("destinations.toml", config.destinations_cfg)
        self.atomic_write("jobs.toml", config.jobs_cfg)
        self.atomic_write("scenarios.toml", config.scenarios_cfg)

        for rule in config.rules:
            self.atomic_write(f"rules/{rule.id}.toml", rule)

        for pack in config.detector_packs:
            self.atomic_write(f"detectors/{pack.id}.toml", pack)


# Alias for compatibility with explorer plan names
ConfigLoader = ConfigIO


def load_all_configs(config_dir: Path | str | None = None) -> KemptConfig:
    """Helper to load all configurations in one call."""
    io = ConfigIO(config_dir=config_dir)
    return io.load_all()


load_configuration = load_all_configs

