"""Project archiving utility with mandatory integrity validation (testzip).

Invariants:
    I1: Source deletion after archiving requires explicit human confirmation.
    I9: Offline core.
"""

from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class ArchiveResult:
    """Outcome of project folder archiving."""

    archive_path: Path
    total_files: int
    uncompressed_bytes: int
    compressed_bytes: int
    is_valid: bool
    error: str | None = None


def create_project_archive(
    source_dir: Path | str,
    output_archive_path: Path | str,
    compression_level: int = 6,
) -> ArchiveResult:
    """Packs a project directory into a ZIP archive and validates its integrity.

    Safety:
        Executes zipfile.ZipFile.testzip() to verify all CRC checksums.
        If testzip detects any corruption, the archive is considered invalid.
    """
    src = Path(source_dir).resolve()
    out = Path(output_archive_path).resolve()

    if not src.exists() or not src.is_dir():
        return ArchiveResult(
            archive_path=out,
            total_files=0,
            uncompressed_bytes=0,
            compressed_bytes=0,
            is_valid=False,
            error=f"Source directory does not exist or is not a directory: {src}",
        )

    out.parent.mkdir(parents=True, exist_ok=True)

    total_files = 0
    uncompressed_bytes = 0

    try:
        with zipfile.ZipFile(
            out,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=compression_level,
        ) as zf:
            for root, _, files in os.walk(src):
                for f in files:
                    file_path = Path(root) / f
                    # Skip the destination archive if it happens to be inside src
                    if file_path.resolve() == out:
                        continue
                    arcname = file_path.relative_to(src)
                    zf.write(file_path, arcname=str(arcname))
                    total_files += 1
                    try:
                        uncompressed_bytes += file_path.stat().st_size
                    except OSError:
                        pass

        # Integrity check via testzip()
        with zipfile.ZipFile(out, mode="r") as zf_test:
            bad_file = zf_test.testzip()
            if bad_file is not None:
                return ArchiveResult(
                    archive_path=out,
                    total_files=total_files,
                    uncompressed_bytes=uncompressed_bytes,
                    compressed_bytes=out.stat().st_size,
                    is_valid=False,
                    error=f"CRC verification failed on member: {bad_file}",
                )

        compressed_bytes = out.stat().st_size
        return ArchiveResult(
            archive_path=out,
            total_files=total_files,
            uncompressed_bytes=uncompressed_bytes,
            compressed_bytes=compressed_bytes,
            is_valid=True,
        )

    except Exception as e:
        return ArchiveResult(
            archive_path=out,
            total_files=total_files,
            uncompressed_bytes=uncompressed_bytes,
            compressed_bytes=0,
            is_valid=False,
            error=str(e),
        )
