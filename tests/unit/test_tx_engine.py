"""Unit tests for TransactionEngine: intra-volume atomic rename, 6-state cross-volume moves, and invariants."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.db import open_journal
from kempt.core.models.records import RunMode
from kempt.core.tx.engine import (
    DestinationExistsError,
    InsufficientSpaceError,
    JournalUpdateError,
    TransactionEngine,
    VerificationError,
)
from kempt.core.tx.recovery import CrashRecoveryEngine
from kempt.core.utils.hashing import hash_bytes_blake3
from kempt.platform.base import (
    CloudPlaceholderError,
    ReparsePointError,
    SharingViolationError,
)
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_intra_volume_atomic_move_success(tmp_path: Path) -> None:
    """Verifies successful intra-volume atomic rename on filesystem."""
    db_file = tmp_path / "journal.db"
    conn = open_journal(db_path=db_file)

    try:
        engine = TransactionEngine(repository=conn)
        run = engine.begin_run(job_name="intra_success", mode=RunMode.MANUAL)
        tx = engine.begin_transaction(run.run_id)

        src_file = tmp_path / "source.txt"
        src_file.write_text("Hello Intra-Volume!", encoding="utf-8")
        dst_file = tmp_path / "dest" / "moved.txt"

        op = engine.execute_move(src_file, dst_file, tx_id=tx.tx_id, run_id=run.run_id)

        assert op.state == "COMMITTED"
        assert not op.is_cross_volume
        assert dst_file.exists()
        assert not src_file.exists()
        assert dst_file.read_text(encoding="utf-8") == "Hello Intra-Volume!"

        engine.commit_transaction(tx.tx_id)
        engine.finish_run(run.run_id)
    finally:
        conn.close()


def test_journal_failure_after_move_remains_recoverable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with open_journal(tmp_path / "journal.db") as conn:
        engine = TransactionEngine(repository=conn)
        run = engine.begin_run(job_name="journal-failure")
        tx = engine.begin_transaction(run.run_id)
        src, dst = tmp_path / "source.txt", tmp_path / "target.txt"
        src.write_text("recoverable", encoding="utf-8")
        update = engine.repository.update_operation_state
        failed = False

        def fail_once(op_id: str, state: object, **kwargs: object) -> None:
            nonlocal failed
            if state == "COMMITTED" and not failed:
                failed = True
                raise OSError("journal temporarily unavailable")
            update(op_id, state, **kwargs)

        monkeypatch.setattr(engine.repository, "update_operation_state", fail_once)
        with pytest.raises(JournalUpdateError):
            engine.execute_move(src, dst, tx_id=tx.tx_id, run_id=run.run_id)
        assert dst.read_text(encoding="utf-8") == "recoverable" and not src.exists()
        assert conn.fetchone("SELECT state FROM operations WHERE tx_id = ?", (tx.tx_id,))[0] == "PREPARED"
        recovery = CrashRecoveryEngine(repository=conn)
        assert recovery.recover().rolled_forward == 1
        assert conn.fetchone("SELECT state FROM operations WHERE tx_id = ?", (tx.tx_id,))[0] == "COMMITTED"
        engine.finish_run(run.run_id, status="aborted")


@pytest.mark.unit
def test_intra_volume_destination_exists_rejected(tmp_path: Path) -> None:
    """Invariant I2: Move aborts if destination already exists, leaving both files intact."""
    db_file = tmp_path / "journal.db"
    with open_journal(db_path=db_file) as conn:
        engine = TransactionEngine(repository=conn)
        run = engine.begin_run(job_name="intra_collision")
        try:
            tx = engine.begin_transaction(run.run_id)

            src_file = tmp_path / "src.txt"
            src_file.write_text("Source Data", encoding="utf-8")
            dst_file = tmp_path / "dst.txt"
            dst_file.write_text("Existing Destination Data", encoding="utf-8")

            with pytest.raises(DestinationExistsError, match="Destination already exists"):
                engine.execute_move(src_file, dst_file, tx_id=tx.tx_id, run_id=run.run_id)

            # Source and destination must remain completely untouched
            assert src_file.exists()
            assert src_file.read_text(encoding="utf-8") == "Source Data"
            assert dst_file.exists()
            assert dst_file.read_text(encoding="utf-8") == "Existing Destination Data"

            # Operation record in DB must be ABORTED
            ops = conn.fetchall("SELECT state FROM operations WHERE tx_id = ?", (tx.tx_id,))
            assert len(ops) == 1
            assert ops[0][0] == "ABORTED"

            engine.abort_transaction(tx.tx_id)
        finally:
            engine.finish_run(run.run_id, status="aborted")


@pytest.mark.unit
def test_intra_volume_reparse_point_omitted(tmp_path: Path) -> None:
    """Invariant I11: Reparse points / symlinks are rejected without mutating."""
    platform = FakePlatform()
    platform.add_file("C:/fake/symlink.txt", b"data", is_reparse=True)

    engine = TransactionEngine(platform_inst=platform)
    run = engine.begin_run(job_name="reparse_test")
    tx = engine.begin_transaction(run.run_id)

    with pytest.raises(ReparsePointError):
        engine.execute_move("C:/fake/symlink.txt", "C:/fake/dst.txt", tx_id=tx.tx_id, run_id=run.run_id)

    engine.finish_run(run.run_id)


@pytest.mark.unit
def test_intra_volume_locked_file_rejected(tmp_path: Path) -> None:
    """Invariant I12: In-use/locked files are rejected."""
    platform = FakePlatform()
    platform.add_file("C:/fake/locked.txt", b"data", is_locked=True)

    engine = TransactionEngine(platform_inst=platform)
    run = engine.begin_run(job_name="locked_test")
    tx = engine.begin_transaction(run.run_id)

    with pytest.raises(SharingViolationError):
        engine.execute_move("C:/fake/locked.txt", "C:/fake/dst.txt", tx_id=tx.tx_id, run_id=run.run_id)

    engine.finish_run(run.run_id)


@pytest.mark.unit
def test_intra_volume_cloud_placeholder_rejected(tmp_path: Path) -> None:
    """Invariant I12: Cloud placeholders are rejected."""
    platform = FakePlatform()
    platform.add_file("C:/fake/cloud.txt", b"data", is_cloud=True)

    engine = TransactionEngine(platform_inst=platform)
    run = engine.begin_run(job_name="cloud_test")
    tx = engine.begin_transaction(run.run_id)

    with pytest.raises(CloudPlaceholderError):
        engine.execute_move("C:/fake/cloud.txt", "C:/fake/dst.txt", tx_id=tx.tx_id, run_id=run.run_id)

    engine.finish_run(run.run_id)


@pytest.mark.unit
def test_cross_volume_6_state_protocol_success() -> None:
    """Verifies complete 6-state progression across simulated volumes (C: -> D:)."""
    platform = FakePlatform()
    content = b"Cross Volume Data Payload for Verification"
    platform.add_file("C:/data/report.pdf", content, zone_id=3)

    # Use InMemoryJournalRepository for pure mock tests
    engine = TransactionEngine(platform_inst=platform)

    run = engine.begin_run(job_name="cross_vol_job")
    tx = engine.begin_transaction(run.run_id)

    op = engine.execute_move("C:/data/report.pdf", "D:/archive/report.pdf", tx_id=tx.tx_id, run_id=run.run_id)

    assert op.state == "COMMITTED"
    assert op.is_cross_volume
    assert op.hash_blake3 == hash_bytes_blake3(content)

    # Destination on D: must exist with exact content
    dst_k = platform._normalize_key(Path("D:/archive/report.pdf"))
    assert dst_k in platform.nodes
    assert platform.nodes[dst_k].content == content

    # Source on C: must no longer exist at original path
    src_k = platform._normalize_key(Path("C:/data/report.pdf"))
    assert src_k not in platform.nodes

    # Quarantine on C: must contain the isolated source file
    q_dir = Path("C:/data/.kempt_quarantine") / run.run_id
    q_file = q_dir / f"{op.op_id}_report.pdf"
    q_k = platform._normalize_key(q_file)
    assert q_k in platform.nodes
    assert platform.nodes[q_k].content == content

    # Alternate Data Stream (:Zone.Identifier) must be preserved
    assert "Zone.Identifier" in platform.nodes[dst_k].ads_streams

    engine.commit_transaction(tx.tx_id)
    engine.finish_run(run.run_id)


@pytest.mark.unit
def test_cross_volume_insufficient_space_rejected() -> None:
    """Verifies cross-volume move aborts before copying if disk space is insufficient."""
    platform = FakePlatform()
    large_content = b"X" * (1024 * 1024)
    platform.add_file("C:/large.bin", large_content)

    # Set free space on D: volume to very low
    vol_d_serial = platform.volumes["D:"].serial_number
    platform.simulated_free_bytes[vol_d_serial] = 1000  # Only 1000 bytes free

    engine = TransactionEngine(platform_inst=platform)
    run = engine.begin_run(job_name="space_test")
    tx = engine.begin_transaction(run.run_id)

    with pytest.raises(InsufficientSpaceError):
        engine.execute_move("C:/large.bin", "D:/large.bin", tx_id=tx.tx_id, run_id=run.run_id)

    # Source file remains intact
    assert "c:\\large.bin" in platform.nodes
    engine.finish_run(run.run_id)


@pytest.mark.unit
def test_cross_volume_verification_failure_cleans_staging(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulates checksum mismatch during verification: cleans staging and aborts."""
    platform = FakePlatform()
    content = b"Original Content"
    platform.add_file("C:/docs/file.txt", content)

    engine = TransactionEngine(platform_inst=platform)
    run = engine.begin_run(job_name="corrupt_test")
    tx = engine.begin_transaction(run.run_id)

    # Force hash computation of staging to return a mismatched hash
    original_compute = engine._compute_hash
    def corrupted_hash(path: Path) -> str:
        if "staging" in str(path):
            return "corrupted_hash_mismatch"
        return original_compute(path)

    monkeypatch.setattr(engine, "_compute_hash", corrupted_hash)

    with pytest.raises(VerificationError, match="BLAKE3 checksum mismatch"):
        engine.execute_move("C:/docs/file.txt", "D:/docs/file.txt", tx_id=tx.tx_id, run_id=run.run_id)

    # Staging must have been cleaned up
    staging_keys = [k for k in platform.nodes if "staging" in k]
    assert len(staging_keys) == 0

    # Destination was NOT published
    assert "d:\\docs\\file.txt" not in platform.nodes

    # Source is intact
    assert "c:\\docs\\file.txt" in platform.nodes

    engine.finish_run(run.run_id)


