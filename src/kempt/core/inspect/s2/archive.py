"""S2 Specialized Extractor for Archives (zip, 7z, tar).

Never unpacks archives to disk. Limits inspection to entry listings and headers.
"""

from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path

from kempt.core.models.metadata import ArchiveMetadata

PROJECT_MARKERS = {
    "requirements.txt",
    "package.json",
    "pyproject.toml",
    "cargo.toml",
    "cmakelists.txt",
    "platformio.ini",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "gemfile",
    "dockerfile",
    ".git/",
}

MAX_ARCHIVE_ENTRIES = 5000


def extract_archive_metadata(path: Path) -> ArchiveMetadata | None:
    """Inspects an archive file (zip or tar) safely without extracting."""
    ext = path.suffix.lower()

    if ext in (".zip", ".jar", ".apk", ".xapk", ".docx", ".xlsx", ".pptx"):
        try:
            if not zipfile.is_zipfile(path):
                return None

            with zipfile.ZipFile(path, "r") as zf:
                infolist = zf.infolist()
                total_entries = len(infolist)
                is_encrypted = any(info.flag_bits & 0x1 for info in infolist)
                total_uncompressed = sum(info.file_size for info in infolist)
                total_compressed = sum(info.compress_size for info in infolist)
                compression_ratio = (
                    round(total_uncompressed / max(1, total_compressed), 2)
                    if total_compressed > 0
                    else 1.0
                )

                # Capture up to MAX_ARCHIVE_ENTRIES names
                filenames = [info.filename for info in infolist[:MAX_ARCHIVE_ENTRIES]]

                return ArchiveMetadata(
                    format="zip",
                    file_count=total_entries,
                    total_uncompressed_size=total_uncompressed,
                    filenames=filenames,
                    is_encrypted=is_encrypted,
                    compression_ratio=compression_ratio,
                )
        except Exception:
            return None

    if ext in (".tar", ".gz", ".tgz", ".bz2", ".xz"):
        try:
            with tarfile.open(path, "r:*") as tf:
                members = []
                for i, m in enumerate(tf):
                    if i >= MAX_ARCHIVE_ENTRIES:
                        break
                    members.append(m.name)
                return ArchiveMetadata(
                    format="tar",
                    file_count=len(members),
                    filenames=members,
                    is_encrypted=False,
                )
        except Exception:
            return None

    return None


def is_project_archive(archive_meta: ArchiveMetadata) -> bool:
    """Checks if archive contains software project files."""
    for filename in archive_meta.filenames:
        fn_lower = filename.lower()
        base_name = fn_lower.split("/")[-1] if "/" in fn_lower else fn_lower
        if base_name in PROJECT_MARKERS or ".git/" in fn_lower:
            return True
    return False
