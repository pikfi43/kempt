"""High-performance streaming cryptographic hashing for Kempt (Invariant I3).

Primary algorithm: BLAKE3 (via blake3 library).
Fallback algorithm: SHA-256 (via hashlib) if blake3 is not installed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

try:
    import blake3  # type: ignore[import-not-found,import-untyped]
    _HAS_BLAKE3 = True
except ImportError:
    _HAS_BLAKE3 = False

DEFAULT_HASH_CHUNK_SIZE = 65536  # 64 KiB chunks


def get_hasher() -> Any:
    """Returns a new BLAKE3 hasher, or SHA-256 hasher fallback."""
    if _HAS_BLAKE3:
        return blake3.blake3()
    return hashlib.sha256()


class Stopped(Exception):
    """The user asked to stop while a long read was in progress."""


def hash_file_blake3(
    path: Path | str,
    chunk_size: int = DEFAULT_HASH_CHUNK_SIZE,
    stop_requested: Callable[[], bool] | None = None,
) -> str:
    """Computes streaming BLAKE3 (or SHA-256 fallback) hex digest of a file.

    Args:
        path: Path to the target file.
        chunk_size: Size of chunks to read into memory (default: 65,536 bytes).

    Returns:
        Lower-case hexadecimal digest string.

    Raises:
        FileNotFoundError: If the file does not exist.
        PermissionError: If read access is denied.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    p = Path(path)
    hasher = get_hasher()
    with p.open("rb") as f:
        while chunk := f.read(chunk_size):
            if stop_requested is not None and stop_requested():
                raise Stopped
            hasher.update(chunk)
    return str(hasher.hexdigest())


def hash_bytes_blake3(data: bytes) -> str:
    """Computes BLAKE3 (or SHA-256 fallback) hex digest of a byte sequence."""
    if _HAS_BLAKE3:
        return str(blake3.blake3(data).hexdigest())
    return hashlib.sha256(data).hexdigest()


compute_blake3_file = hash_file_blake3
compute_blake3_bytes = hash_bytes_blake3