@pytest.mark.unit
def test_stream_copy_with_hash_hashes_source_content(tmp_path: Path) -> None:
    """Item 1 Regression: _stream_copy_with_hash hashes source bytes during streaming write."""
    src = tmp_path / "source_stream.bin"
    dst = tmp_path / "dst_stream.bin"

    data = b"Streaming Verification Payload for Defect 1 Regression" * 1000
    src.write_bytes(data)

    engine = TransactionEngine()
    computed_hash, total_bytes = engine._stream_copy_with_hash(src, dst)

    assert total_bytes == len(data)
    assert dst.exists()
    assert dst.read_bytes() == data

    # Verify that computed_hash matches source content digest
    assert computed_hash == hash_bytes_blake3(data)


@pytest.mark.unit
def test_cross_volume_staging_no_collision_for_identical_filenames() -> None:
    """Item 3 Regression: Two operations moving identically-named files in same run use unique op_id staging."""
    platform = FakePlatform()
    content1 = b"Data from DirA"
    content2 = b"Data from DirB"

    platform.add_file("C:/dirA/data.csv", content1)
    platform.add_file("C:/dirB/data.csv", content2)

    engine = TransactionEngine(platform_inst=platform)
    run = engine.begin_run(job_name="batch_same_name")
    tx = engine.begin_transaction(run.run_id)

    op1 = engine.execute_move("C:/dirA/data.csv", "D:/archive/data_1.csv", tx_id=tx.tx_id, run_id=run.run_id)
    op2 = engine.execute_move("C:/dirB/data.csv", "D:/archive/data_2.csv", tx_id=tx.tx_id, run_id=run.run_id)

    assert op1.staging_path is not None
    assert op2.staging_path is not None
    assert op1.staging_path != op2.staging_path
    assert op1.op_id in op1.staging_path
    assert op2.op_id in op2.staging_path

    assert "d:\\archive\\data_1.csv" in platform.nodes
    assert "d:\\archive\\data_2.csv" in platform.nodes
    assert platform.nodes["d:\\archive\\data_1.csv"].content == content1
    assert platform.nodes["d:\\archive\\data_2.csv"].content == content2

    engine.finish_run(run.run_id)
