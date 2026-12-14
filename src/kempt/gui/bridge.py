"""QWebChannel bridge linking Python core services to the WebEngine frontend.

Invariants:
    I1: Read-only access to database from GUI; mutations through isolated CLI subprocesses.
    I9: Completely offline.
    Contract 1: GUI never imports Core TX.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from kempt.core.i18n import catalog, get_language, set_language, t, use_configured_language
from kempt.core.personal import CONFIG_FILE, save_personal
from kempt.gui.services.personal_service import PersonalService
from kempt.gui.services.runner_service import RunnerService


class KemptBridge(QObject):
    """Bridge exposed to JS via QWebChannel."""

    runner_event = Signal(str)
    runner_finished = Signal(int)
    language_changed = Signal(str)

    def __init__(
        self,
        data_dir: Path | str,
        config_dir: Path | str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self.config_dir = Path(config_dir) if config_dir else self.data_dir.parent / "config"

        self.runner_svc = RunnerService(self.data_dir, self.config_dir, self)
        self.personal_svc = PersonalService(self.config_dir, self.data_dir)
        try:
            use_configured_language(self.personal_svc.settings().language)
        except Exception:
            pass  # an unreadable personal.toml is reported by personal_get

        def _handle_runner_evt(evt: dict) -> None:
            raw = json.dumps(evt, ensure_ascii=False)
            self.runner_event.emit(raw)

        def _handle_runner_finished(res: dict) -> None:
            code = res.get("exit_code", 0) if isinstance(res, dict) else int(res)
            self.runner_finished.emit(code)

        self.runner_svc.eventReceived.connect(_handle_runner_evt)
        self.runner_svc.runFinished.connect(_handle_runner_finished)

    def _personal_reply(self, action: Callable[..., Any], *args: Any) -> str:
        try:
            value = action(*args)
        except Exception as exc:
            value = {"ok": False, "message": str(exc)}
        return json.dumps(value, ensure_ascii=False)

    @Slot(result=str)
    def i18n_catalog(self) -> str:
        return json.dumps({"language": get_language(), "strings": catalog()}, ensure_ascii=False)

    @Slot(result=str)
    def personal_get(self) -> str:
        return self._personal_reply(self.personal_svc.get)

    @Slot(bool, result=str)
    def personal_startup(self, enabled: bool) -> str:
        return self._personal_reply(self.personal_svc.set_startup, enabled)

    @Slot(str, result=str)
    def personal_save(self, raw: str) -> str:
        if self.runner_svc.is_running:
            return json.dumps({"ok": False, "message": t("bridge.run_active")}, ensure_ascii=False)
        def save() -> dict[str, Any]:
            result = self.personal_svc.save(raw)
            previous = get_language()
            if set_language(self.personal_svc.settings().language) != previous:
                self.language_changed.emit(get_language())
            return result
        return self._personal_reply(save)

    @Slot(str, result=str)
    def personal_add(self, path: str) -> str:
        return self._personal_reply(self.personal_svc.add_inbox, path)

    @Slot(bool, result=str)
    def personal_run(self, dry_run: bool) -> str:
        def start() -> dict[str, Any]:
            settings = self.personal_svc.settings()
            if not any(inbox.enabled and any(inbox.routes.values()) for inbox in settings.inboxes):
                raise ValueError(t("bridge.no_source"))
            if not (self.config_dir / CONFIG_FILE).exists():
                save_personal(self.config_dir, settings)
            return self.runner_svc.start_run(dry_run=dry_run)
        return self._personal_reply(start)

    @Slot(result=str)
    def personal_review(self) -> str:
        return self._personal_reply(self.personal_svc.review)

    @Slot(str, str, str, str, result=str)
    def personal_review_action(self, action: str, root: str, path: str, key: str) -> str:
        return self._personal_reply(self.runner_svc.start_review, action, root, path, key)

    @Slot(str, str, str, str, result=str)
    def personal_review_move(self, root: str, path: str, key: str, target_folder: str) -> str:
        return self._personal_reply(self.runner_svc.start_review, "move", root, path, key, target_folder)

    @Slot(str, result=str)
    def personal_open_review(self, root: str) -> str:
        def open_folder() -> dict[str, Any]:
            folder = self.personal_svc.review_folder(root)
            folder.mkdir(exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                raise OSError(t("bridge.explorer_failed", path=folder))
            return {"ok": True}
        return self._personal_reply(open_folder)

    @Slot(result=str)
    def personal_history(self) -> str:
        return self._personal_reply(self.personal_svc.history)

    @Slot(result=str)
    def personal_conflicts(self) -> str:
        return self._personal_reply(self.personal_svc.conflicts)

    @Slot(str, result=str)
    def personal_resolve_conflict(self, op_id: str) -> str:
        return self._personal_reply(self.runner_svc.start_conflict_resolution, op_id)

    @Slot(str, result=str)
    def personal_rollback(self, run_id: str) -> str:
        return self._personal_reply(self.runner_svc.start_rollback, run_id)

    @Slot(str, str, result=str)
    def personal_rollback_file(self, file_path: str, op_id: str) -> str:
        return self._personal_reply(self.runner_svc.start_rollback_file, file_path, op_id)

    @Slot(str, result=str)
    def personal_run_operations(self, run_id: str) -> str:
        return self._personal_reply(self.personal_svc.run_operations, run_id)

    @Slot(bool, result=str)
    def pause_set(self, paused: bool) -> str:
        return self._personal_reply(self.personal_svc.set_pause, paused)

    @Slot(result=str)
    def pick_folder(self) -> str:
        from PySide6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(None, t("bridge.choose_folder"))
        return folder or ""

    @Slot(result=str)
    def run_cancel(self) -> str:
        res = self.runner_svc.cancel_run()
        return json.dumps(res, ensure_ascii=False)
