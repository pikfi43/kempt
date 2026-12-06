"""Conservative topic matching for documents in a personal inbox."""

from __future__ import annotations

import re
from itertools import islice
from pathlib import Path
from typing import Literal, TypeAlias

from kempt.core.inspect.s2.docs import extract_document_metadata

DocumentTopic: TypeAlias = Literal["reports", "projects", "contracts", "finance", "study", "guides"]
DOCUMENT_FOLDERS: dict[DocumentTopic, str] = {
    "reports": "Отчёты",
    "projects": "Проекты",
    "contracts": "Договоры",
    "finance": "Счета и чеки",
    "study": "Учёба",
    "guides": "Инструкции",
}
TOPIC_PATTERNS: dict[DocumentTopic, re.Pattern[str]] = {
    "reports": re.compile(
        r"\b(?:отч[её]т(?:ы|а|ность)?|reports?|протокол\s+аудита|анализ\s+производительности|performance\s+analysis)\b"
    ),
    "projects": re.compile(
        r"\b(?:проект(?:ы|а)?(?!\s+(?:договора|соглашения))|project(?:s)?|roadmap|дорожная\s+карта|техническое\s+задание|тз|спецификация|specification|project\s+plan)\b"
    ),
    "contracts": re.compile(
        r"\b(?:договор(?:а|ы)?|контракт(?:а|ы)?|соглашение|допсоглашение|contract|agreement|nda)\b"
    ),
    "finance": re.compile(
        r"\b(?:чек(?:и)?(?!\s+лист)|квитанция|сч[её]т\s+фактура|сч[её]т\s+на\s+оплату|сч[её]т|кассовый\s+чек|invoice|receipt)\b"
    ),
    "study": re.compile(
        r"\b(?:лекция|лекции|конспект|дипломная\s+работа|курсовая|лабораторная\s+работа|syllabus|lecture|coursework)\b"
    ),
    "guides": re.compile(
        r"\b(?:инструкция|руководство|памятка|чек\s+лист|учебное\s+пособие|handbook|user\s+guide|manual|tutorial|checklist|guide)\b"
    ),
}


def matching_topics(text: str) -> set[DocumentTopic]:
    normalized = re.sub(r"[_./–—-]+", " ", text.casefold())
    return {topic for topic, pattern in TOPIC_PATTERNS.items() if pattern.search(normalized)}


def _match_topic(text: str) -> DocumentTopic | None:
    topics = matching_topics(text)
    return next(iter(topics)) if len(topics) == 1 else None


def topic_from_name(path: Path) -> DocumentTopic | None:
    return _match_topic(path.stem)


def topic_from_document(path: Path, size: int) -> DocumentTopic | None:
    """Use a document title or opening lines when its filename gives no signal."""
    if path.suffix.casefold() in (".txt", ".md"):
        try:
            with path.open("rb") as stream:
                preview = stream.read(4096).decode("utf-8-sig", errors="replace")
        except OSError:
            return None
    elif size <= 8 * 1024 * 1024 and path.suffix.casefold() in (".pdf", ".docx", ".xlsx", ".pptx"):
        metadata = extract_document_metadata(path)
        if metadata is None:
            return None
        if metadata.title and (topic := _match_topic(metadata.title)):
            return topic
        preview = metadata.text_preview or ""
    else:
        return None
    headings = (line.strip("# *\t") for line in preview.splitlines() if line.strip())
    return _match_topic(" ".join(islice(headings, 2))[:180])
