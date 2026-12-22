"""Conservative yet content-aware topic matching for documents in a personal inbox."""

from __future__ import annotations

import re
from itertools import islice
from pathlib import Path
from typing import Literal, TypeAlias

from charset_normalizer import from_bytes

from kempt.core.document_meta import extract_document_metadata
from kempt.core.i18n import t

DocumentTopic: TypeAlias = Literal["reports", "projects", "contracts", "finance", "study", "guides"]
DOCUMENT_TOPICS: tuple[DocumentTopic, ...] = (
    "reports",
    "projects",
    "contracts",
    "finance",
    "study",
    "guides",
)
# Existing folder names (English and Russian) that already count as a topic folder.
DOCUMENT_FOLDER_ALIASES: dict[DocumentTopic, tuple[str, ...]] = {
    "reports": ("Reports", "Отчёты"),
    "projects": ("Projects", "Проекты"),
    "contracts": ("Contracts", "Договоры"),
    "finance": ("Invoices and Receipts", "Счета и чеки"),
    "study": ("Study", "Учёба"),
    "guides": ("Guides", "Инструкции"),
}


def default_document_folders() -> dict[DocumentTopic, str]:
    """Default topic folder names in the active language."""
    return {topic: t(f"folder.{topic}") for topic in DOCUMENT_TOPICS}


TOPIC_PATTERNS: dict[DocumentTopic, re.Pattern[str]] = {
    "reports": re.compile(
        r"\b(?:отч[её]т(?:ы|а|у|ом|е|ов|ность)?|reports?|reporting|status\s+report|annual\s+report|audit\s+report|протокол\s+аудита|анализ\s+производительности|performance\s+analysis|сводка|summary\s+report)\b"
    ),
    "projects": re.compile(
        r"\b(?:проект(?:ы|а|у|ом|е|ов)?(?!\s+(?:договора|соглашения))|project(?:s)?|roadmap|project\s+proposal|дорожная\s+карта|техническое\s+задание|тз|спецификация|specification|project\s+plan|архитектура)\b"
    ),
    "contracts": re.compile(
        r"\b(?:договор(?:а|ы|у|ом|е|ов)?|контракт(?:а|ы|у|ом|е)?|соглашени[еяю]|допсоглашени[еяю]|акт\s+выполненных\s+работ|contracts?|agreements?|nda|оферта)\b"
    ),
    "finance": re.compile(
        r"\b(?:чек(?:и|а|у|ов)?(?!\s+лист)|квитанци[яию]|сч[её]т\s+фактура|сч[её]т\s+на\s+оплату|сч[её]т|кассовый\s+чек|плат[её]жн\w+|накладн\w+|invoices?|receipts?|billing|bank\s+statements?|payment\s+(?:receipts?|confirmation))\b"
    ),
    "study": re.compile(
        r"\b(?:лекци[яию]|конспект(?:ы|а)?|дипломн\w+\s+работ\w+|курсов\w+|лабораторн\w+\s+работ\w+|реферат|семинар|билеты\s+к\s+экзамену|syllabus|lectures?|lecture\s+notes|coursework|homework|thesis|dissertation)\b"
    ),
    "guides": re.compile(
        r"\b(?:инструкци[яию]|руководств[оау]|памятк[аиу]|чек\s+лист|учебное\s+пособие|справочник|handbook|user\s+guide|manuals?|tutorials?|checklists?|guides?|readme)\b"
    ),
}

TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".tsv", ".rtf"}
OFFICE_PDF_EXTENSIONS = {".pdf", ".docx", ".docm", ".xlsx", ".xlsm", ".pptx"}


def _normalize(text: str) -> str:
    return re.sub(r"[_./–—-]+", " ", text.casefold())


def matching_topics(text: str) -> set[DocumentTopic]:
    normalized = _normalize(text)
    return {topic for topic, pattern in TOPIC_PATTERNS.items() if pattern.search(normalized)}


def _match_topic(text: str) -> DocumentTopic | None:
    topics = matching_topics(text)
    return next(iter(topics)) if len(topics) == 1 else None


def topic_from_name(path: Path) -> DocumentTopic | None:
    return _match_topic(path.stem)


def decode_text_bytes(raw: bytes) -> str:
    """Decodes text bytes with UTF-8 fast path and charset-normalizer fallback (e.g. cp1251)."""
    if not raw:
        return ""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        best = from_bytes(raw).best()
        if best is not None:
            return str(best)
        return raw.decode("cp1251", errors="replace")


def extract_document_text(path: Path, size: int) -> tuple[str | None, str]:
    """Extracts (title, body_preview) from text, PDF, or Office documents."""
    ext = path.suffix.casefold()
    if ext in TEXT_EXTENSIONS:
        try:
            with path.open("rb") as stream:
                raw = stream.read(8192)
            return None, decode_text_bytes(raw)
        except OSError:
            return None, ""
    if size <= 16 * 1024 * 1024 and ext in OFFICE_PDF_EXTENSIONS:
        metadata = extract_document_metadata(path)
        if metadata is None:
            return None, ""
        return metadata.title, metadata.text_preview or ""
    return None, ""


def topic_from_document(path: Path, size: int) -> DocumentTopic | None:
    """Determine document topic from title, headings, or weighted body text signals."""
    return topic_from_text(*extract_document_text(path, size))


def topic_from_text(title: str | None, preview: str) -> DocumentTopic | None:
    """Same as topic_from_document for text that has already been extracted."""
    if title and (topic := _match_topic(title)):
        return topic
    if not preview:
        return None

    # 1. Strong signal: opening headings (first 2 non-empty lines)
    headings = (line.strip("# *\t") for line in preview.splitlines() if line.strip())
    opening = " ".join(islice(headings, 2))[:240]
    if opening and (topic := _match_topic(opening)):
        return topic

    # 2. Supporting signal: weighted keyword counts across the body preview
    normalized_body = _normalize(preview[:4000])
    scores: dict[DocumentTopic, int] = {}
    for topic, pattern in TOPIC_PATTERNS.items():
        matches = pattern.findall(normalized_body)
        if matches:
            scores[topic] = len(matches)
    if not scores:
        return None

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    top_topic, top_score = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    if top_score >= 2 and top_score >= runner_up * 2:
        return top_topic
    return None
