"""Win32-safe filename sanitization.

Invariants:
    I13: Strict Win32 name sanitization (reserved device names, trailing dots/spaces, invalid chars).
"""

from __future__ import annotations

import re

WIN32_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{i}" for i in (*range(1, 10), "¹", "²", "³")),
    *(f"LPT{i}" for i in (*range(1, 10), "¹", "²", "³")),
}

INVALID_CHARS_REGEX = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename_component(component: str) -> str:
    """Sanitizes a single directory or file name segment according to Win32 rules."""
    cleaned = INVALID_CHARS_REGEX.sub("_", component).strip()

    # Windows silently strips trailing dots and spaces, which would alias another name.
    cleaned = cleaned.rstrip(". ")
    if not cleaned:
        cleaned = "unnamed"

    base_stem = cleaned.split(".")[0].rstrip(" ").upper()
    if base_stem in WIN32_RESERVED_NAMES:
        cleaned = f"_{cleaned}"

    return cleaned
