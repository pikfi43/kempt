"""Operating system abstraction layer for Windows and testing mocks."""

from __future__ import annotations

import sys

from kempt.platform.base import (
    AccessDeniedError,
    AlreadyExistsError,
    CloudPlaceholderError,
    CrossVolumeError,
    DiskFullError,
    DiskSpace,
    FileId,
    FileStat,
    LockViolationError,
    MutexAcquisitionError,
    MutexLock,
    NotificationState,
    PathNotFoundError,
    Platform,
    PlatformError,
    PlatformFileNotFoundError,
    PowerStatus,
    ReparsePointError,
    SharingViolationError,
    VolumeInfo,
    ZoneIdentifier,
)
from kempt.platform.doctor import (
    CheckStatus,
    DiagnosticReport,
    DiagnosticResult,
    DoctorSuite,
)
from kempt.platform.fake import FakeNode, FakePlatform

_active_platform: Platform | None = None


def get_platform(force_fake: bool = False) -> Platform:
    """Returns the platform abstraction instance.

    Selects Win32Platform on Windows unless force_fake is requested.
    Selects FakePlatform automatically on Linux/macOS.
    """
    global _active_platform
    if _active_platform is not None and not force_fake:
        return _active_platform

    if force_fake or sys.platform != "win32":
        return FakePlatform()

    from kempt.platform.win32 import Win32Platform

    _active_platform = Win32Platform()
    return _active_platform


def set_platform(platform: Platform | None) -> None:
    """Explicitly overrides active platform (used in test fixtures)."""
    global _active_platform
    _active_platform = platform


__all__ = [
    "AccessDeniedError",
    "AlreadyExistsError",
    "CheckStatus",
    "CloudPlaceholderError",
    "CrossVolumeError",
    "DiagnosticReport",
    "DiagnosticResult",
    "DiskFullError",
    "DiskSpace",
    "DoctorSuite",
    "FakeNode",
    "FakePlatform",
    "FileId",
    "FileStat",
    "LockViolationError",
    "MutexAcquisitionError",
    "MutexLock",
    "NotificationState",
    "PathNotFoundError",
    "Platform",
    "PlatformError",
    "PlatformFileNotFoundError",
    "PowerStatus",
    "ReparsePointError",
    "SharingViolationError",
    "VolumeInfo",
    "ZoneIdentifier",
    "get_platform",
    "set_platform",
]
