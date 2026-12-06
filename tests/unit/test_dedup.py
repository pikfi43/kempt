"""Unit tests for Phase Ф8: Duplicate Detection via BLAKE3 hashes."""

from __future__ import annotations

from pathlib import Path

from kempt.core.utils.dedup import scan_for_duplicates


def test_scan_for_duplicates_identifies_identical_files(tmp_path: Path):
    d1 = tmp_path / "folder1"
    d2 = tmp_path / "folder2"
    d1.mkdir()
    d2.mkdir()

    content_a = b"Exact duplicate content stream 123456789"
    content_b = b"Different unique content"

    file_a1 = d1 / "file1.bin"
    file_a2 = d2 / "file2_copy.bin"
    file_b = d1 / "other.bin"

    file_a1.write_bytes(content_a)
    file_a2.write_bytes(content_a)
    file_b.write_bytes(content_b)

    dups = scan_for_duplicates([d1, d2])

    assert len(dups) == 1
    dup_group = dups[0]
    assert len(dup_group.files) == 2
    assert file_a1 in dup_group.files
    assert file_a2 in dup_group.files
    assert dup_group.size_bytes == len(content_a)


def test_scan_for_duplicates_no_duplicates(tmp_path: Path):
    d = tmp_path / "unique_folder"
    d.mkdir()

    (d / "f1.txt").write_text("aaa")
    (d / "f2.txt").write_text("bbb")
    (d / "f3.txt").write_text("ccc")

    dups = scan_for_duplicates([d])
    assert len(dups) == 0
