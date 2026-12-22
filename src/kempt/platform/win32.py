"""Native Windows platform implementation using 64-bit safe ctypes and Win32 APIs."""

from __future__ import annotations

import contextlib
import ctypes
import os
import re
import shutil
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import Path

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
    PlatformError,
    PlatformFileNotFoundError,
    PowerStatus,
    ReparsePointError,
    SharingViolationError,
    VolumeInfo,
    ZoneIdentifier,
)

# Win32 DLL handles with per-thread last-error tracking
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

# Win32 Constants
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF

# File Attributes
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_ATTRIBUTE_OFFLINE = 0x00001000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000

# MoveFileEx Flags
MOVEFILE_REPLACE_EXISTING = 0x00000001
MOVEFILE_COPY_ALLOWED = 0x00000002
MOVEFILE_WRITE_THROUGH = 0x00000008

# CreateFile Access & Share Modes
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000

# Process Priority Modes
PROCESS_MODE_BACKGROUND_BEGIN = 0x00100000
PROCESS_MODE_BACKGROUND_END = 0x00200000

# Win32 Error Codes
ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_ACCESS_DENIED = 5
ERROR_NOT_SAME_DEVICE = 17
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33
ERROR_FILE_EXISTS = 80
ERROR_DISK_FULL = 112
ERROR_ALREADY_EXISTS = 183


class FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", FILETIME),
        ("ftLastAccessTime", FILETIME),
        ("ftLastWriteTime", FILETIME),
        ("dwVolumeSerialNumber", wintypes.DWORD),
        ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD),
        ("nNumberOfLinks", wintypes.DWORD),
        ("nFileIndexHigh", wintypes.DWORD),
        ("nFileIndexLow", wintypes.DWORD),
    ]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", wintypes.BYTE),
        ("BatteryFlag", wintypes.BYTE),
        ("BatteryLifePercent", wintypes.BYTE),
        ("SystemStatusFlag", wintypes.BYTE),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


# Handle-based rename
DELETE_ACCESS = 0x00010000
SYNCHRONIZE = 0x00100000
FILE_LIST_DIRECTORY = 0x0001
FILE_ADD_FILE = 0x0002
FILE_TRAVERSE = 0x0020
FILE_READ_ATTRIBUTES = 0x0080
FILE_FLAG_WRITE_THROUGH = 0x80000000
_FILE_RENAME_INFORMATION_CLASS = 10
_CLOUD_ATTRIBUTES = (
    FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)


class IO_STATUS_BLOCK(ctypes.Structure):
    _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_size_t)]


ntdll = ctypes.WinDLL("ntdll")
ntdll.NtSetInformationFile.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(IO_STATUS_BLOCK),
    ctypes.c_void_p,
    wintypes.ULONG,
    ctypes.c_int,
]
ntdll.NtSetInformationFile.restype = wintypes.LONG
ntdll.RtlNtStatusToDosError.argtypes = [wintypes.LONG]
ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG


# Function Declarations with explicit 64-bit argtypes and restype
kernel32.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
kernel32.MoveFileExW.restype = wintypes.BOOL

kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
kernel32.CreateFileW.restype = wintypes.HANDLE

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.GetFileInformationByHandle.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(BY_HANDLE_FILE_INFORMATION),
]
kernel32.GetFileInformationByHandle.restype = wintypes.BOOL

kernel32.GetFinalPathNameByHandleW.argtypes = [
    wintypes.HANDLE,
    wintypes.LPWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
]
kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD

kernel32.GetVolumeInformationW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPWSTR,
    wintypes.DWORD,
]
kernel32.GetVolumeInformationW.restype = wintypes.BOOL

kernel32.GetDiskFreeSpaceExW.argtypes = [
    wintypes.LPCWSTR,
    ctypes.POINTER(ctypes.c_uint64),
    ctypes.POINTER(ctypes.c_uint64),
    ctypes.POINTER(ctypes.c_uint64),
]
kernel32.GetDiskFreeSpaceExW.restype = wintypes.BOOL

kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
kernel32.GetFileAttributesW.restype = wintypes.DWORD

kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
kernel32.FlushFileBuffers.restype = wintypes.BOOL

kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE

kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
kernel32.ReleaseMutex.restype = wintypes.BOOL

kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(SYSTEM_POWER_STATUS)]
kernel32.GetSystemPowerStatus.restype = wintypes.BOOL

kernel32.GetTickCount64.argtypes = []
kernel32.GetTickCount64.restype = ctypes.c_uint64

kernel32.GetCurrentProcess.argtypes = []
kernel32.GetCurrentProcess.restype = wintypes.HANDLE

kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.SetPriorityClass.restype = wintypes.BOOL

user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL

shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(wintypes.DWORD)]
shell32.SHQueryUserNotificationState.restype = ctypes.c_long  # HRESULT


def _to_extended_path(path: Path | str, resolve: bool = True) -> str:
    """Converts path to Win32 extended-length path prefix (\\\\?\\) for long path immunity."""
    p = Path(path)
    s = str(p.resolve() if resolve else p.absolute())
    if s.startswith("\\\\?\\") or s.startswith("\\??\\"):
        return s
    if s.startswith("\\\\"):  # UNC path \\server\share
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


def _map_win32_error(
    err: int, path: Path | None = None, message_prefix: str = "Operation failed"
) -> PlatformError:
    """Translates Win32 error code into strongly typed PlatformError."""
    if err in (ERROR_ALREADY_EXISTS, ERROR_FILE_EXISTS):
        return AlreadyExistsError(
            f"{message_prefix}: destination already exists", win32_code=err, path=path
        )
    if err == ERROR_SHARING_VIOLATION:
        return SharingViolationError(
            f"{message_prefix}: file sharing violation (in use)",
            win32_code=err,
            path=path,
        )
    if err == ERROR_LOCK_VIOLATION:
        return LockViolationError(f"{message_prefix}: lock violation", win32_code=err, path=path)
    if err == ERROR_ACCESS_DENIED:
        return AccessDeniedError(f"{message_prefix}: access denied", win32_code=err, path=path)
    if err in (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND):
        return PlatformFileNotFoundError(
            f"{message_prefix}: file or path not found", win32_code=err, path=path
        )
    if err == ERROR_NOT_SAME_DEVICE:
        return CrossVolumeError(
            f"{message_prefix}: paths reside on different volumes",
            win32_code=err,
            path=path,
        )
    if err == ERROR_DISK_FULL:
        return DiskFullError(f"{message_prefix}: target disk is full", win32_code=err, path=path)
    return PlatformError(f"{message_prefix}: Win32 error {err}", win32_code=err, path=path)


class Win32MutexLock:
    """Context manager wrapping a native Windows mutex handle."""

    def __init__(self, handle: wintypes.HANDLE, name: str) -> None:
        self.handle = handle
        self.name = name
        self._released = False

    def release(self) -> None:
        if not self._released and self.handle:
            kernel32.ReleaseMutex(self.handle)
            kernel32.CloseHandle(self.handle)
            self._released = True

    def __enter__(self) -> Win32MutexLock:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.release()

    def __del__(self) -> None:
        self.release()


def _open_handle(path: Path, access: int, share: int, flags: int, what: str) -> int:
    handle = kernel32.CreateFileW(
        _to_extended_path(path, resolve=False), access, share, None, OPEN_EXISTING, flags, None
    )
    if handle == INVALID_HANDLE_VALUE:
        raise _map_win32_error(ctypes.get_last_error(), path=path, message_prefix=what)
    return int(handle)


def _handle_info(handle: int, path: Path) -> BY_HANDLE_FILE_INFORMATION:
    info = BY_HANDLE_FILE_INFORMATION()
    if not kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise _map_win32_error(
            ctypes.get_last_error(), path=path, message_prefix="GetFileInformationByHandle failed"
        )
    return info


def _require_exact_path(handle: int, path: Path) -> None:
    """Fails when any component of path led somewhere else (link, junction, substitution)."""
    buffer = ctypes.create_unicode_buffer(32768)
    length = kernel32.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
    if not length or length >= len(buffer):
        raise _map_win32_error(
            ctypes.get_last_error(), path=path, message_prefix="Cannot resolve the opened path"
        )
    actual = buffer.value
    if actual.startswith("\\\\?\\UNC\\"):
        actual = "\\\\" + actual[8:]
    elif actual.startswith("\\\\?\\"):
        actual = actual[4:]
    if os.path.normcase(actual) != os.path.normcase(os.path.abspath(path)):  # noqa: PTH100 - must not resolve links
        raise ReparsePointError(
            f"Invariant I11: '{path}' leads to another location: {actual}", path=path
        )


