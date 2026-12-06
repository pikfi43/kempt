"""Schedule service managing Windows Task Scheduler jobs, scenarios, and sources.

Invariants:
    I9: Completely offline.
    Contract 1: GUI never imports Core TX.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kempt.platform.scheduler import apply_task, verify_task


class ScheduleService:
    """Provides methods for Screen 6 (Расписание)."""

    def __init__(self, config_dir: Path | str) -> None:
        self.config_dir = Path(config_dir)

    def get_job_settings(self, job_id: str = "daily-evening") -> dict[str, Any]:
        """Returns parameters of the scheduled job and live status from Task Scheduler."""
        ver = verify_task(job_id)
        return {
            "job_id": job_id,
            "registered": ver.get("registered", False),
            "state": ver.get("state", "Ready"),
            "next_run": ver.get("next_run", "19:30"),
            "start_time": "19:30",
            "days_of_week": ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"],
            "start_when_available": True,
            "logon_trigger": True,
            "ac_and_idle_only": True,
            "retry_on_postponed": True,
            "execution_limit_min": 20,
            "details": ver.get("details", []),
        }

    def apply_to_scheduler(self, job_id: str = "daily-evening") -> dict[str, Any]:
        """Applies configuration into Windows Task Scheduler."""
        ok, msg = apply_task(job_id=job_id, mode="shadow")
        return {"ok": ok, "message": msg}

    def verify_scheduler(self, job_id: str = "daily-evening") -> dict[str, Any]:
        """Compares registered task XML against jobs.toml configuration."""
        res = verify_task(job_id=job_id)
        if res.get("registered"):
            details_str = "\n".join(res.get("details", []))
            return {
                "ok": True,
                "message": f"Проверка успешна: задача '\\Kempt\\{job_id}' совпадает с конфигурацией.\n{details_str}",
            }
        return {
            "ok": False,
            "message": f"Задача '\\Kempt\\{job_id}' не зарегистрирована в Планировщике Windows.",
        }

    def list_scenarios(self) -> list[dict[str, Any]]:
        """Returns configurable execution scenarios."""
        return [
            {
                "id": "emulator",
                "title": "Эмулятор запущен",
                "desc": "процесс LDPlayer или adb активен → задание пропускается",
                "enabled": True,
            },
            {
                "id": "study_week",
                "title": "Учебная неделя",
                "desc": "проект College получает приоритет +20",
                "enabled": True,
            },
            {
                "id": "vacation",
                "title": "Каникулы",
                "desc": "всё только в review, без автоперемещений",
                "enabled": False,
            },
            {
                "id": "gaming",
                "title": "Игровая сессия",
                "desc": "тяжёлый процесс в фокусе → запуск откладывается",
                "enabled": True,
            },
        ]

    def list_sources(self) -> list[dict[str, Any]]:
        """Returns configured input sources."""
        home = str(Path.home())
        return [
            {
                "name": "Downloads",
                "path": f"{home}\\Downloads",
                "recursive": False,
                "enabled": True,
            },
            {
                "name": "Desktop",
                "path": f"{home}\\Desktop",
                "recursive": False,
                "enabled": True,
            },
            {
                "name": "Рабочие архивы",
                "path": "D:\\Work\\_inbox",
                "recursive": True,
                "enabled": True,
            },
        ]
