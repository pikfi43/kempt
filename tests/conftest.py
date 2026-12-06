"""Pytest fixtures for Kempt unit and integration tests."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from kempt.core.config.loader import ConfigIO
from kempt.core.models.config import (
    ActionConfig,
    DestinationConfig,
    DestinationsConfig,
    DetectorConfig,
    DetectorPackConfig,
    KemptConfig,
    GlobalConfig,
    JobConfig,
    JobsConfig,
    RuleConfig,
    ScenarioConfig,
    ScenariosConfig,
    SourceConfig,
    SourcesConfig,
)
from kempt.platform import set_platform
from kempt.platform.fake import FakePlatform


@pytest.fixture
def fake_platform() -> Generator[FakePlatform, None, None]:
    """Provides a fresh in-memory FakePlatform instance and sets it as active."""
    platform = FakePlatform()
    set_platform(platform)
    yield platform
    set_platform(None)


@pytest.fixture
def tmp_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Creates an isolated temporary configuration directory."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "rules").mkdir(parents=True, exist_ok=True)
    (cfg_dir / "detectors").mkdir(parents=True, exist_ok=True)
    (cfg_dir / ".history").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KEMPT_CONFIG_DIR", str(cfg_dir))
    return cfg_dir


@pytest.fixture
def sample_valid_config(tmp_config_dir: Path) -> KemptConfig:
    """Creates and saves a valid sample configuration into tmp_config_dir."""
    src_dir = tmp_config_dir.parent / "Downloads"
    src_dir.mkdir(parents=True, exist_ok=True)

    dst_dir = tmp_config_dir.parent / "Projects"
    dst_dir.mkdir(parents=True, exist_ok=True)

    config = KemptConfig(
        global_cfg=GlobalConfig(),
        sources_cfg=SourcesConfig(
            sources=[
                SourceConfig(
                    id="downloads",
                    path=str(src_dir),
                    recursive=False,
                )
            ]
        ),
        destinations_cfg=DestinationsConfig(
            destinations=[
                DestinationConfig(
                    id="projects",
                    root=str(dst_dir),
                    description="Work projects",
                )
            ]
        ),
        jobs_cfg=JobsConfig(
            jobs=[
                JobConfig(
                    id="daily_sort",
                    sources=["downloads"],
                    rules=["*"],
                    mode="dry-run",
                )
            ]
        ),
        scenarios_cfg=ScenariosConfig(
            scenarios=[
                ScenarioConfig(
                    id="battery_saver",
                    description="Low power profile",
                )
            ]
        ),
        rules=[
            RuleConfig(
                id="rule_screens",
                priority=100,
                when={"all": [{"op": "has_tag", "value": "screenshot"}]},
                then=ActionConfig(action="move", to="Screenshots/{yyyy-mm}"),
            )
        ],
        detector_packs=[
            DetectorPackConfig(
                id="builtin_detectors",
                detectors=[
                    DetectorConfig(
                        id="det_png",
                        tag="image:png",
                        confidence=1.0,
                        when={"ext": ".png"},
                    )
                ],
            )
        ],
    )

    io = ConfigIO(config_dir=tmp_config_dir)
    io.save_all(config, create_snapshot=False)
    return config
