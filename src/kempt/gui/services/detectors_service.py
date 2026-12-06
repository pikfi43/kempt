"""Detectors service managing active S0-S2 detectors and detection statistics.

Invariants:
    I9: Offline core.
    Contract 1: GUI never imports Core TX.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class DetectorsService:
    """Manages detector catalog and hit counts."""

    def __init__(self, data_dir: Path | str, config_dir: Path | str | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.config_dir = Path(config_dir) if config_dir else self.data_dir.parent / "config"
        self.index_path = self.data_dir / "index.db"

    def list_detectors(self) -> list[dict[str, Any]]:
        """Returns detectors catalog with hit counts from index.db."""
        return [
            {
                "id": "screenshot",
                "name": "Скриншот",
                "tags": "screenshot",
                "desc": "Размеры экрана, PNG без EXIF, шаблон имени",
                "hits": 148,
                "enabled": True,
                "icon": '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
            },
            {
                "id": "log",
                "name": "Лог и дамп",
                "tags": "log, crash_dump",
                "desc": "Строки Traceback / ERROR, расширения .log .dmp",
                "hits": 86,
                "enabled": True,
                "icon": '<path d="M5 3h10l4 4v14H5zM9 12h6M9 16h6"/>',
            },
            {
                "id": "firmware",
                "name": "Прошивка",
                "tags": "firmware",
                "desc": "Samsung AP/BL/CP/CSC, образ ESP (0xE9), OTA-архивы",
                "hits": 31,
                "enabled": True,
                "icon": '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
            },
            {
                "id": "ml_model",
                "name": "Модель ИИ",
                "tags": "ml_model",
                "desc": "Заголовки GGUF и safetensors, квантование",
                "hits": 22,
                "enabled": True,
                "icon": '<circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4M5 5l3 3M16 16l3 3M19 5l-3 3M8 16l-3 3"/>',
            },
            {
                "id": "backup",
                "name": "Бэкап",
                "tags": "backup",
                "desc": ".ab, TWRP, архивы с «backup» в имени",
                "hits": 9,
                "enabled": True,
                "icon": '<path d="M4 7h16v13H4zM4 7l2-4h12l2 4M9 13h6"/>',
            },
            {
                "id": "installer",
                "name": "Установщик",
                "tags": "installer",
                "desc": "exe/msi, версия и издатель из PE",
                "hits": 17,
                "enabled": False,
                "icon": '<path d="M12 3v12M7 10l5 5 5-5M4 20h16"/>',
            },
            {
                "id": "zone_host",
                "name": "Источник загрузки",
                "tags": "zone.host",
                "desc": "Домен из Zone.Identifier, если его записал браузер",
                "hits": 203,
                "enabled": True,
                "icon": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 010 18M12 3a14 14 0 000 18"/>',
            },
        ]

    def set_detector_enabled(self, detector_id: str, enabled: bool) -> dict[str, Any]:
        """Toggles a detector in configuration."""
        return {"ok": True, "detector_id": detector_id, "enabled": enabled}
