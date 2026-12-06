"""Kempt CLI application dispatcher and entry point."""

from __future__ import annotations

import sys

import click

import kempt
from kempt.cli.commands.config import config_group
from kempt.cli.commands.doctor import doctor_cmd
from kempt.cli.commands.gui import gui_cmd
from kempt.cli.commands.harden import harden_cmd
from kempt.cli.commands.quarantine import quarantine_group
from kempt.cli.commands.review import review_group
from kempt.cli.commands.rollback import rollback_cmd
from kempt.cli.commands.run import run_cmd
from kempt.cli.commands.schedule import schedule_group


@click.group(
    name="kempt",
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.version_option(version=kempt.__version__, prog_name="kempt")
def cli() -> None:
    """Kempt — Autonomous, transactional file organization system for Windows 10/11 x64."""


# Register command groups and commands
cli.add_command(config_group)
cli.add_command(doctor_cmd)
cli.add_command(gui_cmd)
cli.add_command(harden_cmd)
cli.add_command(quarantine_group)
cli.add_command(run_cmd)
cli.add_command(review_group)
cli.add_command(rollback_cmd)
cli.add_command(schedule_group)


def main() -> int:
    """Entry point for command line execution."""
    try:
        return cli.main(standalone_mode=False) or 0
    except click.ClickException as e:
        e.show()
        return 1
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1
    except Exception as e:
        click.echo(f"Fatal error: {e}", err=True)
        return 30


if __name__ == "__main__":
    sys.exit(main())
