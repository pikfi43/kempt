"""Personal inbox routing for the Windows desktop application."""

from __future__ import annotations

import fnmatch
import re
import stat
import time
import tomllib
from hashlib import sha256
from itertools import chain
from os import stat_result
from pathlib import Path
from typing import Literal, TypeAlias

from pydantic import BaseModel, Field, field_validator, model_validator

from kempt.core.config.loader import ConfigIO
from kempt.core.document_sort import (
    DOCUMENT_FOLDERS,
    DocumentTopic,
    matching_topics,
    topic_from_document,
    topic_from_name,
)
from kempt.core.planner.planner import ExecutionPlan, PlannedMove
from kempt.core.planner.policy import PolicyGuard
from kempt.core.rules.templater import sanitize_filename_component
from kempt.core.scan import FileScanner
from kempt.core.utils.hashing import hash_file_blake3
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
}
CATEGORIES: dict[Category, tuple[str, tuple[str, ...]]] = {
    "documents": ("Документы и отчёты", ("Documents", "Документы", "Reports", "Отчёты")),
    "images": ("Фото и скриншоты", ("Images", "Photos", "Фото", "Изображения", "Картинки")),
    "archives": ("Архивы", ("Archives", "Архивы", "Archive", "Архив")),
    "installers": ("Установщики", ("Installers", "Установщики")),
    "firmware": ("Прошивки", ("Firmware", "Прошивки")),
    "video": ("Видео", ("Videos", "Видео", "Video")),
    "audio": ("Музыка и аудио", ("Music", "Audio", "Музыка", "Аудио")),
    "models": ("Модели ИИ", ("AI_Models", "Models", "Модели")),
    "review": ("На проверку", ("_На проверку", "На проверку", "Review", "_Kempt_Trash")),
}