class Win32PinnedMove:
    """A source file held open so that exactly this file, unchanged, is renamed.

    While the handle is open nobody can write, rename or delete the source, and the
    destination folder cannot be renamed or replaced.
    """

    def __init__(self, src: Path) -> None:
        self.src = Path(src)
        self._source = _open_handle(
            self.src,
            DELETE_ACCESS | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
            FILE_SHARE_READ,
            FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_WRITE_THROUGH,
            "Cannot hold the source file",
        )
        self._folder: int | None = None
        self._folder_path: Path | None = None
        try:
            attributes = _handle_info(self._source, self.src).dwFileAttributes
            if attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise ReparsePointError(f"Invariant I11: source is a link: {src}", path=self.src)
            if attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise PlatformError(f"Source is a folder, not a file: {src}", path=self.src)
            if attributes & _CLOUD_ATTRIBUTES:
                raise CloudPlaceholderError(
                    f"Invariant I12: Source is cloud offline placeholder: {src}", path=self.src
                )
            _require_exact_path(self._source, self.src)
        except BaseException:
            self.close()
            raise

    def bind_destination(self, folder: Path) -> None:
        """Opens and verifies the destination folder the rename will be relative to."""
        folder = Path(folder)
        handle = _open_handle(
            folder,
            FILE_LIST_DIRECTORY | FILE_ADD_FILE | FILE_TRAVERSE | SYNCHRONIZE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS,
            "Cannot hold the destination folder",
        )
        try:
            attributes = _handle_info(handle, folder).dwFileAttributes
            if attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise ReparsePointError(
                    f"Invariant I11: destination folder is a link: {folder}", path=folder
                )
            if not attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise PlatformError(f"Destination is not a folder: {folder}", path=folder)
            _require_exact_path(handle, folder)
        except BaseException:
            kernel32.CloseHandle(handle)
            raise
        self._folder, self._folder_path = handle, folder

    def rename(self, dst: Path) -> None:
        """Renames the held file into the held folder. Never replaces an existing name."""
        dst = Path(dst)
        if self._folder is None or os.path.normcase(dst.parent) != os.path.normcase(
            self._folder_path or ""
        ):
            self.bind_destination(dst.parent)
        name = dst.name.encode("utf-16-le")

        class FILE_RENAME_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("ReplaceIfExists", ctypes.c_ubyte),
                ("RootDirectory", wintypes.HANDLE),
                ("FileNameLength", wintypes.ULONG),
                ("FileName", wintypes.WCHAR * (len(name) // 2 + 1)),
            ]

        request = FILE_RENAME_INFORMATION(0, self._folder, len(name), dst.name)
        io_status = IO_STATUS_BLOCK()
        status = ntdll.NtSetInformationFile(
            self._source,
            ctypes.byref(io_status),
            ctypes.byref(request),
            ctypes.sizeof(request),
            _FILE_RENAME_INFORMATION_CLASS,
        )
        if status < 0:
            raise _map_win32_error(
                ntdll.RtlNtStatusToDosError(status),
                path=dst,
                message_prefix=f"Atomic move failed ({self.src} -> {dst})",
            )

    def close(self) -> None:
        for attribute in ("_folder", "_source"):
            handle = getattr(self, attribute, None)
            if handle is not None:
                kernel32.CloseHandle(handle)
                setattr(self, attribute, None)


class Win32Platform:
    """Production implementation of Platform protocol using native Win32 APIs via ctypes."""

    def __init__(self) -> None:
        self._pinned: dict[str, Win32PinnedMove] = {}

    @contextlib.contextmanager
    def pin_move(self, src: Path) -> Iterator[Win32PinnedMove]:
        """Holds src open and verified; move_file_atomic(src, ...) then renames that handle."""
        pin = Win32PinnedMove(src)
        key = os.path.normcase(src)
        self._pinned[key] = pin
        try:
            yield pin
        finally:
            self._pinned.pop(key, None)
            pin.close()

    def path_exists(self, path: Path) -> bool:
        return os.path.lexists(path)

    def stat_file(self, path: Path) -> FileStat:
        try:
            st = os.lstat(path)
        except FileNotFoundError as exc:
            raise PlatformFileNotFoundError(f"File not found: {path}", path=path) from exc
        return FileStat(size=st.st_size, mtime=st.st_mtime, mtime_ns=st.st_mtime_ns)

    def make_dirs(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)

    def move_file_atomic(self, src: Path, dst: Path) -> None:
        """Atomic intra-volume move without replace (Invariant I2)."""
        if pin := self._pinned.get(os.path.normcase(src)):
            pin.rename(dst)
            return
        src_ext = _to_extended_path(src)
        dst_ext = _to_extended_path(dst)

        # MOVEFILE_WRITE_THROUGH = 0x8. Explicitly omits MOVEFILE_REPLACE_EXISTING
        success = kernel32.MoveFileExW(src_ext, dst_ext, MOVEFILE_WRITE_THROUGH)
        if not success:
            err = ctypes.get_last_error()
            raise _map_win32_error(
                err, path=dst, message_prefix=f"Atomic move failed ({src} -> {dst})"
            )

    def copy_file(self, src: Path, dst: Path, overwrite: bool = False) -> None:
        """Copies file content and metadata."""
        if not overwrite and dst.exists():
            raise AlreadyExistsError(f"Destination exists: {dst}", path=dst)
        shutil.copy2(src, dst)

    def delete_file(self, path: Path) -> None:
        """Deletes a file. Permitted ONLY for confirmed quarantine purges in kempt.core.tx.purge (Invariant I1)."""
        try:
            path.unlink()
        except FileNotFoundError as e:
            raise PlatformFileNotFoundError(f"File not found: {path}", path=path) from e
        except PermissionError as e:
            raise AccessDeniedError(f"Cannot delete file: {path} ({e})", path=path) from e

    def delete_empty_dir(self, path: Path) -> None:
        with contextlib.suppress(OSError):
            path.rmdir()

    def flush_file_buffers(self, path: Path) -> None:
        path_ext = _to_extended_path(path)
        h = kernel32.CreateFileW(
            path_ext,
            GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if h == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise _map_win32_error(err, path=path, message_prefix="Flush open failed")
        try:
            if not kernel32.FlushFileBuffers(h):
                err = ctypes.get_last_error()
                raise _map_win32_error(err, path=path, message_prefix="FlushFileBuffers failed")
        finally:
            kernel32.CloseHandle(h)

    def get_file_id(self, path: Path) -> FileId:
        path_ext = _to_extended_path(path)
        # DesiredAccess = 0 (metadata query only, non-blocking)
        h = kernel32.CreateFileW(
            path_ext,
            0,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        if h == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise _map_win32_error(err, path=path, message_prefix="Cannot open file for ID")
        try:
            info = BY_HANDLE_FILE_INFORMATION()
            if not kernel32.GetFileInformationByHandle(h, ctypes.byref(info)):
                err = ctypes.get_last_error()
                raise _map_win32_error(
                    err,
                    path=path,
                    message_prefix="GetFileInformationByHandle failed",
                )
            file_index = (info.nFileIndexHigh << 32) | info.nFileIndexLow
            return FileId(volume_serial=info.dwVolumeSerialNumber, file_index=file_index)
        finally:
            kernel32.CloseHandle(h)

    def get_volume_info(self, path: Path) -> VolumeInfo:
        drive_root = os.path.splitdrive(path.resolve())[0] + "\\"
        vol_name = ctypes.create_unicode_buffer(261)
        fs_name = ctypes.create_unicode_buffer(261)
        serial = wintypes.DWORD()
        max_len = wintypes.DWORD()
        flags = wintypes.DWORD()

        res = kernel32.GetVolumeInformationW(
            drive_root,
            vol_name,
            260,
            ctypes.byref(serial),
            ctypes.byref(max_len),
            ctypes.byref(flags),
            fs_name,
            260,
        )
        if not res:
            err = ctypes.get_last_error()
            raise _map_win32_error(err, path=path, message_prefix="GetVolumeInformationW failed")

        fs = fs_name.value.upper()
        return VolumeInfo(
            volume_name=vol_name.value,
            filesystem_name=fs,
            serial_number=serial.value,
            max_component_length=max_len.value,
            filesystem_flags=flags.value,
            supports_ads=(fs == "NTFS"),
            supports_file_ids=(fs == "NTFS"),
            supports_reparse_points=bool(flags.value & 0x0080) or (fs == "NTFS"),
        )

    def get_volume_serial(self, path: Path) -> int:
        return self.get_volume_info(path).serial_number

    def is_same_volume(self, p1: Path, p2: Path) -> bool:
        return self.get_volume_serial(p1) == self.get_volume_serial(p2)

    def get_disk_free_space(self, path: Path) -> DiskSpace:
        drive_root = os.path.splitdrive(path.resolve())[0] + "\\"
        free_caller = ctypes.c_uint64()
        total = ctypes.c_uint64()
        total_free = ctypes.c_uint64()
        res = kernel32.GetDiskFreeSpaceExW(
            drive_root,
            ctypes.byref(free_caller),
            ctypes.byref(total),
            ctypes.byref(total_free),
        )
        if not res:
            err = ctypes.get_last_error()
            raise _map_win32_error(err, path=path, message_prefix="GetDiskFreeSpaceExW failed")
        return DiskSpace(
            free_bytes=total_free.value,
            total_bytes=total.value,
            free_user_bytes=free_caller.value,
        )

    def is_cloud_placeholder(self, path: Path) -> bool:
        path_ext = _to_extended_path(path, resolve=False)
        attrs = kernel32.GetFileAttributesW(path_ext)
        if attrs == INVALID_FILE_ATTRIBUTES:
            return False
        cloud_mask = (
            FILE_ATTRIBUTE_OFFLINE
            | FILE_ATTRIBUTE_RECALL_ON_OPEN
            | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
        )
        return bool(attrs & cloud_mask)

    def is_reparse_point(self, path: Path) -> bool:
        """True for symlinks, junctions, mount points and cloud files.

        A missing path is not a reparse point. Any other failure to read the attributes
        raises, so callers deny the operation instead of assuming the path is safe.
        """
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return False
        return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)

    def is_file_locked(self, path: Path) -> bool:
        path_ext = _to_extended_path(path)
        h = kernel32.CreateFileW(
            path_ext,
            GENERIC_READ,
            0,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if h == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            return err in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION)
        kernel32.CloseHandle(h)
        return False

    def read_zone_identifier(self, path: Path) -> ZoneIdentifier | None:
        ads_path = Path(f"{path}:Zone.Identifier")
        try:
            with ads_path.open(encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except (FileNotFoundError, OSError):
            return None

        zone_id = 3
        host_url = ""
        referrer_url = ""

        m_zid = re.search(r"^ZoneId\s*=\s*(\d+)", content, re.MULTILINE | re.IGNORECASE)
        if m_zid:
            zone_id = int(m_zid.group(1))
        m_host = re.search(r"^HostUrl\s*=\s*(.+)", content, re.MULTILINE | re.IGNORECASE)
        if m_host:
            host_url = m_host.group(1).strip()
        m_ref = re.search(r"^ReferrerUrl\s*=\s*(.+)", content, re.MULTILINE | re.IGNORECASE)
        if m_ref:
            referrer_url = m_ref.group(1).strip()

        return ZoneIdentifier(zone_id=zone_id, host_url=host_url, referrer_url=referrer_url)

    def write_zone_identifier(self, path: Path, zone: ZoneIdentifier) -> None:
        ads_path = Path(f"{path}:Zone.Identifier")
        lines = ["[ZoneTransfer]", f"ZoneId={zone.zone_id}"]
        if zone.host_url:
            lines.append(f"HostUrl={zone.host_url}")
        if zone.referrer_url:
            lines.append(f"ReferrerUrl={zone.referrer_url}")
        content = "\r\n".join(lines) + "\r\n"
        with ads_path.open("w", encoding="utf-8") as f:
            f.write(content)

    def acquire_runner_mutex(
        self, name: str = r"Global\Kempt.Run", timeout_ms: int = 0
    ) -> MutexLock:
        h = kernel32.CreateMutexW(None, True, name)
        err = ctypes.get_last_error()
        # A different namespace cannot enforce the same single-writer invariant.
        if not h:
            raise MutexAcquisitionError(
                f"Failed to create mutex {name}: Win32 error {err}", win32_code=err
            )
        if err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(h)
            raise MutexAcquisitionError(
                f"Mutex '{name}' is already held by another running instance (Invariant I10)"
            )
        return Win32MutexLock(handle=h, name=name)

    def get_power_status(self) -> PowerStatus:
        s = SYSTEM_POWER_STATUS()
        if not kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            raise PlatformError("GetSystemPowerStatus failed", win32_code=ctypes.get_last_error())
        return PowerStatus(
            is_ac_online=(s.ACLineStatus == 1),
            battery_percent=s.BatteryLifePercent,
            has_battery=(s.BatteryFlag != 128 and s.BatteryFlag != 255),
            is_charging=bool(s.BatteryFlag & 8),
        )

    def get_idle_seconds(self) -> float:
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick_32 = kernel32.GetTickCount64() & 0xFFFFFFFF
        last_input_32 = lii.dwTime & 0xFFFFFFFF
        idle_ms = (tick_32 - last_input_32) & 0xFFFFFFFF
        return max(0.0, idle_ms / 1000.0)

    def is_fullscreen_active(self) -> bool:
        state = wintypes.DWORD()
        hr = shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if hr != 0:
            raise PlatformError(f"SHQueryUserNotificationState failed: HRESULT {hr}")
        # QUNS_BUSY=2, QUNS_RUNNING_D3D_FULL_SCREEN=3, QUNS_PRESENTATION_MODE=4
        # Deliberately excludes QUNS_APP=7 (normal UWP/Windows 11 foreground app).
        return state.value in (2, 3, 4)

    def set_background_priority(self, enable: bool = True) -> None:
        mode = PROCESS_MODE_BACKGROUND_BEGIN if enable else PROCESS_MODE_BACKGROUND_END
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), mode)
