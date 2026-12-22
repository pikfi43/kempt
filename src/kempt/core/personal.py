"""Personal inbox routing for the Windows desktop application."""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import time
import tomllib
from hashlib import sha256
from collections.abc import Callable
from itertools import chain
from os import stat_result
from pathlib import Path
from typing import Literal, TypeAlias

from pydantic import BaseModel, Field, field_validator, model_validator

from kempt.core.config.loader import ConfigIO
from kempt.core.document_sort import (
    DocumentTopic,
    extract_document_text,
    matching_topics,
    topic_from_name,
    topic_from_text,
)
from kempt.core.i18n import DEFAULT_LANGUAGE, Language, t
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.planner.planner import ExecutionPlan, PlannedMove
from kempt.core.planner.policy import APPDATA_COMPONENT, PolicyGuard
from kempt.core.scan import FileScanner
from kempt.core.utils.hashing import Stopped, hash_file_blake3
from kempt.core.utils.naming import sanitize_filename_component
from kempt.platform.base import Platform

PERSONAL_JOB = "personal-sort"
CONFIG_FILE = "personal.toml"
MAX_MOVES = 500
PARTIAL = {
    ".crdownload",
    ".part",
    ".partial",
    ".download",
    ".opdownload",
    ".tmp",
    ".filepart",
    ".!ut",
    ".aria2",
}
SHORTCUTS = {".lnk", ".url", ".website", ".appref-ms", ".rdp", ".scf"}
Category: TypeAlias = Literal[
    "documents",
    "images",
    "firmware",
    "archives",
    "installers",
    "video",
    "audio",
    "models",
    "code",
    "design",
    "review",
]
EXTENSIONS: dict[Category, set[str]] = {
    "documents": {
        ".pdf",
        ".doc",
        ".docx",
        ".docm",
        ".odt",
        ".rtf",
        ".txt",
        ".md",
        ".xls",
        ".xlsx",
        ".xlsm",
        ".xlsb",
        ".ods",
        ".csv",
        ".tsv",
        ".ppt",
        ".pptx",
        ".odp",
        ".epub",
        ".djvu",
    },
    "images": {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".bmp",
        ".tif",
        ".tiff",
        ".heic",
        ".heif",
        ".avif",
        ".svg",
        ".ico",
        ".raw",
        ".cr2",
        ".nef",
        ".dng",
    },
    "firmware": {".tar.md5", ".md5", ".ftf", ".kdz", ".pac", ".ofp", ".ipsw", ".nb0"},
    "archives": {
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".xz",
        ".tgz",
        ".bz2",
        ".tbz",
        ".cab",
        ".iso",
        ".zst",
    },
    "installers": {".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".apk", ".msp"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".mpeg", ".mpg", ".mts"},
    "audio": {".mp3", ".flac", ".wav", ".ogg", ".opus", ".aac", ".m4a", ".wma", ".aiff"},
    "models": {".gguf", ".safetensors", ".onnx", ".ckpt", ".pt", ".pth", ".tflite"},
    "code": {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".xml",
        ".sql",
        ".html",
        ".css",
        ".sh",
        ".ps1",
        ".bat",
        ".c",
        ".cpp",
        ".h",
        ".rs",
        ".go",
        ".java",
        ".kt",
        ".cs",
        ".ipynb",
        ".db",
        ".sqlite",
    },
    "design": {
        ".psd",
        ".ai",
        ".fig",
        ".sketch",
        ".xd",
        ".blend",
        ".obj",
        ".fbx",
        ".stl",
        ".3ds",
        ".c4d",
        ".indd",
        ".eps",
    },
}
# Folder names (English and Russian) that already count as the destination of a category.
# Matching data only: the default names for new folders come from ``default_category_folder``.
CATEGORY_ALIASES: dict[Category, tuple[str, ...]] = {
    "documents": ("Documents", "Документы", "Reports", "Отчёты"),
    "images": ("Images", "Photos", "Фото", "Изображения", "Картинки"),
    "archives": ("Archives", "Архивы", "Archive", "Архив"),
    "installers": ("Installers", "Установщики"),
    "firmware": ("Firmware", "Прошивки"),
    "video": ("Videos", "Видео", "Video", "Media", "Медиа"),
    "audio": ("Music", "Audio", "Музыка", "Аудио", "Media", "Медиа"),
    "models": ("AI_Models", "Models", "Модели"),
    "code": ("Code", "Код", "Scripts", "Скрипты"),
    "design": ("Design", "Дизайн", "3D"),
    "review": ("_Review", "_На проверку", "На проверку", "Review", "_Kempt_Trash"),
}


def category_label(category: str) -> str:
    """Display name of a category in the active language."""
    return t(f"category.{category}")


def default_category_folder(category: str) -> str:
    """Default destination folder name for a category in the active language."""
    return t(f"folder.{category}")


def extract_domain_from_url(url: str) -> str:
    """Pure-string hostname extraction without importing network libraries (Contract 2)."""
    if not url:
        return ""
    text = url.strip().lower()
    if "://" in text:
        text = text.split("://", 1)[1]
    host = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    host = host.split("@", 1)[-1].split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host


class ProjectRoute(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    keywords: list[str] = Field(min_length=1, max_length=20)
    domains: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("name")
    @classmethod
    def safe_name(cls, name: str) -> str:
        if name.startswith(".") or sanitize_filename_component(name) != name:
            raise ValueError(t("personal.project_name_invalid"))
        return name

    @field_validator("keywords")
    @classmethod
    def safe_keywords(cls, words: list[str]) -> list[str]:
        cleaned = [word.strip() for word in words]
        if any(not word or len(word) > 80 for word in cleaned):
            raise ValueError(t("personal.keywords_invalid"))
        return cleaned


class Inbox(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    path: str
    enabled: bool = True
    routes: dict[Category, str] = Field(default_factory=dict)
    document_folders: dict[DocumentTopic, str] = Field(default_factory=dict)
    projects: list[ProjectRoute] = Field(default_factory=list, max_length=50)
    exclude: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("path")
    @classmethod
    def absolute_folder(cls, value: str) -> str:
        path = Path(value)
        if not path.is_absolute() or path == Path(path.anchor) or ".." in path.parts:
            raise ValueError(t("personal.folder_invalid"))
        return str(path)

    @field_validator("routes", "document_folders")
    @classmethod
    def child_names(cls, routes: dict[str, str]) -> dict[str, str]:
        for name in routes.values():
            if name and (
                len(name) > 200
                or name.startswith(".")
                or sanitize_filename_component(name) != name
                or any(ord(letter) < 32 for letter in name)
            ):
                raise ValueError(t("personal.route_invalid"))
        return routes


class PersonalSettings(BaseModel):
    language: Language = DEFAULT_LANGUAGE
    enabled: bool = False
    at: str = Field(default="20:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    mode: Literal["auto", "dry-run"] = "auto"
    catch_up: bool = True
    min_age_minutes: int = Field(default=30, ge=0, le=1440)
    on_ac_only: bool = False
    idle_minutes: int = Field(default=0, ge=0, le=120)
    skip_fullscreen: bool = False
    max_gb: float = Field(default=10.0, gt=0.0, le=500.0)
    inboxes: list[Inbox] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def distinct_inboxes(self) -> PersonalSettings:
        roots = [Path(inbox.path) for inbox in self.inboxes]
        if len(set(roots)) != len(roots):
            raise ValueError(t("personal.inbox_duplicate"))
        for inbox in self.inboxes:
            project_names = [project.name.casefold() for project in inbox.projects]
            if len(project_names) != len(set(project_names)):
                raise ValueError(t("personal.projects_duplicate"))
            for folder in filter(None, inbox.routes.values()):
                if Path(inbox.path) / folder in roots:
                    raise ValueError(t("personal.route_is_source"))
            if documents := inbox.routes.get("documents"):
                for folder in filter(None, inbox.document_folders.values()):
                    if Path(inbox.path) / documents / folder in roots:
                        raise ValueError(t("personal.docs_is_source"))
                if project_folder := inbox.document_folders.get("projects"):
                    for project in inbox.projects:
                        if Path(inbox.path) / documents / project_folder / project.name in roots:
                            raise ValueError(t("personal.project_is_source"))
        return self


def load_personal(config_dir: Path) -> PersonalSettings:
    with (config_dir / CONFIG_FILE).open("rb") as stream:
        data = tomllib.load(stream)
    # Configs without a language were written by the Russian-only versions of Kempt.
    data.setdefault("language", "ru")
    return PersonalSettings.model_validate(data)


def save_personal(config_dir: Path, settings: PersonalSettings) -> None:
    ConfigIO(config_dir).atomic_write(CONFIG_FILE, settings)


def is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def check_inbox(path: Path, guard: PolicyGuard) -> None:
    if not path.is_dir() or any(is_link(part) for part in (path, *path.parents)):
        raise ValueError(t("check.unavailable", path=path))
    allowed, reason = guard.check_operation(path / "file", None, "move")
    if not allowed:
        if reason and APPDATA_COMPONENT in reason:
            raise ValueError(t("check.appdata", path=path))
        raise ValueError(t("check.system", path=path))


def plan_fingerprint(settings: PersonalSettings) -> str:
    """Changes when any rule that decides what moves where changes."""
    rules = settings.model_dump_json(include={"inboxes", "min_age_minutes", "max_gb"})
    return sha256(rules.encode()).hexdigest()


def personal_file_key(path: Path, info: stat_result) -> str:
    identity = (
        f"{str(path).casefold()}\n{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"
    )
    return "personal-" + sha256(identity.encode()).hexdigest()


def build_personal_plan(
    settings: PersonalSettings,
    platform: Platform,
    guard: PolicyGuard,
    run_id: str,
    pause_file: Path,
    returned_keys: set[str] | None = None,
    l2_classifier: L2KNNClassifier | None = None,
    stop_requested: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    read_document: Callable[[Path, int], tuple[str | None, str]] | None = None,
) -> tuple[ExecutionPlan, int, int]:
    """Plan loose files and documents in explicitly configured document folders."""
    def stopping() -> bool:
        return pause_file.exists() or (stop_requested is not None and stop_requested())

    read_text = read_document or extract_document_text
    scanner = FileScanner(
        platform=platform,
        min_age_seconds=settings.min_age_minutes * 60,
        with_file_ids=False,  # only planned files need one
        stop_requested=stopping,
    )
    plan = ExecutionPlan(run_id)
    # Valid for this pass only: the engine re-checks every path when it moves.
    checked_folders: dict[Path, bool] = {}
    folder_problems: dict[Path, bool] = {}
    taken_names: dict[Path, set[str]] = {}

    def unusable_folder(folder: Path) -> bool:
        if folder not in folder_problems:
            folder_problems[folder] = is_link(folder) or (folder.exists() and not folder.is_dir())
        return folder_problems[folder]

    def names_in(folder: Path) -> set[str]:
        if folder not in taken_names:
            try:
                taken_names[folder] = {name.casefold() for name in os.listdir(folder)}
            except FileNotFoundError:
                taken_names[folder] = set()
        return taken_names[folder]
    scanned = deferred = 0
    earliest = time.time() - settings.min_age_minutes * 60
    max_bytes = int(settings.max_gb * 1024 * 1024 * 1024)
    for inbox in settings.inboxes:
        if not inbox.enabled:
            continue
        root = Path(inbox.path)
        try:
            check_inbox(root, guard)
        except (ValueError, OSError) as exc:
            plan.policy_blocks.append(str(exc))
            continue
        documents = root / inbox.routes["documents"] if inbox.routes.get("documents") else None
        nested = []
        if documents and any(inbox.document_folders.values()) and documents.exists():
            try:
                check_inbox(documents, guard)
                nested = sorted(
                    scanner.scan_path(documents, recursive=False),
                    key=lambda item: item.name.casefold(),
                )
            except (ValueError, OSError) as exc:
                plan.policy_blocks.append(str(exc))
        loose = sorted(
            scanner.scan_path(root, recursive=False), key=lambda item: item.name.casefold()
        )
        for meta in chain(loose, nested):
            if stopping():
                return plan, scanned, deferred
            scanned += 1
            if progress is not None and scanned % 25 == 0:
                progress(scanned)
            name = meta.name.casefold()
            l2_profile_id: str | None = None
            l2_routed = False
            try:
                info = meta.path.lstat()
            except OSError:
                plan.skipped_count += 1
                continue
            attributes = getattr(info, "st_file_attributes", 0)
            if (
                meta.is_cloud_placeholder
                or meta.is_readonly
                or (settings.min_age_minutes > 0 and info.st_ctime > earliest)
                or attributes & stat.FILE_ATTRIBUTE_SYSTEM
                or name in {"desktop.ini", "thumbs.db"}
                or name.startswith(("~", "$"))
                or meta.extension in PARTIAL | SHORTCUTS
                or any(fnmatch.fnmatchcase(name, pattern.casefold()) for pattern in inbox.exclude)
                or (
                    returned_keys is not None
                    and personal_file_key(meta.path, info) in returned_keys
                )
            ):
                plan.skipped_count += 1
                continue
            category = next(
                (
                    category
                    for category, extensions in EXTENSIONS.items()
                    if meta.extension in extensions
                    or (category == "firmware" and name.endswith(".tar.md5"))
                ),
                "review",
            )
            folder = inbox.routes.get(category)
            if not folder:
                plan.skipped_count += 1
                continue
            target = root / folder
            in_documents = meta.path.parent == documents
            if len(plan.planned_moves) >= MAX_MOVES:
                # The run is full: count the rest without reading or classifying it.
                if not (in_documents and category != "documents"):
                    deferred += 1
                else:
                    plan.skipped_count += 1
                continue
            review_reason = t("plan.unknown_type") if category == "review" else None
            explanation = t("plan.by_extension")
            topic_unknown = False
            source_domain = ""
            if l2_classifier is not None or (
                category == "documents" and any(project.domains for project in inbox.projects)
            ):
                try:
                    if zone := platform.read_zone_identifier(meta.path):
                        source_domain = extract_domain_from_url(zone.host_url or zone.referrer_url)
                except Exception:
                    source_domain = ""
            doc_text = ""
            extracted: tuple[str | None, str] | None = None
            try:
                if unusable_folder(target):
                    raise ValueError(t("plan.target_unavailable", path=target))
                if category == "documents" and any(inbox.document_folders.values()):
                    topic = topic_from_name(meta.path)
                    filename_topics = matching_topics(meta.path.stem)
                    evidence = t("plan.evidence_name")
                    stem_lower = meta.path.stem.casefold()
                    projects = [
                        project
                        for project in inbox.projects
                        if any(
                            re.search(r"(?<!\w)" + re.escape(word.casefold()) + r"(?!\w)", stem_lower)
                            for word in project.keywords
                        )
                        or (
                            source_domain
                            and any(
                                source_domain == dom.casefold() or source_domain.endswith("." + dom.casefold())
                                for dom in project.domains
                            )
                        )
                    ]
                    if not projects and not platform.is_file_locked(meta.path):
                        extracted = read_text(meta.path, meta.size_bytes)
                        title, body = extracted
                        doc_text = f"{title or ''} {body}".strip()
                        if doc_text and inbox.projects:
                            doc_lower = doc_text.casefold()
                            projects = [
                                project
                                for project in inbox.projects
                                if any(
                                    re.search(
                                        r"(?<!\w)" + re.escape(word.casefold()) + r"(?!\w)",
                                        doc_lower,
                                    )
                                    for word in project.keywords
                                )
                            ]
                            if len(projects) == 1:
                                evidence = t("plan.evidence_text")
                    if len(projects) == 1 and (
                        project_folder := inbox.document_folders.get("projects")
                    ):
                        target = target / project_folder / projects[0].name
                        if unusable_folder(target) or unusable_folder(target.parent):
                            raise ValueError(t("plan.project_unavailable", path=target))
                        explanation = t(
                            "plan.explain_project", evidence=evidence, project=projects[0].name
                        )
                        topic = None
                    elif len(projects) > 1:
                        topic = None
                        filename_topics = {"projects", "reports"}
                        explanation = t("plan.multiple_projects")
                    if (
                        not projects
                        and not filename_topics
                        and not platform.is_file_locked(meta.path)
                    ):
                        if extracted is None:
                            extracted = read_text(meta.path, meta.size_bytes)
                        topic = topic_from_text(*extracted)
                        evidence = t("plan.evidence_heading")
                    if not projects and topic and (child := inbox.document_folders.get(topic)):
                        target /= child
                        explanation = t("plan.explain_topic", evidence=evidence, folder=child)
                        if unusable_folder(target):
                            raise ValueError(t("plan.target_unavailable", path=target))
                    elif not projects and len(filename_topics) > 1:
                        explanation = t("plan.multiple_topics")
                    elif not projects:
                        explanation = t("plan.no_topic")
                        topic_unknown = True
                if l2_classifier is not None and (
                    category == "review"
                    or (category == "documents" and topic_unknown)
                ):
                    pred = l2_classifier.predict(
                        str(meta.path),
                        content_sample=doc_text,
                        size_bytes=meta.size_bytes,
                        source_domain=source_domain,
                        source_root=root,
                    )
                    if pred.project_id and pred.target_dir:
                        prof = l2_classifier.projects.get(pred.project_id)
                        prof_label = (prof.label or pred.project_id) if prof else pred.project_id
                        candidate = Path(pred.target_dir)
                        if not candidate.is_absolute():
                            candidate = root / candidate
                        if (
                            pred.can_automate
                            and root in candidate.parents
                            and not is_link(candidate)
                            and (not candidate.exists() or candidate.is_dir())
                        ):
                            target = candidate
                            l2_routed = True
                            review_reason = None
                            l2_profile_id = pred.project_id
                            pct = round(pred.similarity_score * 100)
                            explanation = t(
                                "plan.l2_profile",
                                label=prof_label,
                                pct=pct,
                                wilson=f"{pred.wilson_confidence:.2f}",
                            )
                        elif pred.similarity_score >= 0.50 and category == "review":
                            l2_profile_id = pred.project_id
                            pct = round(pred.similarity_score * 100)
                            review_reason = t("plan.l2_suggest", label=prof_label, pct=pct)
                if in_documents and (category != "documents" or target == documents):
                    plan.skipped_count += 1
                    continue
                dst = target / meta.name
                if (
                    (category != "review" or l2_routed)
                    and dst.name.casefold() in names_in(target)
                    and dst.is_file()
                    and not is_link(dst)
                    and not platform.is_cloud_placeholder(dst)
                    and dst.stat().st_size == meta.size_bytes
                    and hash_file_blake3(dst, stop_requested=stopping)
                    == hash_file_blake3(meta.path, stop_requested=stopping)
                ):
                    category = "review"
                    l2_routed = False
                    l2_profile_id = None
                    review_reason = t("plan.exact_copy")
                    if not (review := inbox.routes.get("review")):
                        plan.skipped_count += 1
                        continue
                    target = root / review
                    if unusable_folder(target):
                        raise ValueError(t("plan.target_unavailable", path=target))
                    dst = target / meta.name
                if review_reason:
                    explanation = review_reason
                stem, suffix = dst.stem, dst.suffix
                taken = names_in(target)
                for index in range(2, MAX_MOVES + 2):
                    if dst.name.casefold() not in taken:
                        break
                    dst = target / f"{stem} ({index}){suffix}"
                else:
                    raise ValueError(t("plan.no_free_name", path=dst))
                allowed, reason = guard.check_operation(
                    meta.path, dst, "move", folder_cache=checked_folders
                )
                if not allowed:
                    raise ValueError(f"{meta.path}: {reason}")
            except Stopped:
                return plan, scanned, deferred
            except (ValueError, OSError) as exc:
                plan.policy_blocks.append(str(exc))
                plan.skipped_count += 1
                continue
            if len(plan.planned_moves) >= MAX_MOVES or (
                plan.total_bytes + meta.size_bytes > max_bytes and plan.planned_moves
            ):
                deferred += 1
                continue
            taken.add(dst.name.casefold())
            try:
                file_id: str | None = str(platform.get_file_id(meta.path))
            except Exception:
                file_id = None
            plan.planned_moves.append(
                PlannedMove(
                    meta.path,
                    dst,
                    meta.size_bytes,
                    meta.mtime,
                    file_id,
                    "l2" if l2_routed and category == "review" else category,
                    review_reason=review_reason,
                    explanation=explanation,
                    l2_profile_id=l2_profile_id,
                    mtime_ns=info.st_mtime_ns,
                )
            )
            plan.total_bytes += meta.size_bytes
    return plan, scanned, deferred
