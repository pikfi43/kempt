"""Abstract platform interface and data structures isolating OS-specific calls."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class FileId:
    """Unique persistent identifier for a file on an NTFS volume.

    Attributes:
        volume_serial: 32-bit volume serial number.
        file_index: 64-bit NTFS file reference number (MFT record index + sequence).
    """

    volume_serial: int
    file_index: int

    def __str__(self) -> str:
        return f"{self.volume_serial:08X}-{self.file_index:016X}"


@dataclass(frozen=True, slots=True)
class FileStat:
    """Size and modification time of a file, read without following reparse points."""

    size: int
    mtime: float
    mtime_ns: int | None = None


@dataclass(frozen=True, slots=True)
class VolumeInfo:
    """Filesystem metadata for a storage volume.

    Attributes:
        volume_name: Label of the volume (e.g. 'Windows', 'Data').
        filesystem_name: Filesystem type (e.g. 'NTFS', 'exFAT', 'FAT32').
        serial_number: 32-bit volume serial number.
        max_component_length: Maximum filename length (typically 255).
        filesystem_flags: Bitmask of filesystem feature flags.
        supports_ads: Whether the volume supports Alternate Data Streams (True on NTFS).
        supports_file_ids: Whether file IDs are stable across renames (True on NTFS).
        supports_reparse_points: Whether reparse points/junctions are supported.
    """

    volume_name: str
    filesystem_name: str
    serial_number: int
    max_component_length: int
    filesystem_flags: int
    supports_ads: bool
    supports_file_ids: bool
    supports_reparse_points: bool


@dataclass(frozen=True, slots=True)
class DiskSpace:
    """Disk space metrics for a volume.

    Attributes:
        free_bytes: Total free bytes available on volume.
        total_bytes: Total capacity in bytes.
        free_user_bytes: Free bytes available to the calling user quota.
    """

    free_bytes: int
    total_bytes: int
    free_user_bytes: int


@dataclass(frozen=True, slots=True)
class ZoneIdentifier:
    """Parsed NTFS :Zone.Identifier Alternate Data Stream data.

    Attributes:
        zone_id: Security zone (0=Local, 1=Intranet, 2=Trusted, 3=Internet, 4=Restricted).
        host_url: Download origin URL if recorded by browser.
        referrer_url: HTTP Referrer URL if recorded by browser.
    """

    zone_id: int
    host_url: str = ""
    referrer_url: str = ""


@dataclass(frozen=True, slots=True)
class PowerStatus:
    """System power and battery status.

    Attributes:
        is_ac_online: True if connected to AC power, False if running on battery.
        battery_percent: Battery charge level (0-100), or 255 if unknown / desktop PC.
        has_battery: True if system has a battery installed.
        is_charging: True if battery is actively charging.
    """

    is_ac_online: bool
    battery_percent: int
    has_battery: bool
    is_charging: bool


class NotificationState(IntEnum):
    """Notification state from SHQueryUserNotificationState."""

    NOT_PRESENT = 1  # Screen saver, locked computer, or switch user session
    BUSY = 2  # Fullscreen app or presentation mode active
    RUNNING_D3D_FULL_SCREEN = 3  # Fullscreen DirectX application running
    PRESENTATION_MODE = 4  # Presentation mode active
    ACCEPTS_NOTIFICATIONS = 5  # Normal state, notifications acceptable
    QUIET_TIME = 6  # Windows Quiet Hours
    APP = 7  # Fullscreen Windows Store application


# -----------------------------------------------------------------------------
# Exception Hierarchy
# -----------------------------------------------------------------------------


class PlatformError(Exception):
    """Base exception for all platform abstraction errors."""

    def __init__(
        self,
        message: str,
        win32_code: int | None = None,
        path: Path | None = None,
    ) -> None:
        super().__init__(message)
        self.win32_code = win32_code
        self.path = path


class AlreadyExistsError(PlatformError):
    """Raised when destination file exists during non-replace move (Win32 183/80, I2)."""


class SharingViolationError(PlatformError):
    """Raised when file is locked by another process (Win32 32, I12)."""


class LockViolationError(PlatformError):
    """Raised when file region lock prevents access (Win32 33)."""


class AccessDeniedError(PlatformError):
    """Raised when permission is denied (Win32 5)."""


class PlatformFileNotFoundError(PlatformError, FileNotFoundError):
    """Raised when file or directory is not found (Win32 2 / 3)."""


class PathNotFoundError(PlatformError):
    """Raised when intermediate path component does not exist (Win32 3)."""


class DiskFullError(PlatformError):
    """Raised when target storage volume is full (Win32 112)."""


class CrossVolumeError(PlatformError):
    """Raised when atomic intra-volume move is attempted across volume boundaries."""


class CloudPlaceholderError(PlatformError):
    """Raised when accessing offline cloud file (Win32 attributes, I12)."""


class ReparsePointError(PlatformError):
    """Raised when encountering symlink or junction point (I11)."""


class MutexAcquisitionError(PlatformError):
    """Raised when single-writer named mutex cannot be acquired (I10)."""


# -----------------------------------------------------------------------------
# Protocols
# -----------------------------------------------------------------------------


@runtime_checkable
class MutexLock(Protocol):
    """Context manager and handle for an acquired named mutex."""

    def release(self) -> None: ...
    def __enter__(self) -> MutexLock: ...
    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None: ...


class PinnedMove(Protocol):
    """A verified source file held for one rename."""

    def bind_destination(self, folder: Path) -> None:
        """Verifies (and holds) the destination folder before the rename."""
        ...


@runtime_checkable
class Platform(Protocol):
    """Abstract interface isolating all Windows OS, NTFS, and hardware calls."""

    # --- Filesystem Queries ---
    def path_exists(self, path: Path) -> bool:
        """True if a file, directory or link exists at path (links are not followed)."""
        ...

    def stat_file(self, path: Path) -> FileStat:
        """Size and mtime of a file.

        Raises:
            PlatformFileNotFoundError: If path does not exist.
        """
        ...

    def make_dirs(self, path: Path) -> None:
        """Creates a directory and its parents if they do not exist."""
        ...

    # --- Filesystem Atomic Operations ---
    def pin_move(self, src: Path) -> AbstractContextManager[PinnedMove]:
        """Holds the source so that move_file_atomic renames exactly that file.

        Raises:
            ReparsePointError: If src or a parent folder is a link (I11).
            SharingViolationError: If another process is writing or holding it (I12).
            CloudPlaceholderError: If it is not stored locally (I12).
        """
        ...

    def move_file_atomic(self, src: Path, dst: Path) -> None:
        """Atomically renames/moves src to dst on the same volume without replacing dst.

        Args:
            src: Source file path.
            dst: Destination file path.

        Raises:
            AlreadyExistsError: If dst already exists (I2).
            SharingViolationError: If src or dst is locked by another process (I12).
            CrossVolumeError: If src and dst are on different volumes.
            PlatformFileNotFoundError: If src does not exist.
            AccessDeniedError: If permissions are insufficient.
        """
        ...

    def copy_file(self, src: Path, dst: Path, overwrite: bool = False) -> None:
        """Copies src to dst.

        Args:
            src: Source file path.
            dst: Destination file path.
            overwrite: If False, raises AlreadyExistsError if dst exists.
        """
        ...

    def delete_file(self, path: Path) -> None:
        """Deletes a file. Permitted ONLY for confirmed quarantine purges in kempt.core.tx.purge (Invariant I1).

        All file deletions across Kempt are confined to confirmed quarantine
        purges within kempt.core.tx.purge. PurgeManager.purge_file / purge_quarantine.

        Raises:
            PlatformFileNotFoundError: If path does not exist.
            SharingViolationError: If file is in use.
        """
        ...

    def delete_empty_dir(self, path: Path) -> None:
        """Removes an empty directory created by Kempt."""
        ...

    def flush_file_buffers(self, path: Path) -> None:
        """Flushes OS and hardware write caches for the specified file."""
        ...

    # --- File Identity & Volume Metadata ---
    def get_file_id(self, path: Path) -> FileId:
        """Retrieves persistent NTFS file identifier (volume serial + 64-bit file index)."""
        ...

    def get_volume_info(self, path: Path) -> VolumeInfo:
        """Retrieves filesystem metadata (NTFS/FAT, serial, ADS support)."""
        ...

    def get_volume_serial(self, path: Path) -> int:
        """Retrieves volume serial number for the given path."""
        ...

    def is_same_volume(self, p1: Path, p2: Path) -> bool:
        """Returns True if p1 and p2 reside on the same volume serial."""
        ...

    def get_disk_free_space(self, path: Path) -> DiskSpace:
        """Queries free, total, and user-available bytes on the volume containing path."""
        ...

    # --- Attributes & State Inspection ---
    def is_cloud_placeholder(self, path: Path) -> bool:
        """Returns True if file has cloud offline attributes (I12)."""
        ...

    def is_reparse_point(self, path: Path) -> bool:
        """Returns True if path is a symlink, junction, or reparse point (I11)."""
        ...

    def is_file_locked(self, path: Path) -> bool:
        """Returns True if file cannot be opened due to sharing violation."""
        ...

    # --- Alternate Data Streams (ADS) ---
    def read_zone_identifier(self, path: Path) -> ZoneIdentifier | None:
        """Reads and parses NTFS :Zone.Identifier stream. Returns None if absent."""
        ...

    def write_zone_identifier(self, path: Path, zone: ZoneIdentifier) -> None:
        """Writes NTFS :Zone.Identifier stream."""
        ...

    # --- Process Concurrency & System Conditions ---
    def acquire_runner_mutex(
        self, name: str = r"Global\Kempt.Run", timeout_ms: int = 0
    ) -> MutexLock:
        """Acquires named mutex ensuring single-writer execution (I10).

        Raises:
            MutexAcquisitionError: If mutex is currently held by another process.
        """
        ...

    def get_power_status(self) -> PowerStatus:
        """Queries AC power connection and battery charge."""
        ...

    def get_idle_seconds(self) -> float:
        """Queries user idle time in seconds since last input."""
        ...

    def is_fullscreen_active(self) -> bool:
        """Returns True if user is running a fullscreen or presentation app."""
        ...

    def set_background_priority(self, enable: bool = True) -> None:
        """Toggles PROCESS_MODE_BACKGROUND_BEGIN/END for minimal CPU and I/O impact."""
        ...
