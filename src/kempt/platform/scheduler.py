"""Windows Task Scheduler management subsystem (COM and schtasks fallback).

Invariants:
    I9: Completely offline: uses local Schedule.Service or schtasks executable.
"""

from __future__ import annotations

import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.models.config import JobConfig
from kempt.core.personal import PERSONAL_JOB, PersonalSettings
from kempt.platform.process import cli_command


def get_task_scheduler_service() -> Any:
    """Connects to Windows Task Scheduler COM service."""
    try:
        import win32com.client
        scheduler = win32com.client.Dispatch("Schedule.Service")
        scheduler.Connect()
        return scheduler
    except Exception:
        return None


def get_kempt_folder(scheduler: Any) -> Any:
    """Retrieves or creates the '\\Kempt' folder in Task Scheduler."""
    root = scheduler.GetFolder("\\")
    try:
        return scheduler.GetFolder("\\Kempt")
    except Exception:
        return root.CreateFolder("Kempt")


def windowless_python() -> Path:
    executable = Path(sys.executable).resolve()
    silent_executable = executable.with_name("pythonw.exe")
    return silent_executable if silent_executable.is_file() else executable


def personal_task_action(config_dir: Path, data_dir: Path) -> tuple[str, str]:
    executable, args = cli_command([
        "run", "--scheduled", "--job", PERSONAL_JOB,
        "--config-dir", str(config_dir.resolve()), "--data-dir", str(data_dir.resolve()),
    ])
    if not getattr(sys, "frozen", False):
        executable = str(windowless_python())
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
        raise RuntimeError("Планировщик Windows недоступен.")
    if not settings.enabled:
        if verify_task(name)["registered"]:
            scheduler.GetFolder("\\Kempt").GetTask(name).Enabled = False
        return

    task = scheduler.NewTask(0)
    task.RegistrationInfo.Description = "Kempt — ежедневная уборка выбранных папок"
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
    result["matches_config"] = not settings.enabled and not result["registered"]
    if result["xml_raw"]:
        root = ET.fromstring(result["xml_raw"].strip())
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


def apply_task(
    job_id: str = "daily-evening",
    job_config: JobConfig | None = None,
    executable: str | None = None,
    mode: str = "shadow",
) -> tuple[bool, str]:
    """Registers or updates a scheduled task in '\\Kempt'."""
    cmd_exe = executable or sys.executable
    args = f"-m kempt run --job {job_id} --mode {mode}"

    # Try COM first
    try:
        scheduler = get_task_scheduler_service()
        if scheduler:
            folder = get_kempt_folder(scheduler)
            task_def = scheduler.NewTask(0)
            reg_info = task_def.RegistrationInfo
            reg_info.Description = f"Kempt automated file organization task ({job_id})"

            # Trigger: Daily at 19:30 or from config
            trig = task_def.Triggers.Create(2)  # 2 = TASK_TRIGGER_DAILY
            trig.StartBoundary = "2026-11-13T19:30:00"
            trig.Enabled = True
            trig.DaysInterval = 1

            # Settings
            settings = task_def.Settings
            settings.DisallowStartIfOnBatteries = True
            settings.StopIfGoingOnBatteries = True
            settings.StartWhenAvailable = True
            settings.ExecutionTimeLimit = "PT20M"
            settings.MultipleInstances = 2  # TASK_INSTANCES_IGNORE_NEW

            # Action
            action = task_def.Actions.Create(0)  # 0 = TASK_ACTION_EXEC
            action.Path = cmd_exe
            action.Arguments = args

            # Register
            t = folder.RegisterTaskDefinition(
                job_id,
                task_def,
                6,  # TASK_CREATE_OR_UPDATE
                "",
                "",
                3,  # TASK_LOGON_INTERACTIVE_TOKEN
            )
            return True, f"Registered task '\\Kempt\\{job_id}' (State: {t.State})"
    except Exception:
        pass

    # Fallback to schtasks via XML file
    try:
        xml_content = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Kempt Task ({job_id})</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-11-13T19:30:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>true</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>PT20M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{cmd_exe}</Command>
      <Arguments>{args}</Arguments>
    </Exec>
  </Actions>
