"""Win32-safe path templating and filename sanitization.

Invariants:
    I13: Strict Win32 path sanitization (reserved device names, trailing dots/spaces, invalid chars).
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any

from kempt.core.models.metadata import FileMetadata

WIN32_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

INVALID_CHARS_REGEX = re.compile(r'[<>:"/\\|?*]')


def sanitize_filename_component(component: str) -> str:
    """Sanitizes a single directory or file name segment according to Win32 rules."""
    # Strip illegal characters
    cleaned = INVALID_CHARS_REGEX.sub("_", component).strip()

    # Strip trailing dots and spaces (Windows removes them or errors)
    cleaned = cleaned.rstrip(". ")
    if not cleaned:
        cleaned = "unnamed"

    # Check for reserved device names
    base_stem = cleaned.split(".")[0].upper()
    if base_stem in WIN32_RESERVED_NAMES:
        cleaned = f"_{cleaned}"

    return cleaned


def sanitize_path(path: Path | str) -> Path:
    """Sanitizes all path components while preserving drive letter or UNC prefix."""
    raw = str(path)
    drive = ""
    if len(raw) >= 2 and raw[1] == ":":
        drive = raw[:2]
        raw = raw[2:].lstrip("\\/")

    parts = [p for p in re.split(r"[\\/]+", raw) if p]
    sanitized_parts = [sanitize_filename_component(p) for p in parts]

    if drive:
        return Path(f"{drive}\\" + "\\".join(sanitized_parts))
    return Path("\\".join(sanitized_parts))


def render_path_template(
    template: str,
    meta: FileMetadata,
    destination_root: Path | str,
    context: dict[str, Any] | None = None,
) -> Path:
    """Renders a dynamic destination path template with safe Win32 substitution."""
    ctx = context or {}
    now = datetime.datetime.fromtimestamp(meta.mtime, datetime.UTC)

    # Clean extension without leading dot
    ext_clean = meta.extension.lstrip(".").lower() or "bin"

    # Pick top tag if available
    top_tag = "untagged"
    if meta.tags:
        best_tag = max(meta.tags.values(), key=lambda t: t.confidence)
        top_tag = best_tag.tag.replace(":", "_")

    project_name = ctx.get("project", "default_project")

    replacements = {
        "{ext}": ext_clean,
        "{name}": meta.name,
        "{stem}": Path(meta.name).stem,
        "{date}": now.strftime("%Y-%m-%d"),
        "{year}": now.strftime("%Y"),
        "{month}": now.strftime("%m"),
        "{day}": now.strftime("%d"),
        "{project}": str(project_name),
        "{tag}": top_tag,
    }

    rendered = template
    for placeholder, val in replacements.items():
        rendered = rendered.replace(placeholder, str(val))

    # Also support context keys e.g. {my_var}
    for k, v in ctx.items():
        rendered = rendered.replace(f"{{{k}}}", str(v))

    sanitized_relative = sanitize_path(rendered)
    return Path(destination_root) / sanitized_relative
