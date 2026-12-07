"""CLI 'run' command executing automated or dry-run file organization."""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import UUID

import click

from kempt.core.config.loader import (
    get_default_config_dir,
    get_default_data_dir,
    load_configuration,
)
from kempt.core.models.config import KemptConfig
from kempt.core.personal import CONFIG_FILE, PERSONAL_JOB, load_personal
from kempt.core.runner import ExitCode, KemptRunner
from kempt.platform.notifications import notify_run_completed


@click.command(name="run")
@click.option(
    "--job",
    "-j",
    "job_name",
    default=None,
    help="Job ID (defaults to personal-sort after setup).",
)
@click.option(
    "--mode",
    "-m",
    type=click.Choice(["auto", "dry-run", "shadow"]),
    default="auto",
    help="Execution mode (default: auto).",
)
@click.option(
    "--events",
    type=click.Choice(["jsonl", "text"]),
    default="text",
    help="Output event stream format for IPC (default: text).",
)
@click.option(
    "--config-dir",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding configuration TOML files.",
)
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases and state.",
)
@click.option("--scheduled", is_flag=True, help="Honor the enabled setting and mode for daily cleanup.")
@click.option("--cancel-token", type=click.UUID, default=None, hidden=True)
def run_cmd(
    job_name: str | None,
    mode: str,
    events: str,
    config_dir: Path | None,
    data_dir: Path | None,
    scheduled: bool,
    cancel_token: UUID | None,
) -> None:
    """Execute a file organization job according to active rules and settings."""
    cfg_dir = config_dir or get_default_config_dir()
    dt_dir = data_dir or get_default_data_dir()
    job_name = job_name or (PERSONAL_JOB if (cfg_dir / CONFIG_FILE).exists() else "daily-sort")

    try:
        personal = load_personal(cfg_dir) if job_name == PERSONAL_JOB else None
        config = KemptConfig() if personal else load_configuration(cfg_dir)
    except Exception as e:
        click.echo(f"Configuration error: {e}", err=True)
        sys.exit(ExitCode.ERROR)

    if scheduled:
        if personal is None or not personal.enabled:
            sys.exit(0)
        mode = personal.mode

    finished_stats: dict[str, int] = {}

    def _on_event(event: object) -> None:
        if getattr(event, "type", None) == "run_finished":
            data = getattr(event, "data", None) or {}
            finished_stats["moves"] = int(data.get("moves", 0) or 0)
            finished_stats["to_review"] = int(data.get("to_review", 0) or 0)
            finished_stats["errors"] = int(data.get("errors", 0) or 0)
        click.echo(event.to_jsonl())  # type: ignore[attr-defined]

    runner = KemptRunner(
        config=config, data_dir=dt_dir,
        event_callback=_on_event,
    )

    exit_code = runner.execute_job(
        job_name=job_name,
        mode=mode,
        stream_jsonl=(events == "jsonl"),
        personal=personal,
        cancel_token=cancel_token.hex if cancel_token is not None else None,
    )

    if scheduled and finished_stats:
        notify_run_completed(
            moved=finished_stats.get("moves", 0),
            to_review=finished_stats.get("to_review", 0),
            errors=finished_stats.get("errors", 0),
        )

    sys.exit(0 if scheduled and exit_code in (ExitCode.WARNING_SKIP, ExitCode.REVIEW_PENDING) else exit_code)
