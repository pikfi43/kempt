"""Fast directory scanner and file stability checker adhering to Windows safety invariants.

Invariants:
    I4: Allowlist bounding & system directory exclusion.
    I9: Offline core.
    I11: Reparse points / symlink skip (never follow junctions).
    I12: Cloud offline placeholder detection (no forced hydration).
"""

from __future__ import annotations

import os
import stat
import time
from collections.abc import Generator
from pathlib import Path
from typing import TYPE_CHECKING

from kempt.core.models.metadata import FileMetadata, InspectionStage
from kempt.platform import get_platform

if TYPE_CHECKING:
    from kempt.platform.base import Platform

# Standard folders whose contents are skipped from traversal
DEFAULT_SKIP_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    "venv",
    ".venv",
    "env",
    ".env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".tox",
    ".idea",
    ".vscode",
    "$recycle.bin",
    "system volume information",
}

# System directories that must never be scanned (Invariant I4)
SYSTEM_PROTECTED_SUBSTRINGS = {
    "\\windows\\",
    "/windows/",
    "\\program files\\",
    "/program files/",
    "\\program files (x86)\\",
    "/program files (x86)/",
    "\\appdata\\",
    "/appdata/",
}


class FileScanner:
    """High-throughput recursive directory scanner implementing S0 inspection."""

    def __init__(
        self,
        platform: Platform | None = None,
        skip_hidden: bool = True,
        skip_reparse_points: bool = True,
        min_age_seconds: float = 3.0,
        max_depth: int = 32,
        custom_skip_dirs: set[str] | None = None,
    ) -> None:
        self.platform = platform or get_platform()
        self.skip_hidden = skip_hidden
        self.skip_reparse_points = skip_reparse_points
        self.min_age_seconds = min_age_seconds
        self.max_depth = max_depth
        self.skip_dirs = (
            DEFAULT_SKIP_DIR_NAMES | custom_skip_dirs
            if custom_skip_dirs
            else DEFAULT_SKIP_DIR_NAMES
        )

    def is_system_path(self, path: Path) -> bool:
        """Checks if path is within a forbidden system directory."""
        path_str = str(path).lower()
        if "\\temp\\" in path_str or "/temp/" in path_str:
            return False
        return any(sub in path_str for sub in SYSTEM_PROTECTED_SUBSTRINGS)

    def scan_path(self, root: Path | str, recursive: bool = True) -> Generator[FileMetadata, None, None]:
        """Scans root (recursively if recursive=True) and yields S0 FileMetadata objects."""
        root_path = Path(root).resolve()
        if not root_path.exists():
            return

        if self.is_system_path(root_path):
            return

        yield from self._scan_dir(root_path, depth=0, recursive=recursive)

    def _scan_dir(
        self,
        dir_path: Path,
        depth: int,
        recursive: bool = True,
    ) -> Generator[FileMetadata, None, None]:
        if depth > self.max_depth:
            return

        try:
            with os.scandir(dir_path) as iterator:
                for entry in iterator:
                    name_lower = entry.name.lower()

                    if entry.is_dir(follow_symlinks=False):
                        if not recursive:
                            continue

                        if name_lower in self.skip_dirs:
                            continue

                        if self.skip_hidden and entry.name.startswith("."):
                            continue

                        # Check reparse point (Invariant I11)
                        if self.skip_reparse_points and (
                            entry.is_symlink() or self.platform.is_reparse_point(Path(entry.path))
                        ):
                            continue

                        yield from self._scan_dir(Path(entry.path), depth + 1, recursive=recursive)

                    elif entry.is_file(follow_symlinks=False):
                        if self.skip_hidden and entry.name.startswith("."):
                            continue

                        meta = self._inspect_s0(entry)
                        if meta is not None:
                            yield meta

        except (PermissionError, FileNotFoundError, OSError):
            # Gracefully ignore locked/inaccessible directories
            return

    def _inspect_s0(self, entry: os.DirEntry) -> FileMetadata | None:
        """Extracts S0 attributes directly from DirEntry without opening the file."""
        file_path = Path(entry.path)

        try:
            st = entry.stat(follow_symlinks=False)
        except (PermissionError, FileNotFoundError, OSError):
            return None

        # Reparse point check (Invariant I11)
        is_reparse = entry.is_symlink() or bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) if hasattr(st, "st_file_attributes") else entry.is_symlink()
        if self.skip_reparse_points and is_reparse:
            return None

        # Cloud placeholder check (Invariant I12)
        is_cloud = self.platform.is_cloud_placeholder(file_path)

        # Hidden attribute check
        is_hidden = entry.name.startswith(".")
        if hasattr(st, "st_file_attributes") and (st.st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN):
            is_hidden = True
            if self.skip_hidden:
                return None

        # Stability check: age must be >= min_age_seconds (not being written right now)
        if self.min_age_seconds > 0:
            now = time.time()
            age = now - st.st_mtime
            if age < self.min_age_seconds:
                return None

        mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))
        file_id_str = None
        try:
            file_id_tuple = self.platform.get_file_id(file_path)
            if file_id_tuple:
                file_id_str = f"{file_id_tuple[0]}:{file_id_tuple[1]}"
        except Exception:
            pass

        ext = file_path.suffix.lower()

        return FileMetadata(
            path=file_path,
            name=file_path.name,
            extension=ext,
            size_bytes=st.st_size,
            mtime=st.st_mtime,
            ctime=st.st_ctime,
            mtime_ns=mtime_ns,
            file_id=file_id_str,
            is_cloud_placeholder=is_cloud,
            is_reparse_point=is_reparse,
            is_hidden=is_hidden,
            is_readonly=not bool(st.st_mode & stat.S_IWRITE),
            is_directory=False,
            current_stage=InspectionStage.S0,
        )
