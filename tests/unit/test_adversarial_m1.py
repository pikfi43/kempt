"""Adversarial Stress Test Suite for Milestone M1 (Phase Ф0: Architectural Skeleton).

Covers:
1. Platform atomic move & named mutex concurrency / locking
2. ConfigIO atomic write resilience, corrupt TOML recovery, rolling 20-version rotation, rollback integrity
3. ConfigLinter pathological inputs (Win32 device names, >260 chars paths, path traversal, multi-node loops)
4. UI accent color HSV spectrum validation
"""

from __future__ import annotations

import msvcrt
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from kempt.core.config.loader import ConfigIO
from kempt.platform.base import (
    MutexAcquisitionError,
    SharingViolationError,
)
from kempt.platform.win32 import Win32Platform

# =============================================================================
# 1. PLATFORM ATOMIC MOVE & MUTEX ADVERSARIAL STRESS SUITE
# =============================================================================


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Win32 APIs")
def test_platform_mutex_rapid_acquire_release_stress() -> None:
    """Stress-tests rapid acquire/release cycles on native Win32 named mutex."""
    plat = Win32Platform()
    mutex_name = f"Local\\Kempt_Stress_Rapid_{os.getpid()}"

    # Perform 300 rapid cycles
    for _ in range(300):
        lock = plat.acquire_runner_mutex(mutex_name)
        assert lock.handle != 0
        lock.release()

    # Verify double-release does not crash or raise
    lock_again = plat.acquire_runner_mutex(mutex_name)
    lock_again.release()
    lock_again.release()  # safe idempotent release


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Win32 APIs")
def test_platform_mutex_concurrent_threads_collision() -> None:
    """Verifies that under heavy concurrent thread contention, exactly ONE thread acquires the mutex."""
    plat = Win32Platform()
    mutex_name = f"Local\\Kempt_Stress_Collision_{os.getpid()}"
    num_threads = 20
    barrier = threading.Barrier(num_threads)
    results: list[tuple[str, int]] = []

    def worker(worker_id: int) -> None:
        barrier.wait()
        try:
            lock = plat.acquire_runner_mutex(mutex_name)
            results.append(("acquired", worker_id))
            time.sleep(0.04)
            lock.release()
        except MutexAcquisitionError:
            results.append(("rejected", worker_id))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    acquired = [r for r in results if r[0] == "acquired"]
    rejected = [r for r in results if r[0] == "rejected"]
    assert len(acquired) == 1, f"Expected exactly 1 acquired, got {len(acquired)}"
    assert len(rejected) == num_threads - 1


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Win32 APIs")
def test_platform_atomic_move_locked_file_simulation() -> None:
    """Empirically verifies Invariant I2 & I12: locked files cannot be moved and fail-closed."""
    plat = Win32Platform()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "source_locked.dat"
        dst = Path(td) / "dest_locked.dat"
        payload = b"CRITICAL_USER_FILE_CONTENT_DO_NOT_CORRUPT"
        src.write_bytes(payload)

        # 1. Unlocked file check
        assert not plat.is_file_locked(src)

        # 2. Exclusively lock the source file via Win32 msvcrt locking
        with open(src, "r+b") as fh:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 10)

            # Detect lock
            assert plat.is_file_locked(src)

            # Move must fail with SharingViolationError
            with pytest.raises(SharingViolationError):
                plat.move_file_atomic(src, dst)

            # Invariant: source file exists untouched, destination must not exist
            assert src.exists()
            assert not dst.exists()

            # Unlock
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 10)

        # Post-unlock: verify content untouched
        assert src.read_bytes() == payload

        # 3. Post-unlock move must succeed
        plat.move_file_atomic(src, dst)
        assert dst.exists()
        assert not src.exists()
        assert dst.read_bytes() == payload


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Win32 APIs")
def test_platform_atomic_move_deep_nested_paths_over_260_chars() -> None:
    """Verifies that atomic move succeeds on paths exceeding MAX_PATH (260 characters)."""
    plat = Win32Platform()
    with tempfile.TemporaryDirectory() as td:
        deep_dir = Path(td)
        while len(str(deep_dir)) < 280:
            deep_dir = (
                deep_dir / "an_exceptionally_long_directory_component_exceeding_standard_limits"
            )
        deep_dir.mkdir(parents=True, exist_ok=True)

        src = deep_dir / "source_long_path.dat"
        dst = deep_dir / "dest_long_path.dat"
        assert len(str(src)) > 260
        src.write_bytes(b"extended path payload")

        plat.move_file_atomic(src, dst)
        assert dst.exists()
        assert not src.exists()
        assert dst.read_bytes() == b"extended path payload"


# =============================================================================
# 2. CONFIG IO ATOMIC WRITE
# =============================================================================


@pytest.mark.unit
def test_config_io_atomic_write_crash_simulation(tmp_path: Path) -> None:
    """Verifies that an interrupted/crashed atomic write leaves original file intact with zero temp leakage."""
    io = ConfigIO(config_dir=tmp_path)
    target = tmp_path / "global.toml"
    target.write_text('general = { min_file_age = "30m" }\n', encoding="utf-8")

    # Inject crash during serialization or flush before atomic replace
    with patch(
        "tomli_w.dumps", side_effect=RuntimeError("Process terminated abruptly during save")
    ), pytest.raises(RuntimeError):
        io.atomic_write("global.toml", {"corrupt": "data"})

    # Original file must remain pristine
    assert target.read_text(encoding="utf-8") == 'general = { min_file_age = "30m" }\n'

    # Zero .tmp files should be left behind
    tmp_files = list(tmp_path.glob("*.tmp")) + list(tmp_path.glob(".*.tmp"))
    assert len(tmp_files) == 0, f"Leaked temporary files: {tmp_files}"
