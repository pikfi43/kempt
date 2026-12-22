"""Settings, Windows schedule status, and read-only history for the dashboard."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing, nullcontext, suppress
from pathlib import Path
from typing import Any

from PySide6.QtCore import QStandardPaths

from kempt.core.document_sort import (
    DOCUMENT_FOLDER_ALIASES,
    DocumentTopic,
    default_document_folders,
)
from kempt.core.i18n import system_language, t, use_configured_language
from kempt.core.ml.l2_knn import L2KNNClassifier, wilson_lower_bound
from kempt.core.personal import (
    CATEGORY_ALIASES,
    CONFIG_FILE,
    EXTENSIONS,
    Inbox,
    PersonalSettings,
    category_label,
    check_inbox,
    default_category_folder,
    is_link,
    load_personal,
    save_personal,
)
from kempt.core.personal_review import checked_review_folder, pending_review
from kempt.core.planner.policy import PolicyGuard
from kempt.gui.services.history import (
    backup_journal,
    export_journal,
    history_page,
    read_journal,
    run_files,
)
from kempt.platform.scheduler import apply_personal_task, personal_task_status
from kempt.platform.startup import set_startup_enabled, startup_enabled

# Categories sorted out of the box; video and audio share one "Media" folder.
DEFAULT_ROUTES = {
    "documents": "documents",
    "images": "images",
    "archives": "archives",
    "installers": "installers",
    "video": "media",
    "audio": "media",
    "review": "review",
}


def existing_document_folders(root: Path, documents: str) -> dict[DocumentTopic, str]:
    """Default topic folders, reusing folders that already exist under Documents in any language."""
    folders: dict[DocumentTopic, str] = dict(default_document_folders())
    nested: dict[str, str] = {}
    with suppress(OSError):
        nested = {
            item.name.casefold(): item.name
            for item in (root / documents).iterdir()
            if item.is_dir() and not is_link(item)
        }
    for topic, aliases in DOCUMENT_FOLDER_ALIASES.items():
        if existing := next((nested[a.casefold()] for a in aliases if a.casefold() in nested), ""):
            folders[topic] = existing
    return folders


def suggested_inbox(path: Path, label: str, *, organize_documents: bool = False) -> Inbox:
    children: dict[str, str] = {}
    with suppress(OSError):
        children = {
            item.name.casefold(): item.name
            for item in path.iterdir()
            if item.is_dir() and not is_link(item)
        }
    routes = {}
    for category, aliases in CATEGORY_ALIASES.items():
        existing = next((children[a.casefold()] for a in aliases if a.casefold() in children), "")
        routes[category] = existing or (DEFAULT_ROUTES.get(category, "") and default_category_folder(
            DEFAULT_ROUTES[category]
        ))
    document_folders = (
        existing_document_folders(path, routes["documents"])
        if organize_documents and routes.get("documents")
        else {}
    )
    return Inbox(name=label, path=str(path), routes=routes, document_folders=document_folders)


class PersonalService:
    def __init__(self, config_dir: Path, data_dir: Path) -> None:
        self.config_dir = config_dir
        self.data_dir = data_dir

    def settings(self) -> PersonalSettings:
        if (self.config_dir / CONFIG_FILE).exists():
            return load_personal(self.config_dir)
        return self.first_run_settings()

    def first_run_settings(self) -> PersonalSettings:
        """Working defaults for a new user: Downloads is sorted, Desktop is offered but off.

        The daily schedule is pre-filled (20:00) and stays disabled until the user enables it.
        """
        language = system_language()
        use_configured_language(language)
        inboxes = []
        for location, label, enabled in (
            (QStandardPaths.StandardLocation.DownloadLocation, t("settings.location_downloads"), True),
            (QStandardPaths.StandardLocation.DesktopLocation, t("settings.location_desktop"), False),
        ):
            raw = QStandardPaths.writableLocation(location)
            if raw and (path := Path(raw)).is_dir():
                inbox = suggested_inbox(path, label, organize_documents=enabled)
                inboxes.append(inbox.model_copy(update={"enabled": enabled}))
        # The first schedule only reports; automatic moves are the user's own later choice.
        return PersonalSettings(language=language, inboxes=inboxes, mode="dry-run")

    def get(self) -> dict[str, Any]:
        settings = self.settings()
        task = personal_task_status(settings, self.config_dir, self.data_dir)
        review_groups = self.review()
        l2 = L2KNNClassifier.load(self.data_dir / "l2_profiles.json")
        l2_profile_list = [
            {
                "id": pid,
                "label": prof.label or pid,
                "source_root": prof.source_root,
                "samples": len(prof.exemplars),
                "total_decisions": prof.total_decisions,
                "successful_decisions": prof.successful_decisions,
                "wilson_pct": math.floor(
                    wilson_lower_bound(prof.successful_decisions, prof.total_decisions) * 100
                ),
                "is_demoted": prof.is_demoted,
            }
            for pid, prof in l2.projects.items()
        ]
        suggested_targets: dict[str, list[str]] = {}
        for inbox in settings.inboxes:
            targets: list[str] = []
            for cat_id, folder in inbox.routes.items():
                if folder and cat_id != "review" and folder not in targets:
                    targets.append(folder)
            if docs := inbox.routes.get("documents"):
                for topic_folder in inbox.document_folders.values():
                    if topic_folder:
                        rel = f"{docs}/{topic_folder}"
                        if rel not in targets:
                            targets.append(rel)
                if proj_dir := inbox.document_folders.get("projects"):
                    for proj in inbox.projects:
                        rel = f"{docs}/{proj_dir}/{proj.name}"
                        if rel not in targets:
                            targets.append(rel)
            suggested_targets[inbox.path] = targets
        return {
            "ok": True,
            "settings": settings.model_dump(mode="json"),
            "task": {
                key: task[key] for key in ("registered", "matches_config", "next_run", "state")
            },
            "paused": (self.data_dir.parent / "PAUSE").exists(),
            "startup": startup_enabled(self.config_dir, self.data_dir),
            "recovery_conflicts": len(self.conflicts()),
            "review_count": sum(group["count"] for group in review_groups),
            **self.summary(),
            "l2_path": str(self.data_dir / "l2_profiles.json"),
            "l2_profiles": len(l2.projects),
            "l2_samples": sum(len(p.exemplars) for p in l2.projects.values()),
            "l2_profile_list": l2_profile_list,
            "suggested_targets": suggested_targets,
            "document_topics": default_document_folders(),
            "document_topic_suggestions": {
                inbox.path: existing_document_folders(Path(inbox.path), inbox.routes["documents"])
                for inbox in settings.inboxes
                if inbox.routes.get("documents")
            },
            "categories": [
                {
                    "id": key,
                    "label": category_label(key),
                    "extensions": sorted(EXTENSIONS.get(key, set())),
                }
                for key in CATEGORY_ALIASES
            ],
        }

    def set_pause(self, paused: bool) -> dict[str, Any]:
        """Creates or removes the PAUSE marker shared by manual and scheduled runs."""
        pause_file = self.data_dir.parent / "PAUSE"
        if paused:
            pause_file.parent.mkdir(parents=True, exist_ok=True)
            pause_file.write_text("PAUSED", encoding="utf-8")
        else:
            pause_file.unlink(missing_ok=True)
        return {"ok": True, "paused": paused}

    def set_startup(self, enabled: bool) -> dict[str, Any]:
        return {"ok": True, "startup": set_startup_enabled(self.config_dir, self.data_dir, enabled)}

    def save(self, raw: str) -> dict[str, Any]:
        settings = PersonalSettings.model_validate_json(raw)
        previous = self.settings()
        document_targets: set[Path] = set()
        for inbox in settings.inboxes:
            if not inbox.enabled:
                continue
            check_inbox(Path(inbox.path), PolicyGuard())
            for route in filter(None, inbox.routes.values()):
                target = Path(inbox.path) / route
                if is_link(target) or (target.exists() and not target.is_dir()):
                    raise ValueError(t("settings.target_invalid", path=target))
            if documents := inbox.routes.get("documents"):
                for child in filter(None, inbox.document_folders.values()):
                    target = Path(inbox.path) / documents / child
                    if is_link(target) or (target.exists() and not target.is_dir()):
                        raise ValueError(t("settings.target_invalid", path=target))
                    document_targets.add(target)
                if project_folder := inbox.document_folders.get("projects"):
                    for project in inbox.projects:
                        target = Path(inbox.path) / documents / project_folder / project.name
                        if is_link(target) or (target.exists() and not target.is_dir()):
                            raise ValueError(t("settings.project_invalid", path=target))
                        document_targets.add(target)
        if settings.enabled and not any(
            inbox.enabled and any(inbox.routes.values()) for inbox in settings.inboxes
        ):
            raise ValueError(t("settings.no_source"))
        schedule_changed = (settings.enabled, settings.at, settings.catch_up) != (
            previous.enabled,
            previous.at,
            previous.catch_up,
        )
        for target in sorted(document_targets):
            target.mkdir(parents=True, exist_ok=True)
        save_personal(self.config_dir, settings)
        try:
            if schedule_changed or (
                settings.enabled
                and not personal_task_status(
                    settings,
                    self.config_dir,
                    self.data_dir,
                )["matches_config"]
            ):
                apply_personal_task(settings, self.config_dir, self.data_dir)
        except Exception:
            save_personal(self.config_dir, previous)
            raise
        try:
            return self.get()
        except Exception as exc:
            # Both settings and task changes have already succeeded.
            raise RuntimeError(t("settings.refresh_failed", error=exc)) from exc

    def add_inbox(self, path: str) -> dict[str, Any]:
        return suggested_inbox(Path(path), Path(path).name).model_dump(mode="json")

    def review_folder(self, root: str) -> Path:
        inbox = next(
            (item for item in self.settings().inboxes if Path(item.path) == Path(root)), None
        )
        if inbox is None:
            raise ValueError(t("review.no_folder"))
        return checked_review_folder(inbox)

    def review(self) -> list[dict[str, Any]]:
        groups = []
        journal = self.data_dir / "journal.db"
        connection = (
            closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=2))
            if journal.is_file()
            else nullcontext()
        )
        with connection as conn:
            for inbox in self.settings().inboxes:
                if not inbox.routes.get("review"):
                    continue
                path = Path(inbox.path) / inbox.routes["review"]
                files = []
                error = None
                try:
                    checked_review_folder(inbox)
                    if path.exists():
                        for candidate in sorted(
                            path.iterdir(), key=lambda item: item.name.casefold()
                        ):
                            if item := pending_review(conn, inbox, candidate):
                                files.append(
                                    {
                                        "key": item.key,
                                        "name": item.path.name,
                                        "path": str(item.path),
                                        "original": str(item.original) if item.original else None,
                                        "reason": item.reason,
                                        "moved_by_kempt": item.op_id is not None,
                                        "size": item.size,
                                    }
                                )
                except (ValueError, OSError) as exc:
                    error = str(exc)
                groups.append(
                    {
                        "root": inbox.path,
                        "label": inbox.name,
                        "path": str(path),
                        "count": len(files),
                        "files": files,
                        "error": error,
                    }
                )
        return groups

    def history(self, query: str = "") -> dict[str, Any]:
        return history_page(self.data_dir, json.loads(query) if query else None)

    def run_operations(self, run_id: str) -> list[dict[str, Any]]:
        """Every file of one run, for per-file inspection and return."""
        return run_files(self.data_dir, run_id)

    def export_history(self, target: str) -> dict[str, Any]:
        sources = [inbox.path for inbox in self.settings().inboxes]
        return {"ok": True, "runs": export_journal(self.data_dir, sources, self._user_copy(target))}

    def backup_history(self, target: str) -> dict[str, Any]:
        path = self._user_copy(target)
        path.unlink(missing_ok=True)  # the save dialog has already confirmed the replacement
        backup_journal(self.data_dir, path)
        return {"ok": True}

    def _user_copy(self, target: str) -> Path:
        """A copy chosen in a save dialog must never replace Kempt's own files."""
        path = Path(target)
        if path.resolve().is_relative_to(self.data_dir.resolve()) or (
            path.exists() and any(path.samefile(own) for own in self.data_dir.glob("journal.db*"))
        ):
            raise ValueError(t("history.own_folder", path=self.data_dir))
        return path

    def forget_learned(self) -> dict[str, Any]:
        """Removes the learned profiles, including words taken from documents."""
        L2KNNClassifier().save(self.data_dir / "l2_profiles.json")
        return {"ok": True}

    def summary(self) -> dict[str, Any]:
        """Counters that must not depend on how much history is shown."""
        empty = {"total_moved": 0, "last_run": None, "last_auto_run": None}
        with read_journal(self.data_dir) as conn:
            if conn is None:
                return empty
            latest = """SELECT run_id, job_name, mode, started_at, status, stats_json, error_msg
                        FROM runs WHERE job_name = 'personal-sort'{} ORDER BY started_at DESC LIMIT 1"""
            last = conn.execute(latest.format("")).fetchone()
            last_auto = conn.execute(latest.format(" AND mode = 'auto'")).fetchone()
            moved = conn.execute(
                """SELECT COUNT(*) FROM operations o JOIN runs r USING (run_id)
                   WHERE r.job_name = 'personal-sort' AND r.mode = 'auto'
                     AND o.state IN ('COMMITTED', 'ROLLED_BACK')"""
            ).fetchone()[0]
        return {
            "total_moved": moved,
            "last_run": dict(last) if last else None,
            "last_auto_run": dict(last_auto) if last_auto else None,
        }

    def conflicts(self) -> list[dict[str, str]]:
        journal = self.data_dir / "journal.db"
        if not journal.is_file():
            return []
        with closing(sqlite3.connect(f"{journal.resolve().as_uri()}?mode=ro", uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(
                """SELECT op_id, src_path, dst_path, staging_path, state, error_msg
                   FROM operations WHERE state IN ('CONFLICT','DESYNC','CONFLICT_SRC_CHANGED')
                   ORDER BY created_at DESC"""
            )]
