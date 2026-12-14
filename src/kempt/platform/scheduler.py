"""Windows Task Scheduler management subsystem (COM and schtasks fallback).

Invariants:
    I9: Completely offline: uses local Schedule.Service or schtasks executable.
"""

from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.i18n import t
from kempt.core.personal import PERSONAL_JOB, PersonalSettings
from kempt.platform.process import windowless_command


def get_task_scheduler_service() -> Any:
    """Connects to Windows Task Scheduler COM service."""
    try:
        import win32com.client
        scheduler = win32com.client.Dispatch("Schedule.Service")
        scheduler.Connect()
        return scheduler
    except Exception:
        return None


def _is_missing_task(exc: Exception) -> bool:
    """True only for "file/path not found".

    pywin32 reports Schedule.Service failures as DISP_E_EXCEPTION in ``hresult``; the real
    code is the scode in ``excepinfo``.
    """
    codes = [getattr(exc, "hresult", None)]
    if info := getattr(exc, "excepinfo", None):
        codes.append(info[5])
    return isinstance(exc, FileNotFoundError) or any(
        isinstance(code, int) and (code & 0xFFFFFFFF) in (0x80070002, 0x80070003) for code in codes
    )


def get_kempt_folder(scheduler: Any) -> Any:
    """Retrieves or creates the '\\Kempt' folder in Task Scheduler."""
    root = scheduler.GetFolder("\\")
    try:
        return scheduler.GetFolder("\\Kempt")
    except Exception:
        return root.CreateFolder("Kempt")


def personal_task_action(config_dir: Path, data_dir: Path) -> tuple[str, str]:
    executable, args = windowless_command([
        "run", "--scheduled",
        "--config-dir", str(config_dir.resolve()), "--data-dir", str(data_dir.resolve()),
    ])
    return executable, subprocess.list2cmdline(args)


def personal_task_name(config_dir: Path, data_dir: Path) -> str:
    paths = (config_dir.resolve(), data_dir.resolve())
    if paths == (get_default_config_dir().resolve(), get_default_data_dir().resolve()):
        return PERSONAL_JOB
    identity = "\n".join(str(path).casefold() for path in paths)
    return f"{PERSONAL_JOB}-{sha256(identity.encode()).hexdigest()[:12]}"


def next_daily_boundary(at: str, now: datetime) -> datetime:
    hour, minute = map(int, at.split(":"))
    boundary = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return boundary + timedelta(days=1) if boundary <= now else boundary


def apply_personal_task(settings: PersonalSettings, config_dir: Path, data_dir: Path) -> None:
    name = personal_task_name(config_dir, data_dir)
    scheduler = get_task_scheduler_service()
    if scheduler is None:
        raise RuntimeError(t("scheduler.unavailable"))
    if not settings.enabled:
        status = verify_task(name)
        if not status["registered"] and status["state"] != "Absent":
            raise RuntimeError(t("scheduler.unavailable"))
        if status["registered"]:
            scheduler.GetFolder("\\Kempt").GetTask(name).Enabled = False
        return

    task = scheduler.NewTask(0)
    task.RegistrationInfo.Description = t("scheduler.description")
    trigger = task.Triggers.Create(2)  # TASK_TRIGGER_DAILY
    trigger.StartBoundary = next_daily_boundary(settings.at, datetime.now()).isoformat()
    trigger.DaysInterval = 1
    trigger.Enabled = True
    task.Settings.Enabled = True
    task.Settings.StartWhenAvailable = settings.catch_up
    task.Settings.DisallowStartIfOnBatteries = False
    task.Settings.StopIfGoingOnBatteries = False
    task.Settings.RunOnlyIfIdle = False
    task.Settings.MultipleInstances = 2  # TASK_INSTANCES_IGNORE_NEW
    task.Settings.ExecutionTimeLimit = "PT1H"
    action = task.Actions.Create(0)  # TASK_ACTION_EXEC
    action.Path, action.Arguments = personal_task_action(config_dir, data_dir)
    get_kempt_folder(scheduler).RegisterTaskDefinition(
        name, task, 6, "", "", 3,  # TASK_CREATE_OR_UPDATE, TASK_LOGON_INTERACTIVE_TOKEN
    )


def personal_task_status(settings: PersonalSettings, config_dir: Path, data_dir: Path) -> dict[str, Any]:
    result = verify_task(personal_task_name(config_dir, data_dir))
    result["matches_config"] = not settings.enabled and result["state"] == "Absent"
    if result["xml_raw"]:
        # Task XML comes from the local Task Scheduler for Kempt's own task, not from a file.
        root = ET.fromstring(result["xml_raw"].strip())  # nosec B314
        ns = {"": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        boundary = root.findtext("./Triggers/CalendarTrigger/StartBoundary", "", ns)
        exe, args = personal_task_action(config_dir, data_dir)
        active = root.findtext("./Settings/Enabled", "true", ns) != "false" and result["state"] != "Disabled"
        result["matches_config"] = active == settings.enabled and (
            not active or (
                boundary[11:16] == settings.at
                and root.findtext("./Triggers/CalendarTrigger/ScheduleByDay/DaysInterval", "", ns) == "1"
                and root.findtext("./Settings/StartWhenAvailable", "false", ns) == str(settings.catch_up).lower()
                and root.findtext("./Actions/Exec/Command", "", ns).casefold() == exe.casefold()
                and root.findtext("./Actions/Exec/Arguments", "", ns) == args
            )
        )
    return result


def verify_task(name: str) -> dict[str, Any]:
    """Reads the registered Kempt task: registration, state, next run and raw XML."""
    result: dict[str, Any] = {
        "registered": False,
        "matches_config": False,
        "next_run": None,
        "state": "Unknown",
        "xml_raw": None,
    }
    try:
        scheduler = get_task_scheduler_service()
        if scheduler:
            try:
                task = scheduler.GetFolder("\\Kempt").GetTask(name)
            except Exception as exc:
                # Only explicit file/path-not-found results confirm absence.
                if _is_missing_task(exc):
                    result["state"] = "Absent"
                    return result
                raise
            result["registered"] = True
            # Task Scheduler exposes the next run as a Windows local wall time.
            next_run = task.NextRunTime
            result["next_run"] = next_run.strftime("%Y-%m-%dT%H:%M:%S") if next_run.year >= 2000 else None
            result["state"] = {1: "Disabled", 2: "Queued", 3: "Ready", 4: "Running"}.get(task.State, "Unknown")
            result["xml_raw"] = task.Xml
    except Exception:
        pass

    if not result["xml_raw"]:
        try:
            res = subprocess.run(
                ["schtasks", "/Query", "/TN", f"\\Kempt\\{name}", "/XML"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res.returncode == 0 and res.stdout:
                result["registered"] = True
                result["xml_raw"] = res.stdout
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
    return result
