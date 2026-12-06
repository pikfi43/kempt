"""CLI commands for managing, inspecting, and checking Kempt configuration."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from kempt.core.config.linter import ConfigLinter
from kempt.core.config.loader import ConfigIO, ConfigLoadError


@click.group(name="config")
def config_group() -> None:
    """Inspect, validate, and manage Kempt configuration files."""


def execute_config_check(
    config_dir: Path | None = None,
    json_output: bool = False,
    fix: bool = False,
    ctx: click.Context | None = None,
) -> int:
    """Validate configuration syntax, safety boundaries, and routing conflicts."""
    console = Console()
    io = ConfigIO(config_dir=config_dir)

    if not io.config_dir.exists():
        if not fix:
            if json_output:
                click.echo(
                    json.dumps(
                        {
                            "is_valid": False,
                            "errors": [
                                {
                                    "code": "CONFIG_DIR_NOT_FOUND",
                                    "message": f"Configuration directory does not exist: {io.config_dir}",
                                    "severity": "ERROR",
                                }
                            ],
                            "warnings": [],
                        },
                        indent=2,
                    )
                )
            else:
                click.echo(f"Configuration directory does not exist: {io.config_dir}", err=True)
            if ctx is not None:
                ctx.exit(20)
            sys.exit(20)
        else:
            io.ensure_directories()

    try:
        config = io.load_all()
    except ConfigLoadError as e:
        if json_output:
            click.echo(
                json.dumps(
                    {
                        "is_valid": False,
                        "errors": [{"code": "LOAD_ERROR", "message": str(e), "severity": "ERROR"}],
                        "warnings": [],
                    },
                    indent=2,
                )
            )
        else:
            console.print(
                Panel(
                    f"[bold red]Configuration Load Failure[/bold red]:\n{e}",
                    border_style="red",
                )
            )
        if ctx is not None:
            ctx.exit(20)
        sys.exit(20)

    linter = ConfigLinter(config)
    result = linter.lint_all()

    if json_output:
        data = {
            "is_valid": result.is_valid,
            "errors": [
                {
                    "severity": i.severity,
                    "code": i.code,
                    "message": i.message,
                    "context": i.context,
                    "remediation": i.remediation,
                }
                for i in result.errors
            ],
            "warnings": [
                {
                    "severity": i.severity,
                    "code": i.code,
                    "message": i.message,
                    "context": i.context,
                    "remediation": i.remediation,
                }
                for i in result.warnings
            ],
        }
        click.echo(json.dumps(data, indent=2))
        exit_code = 0 if result.is_valid else 20
        if ctx is not None:
            ctx.exit(exit_code)
        sys.exit(exit_code)

    if not result.issues:
        console.print(
            Panel(
                f"[bold green]Configuration Valid[/bold green]\n"
                f"Config dir: {io.config_dir}\n"
                f"Sources: {len(config.sources_cfg.sources)} | Destinations: {len(config.destinations_cfg.destinations)} | Jobs: {len(config.jobs_cfg.jobs)} | Rules: {len(config.rules)}",
                border_style="green",
            )
        )
        if ctx is not None:
            ctx.exit(0)
        sys.exit(0)

    table = Table(title="Configuration Check Issues", show_lines=True)
    table.add_column("Severity", width=10, justify="center")
    table.add_column("Code", width=28)
    table.add_column("Message & Remediation")

    for issue in result.issues:
        sev_style = (
            "[bold red]ERROR[/bold red]"
            if issue.severity == "ERROR"
            else "[bold yellow]WARN[/bold yellow]"
        )
        msg = issue.message
        if issue.context:
            msg += f"\n[dim]Context: {issue.context}[/dim]"
        if issue.remediation:
            msg += f"\n[dim yellow]Fix: {issue.remediation}[/dim yellow]"
        table.add_row(sev_style, issue.code, msg)

    console.print(table)

    if not result.is_valid:
        console.print(
            Panel(
                f"[bold red]Check Failed[/bold red]: Found {len(result.errors)} errors and {len(result.warnings)} warnings.",
                border_style="red",
            )
        )
        if ctx is not None:
            ctx.exit(20)
        sys.exit(20)
    else:
        console.print(
            Panel(
                f"[bold yellow]Check Passed with Warnings[/bold yellow]: Found {len(result.warnings)} warnings.",
                border_style="yellow",
            )
        )
        if ctx is not None:
            ctx.exit(0)
        sys.exit(0)


@config_group.command(name="check")
@click.option(
    "--config-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Configuration directory override.",
)
@click.option("--json", "json_output", is_flag=True, help="Output linting results in JSON.")
@click.option(
    "--fix",
    is_flag=True,
    help="Automatically initialize missing config directories.",
)
@click.pass_context
def check_cmd(
    ctx: click.Context, config_dir: Path | None, json_output: bool, fix: bool = False
) -> None:
    """Validate configuration syntax, safety boundaries, and routing conflicts."""
    execute_config_check(config_dir=config_dir, json_output=json_output, fix=fix, ctx=ctx)


@config_group.command(name="show")
@click.option(
    "--config-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Configuration directory override.",
)
@click.option("--json", "json_output", is_flag=True, help="Output config in JSON format.")
def show_cmd(config_dir: Path | None, json_output: bool) -> None:
    """Display currently loaded configuration."""
    io = ConfigIO(config_dir=config_dir)
    try:
        config = io.load_all()
    except ConfigLoadError as e:
        click.echo(f"Error loading configuration: {e}", err=True)
        sys.exit(20)

    if json_output:
        click.echo(config.model_dump_json(indent=2))
    else:
        console = Console()
        console.print(f"[bold cyan]Kempt Configuration[/bold cyan] ({io.config_dir})")
        console.print(
            f"Sources: {[s.id for s in config.sources_cfg.sources]}\n"
            f"Destinations: {[d.id for d in config.destinations_cfg.destinations]}\n"
            f"Jobs: {[j.id for j in config.jobs_cfg.jobs]}\n"
            f"Rules: {[r.id for r in config.rules]}"
        )


@config_group.command(name="history")
@click.option(
    "--config-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Configuration directory override.",
)
def history_cmd(config_dir: Path | None) -> None:
    """List 20-version historical snapshots."""
    io = ConfigIO(config_dir=config_dir)
    records = io.history_manager.list_history()
    if not records:
        click.echo("No configuration snapshots found in .history/")
        return

    table = Table(title="Configuration Version History")
    table.add_column("Version", justify="right")
    table.add_column("Timestamp")
    table.add_column("Reason")
    table.add_column("Files", justify="right")
    table.add_column("Archive")

    for r in records:
        table.add_row(
            f"v{r.version:04d}",
            r.timestamp,
            r.reason,
            str(r.files_count),
            r.zip_filename,
        )

    Console().print(table)


@config_group.command(name="rollback")
@click.argument("version", type=int)
@click.option(
    "--config-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Configuration directory override.",
)
def rollback_cmd(version: int, config_dir: Path | None) -> None:
    """Restore configuration from a historical version."""
    io = ConfigIO(config_dir=config_dir)
    try:
        rec = io.history_manager.rollback(version)
        click.echo(
            f"Successfully rolled back configuration to version {rec.version} ({rec.zip_filename})"
        )
    except Exception as e:
        click.echo(f"Rollback failed: {e}", err=True)
        sys.exit(20)
