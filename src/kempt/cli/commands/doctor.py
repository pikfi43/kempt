"""CLI command for running diagnostic pre-flight checks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from kempt.platform.doctor import CheckStatus, DoctorSuite


def execute_doctor(
    json_output: bool = False,
    app_data: Path | None = None,
    console: Console | None = None,
) -> int:
    """Runs diagnostics suite and prints formatted results.

    Returns exit code: 0 for all pass, 2 for warnings, 1 for failures.
    """
    suite = DoctorSuite()
    report = suite.run_all(app_data_dir=app_data)
    out_console = console or Console()

    if json_output:
        data = {
            "timestamp": report.timestamp,
            "system_info": report.system_info,
            "exit_code": report.exit_code,
            "results": [
                {
                    "check_id": r.check_id,
                    "category": r.category,
                    "name": r.name,
                    "status": r.status.value,
                    "message": r.message,
                    "remediation": r.remediation,
                }
                for r in report.results
            ],
        }
        click.echo(json.dumps(data, indent=2))
        return report.exit_code

    # Rich formatted output
    table = Table(title="Kempt Environment Diagnostics", show_lines=True, header_style="bold")
    table.add_column("Status", width=8, justify="center")
    table.add_column("Category", width=14)
    table.add_column("Check Name", width=26)
    table.add_column("Details & Remediation")

    status_styles = {
        CheckStatus.PASS: "[bold green]PASS[/bold green]",
        CheckStatus.WARN: "[bold yellow]WARN[/bold yellow]",
        CheckStatus.FAIL: "[bold red]FAIL[/bold red]",
        CheckStatus.SKIP: "[dim]SKIP[/dim]",
    }

    for r in report.results:
        msg = r.message
        if r.remediation:
            msg += f"\n[dim yellow]Fix: {r.remediation}[/dim yellow]"
        table.add_row(
            status_styles.get(r.status, str(r.status)),
            r.category,
            r.name,
            msg,
        )

    out_console.print(table)

    if report.has_failures:
        out_console.print(
            Panel(
                "[bold red]Diagnostics Failed[/bold red]: One or more required checks failed. Resolve errors before running organization jobs.",
                border_style="red",
            )
        )
    elif report.has_warnings:
        out_console.print(
            Panel(
                "[bold yellow]Diagnostics Passed with Warnings[/bold yellow]: System is operational but some non-critical features may be degraded.",
                border_style="yellow",
            )
        )
    else:
        out_console.print(
            Panel(
                "[bold green]Diagnostics Succeeded[/bold green]: All environmental preconditions and APIs are fully operational.",
                border_style="green",
            )
        )

    return report.exit_code


@click.command(name="doctor")
@click.option("--json", "json_output", is_flag=True, help="Output diagnostics in JSON format.")
@click.option(
    "--app-data",
    type=click.Path(path_type=Path),
    default=None,
    help="AppData directory override.",
)
def doctor_cmd(json_output: bool, app_data: Path | None) -> None:
    """Run comprehensive system diagnostics, checking Win32 APIs, NTFS, and databases."""
    code = execute_doctor(json_output=json_output, app_data=app_data)
    sys.exit(code)
