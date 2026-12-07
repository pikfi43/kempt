"""Resolve executable commands for source and packaged Kempt installations."""

from __future__ import annotations

import sys
from pathlib import Path


def cli_command(arguments: list[str]) -> tuple[str, list[str]]:
    executable = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        if executable.stem.casefold() != "kemptcli":
            executable = executable.parent / "worker" / "KemptCLI" / "KemptCLI.exe"
        return str(executable), arguments
    console = executable.with_name("python.exe")
    if executable.name.casefold() == "pythonw.exe" and console.is_file():
        executable = console
    return str(executable), ["-m", "kempt", *arguments]


def gui_command(arguments: list[str]) -> tuple[str, list[str]]:
    executable = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        return str(executable), ["gui", *arguments]
    windowless = executable.with_name("pythonw.exe")
    if windowless.is_file():
        executable = windowless
    return str(executable), ["-m", "kempt", "gui", *arguments]
