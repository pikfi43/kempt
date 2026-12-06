"""Manage the per-user shortcut that opens Kempt at Windows sign-in."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from kempt.core.personal import PERSONAL_JOB
from kempt.platform.scheduler import personal_task_name, windowless_python


def _startup_entry(config_dir: Path, data_dir: Path) -> tuple[Any, Path, Path, str]:
    import win32com.client

    shell = win32com.client.Dispatch("WScript.Shell")
    name = personal_task_name(config_dir, data_dir)
    filename = "Kempt.lnk" if name == PERSONAL_JOB else f"Kempt-{name.rsplit('-', 1)[-1]}.lnk"
    shortcut = Path(shell.SpecialFolders("Startup")) / filename
    executable = windowless_python()
    arguments = subprocess.list2cmdline(
        [
            "-m",
            "kempt",
            "gui",
            "--config-dir",
            str(config_dir.resolve()),
            "--data-dir",
            str(data_dir.resolve()),
        ]
    )
    return shell, shortcut, executable, arguments


def startup_enabled(config_dir: Path, data_dir: Path) -> bool:
    if sys.platform != "win32":
        return False
    shell, path, executable, arguments = _startup_entry(config_dir, data_dir)
    if not path.is_file():
        return False
    link = shell.CreateShortcut(str(path))
    return Path(link.TargetPath) == executable and link.Arguments == arguments


def set_startup_enabled(config_dir: Path, data_dir: Path, enabled: bool) -> bool:
    if sys.platform != "win32":
        raise RuntimeError("Автозапуск окна доступен в Windows.")
    shell, path, executable, arguments = _startup_entry(config_dir, data_dir)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise OSError(f"Путь автозапуска занят: {path}")
    link = shell.CreateShortcut(str(path))
    if path.exists() and (link.Description != "Kempt" or link.Arguments != arguments):
        raise OSError(f"В папке автозапуска уже есть другой ярлык: {path}")
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        link.TargetPath = str(executable)
        link.Arguments = arguments
        link.WorkingDirectory = str(executable.parent)
        link.Description = "Kempt"
        link.Save()
    else:
        path.unlink(missing_ok=True)
    actual = startup_enabled(config_dir, data_dir)
    if actual != enabled:
        raise OSError("Windows не сохранила настройку автозапуска.")
    return actual
