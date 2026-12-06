"""Doctor diagnostics subsystem validating environment, NTFS, APIs, databases, and resources."""

from __future__ import annotations

import contextlib
import datetime
import os
import platform
import sqlite3
import sys
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from kempt.platform.base import Platform, ZoneIdentifier
from kempt.platform.fake import FakePlatform


class CheckStatus(StrEnum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"
    SKIP = "SKIP"


@dataclass(frozen=True, slots=True)
class DiagnosticResult:
    check_id: str
    category: str
    name: str
    status: CheckStatus
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    remediation: str | None = None


@dataclass(frozen=True, slots=True)
class DiagnosticReport:
    timestamp: str
    system_info: dict[str, str]
    results: list[DiagnosticResult]

    @property
    def has_failures(self) -> bool:
        return any(r.status == CheckStatus.FAIL for r in self.results)

    @property
    def has_warnings(self) -> bool:
        return any(r.status == CheckStatus.WARN for r in self.results)

    @property
    def exit_code(self) -> int:
        if self.has_failures:
            return 1
        if self.has_warnings:
            return 2
        return 0


class DoctorSuite:
    """Orchestrates comprehensive environment diagnostics for Kempt."""

    def __init__(self, platform_inst: Platform | None = None) -> None:
        if platform_inst is not None:
            self.platform = platform_inst
        else:
            from kempt.platform import get_platform

            self.platform = get_platform()

    def run_all(self, app_data_dir: Path | None = None) -> DiagnosticReport:
        results: list[DiagnosticResult] = []

        results.append(self.check_python_runtime())
        results.extend(self.check_package_dependencies())
        results.append(self.check_ntfs_features())
        results.append(self.check_long_paths())
        results.append(self.check_win32_apis())
        results.append(self.check_mutex_creation())
        results.append(self.check_task_scheduler())
        results.append(self.check_disk_space())
        results.extend(self.check_database_integrity(app_data_dir))
        results.append(self.check_quarantine_health(app_data_dir))

        sys_info = {
            "os": platform.platform(),
            "python": sys.version.split()[0],
            "arch": platform.architecture()[0],
            "machine": platform.machine(),
        }

        return DiagnosticReport(
            timestamp=datetime.datetime.now(datetime.UTC).isoformat(),
            system_info=sys_info,
            results=results,
        )

    # --- Check 1: Python Runtime & Architecture ---
    def check_python_runtime(self) -> DiagnosticResult:
        is_64bit = sys.maxsize > 2**32
        ver = sys.version_info
        if not is_64bit:
            return DiagnosticResult(
                check_id="runtime.arch",
                category="Runtime",
                name="64-Bit Python Architecture",
                status=CheckStatus.FAIL,
                message="Kempt requires a 64-bit Python runtime (detected 32-bit)",
                remediation="Install Python 3.11+ x64 from python.org",
            )
        if ver < (3, 11):
            return DiagnosticResult(
                check_id="runtime.version",
                category="Runtime",
                name="Python Version >= 3.11",
                status=CheckStatus.FAIL,
                message=f"Python version {ver.major}.{ver.minor} is below minimum requirement 3.11",
                remediation="Upgrade Python to version 3.11 or 3.12",
            )
        return DiagnosticResult(
            check_id="runtime.ok",
            category="Runtime",
            name="Python 64-bit Runtime",
            status=CheckStatus.PASS,
            message=f"Python {ver.major}.{ver.minor}.{ver.micro} 64-bit ({platform.machine()})",
        )

    # --- Check 2: Package Dependencies ---
    def check_package_dependencies(self) -> list[DiagnosticResult]:
        res: list[DiagnosticResult] = []
        core_packages = [
            ("pydantic", "Data validation schemas"),
            ("psutil", "Process and system resource tracking"),
            ("pefile", "PE executable metadata extraction"),
            ("pypdf", "PDF metadata and inspection"),
            ("PIL", "Image inspection (Pillow)"),
            ("rich", "Terminal formatting and CLI output"),
            ("pytest", "Testing framework"),
        ]
        for pkg, purpose in core_packages:
            try:
                __import__(pkg)
                res.append(
                    DiagnosticResult(
                        check_id=f"dep.{pkg}",
                        category="Dependencies",
                        name=f"Package: {pkg}",
                        status=CheckStatus.PASS,
                        message=f"Installed ({purpose})",
                    )
                )
            except ImportError:
                res.append(
                    DiagnosticResult(
                        check_id=f"dep.{pkg}",
                        category="Dependencies",
                        name=f"Package: {pkg}",
                        status=CheckStatus.FAIL,
                        message=f"Missing required package: {pkg} ({purpose})",
                        remediation=f"Run: pip install {pkg}",
                    )
                )

        # Optional ML & Windows packages
        optional_packages = [
            (
                "onnxruntime",
                "L2 kNN feature embeddings",
                "L2 classification will be disabled",
            ),
            (
                "win32com",
                "COM Task Scheduler automation",
                "Task scheduler management requires pywin32",
            ),
            (
                "winotify",
                "Windows Toast notifications",
                "Notifications will fall back to log",
            ),
        ]
        for pkg, purpose, impact in optional_packages:
            try:
                __import__(pkg)
                res.append(
                    DiagnosticResult(
                        check_id=f"dep.opt.{pkg}",
                        category="Optional Dependencies",
                        name=f"Optional: {pkg}",
                        status=CheckStatus.PASS,
                        message=f"Available ({purpose})",
                    )
                )
            except ImportError:
                res.append(
                    DiagnosticResult(
                        check_id=f"dep.opt.{pkg}",
                        category="Optional Dependencies",
                        name=f"Optional: {pkg}",
                        status=CheckStatus.WARN,
                        message=f"Not installed: {pkg} ({impact})",
                        remediation=f"Run: pip install {pkg}",
                    )
                )
        return res

    # --- Check 3: NTFS & ADS Features ---
    def check_ntfs_features(self) -> DiagnosticResult:
        import tempfile

        if isinstance(self.platform, FakePlatform):
            # In-memory mock platform passes simulated NTFS features
            vinfo = self.platform.get_volume_info(Path("C:\\"))
            return DiagnosticResult(
                check_id="fs.ntfs",
                category="Filesystem",
                name="NTFS Features (ADS, File ID)",
                status=CheckStatus.PASS,
                message=f"Simulated NTFS verified on C: (ADS: {vinfo.supports_ads}, File ID: {vinfo.supports_file_ids})",
            )

        try:
            with tempfile.NamedTemporaryFile(delete=False) as tf:
                tname = tf.name
            try:
                p = Path(tname)
                fid = self.platform.get_file_id(p)
                vinfo = self.platform.get_volume_info(p)

                # Test ADS write & read
                zid_test = ZoneIdentifier(zone_id=3, host_url="https://test.kempt.internal")
                self.platform.write_zone_identifier(p, zid_test)
                read_zid = self.platform.read_zone_identifier(p)

                ads_ok = read_zid is not None and read_zid.zone_id == 3
                if vinfo.filesystem_name == "NTFS" and ads_ok:
                    return DiagnosticResult(
                        check_id="fs.ntfs",
                        category="Filesystem",
                        name="NTFS Features (ADS, File ID)",
                        status=CheckStatus.PASS,
                        message=f"NTFS verified on {p.drive} (ADS: OK, File ID: {fid})",
                    )
                if not ads_ok:
                    return DiagnosticResult(
                        check_id="fs.ntfs",
                        category="Filesystem",
                        name="NTFS ADS Support",
                        status=CheckStatus.WARN,
                        message=f"Volume {p.drive} is {vinfo.filesystem_name}; ADS streams not preserved",
                        remediation="Ensure source directories reside on NTFS formatted partitions",
                    )
            finally:
                with contextlib.suppress(Exception):
                    Path(tname).unlink(missing_ok=True)
        except Exception as e:
            return DiagnosticResult(
                check_id="fs.ntfs",
                category="Filesystem",
                name="NTFS Features",
                status=CheckStatus.FAIL,
                message=f"NTFS feature probe failed: {e}",
                remediation="Ensure temp directory has write access on a valid NTFS drive",
            )
        return DiagnosticResult(
            check_id="fs.ntfs",
            category="Filesystem",
            name="NTFS Features",
            status=CheckStatus.PASS,
            message="OK",
        )

    # --- Check 4: Long Paths Registry Setting ---
    def check_long_paths(self) -> DiagnosticResult:
        if sys.platform != "win32":
            return DiagnosticResult(
                check_id="fs.long_paths",
                category="Filesystem",
                name="Long Paths Support",
                status=CheckStatus.PASS,
                message="Non-Windows platform handles long paths natively",
            )
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\FileSystem",
            ) as k:
                val, _ = winreg.QueryValueEx(k, "LongPathsEnabled")
                if val == 1:
                    return DiagnosticResult(
                        check_id="fs.long_paths",
                        category="Filesystem",
                        name="Win32 Long Paths",
                        status=CheckStatus.PASS,
                        message="LongPathsEnabled = 1 in Windows Registry",
                    )
        except Exception:
            pass
        return DiagnosticResult(
            check_id="fs.long_paths",
            category="Filesystem",
            name="Win32 Long Paths",
            status=CheckStatus.WARN,
            message="LongPathsEnabled registry key is disabled or not set (prefix \\\\?\\ will be used)",
            remediation="Run in admin PowerShell: Set-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\FileSystem' -Name 'LongPathsEnabled' -Value 1",
        )

    # --- Check 5: Win32 Subsystem & Mutex ---
    def check_win32_apis(self) -> DiagnosticResult:
        try:
            pwr = self.platform.get_power_status()
            idle = self.platform.get_idle_seconds()
            fs = self.platform.is_fullscreen_active()
            return DiagnosticResult(
                check_id="win32.apis",
                category="Win32",
                name="System State APIs",
                status=CheckStatus.PASS,
                message=f"APIs operational (AC: {pwr.is_ac_online}, Battery: {pwr.battery_percent}%, Idle: {idle:.1f}s, Fullscreen: {fs})",
            )
        except Exception as e:
            return DiagnosticResult(
                check_id="win32.apis",
                category="Win32",
                name="System State APIs",
                status=CheckStatus.FAIL,
                message=f"Win32 query failed: {e}",
                remediation="Verify user32.dll and kernel32.dll accessibility",
            )

    def check_mutex_creation(self) -> DiagnosticResult:
        test_mutex_name = r"Local\Kempt_Doctor_Probe"
        try:
            lock = self.platform.acquire_runner_mutex(name=test_mutex_name)
            lock.release()
            return DiagnosticResult(
                check_id="win32.mutex",
                category="Win32",
                name="Named Mutex Creation",
                status=CheckStatus.PASS,
                message=f"Acquired and released mutex probe ({test_mutex_name})",
            )
        except Exception as e:
            return DiagnosticResult(
                check_id="win32.mutex",
                category="Win32",
                name="Named Mutex Creation",
                status=CheckStatus.FAIL,
                message=f"Mutex creation failed: {e}",
                remediation="Check user privileges for creating synchronization objects",
            )

    # --- Check 6: Task Scheduler Service ---
    def check_task_scheduler(self) -> DiagnosticResult:
        if sys.platform != "win32":
            return DiagnosticResult(
                check_id="scheduler.com",
                category="Scheduler",
                name="Windows Task Scheduler",
                status=CheckStatus.SKIP,
                message="Task Scheduler is Windows-only",
            )
        try:
            import win32com.client

            scheduler = win32com.client.Dispatch("Schedule.Service")
            scheduler.Connect()
            return DiagnosticResult(
                check_id="scheduler.com",
                category="Scheduler",
                name="Task Scheduler COM Service",
                status=CheckStatus.PASS,
                message="Connected successfully to Schedule.Service",
            )
        except Exception as e:
            return DiagnosticResult(
                check_id="scheduler.com",
                category="Scheduler",
                name="Task Scheduler COM Service",
                status=CheckStatus.WARN,
                message=f"Could not connect via COM: {e}",
                remediation="Ensure 'Task Scheduler' service (Schedule) is running in services.msc",
            )

    # --- Check 7: Disk Space & Capacity ---
    def check_disk_space(self) -> DiagnosticResult:
        try:
            space = self.platform.get_disk_free_space(Path("C:\\"))
            free_gb = space.free_user_bytes / (1024**3)
            total_gb = space.total_bytes / (1024**3)
            if free_gb < 1.0:
                return DiagnosticResult(
                    check_id="disk.space",
                    category="Storage",
                    name="Disk Free Space (C:)",
                    status=CheckStatus.FAIL,
                    message=f"Critical: only {free_gb:.2f} GB free on C: (min 1 GB)",
                    remediation="Free disk space on primary system volume C:",
                )
            if free_gb < 5.0:
                return DiagnosticResult(
                    check_id="disk.space",
                    category="Storage",
                    name="Disk Free Space (C:)",
                    status=CheckStatus.WARN,
                    message=f"Low disk space: {free_gb:.2f} GB free of {total_gb:.1f} GB",
                    remediation="Recommended free space is at least 5 GB for staging and quarantine",
                )
            return DiagnosticResult(
                check_id="disk.space",
                category="Storage",
                name="Disk Free Space (C:)",
                status=CheckStatus.PASS,
                message=f"{free_gb:.1f} GB free of {total_gb:.1f} GB",
            )
        except Exception as e:
            return DiagnosticResult(
                check_id="disk.space",
                category="Storage",
                name="Disk Free Space",
                status=CheckStatus.WARN,
                message=f"Could not query disk space: {e}",
            )

    # --- Check 8: Database Integrity ---
    def check_database_integrity(self, app_data_dir: Path | None = None) -> list[DiagnosticResult]:
        res: list[DiagnosticResult] = []
        base = app_data_dir or (Path(os.environ.get("APPDATA", ".")) / "Kempt")
        store_dir = base / "store"

        for db_name in ("journal.db", "index.db"):
            db_path = store_dir / db_name
            if not db_path.exists():
                res.append(
                    DiagnosticResult(
                        check_id=f"db.{db_name}",
                        category="Database",
                        name=f"Database: {db_name}",
                        status=CheckStatus.PASS,
                        message=f"Not initialized yet (will be created on first run at {db_path})",
                    )
                )
                continue

            conn = None
            try:
                conn = sqlite3.connect(str(db_path))
                cursor = conn.cursor()
                cursor.execute("PRAGMA quick_check")
                row = cursor.fetchone()
                cursor.execute("PRAGMA journal_mode")
                j_mode = cursor.fetchone()[0]

                if row and row[0] == "ok":
                    res.append(
                        DiagnosticResult(
                            check_id=f"db.{db_name}",
                            category="Database",
                            name=f"Database: {db_name}",
                            status=CheckStatus.PASS,
                            message=f"Integrity OK (mode: {j_mode})",
                        )
                    )
                else:
                    res.append(
                        DiagnosticResult(
                            check_id=f"db.{db_name}",
                            category="Database",
                            name=f"Database: {db_name}",
                            status=CheckStatus.FAIL,
                            message=f"Corruption detected: {row}",
                            remediation=f"Restore {db_name} from latest backup",
                        )
                    )
            except Exception as e:
                res.append(
                    DiagnosticResult(
                        check_id=f"db.{db_name}",
                        category="Database",
                        name=f"Database: {db_name}",
                        status=CheckStatus.FAIL,
                        message=f"Failed to inspect database: {e}",
                        remediation=f"Check permissions or restore {db_name}",
                    )
                )
            finally:
                if conn is not None:
                    with contextlib.suppress(Exception):
                        conn.close()
        return res

    # --- Check 9: Quarantine Health ---
    def check_quarantine_health(self, app_data_dir: Path | None = None) -> DiagnosticResult:
        base = app_data_dir or (Path(os.environ.get("APPDATA", ".")) / "Kempt")
        quarantine_dir = base / "quarantine"
        quarantine_dir.mkdir(parents=True, exist_ok=True)

        if isinstance(self.platform, FakePlatform):
            probe_path = quarantine_dir / ".probe"
            self.platform.add_file(probe_path, content=b"probe")
            self.platform.nodes.pop(self.platform._normalize_key(probe_path), None)
            return DiagnosticResult(
                check_id="storage.quarantine",
                category="Storage",
                name="Quarantine Directory",
                status=CheckStatus.PASS,
                message=f"Simulated quarantine accessible at {quarantine_dir}",
            )

        try:
            quarantine_dir.mkdir(parents=True, exist_ok=True)
            test_file = quarantine_dir / ".probe"
            test_file.write_text("probe", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            return DiagnosticResult(
                check_id="storage.quarantine",
                category="Storage",
                name="Quarantine Directory",
                status=CheckStatus.PASS,
                message=f"Accessible and writable at {quarantine_dir}",
            )
        except Exception as e:
            return DiagnosticResult(
                check_id="storage.quarantine",
                category="Storage",
                name="Quarantine Directory",
                status=CheckStatus.FAIL,
                message=f"Cannot write to quarantine directory: {e}",
                remediation=f"Verify write permissions for folder: {quarantine_dir}",
            )
