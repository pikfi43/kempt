"""Condition evaluators and predicates for rule execution on FileMetadata.

Invariants:
    I9: Offline core.
    I14: Deterministic rule evaluation.
"""

from __future__ import annotations

import fnmatch
import re
from typing import Any

from kempt.core.models.config import parse_duration_seconds
from kempt.core.models.metadata import FileMetadata


def parse_size_to_bytes(val: str | int | float) -> int:
    """Parses human-readable size string (e.g. '10MB', '500KB', '1GB') or int."""
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip().upper()
    units = {
        "B": 1,
        "KB": 1024,
        "K": 1024,
        "MB": 1024 * 1024,
        "M": 1024 * 1024,
        "GB": 1024 * 1024 * 1024,
        "G": 1024 * 1024 * 1024,
        "TB": 1024 * 1024 * 1024 * 1024,
    }
    for unit, factor in sorted(units.items(), key=lambda x: -len(x[0])):
        if s.endswith(unit):
            num = float(s[:-len(unit)].strip())
            return int(num * factor)
    return int(float(s))


def parse_age_to_seconds(val: str | int | float) -> float:
    """Parses age string (e.g. '7d', '24h', '30m') or seconds."""
    if isinstance(val, (int, float)):
        return float(val)
    return float(parse_duration_seconds(str(val)))


def evaluate_predicate(predicate_name: str, args: Any, meta: FileMetadata) -> bool:
    """Evaluates a single predicate against FileMetadata."""
    name_lower = meta.name.lower()
    ext_lower = meta.extension.lower()

    # --- Name & Path ---
    if predicate_name == "name_glob":
        pattern = str(args).lower()
        return fnmatch.fnmatch(name_lower, pattern)

    if predicate_name == "name_regex":
        return bool(re.search(str(args), meta.name, re.IGNORECASE))

    if predicate_name == "ext_in":
        allowed = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in args}
        return ext_lower in allowed

    if predicate_name == "in_folder":
        folder_target = str(args).lower()
        parts = [p.lower() for p in meta.path.parent.parts]
        return folder_target in parts

    if predicate_name == "path_regex":
        return bool(re.search(str(args), str(meta.path), re.IGNORECASE))

    # --- Size & Age ---
    if predicate_name == "size_gt":
        return meta.size_bytes > parse_size_to_bytes(args)

    if predicate_name == "size_lt":
        return meta.size_bytes < parse_size_to_bytes(args)

    if predicate_name == "age_gt":
        threshold_sec = parse_age_to_seconds(args)
        return (meta.age_hours * 3600.0) > threshold_sec

    if predicate_name == "age_lt":
        threshold_sec = parse_age_to_seconds(args)
        return (meta.age_hours * 3600.0) < threshold_sec

    # --- Tags ---
    if predicate_name == "tag":
        return meta.has_tag(str(args))

    if predicate_name == "tag_any":
        return any(meta.has_tag(t) for t in args)

    if predicate_name == "tag_conf_gte":
        tag_name, min_conf = args
        return meta.tag_confidence(tag_name) >= float(min_conf)

    # --- Origin (Zone.Identifier) ---
    if predicate_name == "zone_host_in":
        if not meta.zone or not meta.zone.host_domain:
            return False
        allowed_hosts = {h.lower() for h in args}
        return meta.zone.host_domain in allowed_hosts

    if predicate_name == "zone_referrer_regex":
        if not meta.zone or not meta.zone.referrer_url:
            return False
        return bool(re.search(str(args), meta.zone.referrer_url, re.IGNORECASE))

    # --- Archives ---
    if predicate_name == "archive_contains_any":
        if not meta.archive:
            return False
        markers = {m.lower() for m in args}
        for fn in meta.archive.filenames:
            base = fn.lower().split("/")[-1]
            if base in markers:
                return True
        return False

    if predicate_name == "archive_contains_all":
        if not meta.archive:
            return False
        markers = {m.lower() for m in args}
        archive_files = {fn.lower().split("/")[-1] for fn in meta.archive.filenames}
        return markers.issubset(archive_files)

    if predicate_name == "archive_entries_gt":
        return bool(meta.archive and meta.archive.file_count > int(args))

    if predicate_name == "archive_encrypted":
        return bool(meta.archive and meta.archive.is_encrypted)

    # --- Content ---
    if predicate_name == "text_contains_any":
        if not meta.head_text and not meta.tail_text:
            return False
        combined = (meta.head_text or "") + "\n" + (meta.tail_text or "")
        combined_lower = combined.lower()
        return any(kw.lower() in combined_lower for kw in args)

    if predicate_name == "text_regex":
        if not meta.head_text and not meta.tail_text:
            return False
        combined = (meta.head_text or "") + "\n" + (meta.tail_text or "")
        return bool(re.search(str(args), combined, re.IGNORECASE))

    if predicate_name == "exif_has_camera":
        return bool(meta.media and meta.media.has_exif_camera)

    if predicate_name == "image_size_in":
        if not meta.media or meta.media.width is None or meta.media.height is None:
            return False
        target_res = [(r[0], r[1]) for r in args]
        return (meta.media.width, meta.media.height) in target_res

    # Unknown predicate defaults to False
    return False
