"""CLI command to configure Windows Firewall outbound isolation (Invariant I9)."""

from __future__ import annotations

import subprocess
import sys

import click


@click.command(name="harden")
@click.option("--check", is_flag=True, help="Check if outbound block firewall rule is active.")
@click.option("--apply", is_flag=True, help="Configure Windows Defender Firewall outbound block rule.")
def harden_cmd(check: bool, apply: bool) -> None:
    """Windows Defender Firewall outbound isolation rule manager (Invariant I9)."""
    rule_name = "Kempt_Outbound_Block"
    python_exe = sys.executable

    if check:
        click.echo(f"Checking Windows Firewall for rule '{rule_name}'...")
        try:
            res = subprocess.run(
                ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
                capture_output=True,
                text=True,
            )
            if "Kempt_Outbound_Block" in res.stdout:
                click.echo("✓ Outbound block rule is ACTIVE and configured in Windows Firewall.")
            else:
                click.echo("ℹ Outbound block rule not found. Run 'kempt harden --apply' with Administrator privileges.")
        except Exception as e:
            click.echo(f"Error querying Windows Firewall: {e}", err=True)
        return

    if apply:
        click.echo(f"Configuring outbound block rule for '{python_exe}'...")
        cmd = [
            "netsh", "advfirewall", "firewall", "add", "rule",
            f"name={rule_name}",
            "dir=out",
            "action=block",
            f"program={python_exe}",
            "enable=yes",
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0:
                click.echo("✓ Outbound block rule successfully created. Network egress is blocked.")
            else:
                click.echo(f"Notice: Elevation required or command output: {res.stdout.strip() or res.stderr.strip()}")
                click.echo(f"Run in an elevated Administrator prompt:\n{' '.join(cmd)}")
        except Exception as e:
            click.echo(f"Error configuring firewall: {e}", err=True)
        return

    # Default help
    click.echo("Kempt Hardening Tool (Invariant I9 Offline Core)")
    click.echo("Use --check to inspect firewall status, or --apply to enforce outbound isolation.")
