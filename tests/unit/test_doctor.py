"""Unit tests for Doctor diagnostics subsystem and CLI command."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from rich.console import Console

from kempt.cli.commands.doctor import execute_doctor
from kempt.platform.doctor import CheckStatus, DoctorSuite
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_doctor_python_runtime() -> None:
    suite = DoctorSuite(platform_inst=FakePlatform())
    res = suite.check_python_runtime()
    assert res.status == CheckStatus.PASS
    assert "64-bit" in res.message


@pytest.mark.unit
def test_doctor_package_dependencies() -> None:
    suite = DoctorSuite(platform_inst=FakePlatform())
    results = suite.check_package_dependencies()
    assert len(results) > 0
    pkg_names = {r.name for r in results}
    assert "Package: pydantic" in pkg_names
    assert "Package: rich" in pkg_names
    assert "Package: pytest" not in pkg_names, "pytest is not shipped with the app"


@pytest.mark.unit
def test_doctor_ntfs_features(fake_platform: FakePlatform) -> None:
    suite = DoctorSuite(platform_inst=fake_platform)
    res = suite.check_ntfs_features()
    assert res.status == CheckStatus.PASS


@pytest.mark.unit
def test_doctor_disk_space(fake_platform: FakePlatform) -> None:
    suite = DoctorSuite(platform_inst=fake_platform)
    res = suite.check_disk_space()
    assert res.status == CheckStatus.PASS
    assert "GB free" in res.message


@pytest.mark.unit
def test_doctor_database_integrity(tmp_path: Path) -> None:
    suite = DoctorSuite(platform_inst=FakePlatform())

    # 1. Non-existent DB reports PASS (not initialized yet)
    res1 = suite.check_database_integrity(app_data_dir=tmp_path)
    assert [r.name for r in res1] == ["Database: journal.db"]
    assert all(r.status == CheckStatus.PASS for r in res1)

    # 2. Created valid SQLite DB
    store_dir = tmp_path / "store"
    store_dir.mkdir(parents=True, exist_ok=True)
    db_path = store_dir / "journal.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE test (id INT)")
    conn.commit()
    conn.close()

    res2 = suite.check_database_integrity(app_data_dir=tmp_path)
    j_res = next(r for r in res2 if "journal.db" in r.name)
    assert j_res.status == CheckStatus.PASS
    assert "Integrity OK" in j_res.message


@pytest.mark.unit
def test_doctor_quarantine_health(tmp_path: Path) -> None:
    suite = DoctorSuite(platform_inst=FakePlatform())
    res = suite.check_quarantine_health(app_data_dir=tmp_path)
    assert res.status == CheckStatus.PASS
    assert (tmp_path / "quarantine").exists()


@pytest.mark.unit
def test_doctor_report_aggregation(fake_platform: FakePlatform, tmp_path: Path) -> None:
    suite = DoctorSuite(platform_inst=fake_platform)
    report = suite.run_all(app_data_dir=tmp_path)

    assert len(report.results) >= 10
    assert report.exit_code in (0, 2)
    assert "os" in report.system_info
    assert "python" in report.system_info


@pytest.mark.unit
def test_doctor_cli_execution(fake_platform: FakePlatform, tmp_path: Path) -> None:
    console = Console(record=True)
    code = execute_doctor(json_output=False, app_data=tmp_path, console=console)
    assert code in (0, 2)
    output = console.export_text()
    assert "Kempt Environment Diagnostics" in output


@pytest.mark.unit
def test_doctor_corrupt_database_no_handle_leak(tmp_path: Path) -> None:
    suite = DoctorSuite()
    store_dir = tmp_path / "store"
    store_dir.mkdir(parents=True, exist_ok=True)
    corrupt_db = store_dir / "journal.db"
    corrupt_db.write_bytes(b"INVALID_CORRUPTED_NON_SQLITE_DATA")

    results = suite.check_database_integrity(app_data_dir=tmp_path)
    j_res = next(r for r in results if "journal.db" in r.name)
    assert j_res.status == CheckStatus.FAIL

    # On Windows, if handle was leaked, unlink raises PermissionError [WinError 32]
    corrupt_db.unlink()
    assert not corrupt_db.exists()



@pytest.mark.unit
def test_doctor_requires_exactly_the_declared_runtime_dependencies() -> None:
    """doctor must not demand packages that pyproject.toml does not install (CI runs on a clean machine)."""
    import re
    import tomllib

    from kempt.platform.doctor import CORE_PACKAGES

    pyproject = Path(__file__).parents[2] / "pyproject.toml"
    declared = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    names = {re.split(r"[<>=;\s\[]", dep, maxsplit=1)[0].lower().replace("-", "_") for dep in declared}
    windows_only = {"pywin32", "winotify", "send2trash"}
    assert {pkg for pkg, _ in CORE_PACKAGES} == names - windows_only
