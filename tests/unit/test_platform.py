"""Unit tests for Platform protocol, FakePlatform, and Win32Platform."""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path

import pytest

from kempt.platform.base import (
    AlreadyExistsError,
    CrossVolumeError,
    DiskFullError,
    MutexAcquisitionError,
    PlatformFileNotFoundError,
    SharingViolationError,
    ZoneIdentifier,
)
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_fake_platform_atomic_move() -> None:
    plat = FakePlatform()
    src = Path("C:\\folder\\file1.txt")
    dst = Path("C:\\folder\\file2.txt")

    plat.add_file(src, content=b"hello kempt")
    fid_before = plat.get_file_id(src)

    # 1. Successful intra-volume move
    plat.move_file_atomic(src, dst)

    fid_after = plat.get_file_id(dst)
    assert fid_after == fid_before  # Invariant: file ID preserved across move

    with pytest.raises(PlatformFileNotFoundError):
        plat.get_file_id(src)

    # 2. Invariant I2: Overwrite forbidden (AlreadyExistsError)
    plat.add_file(src, content=b"another file")
    with pytest.raises(AlreadyExistsError):
        plat.move_file_atomic(src, dst)

    # 3. Invariant I12: Locked file cannot be moved
    locked_src = Path("C:\\folder\\locked.txt")
    plat.add_file(locked_src, content=b"locked", is_locked=True)
    with pytest.raises(SharingViolationError):
        plat.move_file_atomic(locked_src, Path("C:\\folder\\unlocked.txt"))

    # 4. Cross-volume move rejected in atomic move
    cross_dst = Path("D:\\folder\\file_on_d.txt")
    with pytest.raises(CrossVolumeError):
        plat.move_file_atomic(src, cross_dst)


@pytest.mark.unit
def test_fake_platform_zone_identifier() -> None:
    plat = FakePlatform()
    p = Path("C:\\downloads\\archive.zip")
    plat.add_file(p, content=b"zipdata")

    # Read absent ADS
    assert plat.read_zone_identifier(p) is None

    # Write and read ADS
    zid = ZoneIdentifier(
        zone_id=3,
        host_url="https://github.com/release.zip",
        referrer_url="https://google.com",
    )
    plat.write_zone_identifier(p, zid)

    res = plat.read_zone_identifier(p)
    assert res is not None
    assert res.zone_id == 3
    assert res.host_url == "https://github.com/release.zip"
    assert res.referrer_url == "https://google.com"


@pytest.mark.unit
def test_fake_platform_mutex_acquisition() -> None:
    plat = FakePlatform()
    mutex_name = r"Global\Kempt.Run"

    # First acquisition succeeds
    lock1 = plat.acquire_runner_mutex(mutex_name)

    # Second acquisition fails (Invariant I10)
    with pytest.raises(MutexAcquisitionError, match="already held"):
        plat.acquire_runner_mutex(mutex_name)

    # Release allows re-acquisition
    lock1.release()
    lock2 = plat.acquire_runner_mutex(mutex_name)
    lock2.release()


@pytest.mark.unit
def test_fake_platform_fault_injection() -> None:
    plat = FakePlatform()
    src = Path("C:\\f1.txt")
    dst = Path("C:\\f2.txt")
    plat.add_file(src, content=b"data")

    def fail_hook(args: object) -> None:
        raise OSError("Injected power cut simulation")

    plat.fault_hooks["move_file_atomic"] = fail_hook

    with pytest.raises(OSError, match="Injected power cut"):
        plat.move_file_atomic(src, dst)


@pytest.mark.unit
def test_fake_platform_disk_full_copy() -> None:
    plat = FakePlatform()
    src = Path("C:\\large.iso")
    dst = Path("E:\\backup.iso")
    plat.add_file(src, content=b"x" * 1024)

    # Set free bytes to 512 bytes on volume E:
    plat.simulated_free_bytes[0x33333333] = 512

    with pytest.raises(DiskFullError):
        plat.copy_file(src, dst)


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "win32", reason="Win32 tests run only on Windows")
def test_win32_platform_live() -> None:
    from kempt.platform.win32 import Win32Platform, _to_extended_path

    plat = Win32Platform()

    # Test long path prefix
    ext_path = _to_extended_path(r"C:\test\sample.txt")
    assert ext_path.startswith("\\\\?\\")

    # Test with live temporary files
    with (
        tempfile.NamedTemporaryFile(delete=False) as tf1,
        tempfile.NamedTemporaryFile(delete=False) as tf2,
    ):
        t1 = Path(tf1.name)
        t2 = Path(tf2.name)

    try:
        # File ID query
        fid = plat.get_file_id(t1)
        assert fid.volume_serial != 0
        assert fid.file_index != 0

        # Volume Info query
        vinfo = plat.get_volume_info(t1)
        assert vinfo.serial_number == fid.volume_serial

        # Invariant I2: Atomic move to existing file MUST fail with AlreadyExistsError
        with pytest.raises(AlreadyExistsError):
            plat.move_file_atomic(t1, t2)

        # Move to non-existing file succeeds
        t3 = t1.parent / f"fm_test_move_{os.getpid()}.tmp"
        if t3.exists():
            t3.unlink()
        try:
            plat.move_file_atomic(t1, t3)
            assert t3.exists()
            assert not t1.exists()
        finally:
            if t3.exists():
                with contextlib.suppress(OSError):
                    t3.unlink()

        # Mutex probe
        test_mutex = r"Local\Kempt_Unit_Test_Probe"
        lock = plat.acquire_runner_mutex(test_mutex)
        with pytest.raises(MutexAcquisitionError):
            plat.acquire_runner_mutex(test_mutex)
        lock.release()

        # System state queries
        pwr = plat.get_power_status()
        assert isinstance(pwr.is_ac_online, bool)
        idle = plat.get_idle_seconds()
        assert idle >= 0.0

    finally:
        for p in (t1, t2):
            if p.exists():
                with contextlib.suppress(OSError):
                    p.unlink()


def test_fake_move_keeps_mtime_and_file_id_like_a_real_rename() -> None:
    from kempt.platform.fake import FakePlatform

    platform = FakePlatform()
    node = platform.add_file("C:/a/file.txt", b"x")
    before_mtime, before_id = node.mtime_ns, platform.get_file_id(Path("C:/a/file.txt"))
    platform.move_file_atomic(Path("C:/a/file.txt"), Path("C:/b/file.txt"))
    assert platform.nodes["c:\\b\\file.txt"].mtime_ns == before_mtime
    assert platform.get_file_id(Path("C:/b/file.txt")) == before_id
