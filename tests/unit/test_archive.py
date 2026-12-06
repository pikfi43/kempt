"""Unit tests for Phase Ф8: Project Archiving and CRC testzip validation."""

from __future__ import annotations

import zipfile
from pathlib import Path

from kempt.core.tx.archive import create_project_archive


def test_create_project_archive_success(tmp_path: Path):
    project_dir = tmp_path / "MyProject"
    project_dir.mkdir()
    (project_dir / "main.py").write_text("print('hello')", encoding="utf-8")
    (project_dir / "data.csv").write_text("a,b,c\n1,2,3", encoding="utf-8")
    sub = project_dir / "sub"
    sub.mkdir()
    (sub / "nested.txt").write_text("nested content", encoding="utf-8")

    archive_out = tmp_path / "archives" / "MyProject.zip"

    res = create_project_archive(project_dir, archive_out)

    assert res.is_valid is True
    assert res.total_files == 3
    assert res.uncompressed_bytes > 0
    assert res.compressed_bytes > 0
    assert archive_out.exists()

    # Validate directly with zipfile testzip
    with zipfile.ZipFile(archive_out, "r") as zf:
        assert zf.testzip() is None
        namelist = zf.namelist()
        assert "main.py" in namelist
        assert "sub/nested.txt" in [n.replace("\\", "/") for n in namelist]


def test_create_project_archive_nonexistent_directory(tmp_path: Path):
    non_dir = tmp_path / "DoesntExist"
    out = tmp_path / "out.zip"
    res = create_project_archive(non_dir, out)
    assert res.is_valid is False
    assert not out.exists()
