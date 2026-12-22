"""CLI command to configure Windows Firewall outbound isolation (Invariant I9)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import click

RULE_NAME = "Kempt_Outbound_Block"


def kempt_programs() -> list[Path]:
    """Every executable Kempt runs: both builds and the WebEngine helper, not just the current one."""
    current = Path(sys.executable)
    if getattr(sys, "frozen", False):
        folder = current.parent
        candidates = [folder / "Kempt.exe", folder / "KemptCLI.exe", *folder.glob("**/QtWebEngineProcess.exe")]
    else:
        candidates = [current, current.with_name("python.exe"), current.with_name("pythonw.exe")]
        try:
            import PySide6

            candidates.append(Path(PySide6.__file__).with_name("QtWebEngineProcess.exe"))
        except ImportError:
            pass
    return list(dict.fromkeys(path for path in candidates if path.is_file()))


def _netsh(*args: str) -> subprocess.CompletedProcess[str]:
    encoding = "oem" if sys.platform == "win32" else None
    return subprocess.run(
        ["netsh", "advfirewall", "firewall", *args],
        capture_output=True, text=True, encoding=encoding, errors="replace",
    )


@click.command(name="harden")
@click.option("--check", is_flag=True, help="Check which Kempt programs have an outbound block rule.")
@click.option("--apply", is_flag=True, help="Block outbound traffic of every Kempt program.")
def harden_cmd(check: bool, apply: bool) -> None:
    """Windows Defender Firewall outbound isolation rule manager (Invariant I9)."""
    if check:
        try:
            listed = _netsh("show", "rule", f"name={RULE_NAME}", "verbose").stdout.casefold()
        except OSError as e:
            raise click.ClickException(f"Error querying Windows Firewall: {e}") from e
        missing = [path for path in kempt_programs() if str(path).casefold() not in listed]
        for path in kempt_programs():
            click.echo(f"{'NOT BLOCKED' if path in missing else 'blocked'}: {path}")
        if missing:
            click.echo("Run 'kempt harden --apply' with Administrator privileges.")
            sys.exit(1)
        return

    if apply:
        failed = False
        for path in kempt_programs():
            args = ["add", "rule", f"name={RULE_NAME}", "dir=out", "action=block", f"program={path}", "enable=yes"]
            try:
                res = _netsh(*args)
            except OSError as e:
                raise click.ClickException(f"Error configuring firewall: {e}") from e
            if res.returncode == 0:
                click.echo(f"blocked: {path}")
            else:
                failed = True
                click.echo(f"Failed for {path}: {res.stdout.strip() or res.stderr.strip()}", err=True)
        if failed:
            click.echo("Run this command from an elevated Administrator prompt.", err=True)
            sys.exit(1)
        return

    click.echo("Kempt Hardening Tool (Invariant I9 Offline Core)")
    click.echo("Use --check to inspect firewall status, or --apply to enforce outbound isolation.")
