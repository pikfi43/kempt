"""Unit tests for Phase Ф4: KemptRunner, system conditions, and CLI IPC events."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.models.config import (
    ActionConfig,
    DestinationConfig,
    DestinationsConfig,
    KemptConfig,
    GeneralSettings,
    GlobalConfig,
    JobConfig,
    JobsConfig,
    RuleConfig,
    SourceConfig,
    SourcesConfig,
)
from kempt.core.runner import ExitCode, KemptRunner, RunEvent
from kempt.platform.base import PlatformFileNotFoundError
from kempt.platform.fake import FakePlatform


@pytest.fixture
def test_setup(tmp_path: Path) -> tuple[KemptConfig, Path, Path, FakePlatform]:
    src_dir = tmp_path / "Downloads"
    src_dir.mkdir()
    dst_dir = tmp_path / "Organized"
    dst_dir.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Create test source file
    sample = src_dir / "invoice.pdf"
    sample.write_bytes(b"%PDF-1.4\nTest Invoice")

    config = KemptConfig(
        global_cfg=GlobalConfig(general=GeneralSettings()),
        sources_cfg=SourcesConfig(sources=[SourceConfig(id="downloads", path=str(src_dir))]),
        destinations_cfg=DestinationsConfig(destinations=[DestinationConfig(id="archive", root=str(dst_dir))]),
        rules=[
            RuleConfig(
                id="pdf_rule",
                priority=100,
                when={"ext_in": ["pdf"]},
                then=ActionConfig(action="move", to="PDFs/{name}"),
            )
        ],
        jobs_cfg=JobsConfig(
            jobs=[
                JobConfig(
                    id="daily-sort",
                    sources=["downloads"],
                    rules=["pdf_rule"],
                )
            ]
        ),
    )

    platform = FakePlatform()
    platform.add_file(sample, sample.read_bytes())
    return config, src_dir, data_dir, platform


@pytest.mark.unit
def test_runner_dry_run(test_setup: tuple[KemptConfig, Path, Path, FakePlatform]) -> None:
    config, src_dir, data_dir, platform = test_setup
    events: list[RunEvent] = []

    runner = KemptRunner(
        config=config,
        data_dir=data_dir,
        platform_inst=platform,
        event_callback=lambda e: events.append(e),
    )

    code = runner.execute_job(job_name="daily-sort", mode="dry-run")
    assert code == ExitCode.SUCCESS, [e.to_jsonl() for e in events]

    # Verify event stream
    types = [e.type for e in events]
    assert "run_started" in types
    assert "scan_progress" in types
    assert "decision" in types
    assert "dry_run_summary" in types
    assert "run_finished" in types

    # File should not have been moved
    assert (src_dir / "invoice.pdf").exists()


@pytest.mark.unit
def test_runner_auto_execution(test_setup: tuple[KemptConfig, Path, Path, FakePlatform]) -> None:
    config, src_dir, data_dir, platform = test_setup
    events: list[RunEvent] = []

    runner = KemptRunner(
        config=config,
        data_dir=data_dir,
        platform_inst=platform,
        event_callback=lambda e: events.append(e),
    )

    code = runner.execute_job(job_name="daily-sort", mode="auto")
    assert code == ExitCode.SUCCESS, [e.to_jsonl() for e in events]

    types = [e.type for e in events]
    assert "tx_state" in types
    assert "run_finished" in types

    destination = Path(config.destinations_cfg.destinations[0].root) / "PDFs" / "invoice.pdf"
    assert platform.get_file_id(destination) is not None
    with pytest.raises(PlatformFileNotFoundError):
        platform.get_file_id(src_dir / "invoice.pdf")
