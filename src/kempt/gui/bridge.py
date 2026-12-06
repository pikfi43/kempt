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

from kempt.core.personal import CONFIG_FILE, PERSONAL_JOB, save_personal
from kempt.gui.services.detectors_service import DetectorsService
from kempt.gui.services.history_service import HistoryService
from kempt.gui.services.overview_service import OverviewService
from kempt.gui.services.personal_service import PersonalService
from kempt.gui.services.projects_service import ProjectsService
from kempt.gui.services.quality_service import QualityService
from kempt.gui.services.quarantine_service import QuarantineService
from kempt.gui.services.review_service import ReviewService
from kempt.gui.services.rules_service import RulesService
from kempt.gui.services.runner_service import RunnerService
from kempt.gui.services.schedule_service import ScheduleService
from kempt.gui.services.settings_service import SettingsService


class KemptBridge(QObject):
    """Bridge exposed to JS via QWebChannel for all 10 application screens."""

    runEventReceived = Signal(str)
    runner_event = Signal(str)
    runner_finished = Signal(int)
    state_changed = Signal()

    def __init__(
        self,
        data_dir: Path | str,
        config_dir: Path | str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self.config_dir = Path(config_dir) if config_dir else self.data_dir.parent / "config"

        # Initialize modular services
        self.overview_svc = OverviewService(self.data_dir, self.config_dir)
        self.review_svc = ReviewService(self.data_dir, self.config_dir)
        self.rules_svc = RulesService(self.config_dir, self.data_dir)
        self.projects_svc = ProjectsService(self.config_dir)
        self.detectors_svc = DetectorsService(self.data_dir, self.config_dir)
        self.schedule_svc = ScheduleService(self.config_dir)
        self.quarantine_svc = QuarantineService(self.data_dir, self.config_dir)
        self.history_svc = HistoryService(self.data_dir)
        self.quality_svc = QualityService(self.data_dir)
        self.settings_svc = SettingsService(self.config_dir, self.data_dir)
        self.runner_svc = RunnerService(self.data_dir, self.config_dir, self)
        self.personal_svc = PersonalService(self.config_dir, self.data_dir)

        def _handle_runner_evt(evt: dict) -> None:
            raw = json.dumps(evt, ensure_ascii=False)
            self.runEventReceived.emit(raw)
            self.runner_event.emit(raw)

        def _handle_runner_finished(res: dict) -> None:
            code = res.get("exit_code", 0) if isinstance(res, dict) else int(res)
            self.runner_finished.emit(code)
            self.state_changed.emit()

        self.runner_svc.eventReceived.connect(_handle_runner_evt)
        self.runner_svc.runFinished.connect(_handle_runner_finished)

    def _personal_reply(self, action: Callable[..., Any], *args: Any) -> str:
        try:
            value = action(*args)
        except Exception as exc:
            value = {"ok": False, "message": str(exc)}
        return json.dumps(value, ensure_ascii=False)

    @Slot(result=str)
    def personal_get(self) -> str:
        return self._personal_reply(self.personal_svc.get)

    @Slot(bool, result=str)
    def personal_startup(self, enabled: bool) -> str:
        return self._personal_reply(self.personal_svc.set_startup, enabled)

    @Slot(str, result=str)
    def personal_save(self, raw: str) -> str:
        if self.runner_svc.is_running:
            return json.dumps({"ok": False, "message": "Дождитесь окончания текущего запуска."}, ensure_ascii=False)
        return self._personal_reply(self.personal_svc.save, raw)

    @Slot(str, result=str)
    def personal_add(self, path: str) -> str:
        return self._personal_reply(self.personal_svc.add_inbox, path)

    @Slot(bool, result=str)
    def personal_run(self, dry_run: bool) -> str:
        def start() -> dict[str, Any]:
            settings = self.personal_svc.settings()
            if not any(inbox.enabled and any(inbox.routes.values()) for inbox in settings.inboxes):
                raise ValueError("Включите хотя бы одну папку и укажите, куда раскладывать файлы.")
            if not (self.config_dir / CONFIG_FILE).exists():
                save_personal(self.config_dir, settings)
            return self.runner_svc.start_run(PERSONAL_JOB, dry_run=dry_run, mode="auto")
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
                raise OSError(f"Проводник не смог открыть {folder}")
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

    @Slot(str, result=str)
    def personal_rollback_file(self, file_path: str) -> str:
        return self._personal_reply(self.runner_svc.start_rollback_file, file_path)

    @Slot(str, result=str)
    def personal_run_operations(self, run_id: str) -> str:
        return self._personal_reply(self.personal_svc.run_operations, run_id)

    # --- Screen 1: Overview ---
    @Slot(result=str)
    def overview(self) -> str:
        return json.dumps(self.overview_svc.get_overview_data(), ensure_ascii=False)

    # --- Screen 2: Review ---
    @Slot(str, str, str, result=str)
    def review_list(self, filter_type: str, query: str, sort_by: str) -> str:
        items = self.review_svc.list_items(filter_type=filter_type, query=query, sort_by=sort_by)
        return json.dumps(items, ensure_ascii=False)

    @Slot(str, result=str)
    def review_accept(self, ids_json: str) -> str:
        ids = json.loads(ids_json) if ids_json.startswith("[") else [ids_json]
        res = self.review_svc.accept_items(ids)
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, result=str)
    def review_skip(self, ids_json: str) -> str:
        ids = json.loads(ids_json) if ids_json.startswith("[") else [ids_json]
        res = self.review_svc.skip_items(ids)
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, str, result=str)
    def review_choose_folder(self, item_id: str, chosen_path: str) -> str:
        res = self.review_svc.choose_folder(item_id, chosen_path)
        return json.dumps(res, ensure_ascii=False)

    @Slot(int, result=str)
    def review_bulk_accept(self, min_conf: int) -> str:
        res = self.review_svc.bulk_accept(min_conf)
        return json.dumps(res, ensure_ascii=False)

    # --- Screen 3: Rules ---
    @Slot(result=str)
    def rules_list(self) -> str:
        return json.dumps(self.rules_svc.list_rules(), ensure_ascii=False)

    @Slot(str, str, result=str)
    def rule_set_mode(self, rule_id: str, mode: str) -> str:
        res = self.rules_svc.set_rule_mode(rule_id, mode)
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, str, result=str)
    def rule_preview_path(self, template: str, sample_file: str) -> str:
        return self.rules_svc.preview_path(template, sample_file)

    @Slot(str, result=str)
    def rule_test(self, rule_id: str) -> str:
        res = self.rules_svc.test_rule(rule_id)
        return json.dumps(res, ensure_ascii=False)

    # --- Screen 4: Projects ---
    @Slot(result=str)
    def projects_list(self) -> str:
        return json.dumps(self.projects_svc.list_projects(), ensure_ascii=False)

    # --- Screen 5: Detectors ---
    @Slot(result=str)
    def detectors_list(self) -> str:
        return json.dumps(self.detectors_svc.list_detectors(), ensure_ascii=False)

    @Slot(str, bool, result=str)
    def detector_set_enabled(self, detector_id: str, enabled: bool) -> str:
        res = self.detectors_svc.set_detector_enabled(detector_id, enabled)
        return json.dumps(res, ensure_ascii=False)

    # --- Screen 6: Schedule ---
    @Slot(result=str)
    def schedule_get(self) -> str:
        return json.dumps(self.schedule_svc.get_job_settings(), ensure_ascii=False)

    @Slot(str, result=str)
    def schedule_apply(self, job_id: str) -> str:
        res = self.schedule_svc.apply_to_scheduler(job_id)
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, result=str)
    def schedule_verify(self, job_id: str) -> str:
        res = self.schedule_svc.verify_scheduler(job_id)
        return json.dumps(res, ensure_ascii=False)

    @Slot(result=str)
    def scenarios_list(self) -> str:
        return json.dumps(self.schedule_svc.list_scenarios(), ensure_ascii=False)

    @Slot(result=str)
    def sources_list(self) -> str:
        return json.dumps(self.schedule_svc.list_sources(), ensure_ascii=False)

    # --- Screen 7: Quarantine ---
    @Slot(result=str)
    def quarantine_stats(self) -> str:
        return json.dumps(self.quarantine_svc.get_quarantine_stats(), ensure_ascii=False)

    @Slot(result=str)
    def quarantine_list(self) -> str:
        return json.dumps(self.quarantine_svc.list_items(), ensure_ascii=False)

    @Slot(str, result=str)
    def quarantine_restore(self, item_id: str) -> str:
        res = self.quarantine_svc.restore_item(item_id)
        return json.dumps(res, ensure_ascii=False)

    @Slot(result=str)
    def quarantine_purge_expired(self) -> str:
        res = self.quarantine_svc.purge_expired()
        return json.dumps(res, ensure_ascii=False)

    # --- Screen 8: History ---
    @Slot(int, result=str)
    def history_runs(self, limit: int) -> str:
        return json.dumps(self.history_svc.list_runs(limit), ensure_ascii=False)

    @Slot(str, result=str)
    def history_rollback(self, run_id: str) -> str:
        res = self.history_svc.rollback_run(run_id)
        return json.dumps(res, ensure_ascii=False)

    # --- Screen 9: Quality ---
    @Slot(result=str)
    def quality_overview(self) -> str:
        return json.dumps(self.quality_svc.get_quality_data(), ensure_ascii=False)

    # --- Screen 10: Settings ---
    @Slot(result=str)
    def settings_get(self) -> str:
        return json.dumps(self.settings_svc.get_settings(), ensure_ascii=False)

    @Slot(str, result=str)
    def settings_save(self, json_data: str) -> str:
        data = json.loads(json_data)
        res = self.settings_svc.save_settings(data)
        return json.dumps(res, ensure_ascii=False)

    @Slot(result=str)
    def invariants_list(self) -> str:
        return json.dumps(self.settings_svc.list_invariants(), ensure_ascii=False)

    @Slot(result=bool)
    def pause_get(self) -> bool:
        return self.settings_svc.get_pause_status()

    @Slot(bool, result=str)
    def pause_set(self, paused: bool) -> str:
        res = self.settings_svc.set_pause(paused)
        return json.dumps(res, ensure_ascii=False)

    # --- Background Run Simulation / Real CLI ---
    @Slot(result=str)
    def pick_folder(self) -> str:
        from PySide6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(None, "Выберите папку")
        return folder or ""

    @Slot(str, bool, result=str)
    def run_start(self, job_id: str, dry_run: bool) -> str:
        res = self.runner_svc.start_run(job_id=job_id, dry_run=dry_run)
        return json.dumps(res, ensure_ascii=False)

    @Slot(result=str)
    def run_cancel(self) -> str:
        res = self.runner_svc.cancel_run()
        return json.dumps(res, ensure_ascii=False)
