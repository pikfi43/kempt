"""Unit tests for cryptographic streaming hashing and fallbacks (BLAKE3 / SHA-256)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

import kempt.core.utils.hashing as hashing_mod
from kempt.core.utils.hashing import (
    get_hasher,
    hash_bytes_blake3,
    hash_file_blake3,
)


@pytest.mark.unit
def test_hashing_blake3_bytes_and_file(tmp_path: Path) -> None:
    """Verifies BLAKE3 hashing of bytes and files produces matching digests."""
    payload = b"Kempt High Performance Transactional Storage Payload 1234567890"
    file_path = tmp_path / "test_file.bin"
    file_path.write_bytes(payload)

    digest_bytes = hash_bytes_blake3(payload)
    digest_file = hash_file_blake3(file_path)

    assert isinstance(digest_bytes, str)
    assert len(digest_bytes) == 64
    assert digest_bytes == digest_file


@pytest.mark.unit
def test_hashing_empty_file_and_empty_bytes(tmp_path: Path) -> None:
    """Verifies hashing empty payload."""
    empty_file = tmp_path / "empty.bin"
    empty_file.write_bytes(b"")

    empty_digest = hash_file_blake3(empty_file)
    empty_bytes_digest = hash_bytes_blake3(b"")

    assert empty_digest == empty_bytes_digest
    assert len(empty_digest) == 64


@pytest.mark.unit
def test_hashing_get_hasher_streaming() -> None:
    """Verifies get_hasher incremental streaming matches one-shot bytes hash."""
    hasher = get_hasher()
    chunks = [b"Chunk1_", b"Chunk2_", b"Chunk3_Final"]
    for c in chunks:
        hasher.update(c)

    incremental_digest = str(hasher.hexdigest())
    full_digest = hash_bytes_blake3(b"".join(chunks))

    assert incremental_digest == full_digest


@pytest.mark.unit
def test_hashing_sha256_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verifies that when _HAS_BLAKE3 is False, fallback transparently uses SHA-256."""
    monkeypatch.setattr(hashing_mod, "_HAS_BLAKE3", False)

    data = b"Testing SHA-256 Fallback Mechanics"
    expected_sha = hashlib.sha256(data).hexdigest()

    test_file = tmp_path / "fallback.bin"
    test_file.write_bytes(data)

    fallback_file_digest = hash_file_blake3(test_file)
    fallback_bytes_digest = hash_bytes_blake3(data)
    hasher = get_hasher()
    hasher.update(data)
    fallback_hasher_digest = hasher.hexdigest()

    assert fallback_file_digest == expected_sha
    assert fallback_bytes_digest == expected_sha
    assert fallback_hasher_digest == expected_sha


@pytest.mark.unit
def test_hashing_nonexistent_file_raises(tmp_path: Path) -> None:
    """Verifies FileNotFoundError when attempting to hash non-existent path."""
    nonexistent = tmp_path / "does_not_exist.bin"
    with pytest.raises(FileNotFoundError):
        hash_file_blake3(nonexistent)


@pytest.mark.unit
def test_hashing_chunk_size_boundary(tmp_path: Path) -> None:
    """Verifies custom chunk sizes produce identical cryptographic hash."""
    data = b"Arbitrary binary content for chunking verification." * 500
    test_file = tmp_path / "chunked.bin"
    test_file.write_bytes(data)

    hash_default = hash_file_blake3(test_file)
    hash_small = hash_file_blake3(test_file, chunk_size=32)
    hash_large = hash_file_blake3(test_file, chunk_size=131072)

    assert hash_default == hash_small == hash_large
