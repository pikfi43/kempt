"""Unit tests for Phase Ф2: Scanning, Inspection pipeline, and Detectors."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from kempt.core.db.index_db import IndexDatabase
from kempt.core.inspect import (
    DetectorEngine,
    FileInspector,
    inspect_s1,
    parse_zone_identifier_content,
)
from kempt.core.models.metadata import FileMetadata, InspectionStage
from kempt.core.scan import FileScanner
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_parse_zone_identifier_content() -> None:
    content = """[ZoneTransfer]
ZoneId=3
HostUrl=https://download.visualstudio.microsoft.com/download/pr/installer.exe
ReferrerUrl=https://visualstudio.microsoft.com/
"""
    info = parse_zone_identifier_content(content)
    assert info.zone_id == 3
    assert info.host_domain == "download.visualstudio.microsoft.com"
    assert info.referrer_url == "https://visualstudio.microsoft.com/"


@pytest.mark.unit
def test_scanner_traversal_and_skips(tmp_path: Path) -> None:
    # Set up directory tree
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "report.pdf").write_bytes(b"%PDF-1.4\nsome content")

    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("git config", encoding="utf-8")

    hidden_file = tmp_path / ".hidden_file.txt"
    hidden_file.write_text("hidden", encoding="utf-8")

    fake_platform = FakePlatform()
    scanner = FileScanner(platform=fake_platform, skip_hidden=True, min_age_seconds=0.0)

    results = list(scanner.scan_path(tmp_path))
    assert len(results) == 1
    assert results[0].name == "report.pdf"
    assert results[0].extension == ".pdf"
    assert results[0].current_stage == InspectionStage.S0


@pytest.mark.unit
def test_s1_magic_bytes_and_spoofing(tmp_path: Path) -> None:
    # Create fake disguised executable (.jpg with MZ header)
    spoofed = tmp_path / "photo.jpg"
    spoofed.write_bytes(b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 500)

    meta = FileMetadata(
        path=spoofed,
        name=spoofed.name,
        extension=".jpg",
        size_bytes=spoofed.stat().st_size,
        mtime=spoofed.stat().st_mtime,
        ctime=spoofed.stat().st_ctime,
    )

    inspect_s1(meta)
    assert meta.magic_mime == "application/x-dosexec"
    assert meta.extension_spoofed is True
    assert meta.has_tag("spoofed_extension")


@pytest.mark.unit
def test_s2_archive_project_detection(tmp_path: Path) -> None:
    zip_path = tmp_path / "backend_project.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("app/main.py", "print('hello')")
        zf.writestr("requirements.txt", "fastapi>=0.100\nuvicorn\n")

    meta = FileMetadata(
        path=zip_path,
        name=zip_path.name,
        extension=".zip",
        size_bytes=zip_path.stat().st_size,
        mtime=zip_path.stat().st_mtime,
        ctime=zip_path.stat().st_ctime,
    )

    inspector = FileInspector()
    inspector.inspect_file(meta, target_stage=InspectionStage.S2)

    assert meta.archive is not None
    assert meta.archive.file_count == 2
    assert "requirements.txt" in meta.archive.filenames
    assert meta.has_tag("archive_project")


@pytest.mark.unit
def test_detector_junk_and_screenshots(tmp_path: Path) -> None:
    zero_file = tmp_path / "empty.dat"
    zero_file.write_bytes(b"")

    meta_zero = FileMetadata(
        path=zero_file,
        name=zero_file.name,
        extension=".dat",
        size_bytes=0,
        mtime=zero_file.stat().st_mtime,
        ctime=zero_file.stat().st_ctime,
    )

    detectors = DetectorEngine()
    detectors.evaluate(meta_zero)
    assert meta_zero.has_tag("junk")
    assert meta_zero.tags["junk"].confidence == 1.0

    # Screenshot naming pattern
    scr_file = tmp_path / "Screenshot_20261110-153000.png"
    scr_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
    meta_scr = FileMetadata(
        path=scr_file,
        name=scr_file.name,
        extension=".png",
        size_bytes=108,
        mtime=scr_file.stat().st_mtime,
        ctime=scr_file.stat().st_ctime,
    )
    detectors.evaluate(meta_scr)
    assert meta_scr.has_tag("screenshot")


@pytest.mark.unit
def test_index_db_caching(tmp_path: Path) -> None:
    db_file = tmp_path / "index.db"
    index_db = IndexDatabase(db_file)

    sample = tmp_path / "test.log"
    sample.write_text("Traceback (most recent call last):\n  File 'app.py', line 1\nZeroDivisionError", encoding="utf-8")

    meta = FileMetadata(
        path=sample,
        name=sample.name,
        extension=".log",
        size_bytes=sample.stat().st_size,
        mtime=sample.stat().st_mtime,
        ctime=sample.stat().st_ctime,
        mtime_ns=int(sample.stat().st_mtime * 1e9),
        file_id="1234:5678",
    )

    inspector = FileInspector(index_db=index_db)
    inspector.inspect_file(meta, target_stage=InspectionStage.S3)

    assert meta.has_tag("crash_dump")
    assert meta.head_text is not None

    # Modify memory meta to check if cache restores it
    fresh_meta = FileMetadata(
        path=sample,
        name=sample.name,
        extension=".log",
        size_bytes=sample.stat().st_size,
        mtime=sample.stat().st_mtime,
        ctime=sample.stat().st_ctime,
        mtime_ns=int(sample.stat().st_mtime * 1e9),
        file_id="1234:5678",
    )

    inspector.inspect_file(fresh_meta, target_stage=InspectionStage.S3)
    assert fresh_meta.has_tag("crash_dump")
    assert fresh_meta.head_text == meta.head_text


@pytest.mark.unit
def test_detector_firmware_and_android_backup(tmp_path: Path) -> None:
    detectors = DetectorEngine()

    # 1. ESP32 binary with magic byte 0xE9
    esp_file = tmp_path / "firmware_build.bin"
    esp_file.write_bytes(b"\xE9\x04\x00\x20" + b"\x00" * 60)
    meta_esp = FileMetadata(
        path=esp_file,
        name=esp_file.name,
        extension=".bin",
        size_bytes=64,
        mtime=0.0,
        ctime=0.0,
        header_bytes=b"\xE9\x04\x00\x20",
    )
    detectors.evaluate(meta_esp)
    assert meta_esp.has_tag("firmware")
    assert "0xE9" in meta_esp.tags["firmware"].evidence

    # 2. Samsung firmware package
    samsung_name = "AP_G988BXXS_meta.tar.md5"
    meta_samsung = FileMetadata(
        path=tmp_path / samsung_name,
        name=samsung_name,
        extension=".md5",
        size_bytes=1024,
        mtime=0.0,
        ctime=0.0,
    )
    detectors.evaluate(meta_samsung)
    assert meta_samsung.has_tag("firmware")
    assert "Samsung" in meta_samsung.tags["firmware"].evidence

    # 3. Android backup (.ab with header ANDROID BACKUP)
    ab_file = tmp_path / "my_backup.ab"
    meta_ab = FileMetadata(
        path=ab_file,
        name=ab_file.name,
        extension=".ab",
        size_bytes=2048,
        mtime=0.0,
        ctime=0.0,
        header_bytes=b"ANDROID BACKUP\n1\n0\nnone\n",
    )
    detectors.evaluate(meta_ab)
    assert meta_ab.has_tag("backup")
    assert "ANDROID BACKUP" in meta_ab.tags["backup"].evidence
