"""Pure Python in-memory mock platform for CI, unit tests, and fault injection."""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kempt.platform.base import (
    AlreadyExistsError,
    CrossVolumeError,
    DiskFullError,
    DiskSpace,
    FileId,
    FileStat,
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


@dataclass
class FakeNode:
    """In-memory representation of a simulated file or directory."""

    path: Path
    is_dir: bool = False
    content: bytes = b""
    volume_serial: int = 0x11111111
    file_index: int = 1
    mtime_ns: int = field(default_factory=time.time_ns)
    ctime_ns: int = field(default_factory=time.time_ns)
    is_reparse_point: bool = False
    is_cloud_placeholder: bool = False
    is_locked: bool = False
    ads_streams: dict[str, str] = field(default_factory=dict)


class FakeMutexLock:
    def __init__(self, platform: FakePlatform, name: str) -> None:
        self.platform = platform
        self.name = name
        self._released = False

    def release(self) -> None:
        if not self._released:
            self.platform.held_mutexes.discard(self.name)
            self._released = True

    def __enter__(self) -> FakeMutexLock:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.release()


class FakePinnedMove:
    def __init__(self, platform: FakePlatform) -> None:
        self.platform = platform

    def bind_destination(self, folder: Path) -> None:
        self.platform._require_no_links(Path(folder))


class FakePlatform:
    """Pure Python, in-memory implementation of Platform for CI, testing, and fault injection."""

    def __init__(self) -> None:
        self.nodes: dict[str, FakeNode] = {}
        self.volumes: dict[str, VolumeInfo] = {
            "C:": VolumeInfo(
                volume_name="System",
                filesystem_name="NTFS",
                serial_number=0x11111111,
                max_component_length=255,
                filesystem_flags=0x3E72EFF,
                supports_ads=True,
                supports_file_ids=True,
                supports_reparse_points=True,
            ),
            "D:": VolumeInfo(
                volume_name="Data",
                filesystem_name="NTFS",
                serial_number=0x22222222,
                max_component_length=255,
                filesystem_flags=0x3E72EFF,
                supports_ads=True,
                supports_file_ids=True,
                supports_reparse_points=True,
            ),
            "E:": VolumeInfo(
                volume_name="Flash",
                filesystem_name="FAT32",
                serial_number=0x33333333,
                max_component_length=255,
                filesystem_flags=0x0,
                supports_ads=False,
                supports_file_ids=False,
                supports_reparse_points=False,
            ),
        }
        self.next_file_index = 1000
        self.held_mutexes: set[str] = set()

        # Simulated Environment State
        self.simulated_power = PowerStatus(
            is_ac_online=True,
            battery_percent=100,
            has_battery=False,
            is_charging=False,
        )
        self.simulated_idle_seconds = 600.0
        self.simulated_fullscreen = False
        self.simulated_background_priority = False
        self.simulated_free_bytes: dict[int, int] = {
            0x11111111: 100 * 1024 * 1024 * 1024,  # 100 GB
            0x22222222: 500 * 1024 * 1024 * 1024,  # 500 GB
            0x33333333: 4 * 1024 * 1024 * 1024,  # 4 GB
        }

        # Fault Injection Hooks: map operation name to callback
        self.fault_hooks: dict[str, Callable[[Any], None]] = {}

    def _normalize_key(self, path: Path | str) -> str:
        return str(path).replace("/", "\\").lower()

    def _get_drive(self, path: Path | str) -> str:
        p_str = str(path).replace("/", "\\")
        if len(p_str) >= 2 and p_str[1] == ":":
            return p_str[:2].upper()
        return "C:"

    def _get_volume_for_path(self, path: Path | str) -> VolumeInfo:
        drive = self._get_drive(path)
        return self.volumes.get(drive, self.volumes["C:"])

    # --- Test Helper Methods ---
    def add_file(
        self,
        path: Path | str,
        content: bytes = b"",
        is_locked: bool = False,
        is_cloud: bool = False,
        is_reparse: bool = False,
        zone_id: int | None = None,
    ) -> FakeNode:
        """Helper to stage files in mock filesystem."""
        p = Path(path)
        vol = self._get_volume_for_path(p)
        self.next_file_index += 1
        node = FakeNode(
            path=p,
            is_dir=False,
            content=content,
            volume_serial=vol.serial_number,
            file_index=self.next_file_index,
            is_locked=is_locked,
            is_cloud_placeholder=is_cloud,
            is_reparse_point=is_reparse,
        )
        if zone_id is not None:
            node.ads_streams["Zone.Identifier"] = f"[ZoneTransfer]\r\nZoneId={zone_id}\r\n"
        self.nodes[self._normalize_key(p)] = node
        return node

    # --- Platform Protocol Implementation ---
    @contextlib.contextmanager
    def pin_move(self, src: Path) -> Iterator[FakePinnedMove]:
        """Same checks as the Win32 pin: an ordinary, local, existing file behind no link."""
        node = self.nodes.get(self._normalize_key(src))
        if node is None:
            raise PlatformFileNotFoundError(f"File not found: {src}", path=Path(src))
        if node.is_dir:
            raise PlatformError(f"Source is a folder, not a file: {src}", path=Path(src))
        self._require_no_links(Path(src))
        yield FakePinnedMove(self)

    def _require_no_links(self, path: Path) -> None:
        for component in (path, *path.parents):
            if self.is_reparse_point(component):
                raise ReparsePointError(f"Invariant I11: link in path: {component}", path=component)

    def path_exists(self, path: Path) -> bool:
        key = self._normalize_key(path)
        return key in self.nodes or any(k.startswith(key + "\\") for k in self.nodes)

    def stat_file(self, path: Path) -> FileStat:
        node = self.nodes.get(self._normalize_key(path))
        if node is None or node.is_dir:
            raise PlatformFileNotFoundError(f"File not found: {path}", path=path)
        return FileStat(size=len(node.content), mtime=node.mtime_ns / 1e9, mtime_ns=node.mtime_ns)

    def make_dirs(self, path: Path) -> None:
        """Directories are implicit in the in-memory filesystem."""

    def move_file_atomic(self, src: Path, dst: Path) -> None:
        if "move_file_atomic" in self.fault_hooks:
            self.fault_hooks["move_file_atomic"]((src, dst))

        src_key = self._normalize_key(src)
        dst_key = self._normalize_key(dst)

        if src_key not in self.nodes:
            raise PlatformFileNotFoundError(f"Source file not found: {src}", path=src)
        node = self.nodes[src_key]
        if node.is_locked:
            raise SharingViolationError(f"File is locked: {src}", path=src)
        if dst_key in self.nodes:
            raise AlreadyExistsError(f"Destination exists: {dst}", path=dst)

        src_vol = self.get_volume_serial(src)
        dst_vol = self.get_volume_serial(dst)
        if src_vol != dst_vol:
            raise CrossVolumeError(
                f"Cannot atomically move across volumes ({src_vol:#x} != {dst_vol:#x})",
                path=dst,
            )

        # Like MoveFileExW within a volume: the file keeps its id, content and mtime.
        del self.nodes[src_key]
        node.path = dst
        self.nodes[dst_key] = node

    def copy_file(self, src: Path, dst: Path, overwrite: bool = False) -> None:
        src_key = self._normalize_key(src)
        dst_key = self._normalize_key(dst)
        if src_key not in self.nodes:
            raise PlatformFileNotFoundError(f"Source not found: {src}", path=src)
        if not overwrite and dst_key in self.nodes:
            raise AlreadyExistsError(f"Destination exists: {dst}", path=dst)

        src_node = self.nodes[src_key]
        vol = self._get_volume_for_path(dst)
        free = self.simulated_free_bytes.get(vol.serial_number, 10**9)
        if len(src_node.content) > free:
            raise DiskFullError(f"Target volume out of space on {dst}", path=dst)

        self.next_file_index += 1
        new_node = FakeNode(
            path=dst,
            is_dir=False,
            content=bytes(src_node.content),
            volume_serial=vol.serial_number,
            file_index=self.next_file_index,
            ads_streams=dict(src_node.ads_streams),
        )
        self.nodes[dst_key] = new_node

    def delete_file(self, path: Path) -> None:
        """Deletes a file. Permitted ONLY for confirmed quarantine purges in kempt.core.tx.purge (Invariant I1)."""
        k = self._normalize_key(path)
        if k not in self.nodes:
            raise PlatformFileNotFoundError(f"File not found: {path}", path=path)
        node = self.nodes[k]
        if node.is_locked:
            raise SharingViolationError(f"File is locked: {path}", path=path)
        del self.nodes[k]

    def delete_empty_dir(self, path: Path) -> None:
        k = self._normalize_key(path)
        if k in self.nodes and self.nodes[k].is_dir:
            del self.nodes[k]

    def flush_file_buffers(self, path: Path) -> None:
        k = self._normalize_key(path)
        if k not in self.nodes:
            raise PlatformFileNotFoundError(f"File not found: {path}", path=path)

    def get_file_id(self, path: Path) -> FileId:
        k = self._normalize_key(path)
        if k not in self.nodes:
            raise PlatformFileNotFoundError(f"File not found: {path}", path=path)
        node = self.nodes[k]
        return FileId(volume_serial=node.volume_serial, file_index=node.file_index)

    def get_volume_info(self, path: Path) -> VolumeInfo:
        return self._get_volume_for_path(path)

    def get_volume_serial(self, path: Path) -> int:
        return self._get_volume_for_path(path).serial_number

    def is_same_volume(self, p1: Path, p2: Path) -> bool:
        return self.get_volume_serial(p1) == self.get_volume_serial(p2)

    def get_disk_free_space(self, path: Path) -> DiskSpace:
        vol = self._get_volume_for_path(path)
        free = self.simulated_free_bytes.get(vol.serial_number, 50 * 1024 * 1024 * 1024)
        total = 500 * 1024 * 1024 * 1024
        return DiskSpace(free_bytes=free, total_bytes=total, free_user_bytes=free)

    def is_cloud_placeholder(self, path: Path) -> bool:
        k = self._normalize_key(path)
        node = self.nodes.get(k)
        return node.is_cloud_placeholder if node else False

    def is_reparse_point(self, path: Path) -> bool:
        k = self._normalize_key(path)
        node = self.nodes.get(k)
        return node.is_reparse_point if node else False

    def is_file_locked(self, path: Path) -> bool:
        k = self._normalize_key(path)
        node = self.nodes.get(k)
        return node.is_locked if node else False

    def read_zone_identifier(self, path: Path) -> ZoneIdentifier | None:
        k = self._normalize_key(path)
        node = self.nodes.get(k)
        if not node or "Zone.Identifier" not in node.ads_streams:
            return None
        content = node.ads_streams["Zone.Identifier"]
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
        k = self._normalize_key(path)
        if k not in self.nodes:
            raise PlatformFileNotFoundError(f"File not found: {path}", path=path)
        node = self.nodes[k]
        lines = ["[ZoneTransfer]", f"ZoneId={zone.zone_id}"]
        if zone.host_url:
            lines.append(f"HostUrl={zone.host_url}")
        if zone.referrer_url:
            lines.append(f"ReferrerUrl={zone.referrer_url}")
        node.ads_streams["Zone.Identifier"] = "\r\n".join(lines) + "\r\n"

    def acquire_runner_mutex(
        self, name: str = r"Global\Kempt.Run", timeout_ms: int = 0
    ) -> MutexLock:
        if name in self.held_mutexes:
            raise MutexAcquisitionError(f"Mutex '{name}' already held (Invariant I10)")
        self.held_mutexes.add(name)
        return FakeMutexLock(self, name)

    def get_power_status(self) -> PowerStatus:
        return self.simulated_power

    def get_idle_seconds(self) -> float:
        return self.simulated_idle_seconds

    def is_fullscreen_active(self) -> bool:
        return self.simulated_fullscreen

    def set_background_priority(self, enable: bool = True) -> None:
        self.simulated_background_priority = enable
