"""S2 & S3 Text and Log inspection.

Reads up to 64KB head + 4KB tail for text analysis, log errors, and language classification.
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_HEAD_BYTES = 64 * 1024  # 64 KB
MAX_TAIL_BYTES = 4 * 1024   # 4 KB

ERROR_PATTERNS = [
    re.compile(r"Traceback \(most recent call last\):", re.IGNORECASE),
    re.compile(r"\[ERROR\]|\bERROR\b|\bFATAL\b|\bCRITICAL\b", re.IGNORECASE),
    re.compile(r"NullPointerException|Exception in thread|Segmentation fault", re.IGNORECASE),
]


def detect_and_decode_text(raw_bytes: bytes) -> tuple[str, str]:
    """Tries decoding bytes using utf-8, cp1251, latin1, or returns replaced text."""
    for enc in ("utf-8", "cp1251", "utf-16", "latin1"):
        try:
            return raw_bytes.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace"), "utf-8-lossy"


def inspect_text_content(path: Path) -> tuple[str | None, str | None, str | None, list[str]]:
    """Extracts head_text, tail_text, encoding, and detected error strings."""
    try:
        file_size = path.stat().st_size
        with path.open("rb") as f:
            head_bytes = f.read(MAX_HEAD_BYTES)
            head_text, encoding = detect_and_decode_text(head_bytes)

            tail_text = None
            if file_size > MAX_HEAD_BYTES:
                seek_pos = max(0, file_size - MAX_TAIL_BYTES)
                f.seek(seek_pos)
                tail_bytes = f.read(MAX_TAIL_BYTES)
                tail_text, _ = detect_and_decode_text(tail_bytes)

        # Look for error signatures
        found_errors = []
        combined_text = head_text + ("\n" + tail_text if tail_text else "")
        for pat in ERROR_PATTERNS:
            match = pat.search(combined_text)
            if match:
                found_errors.append(match.group(0))

        return head_text, tail_text, encoding, found_errors
    except Exception:
        return None, None, None, []
