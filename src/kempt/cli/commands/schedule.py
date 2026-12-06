"""CLI command group for Windows Task Scheduler management."""

from __future__ import annotations

import click

from kempt.platform.scheduler import apply_task, verify_task


@click.group(name="schedule")
def schedule_group() -> None:
    """Manage Windows Task Scheduler jobs for Kempt."""


@schedule_group.command(name="apply")
@click.option("--job", default="daily-evening", help="Job name to register in Task Scheduler.")
@click.option("--mode", default="shadow", help="Run mode (shadow, auto, dry-run).")
def apply_schedule_cmd(job: str, mode: str) -> None:
    """Register or update task in Windows Task Scheduler."""
    click.echo(f"Applying task '\\Kempt\\{job}' (mode={mode})...")
    ok, msg = apply_task(job_id=job, mode=mode)
    if ok:
        click.echo(f"✓ {msg}")
    else:
        click.echo(f"Error: {msg}", err=True)
        raise SystemExit(1)


@schedule_group.command(name="verify")
@click.option("--job", default="daily-evening", help="Job name to verify.")
def verify_schedule_cmd(job: str) -> None:
    """Verify registered task XML against configuration."""
    click.echo(f"Verifying Task Scheduler task '\\Kempt\\{job}'...")
    res = verify_task(job_id=job)
    if not res.get("registered"):
        click.echo(f"Task '\\Kempt\\{job}' is NOT registered in Windows Task Scheduler.", err=True)
        raise SystemExit(1)

    click.echo(f"✓ Task '\\Kempt\\{job}' is registered.")
    click.echo(f"  Status: {res.get('state')} | Next run: {res.get('next_run')}")
    for d in res.get("details", []):
        click.echo(f"  {d}")
