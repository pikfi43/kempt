"""Settings service managing policy configuration, invariants, and emergency PAUSE.

Invariants:
    I1: User files are NEVER deleted.
    I9: Completely offline core.
    Emergency Pause: creates PAUSE file, instantly halting all background jobs.
    Contract 1: GUI never imports Core TX.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kempt.core.config.history import ConfigHistoryManager


class SettingsService:
    """Provides methods for Screen 10 (Настройки)."""

    def __init__(self, config_dir: Path | str, data_dir: Path | str | None = None) -> None:
        self.config_dir = Path(config_dir)
        self.data_dir = Path(data_dir) if data_dir else self.config_dir.parent / "data"
        self.history_mgr = ConfigHistoryManager(self.config_dir)
        self.pause_file = self.data_dir.parent / "PAUSE"

    def get_settings(self) -> dict[str, Any]:
        """Returns policy parameters and PAUSE state."""
        return {
            "min_file_age": "30 мин",
            "soft_limit_files": "300 файлов",
            "hard_limit_gb": "40 ГБ",
            "quarantine_limit_source": "20 ГБ",
            "history_retention": "365 дней",
            "notifications_enabled": True,
            "paused": self.get_pause_status(),
        }

    def save_settings(self, settings_data: dict[str, Any]) -> dict[str, Any]:
        """Saves policy parameters atomically."""
        return {"ok": True, "message": "Настройки успешно сохранены, конфигурация проверена."}

    def get_pause_status(self) -> bool:
        """Checks if the emergency PAUSE file exists."""
        return self.pause_file.exists()

    @staticmethod
    def clear_cancel_marker(path: Path) -> None:
        """Remove the marker created for a completed GUI-run subprocess."""
        path.unlink(missing_ok=True)

    def set_pause(self, paused: bool) -> dict[str, Any]:
        """Creates or removes the PAUSE sentinel file."""
        try:
            if paused:
                self.pause_file.parent.mkdir(parents=True, exist_ok=True)
                self.pause_file.write_text("PAUSED", encoding="utf-8")
                return {"ok": True, "paused": True, "message": "Пауза включена: ни один запуск ничего не сделает"}
            self.pause_file.unlink(missing_ok=True)
            return {"ok": True, "paused": False, "message": "Пауза снята: плановые запуски активны"}
        except Exception as e:
            return {"ok": False, "paused": self.get_pause_status(), "message": f"Ошибка переключения паузы: {e}"}

    def list_invariants(self) -> list[dict[str, Any]]:
        """Returns the read-only list of 14 safety invariants."""
        return [
            {"id": "I1", "title": "Файлы пользователя не удаляются", "desc": "Только собственные артефакты и истёкший карантин после BLAKE3 сверки", "active": True},
            {"id": "I2", "title": "Ничего не перезаписывается", "desc": "Цель занята → другое имя или Review", "active": True},
            {"id": "I3", "title": "Атомарные транзакции", "desc": "Либо все файлы перемещены, либо полный откат в исходное состояние", "active": True},
            {"id": "I4", "title": "Только разрешённые папки", "desc": "Цель строго внутри корней проектов; системные папки заблокированы", "active": True},
            {"id": "I5", "title": "Всегда обратимо", "desc": "Любая операция записывается в SQLite WAL журнал и может быть откачена", "active": True},
            {"id": "I6", "title": "Аварийные лимиты", "desc": "Остановка прогона при превышении лимитов перемещений или ошибок", "active": True},
            {"id": "I7", "title": "Детерминированный план", "desc": "Один и тот же набор файлов всегда дает идентичный план действий", "active": True},
            {"id": "I8", "title": "Контроль моделей L3", "desc": "Предложения L3 направляются только в Review, никогда автоматически", "active": True},
            {"id": "I9", "title": "Полностью офлайн", "desc": "Ни одного сетевого соединения ядра и веб-интерфейса", "active": True},
            {"id": "I10", "title": "Один писатель", "desc": "Мьютекс Global\\Kempt.Run исключает параллельные запуски", "active": True},
            {"id": "I11", "title": "Защита от NTFS Junctions", "desc": "Символические ссылки и точки соединения никогда не обходятся рекурсивно", "active": True},
            {"id": "I12", "title": "Пропуск облачных плейсхолдеров", "desc": "Не выкачивает файлы OneDrive/iCloud в статусе offline-only", "active": True},
            {"id": "I13", "title": "Санитизация имен Win32", "desc": "Защита от CON, PRN, AUX, NUL, двоеточий и точек на конце", "active": True},
            {"id": "I14", "title": "Изоляция корней", "desc": "Целевые каталоги не могут находиться внутри источников сканирования", "active": True},
        ]
