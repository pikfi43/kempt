"""Kempt CLI application dispatcher and entry point."""

from __future__ import annotations

import sys

import click

import kempt
from kempt.cli.commands.doctor import doctor_cmd
from kempt.cli.commands.gui import gui_cmd
from kempt.cli.commands.harden import harden_cmd
from kempt.cli.commands.review import review_group
from kempt.cli.commands.rollback import rollback_cmd
from kempt.cli.commands.run import run_cmd
from kempt.core.config.loader import get_default_config_dir
from kempt.core.extraction import HELPER_COMMAND, serve
from kempt.core.i18n import LANGUAGES, set_language, use_configured_language
from kempt.core.personal import load_personal


def configured_language() -> str | None:
    """Language from the default personal.toml, if it can be read."""
    try:
        return load_personal(get_default_config_dir()).language
    except (OSError, ValueError):
        return None


@click.group(
    name="kempt",
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.version_option(version=kempt.__version__, prog_name="kempt")
@click.option(
    "--lang",
    type=click.Choice(LANGUAGES),
    default=None,
    help="Interface language (default: the language in personal.toml, otherwise en).",
)
def cli(lang: str | None) -> None:
    """Kempt — sorts files in chosen Windows folders, with a journal and rollback."""
    if lang:
        set_language(lang)
    else:
        use_configured_language(configured_language())


# Register command groups and commands
cli.add_command(doctor_cmd)
cli.add_command(gui_cmd)
cli.add_command(harden_cmd)
cli.add_command(run_cmd)
cli.add_command(review_group)
cli.add_command(rollback_cmd)


@click.command(name=HELPER_COMMAND, hidden=True)
def extract_helper_cmd() -> None:
    """Internal: reads document text for the sorting worker."""
    serve(sys.stdin, sys.stdout)


cli.add_command(extract_helper_cmd)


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
