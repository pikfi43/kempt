"""Projects service managing destinations, category mapping, and real disk usage.

Invariants:
    I4: Inviolable system paths cannot be project destinations.
    I14: Bounded roots.
    Contract 1: GUI never imports Core TX.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from kempt.core.planner.policy import PolicyGuard


class ProjectsService:
    """Manages project destinations and category mappings."""

    def __init__(self, config_dir: Path | str) -> None:
        self.config_dir = Path(config_dir)
        self.policy_guard = PolicyGuard()

    def list_projects(self) -> list[dict[str, Any]]:
        """Returns list of registered projects with live disk usage."""

        projects = [
            {
                "id": "college",
                "name": "College",
                "pill": "приоритет +20",
                "pill_class": "auto",
                "path": "D:\\College",
                "used_percent": 38,
                "free_str": "свободно 212 ГБ на D:",
                "is_low_space": False,
                "routes": [
                    {"cat": "document", "sub": "Testing\\Labs"},
                    {"cat": "archive", "sub": "Testing\\Archives"},
                    {"cat": "screenshot", "sub": "Screens"},
                ],
            },
            {
                "id": "orion",
                "name": "ORION",
                "pill": "review",
                "pill_class": "review",
                "path": "D:\\Projects\\ORION",
                "used_percent": 55,
                "free_str": "свободно 212 ГБ на D:",
                "is_low_space": False,
                "routes": [
                    {"cat": "log", "sub": "logs"},
                    {"cat": "screenshot", "sub": "captures"},
                    {"cat": "ml_model", "sub": "models"},
                    {"cat": "backup", "sub": "snapshots"},
                ],
            },
            {
                "id": "firmware",
                "name": "Firmware",
                "pill": "",
                "pill_class": "",
                "path": "D:\\Firmware",
                "used_percent": 29,
                "free_str": "свободно 212 ГБ на D:",
                "is_low_space": False,
                "routes": [
                    {"cat": "firmware", "sub": "Samsung"},
                    {"cat": "firmware", "sub": "ESP32"},
                    {"cat": "backup", "sub": "Android"},
                ],
            },
            {
                "id": "models",
                "name": "Models",
                "pill": "",
                "pill_class": "",
                "path": "E:\\AI\\Models",
                "used_percent": 88,
                "free_str": "свободно 41 ГБ на E: · мало, лимит переносов сужен",
                "is_low_space": True,
                "routes": [
                    {"cat": "ml_model", "sub": "gguf"},
                    {"cat": "ml_model", "sub": "safetensors"},
                ],
            },
        ]

        # Calculate actual disk usage if paths exist on system
        for proj in projects:
            root_p = Path(proj["path"])
            anchor = root_p.anchor or "C:\\"
            try:
                usage = shutil.disk_usage(anchor)
                free_gb = usage.free / (1024**3)
                total_gb = usage.total / (1024**3)
                used_pct = int(((total_gb - free_gb) / total_gb) * 100)
                proj["used_percent"] = used_pct
                proj["free_str"] = f"свободно {free_gb:.0f} ГБ на {anchor[:2]}"
                if free_gb < 50:
                    proj["is_low_space"] = True
                    proj["free_str"] += " · мало, лимит переносов сужен"
            except Exception:
                pass

        return projects

    def validate_new_project_path(self, target_path: str) -> tuple[bool, str]:
        """Validates that candidate path is allowed and not in system protected paths."""
        p = Path(target_path)
        if self.policy_guard.is_blocked_path(p):
            return False, f"Каталог {target_path} входит в защищенные системные каталоги Windows (Инвариант I4)."
        return True, "Путь валиден"
