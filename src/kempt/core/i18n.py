"""User-facing text catalogs (English default, Russian) with English fallback.

Event keys, database fields and internal statuses stay in English and never go through ``t``.
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path
from typing import Any, Literal, TypeAlias

Language: TypeAlias = Literal["en", "ru"]
LANGUAGES: tuple[Language, ...] = ("en", "ru")
DEFAULT_LANGUAGE: Language = "en"
LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"

_active: Language = DEFAULT_LANGUAGE
_explicit = False


@cache
def _load(language: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{language}.json"
    try:
        with path.open(encoding="utf-8") as stream:
            data: dict[str, str] = json.load(stream)
    except (OSError, ValueError):
        return {}  # t() then returns the key instead of failing inside an error path
    return data


def normalize(language: str | None) -> Language:
    value = (language or "").strip().lower()[:2]
    return value if value in LANGUAGES else DEFAULT_LANGUAGE  # type: ignore[return-value]


def set_language(language: str | None, *, explicit: bool = True) -> Language:
    """Activates a language. An explicit choice (``--lang``) wins over the configured one."""
    global _active, _explicit
    if explicit or not _explicit:
        _active = normalize(language)
        _explicit = _explicit or explicit
    return _active


def use_configured_language(language: str | None) -> Language:
    """Applies the language from personal.toml unless ``--lang`` or KEMPT_LANG already chose one."""
    return set_language(language, explicit=False)


def reset() -> None:
    """Back to the default language with no explicit choice (used by tests)."""
    global _active, _explicit
    _active, _explicit = DEFAULT_LANGUAGE, False
    if env := os.environ.get("KEMPT_LANG"):
        set_language(env)


def system_language() -> Language:
    """Windows display language if it is supported, otherwise English."""
    try:
        import ctypes

        lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return DEFAULT_LANGUAGE
    return "ru" if lang_id & 0x3FF == 0x19 else DEFAULT_LANGUAGE  # LANG_RUSSIAN


def get_language() -> Language:
    return _active


def catalog(language: str | None = None) -> dict[str, str]:
    """English strings overlaid with the requested language."""
    lang = normalize(language or _active)
    merged = dict(_load("en"))
    if lang != "en":
        merged.update(_load(lang))
    return merged


def t(key: str, /, **kwargs: Any) -> str:
    """Translates ``key`` into the active language; falls back to English, then to the key."""
    text = _load(_active).get(key) if _active != "en" else None
    if text is None:
        text = _load("en").get(key, key)
    return text.format(**kwargs) if kwargs else text


reset()
