"""Cryptographic duplicate detection utility using BLAKE3 streaming hashes.

Invariants:
    I1: Duplicate removal is never automatic; candidates are strictly proposed to Review queue.
    I9: Offline core.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from kempt.core.utils.hashing import hash_bytes_blake3, hash_file_blake3


@dataclass(slots=True)
class DuplicateGroup:
    """Group of files sharing identical size and cryptographic hash."""

    content_hash: str
    size_bytes: int
    files: list[Path] = field(default_factory=list)


def scan_for_duplicates(
    directories: list[Path | str],
    min_size_bytes: int = 1,
) -> list[DuplicateGroup]:
    """Finds duplicate files across multiple directories using multi-tier hashing.

    Tiers:
        1. File size grouping (O(1) stat check)
        2. Prefix hash (first 4KB BLAKE3 check)
        3. Full BLAKE3 streaming verification
    """
    size_map: dict[int, list[Path]] = {}

    for d in directories:
        dir_path = Path(d).resolve()
        if not dir_path.exists() or not dir_path.is_dir():
            continue

        for root, _, files in os.walk(dir_path):
            for f in files:
                p = Path(root) / f
                try:
                    sz = p.stat().st_size
                    if sz >= min_size_bytes:
                        size_map.setdefault(sz, []).append(p)
                except OSError:
                    continue

    # Filter out unique sizes
    candidate_groups = [paths for sz, paths in size_map.items() if len(paths) > 1]
    duplicate_groups: list[DuplicateGroup] = []

    for group in candidate_groups:
        prefix_map: dict[str, list[Path]] = {}
        for p in group:
            try:
                with p.open("rb") as fp:
                    prefix_bytes = fp.read(4096)
                pref_hash = hash_bytes_blake3(prefix_bytes)
                prefix_map.setdefault(pref_hash, []).append(p)
            except OSError:
                continue

        # For candidates with identical prefix, compute full hash
        for _pref_hash, p_paths in prefix_map.items():
            if len(p_paths) <= 1:
                continue

            full_hash_map: dict[str, list[Path]] = {}
            for p in p_paths:
                try:
                    f_hash = hash_file_blake3(p)
                    full_hash_map.setdefault(f_hash, []).append(p)
                except OSError:
                    continue

            for f_hash, dup_paths in full_hash_map.items():
                if len(dup_paths) > 1:
                    try:
                        sz = dup_paths[0].stat().st_size
                    except OSError:
                        sz = 0
                    duplicate_groups.append(
                        DuplicateGroup(
                            content_hash=f_hash,
                            size_bytes=sz,
                            files=dup_paths,
                        )
                    )

    return duplicate_groups
