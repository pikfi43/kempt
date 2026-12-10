"""File metadata produced by the scanner and the document extractor.

Invariants:
    I11: Reparse points / symlink skip.
    I12: Cloud placeholder skip.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class DocumentMetadata:
    """Document extractor metadata (Office, PDF)."""

    doc_type: str = ""
    title: str | None = None
    author: str | None = None
    page_count: int | None = None
    text_preview: str | None = None


@dataclass(slots=True)
class FileMetadata:
    """Attributes read from a directory entry without opening the file."""

    path: Path
    name: str
    extension: str
    size_bytes: int
    mtime: float
    ctime: float
    mtime_ns: int = 0
    file_id: str | None = None
    is_cloud_placeholder: bool = False
    is_reparse_point: bool = False
    is_hidden: bool = False
    is_readonly: bool = False