class ProjectRoute(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    keywords: list[str] = Field(min_length=1, max_length=20)

    @field_validator("name")
    @classmethod
    def safe_name(cls, name: str) -> str:
        if name.startswith(".") or sanitize_filename_component(name) != name:
            raise ValueError("Название проекта должно быть именем обычной подпапки.")
        return name

    @field_validator("keywords")
    @classmethod
    def safe_keywords(cls, words: list[str]) -> list[str]:
        cleaned = [word.strip() for word in words]
        if any(not word or len(word) > 80 for word in cleaned):
            raise ValueError("Укажите непустые ключевые слова длиной до 80 символов.")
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
            raise ValueError("Выберите отдельную папку с файлами.")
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
                raise ValueError("В назначениях указывайте только имена обычных подпапок.")
        return routes


class PersonalSettings(BaseModel):
    enabled: bool = False
    at: str = Field(default="19:30", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    mode: Literal["auto", "dry-run"] = "auto"
    catch_up: bool = True
    min_age_minutes: int = Field(default=30, ge=0, le=1440)
    inboxes: list[Inbox] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def distinct_inboxes(self) -> PersonalSettings:
        roots = [Path(inbox.path) for inbox in self.inboxes]
        if len(set(roots)) != len(roots):
            raise ValueError("Каждую исходную папку можно добавить только один раз.")
        for inbox in self.inboxes:
            project_names = [project.name.casefold() for project in inbox.projects]
            if len(project_names) != len(set(project_names)):
                raise ValueError("Названия проектов в одной папке должны различаться.")
            for folder in filter(None, inbox.routes.values()):
                if Path(inbox.path) / folder in roots:
                    raise ValueError("Подпапка назначения уже выбрана источником сортировки.")
            if documents := inbox.routes.get("documents"):
                for folder in filter(None, inbox.document_folders.values()):
                    if Path(inbox.path) / documents / folder in roots:
                        raise ValueError("Подпапка документов уже выбрана источником сортировки.")
                if project_folder := inbox.document_folders.get("projects"):
                    for project in inbox.projects:
                        if Path(inbox.path) / documents / project_folder / project.name in roots:
                            raise ValueError("Папка проекта уже выбрана источником сортировки.")
        return self


def load_personal(config_dir: Path) -> PersonalSettings:
    with (config_dir / CONFIG_FILE).open("rb") as stream:
        return PersonalSettings.model_validate(tomllib.load(stream))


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
        raise ValueError(f"Папка недоступна или является ссылкой: {path}")
    if not guard.check_operation(path / "file", None, "move")[0]:
        raise ValueError(f"Системная папка защищена: {path}")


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
) -> tuple[ExecutionPlan, int, int]:
    """Plan loose files and documents in explicitly configured document folders."""
    scanner = FileScanner(platform=platform, min_age_seconds=settings.min_age_minutes * 60)
    plan = ExecutionPlan(run_id)
    reserved: set[Path] = set()
    scanned = deferred = 0
    earliest = time.time() - settings.min_age_minutes * 60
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
            if pause_file.exists():
                return plan, scanned, deferred
            scanned += 1
            name = meta.name.casefold()
            try:
                info = meta.path.lstat()
            except OSError:
                plan.skipped_count += 1
                continue
            attributes = getattr(info, "st_file_attributes", 0)
            if (
                meta.is_cloud_placeholder
                or meta.is_readonly
                or info.st_ctime > earliest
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
            review_reason = "Тип файла не определён." if category == "review" else None
            explanation = "По расширению файла."
            try:
                if is_link(target) or (target.exists() and not target.is_dir()):
                    raise ValueError(f"Назначение недоступно или является ссылкой: {target}")
                if category == "documents" and any(inbox.document_folders.values()):
                    topic = topic_from_name(meta.path)
                    filename_topics = matching_topics(meta.path.stem)
                    evidence = "По названию"
                    name = meta.path.stem.casefold()
                    projects = [
                        project
                        for project in inbox.projects
                        if any(
                            re.search(r"(?<!\w)" + re.escape(word.casefold()) + r"(?!\w)", name)
                            for word in project.keywords
                        )
                    ]
                    if len(projects) == 1 and (
                        project_folder := inbox.document_folders.get("projects")
                    ):
                        target = target / project_folder / projects[0].name
                        if any(
                            is_link(path) or (path.exists() and not path.is_dir())
                            for path in (target, target.parent)
                        ):
                            raise ValueError(
                                f"Папка проекта недоступна или является ссылкой: {target}"
                            )
                        explanation = f"По названию: проект {projects[0].name}."
                        topic = None
                    elif len(projects) > 1:
                        topic = None
                        filename_topics = {"projects", "reports"}
                        explanation = (
                            "Несколько проектов подходят по названию. Общая папка документов."
                        )
                    if (
                        not projects
                        and not filename_topics
                        and not platform.is_file_locked(meta.path)
                    ):
                        topic = topic_from_document(meta.path, meta.size_bytes)
                        evidence = "По заголовку или началу текста"
                    if not projects and topic and (child := inbox.document_folders.get(topic)):
                        target /= child
                        explanation = f"{evidence}: {DOCUMENT_FOLDERS[topic]}."
                        if is_link(target) or (target.exists() and not target.is_dir()):
                            raise ValueError(
                                f"Назначение недоступно или является ссылкой: {target}"
                            )
                    elif not projects and len(filename_topics) > 1:
                        explanation = "В названии несколько тем. Оставлен в общей папке документов."
                    elif not projects:
                        explanation = "Тема не определена. Общая папка документов."
                if in_documents and (category != "documents" or target == documents):
                    plan.skipped_count += 1
                    continue
                dst = target / meta.name
                if (
                    category != "review"
                    and dst.is_file()
                    and not is_link(dst)
                    and not platform.is_cloud_placeholder(dst)
                    and dst.stat().st_size == meta.size_bytes
                    and hash_file_blake3(dst) == hash_file_blake3(meta.path)
                ):
                    category = "review"
                    review_reason = "Найдена точная копия в папке назначения."
                    if not (review := inbox.routes.get("review")):
                        plan.skipped_count += 1
                        continue
                    target = root / review
                    if is_link(target) or (target.exists() and not target.is_dir()):
                        raise ValueError(f"Назначение недоступно или является ссылкой: {target}")
                    dst = target / meta.name
                if review_reason:
                    explanation = review_reason
                stem, suffix = dst.stem, dst.suffix
                for index in range(2, MAX_MOVES + 2):
                    if not (dst.exists() or is_link(dst) or dst in reserved):
                        break
                    dst = target / f"{stem} ({index}){suffix}"
                else:
                    raise ValueError(f"Не найдено свободное имя: {dst}")
                allowed, reason = guard.check_operation(meta.path, dst, "move")
                if not allowed:
                    raise ValueError(f"{meta.path}: {reason}")
            except (ValueError, OSError) as exc:
                plan.policy_blocks.append(str(exc))
                plan.skipped_count += 1
                continue
            if len(plan.planned_moves) >= MAX_MOVES:
                deferred += 1
                continue
            reserved.add(dst)
            plan.planned_moves.append(
                PlannedMove(
                    meta.path,
                    dst,
                    meta.size_bytes,
                    meta.mtime,
                    meta.file_id,
                    category,
                    review_reason=review_reason,
                    explanation=explanation,
                )
            )
            plan.total_bytes += meta.size_bytes
    return plan, scanned, deferred
