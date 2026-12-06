"""CLI command to launch the Kempt PySide6 desktop interface."""

from __future__ import annotations

from pathlib import Path

import click


@click.command(name="gui")
@click.option(
    "--config-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Path to configuration directory.",
)
@click.option(
    "--data-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Path to data directory containing databases.",
)
@click.option(
    "--minimized",
    is_flag=True,
    default=False,
    help="Start minimized to the system tray when available.",
)
def gui_cmd(config_dir: Path | None, data_dir: Path | None, minimized: bool) -> None:
    """Launch the Kempt PySide6 desktop GUI."""
    try:
        from kempt.gui.app import run_gui
        exit_code = run_gui(config_dir=config_dir, data_dir=data_dir, minimized=minimized)
        raise SystemExit(exit_code)
    except ImportError as e:
        click.echo(f"GUI dependencies not available or PySide6 error: {e}", err=True)
        raise SystemExit(1) from e