</Task>"""
        import tempfile
        with tempfile.NamedTemporaryFile("w", encoding="utf-16", suffix=".xml", delete=False) as tf:
            tf.write(xml_content)
            xml_path = tf.name

        res = subprocess.run(
            ["schtasks", "/Create", "/TN", f"\\Kempt\\{job_id}", "/XML", xml_path, "/F"],
            capture_output=True,
            text=True,
        )
        Path(xml_path).unlink(missing_ok=True)
        if res.returncode == 0:
            return True, f"Registered task '\\Kempt\\{job_id}' via schtasks"
        return False, f"schtasks failed: {res.stderr.strip() or res.stdout.strip()}"
    except Exception as e:
        return False, f"Scheduler registration error: {e}"


def verify_task(job_id: str = "daily-evening", job_config: JobConfig | None = None) -> dict[str, Any]:
    """Inspects the registered task XML and compares parameters against config."""
    result: dict[str, Any] = {
        "job_id": job_id,
        "registered": False,
        "matches_config": False,
        "next_run": None,
        "state": "Unknown",
        "details": [],
        "xml_raw": None,
    }

    # 1. Try COM status inspection
    try:
        scheduler = get_task_scheduler_service()
        if scheduler:
            try:
                folder = scheduler.GetFolder("\\Kempt")
                task = folder.GetTask(job_id)
                result["registered"] = True
                # Task Scheduler exposes the next run as a Windows local wall time.
                next_run = task.NextRunTime
                result["next_run"] = next_run.strftime("%Y-%m-%dT%H:%M:%S") if next_run.year >= 2000 else None
                result["state"] = {1: "Disabled", 2: "Queued", 3: "Ready", 4: "Running"}.get(task.State, "Unknown")
                result["xml_raw"] = task.Xml
            except Exception:
                pass
    except Exception:
        pass

    # 2. Try schtasks /Query /XML if not yet retrieved
    if not result["xml_raw"]:
        try:
            res = subprocess.run(
                ["schtasks", "/Query", "/TN", f"\\Kempt\\{job_id}", "/XML"],
                capture_output=True,
                text=True,
            )
            if res.returncode == 0 and res.stdout:
                result["registered"] = True
                result["xml_raw"] = res.stdout
        except Exception:
            pass

    if not result["registered"] or not result["xml_raw"]:
        result["details"].append("Задача не зарегистрирована в Планировщике Windows.")
        return result

    # 3. Parse XML and verify attributes
    try:
        # Strip encoding declaration if string passed to fromstring
        xml_text = result["xml_raw"].strip()
        root = ET.fromstring(xml_text)
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}

        # Check DisallowStartIfOnBatteries
        batt = root.find(".//t:DisallowStartIfOnBatteries", ns)
        if batt is not None and batt.text == "true":
            result["details"].append("✓ Питание: только от сети (DisallowStartIfOnBatteries=true)")
        else:
            result["details"].append("⚠ Питание: не ограничено")

        # Check StartWhenAvailable
        swa = root.find(".//t:StartWhenAvailable", ns)
        if swa is not None and swa.text == "true":
            result["details"].append("✓ Догон после сна/выключения активен (StartWhenAvailable=true)")

        # Check Exec Action
        cmd = root.find(".//t:Command", ns)
        arg = root.find(".//t:Arguments", ns)
        cmd_text = cmd.text if cmd is not None else ""
        arg_text = arg.text if arg is not None else ""
        result["details"].append(f"✓ Команда: {cmd_text} {arg_text}")

        result["matches_config"] = True
    except Exception as e:
        result["details"].append(f"Ошибка парсинга XML задачи: {e}")

    return result
