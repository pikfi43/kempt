"""Unit tests for TransactionEngine: intra-volume atomic rename, refusal of cross-volume moves, and invariants."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kempt.core.db import open_journal
from kempt.core.models.records import RunMode
from kempt.core.tx.engine import TransactionEngine
from kempt.core.tx.errors import (
    CrossVolumeMoveError,
    DestinationExistsError,
    JournalUpdateError,
    JournalWriteError,
)
from kempt.core.tx.recovery import CrashRecoveryEngine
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

            # The check happens before journaling: no row is written
            assert conn.fetchall("SELECT state FROM operations WHERE tx_id = ?", (tx.tx_id,)) == []

            engine.abort_transaction(tx.tx_id)
        finally:
            engine.finish_run(run.run_id, status="aborted")


@pytest.mark.unit
def test_intra_volume_reparse_point_omitted(tmp_path: Path) -> None:
    """Invariant I11: Reparse points / symlinks are rejected without mutating."""
    platform = FakePlatform()
    platform.add_file("C:/fake/symlink.txt", b"data", is_reparse=True)

    with open_journal(tmp_path / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn, platform_inst=platform)
        run = engine.begin_run(job_name="reparse_test")
        tx = engine.begin_transaction(run.run_id)

        with pytest.raises(ReparsePointError):
            engine.execute_move("C:/fake/symlink.txt", "C:/fake/dst.txt", tx_id=tx.tx_id, run_id=run.run_id)

        assert conn.fetchall("SELECT 1 FROM operations") == []
        engine.finish_run(run.run_id)


@pytest.mark.unit
def test_intra_volume_locked_file_rejected(tmp_path: Path) -> None:
    """Invariant I12: In-use/locked files are rejected."""
    platform = FakePlatform()
    platform.add_file("C:/fake/locked.txt", b"data", is_locked=True)

    with open_journal(tmp_path / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn, platform_inst=platform)
        run = engine.begin_run(job_name="locked_test")
        tx = engine.begin_transaction(run.run_id)

        with pytest.raises(SharingViolationError):
            engine.execute_move("C:/fake/locked.txt", "C:/fake/dst.txt", tx_id=tx.tx_id, run_id=run.run_id)

        assert conn.fetchall("SELECT 1 FROM operations") == []
        engine.finish_run(run.run_id)


@pytest.mark.unit
def test_intra_volume_cloud_placeholder_rejected(tmp_path: Path) -> None:
    """Invariant I12: Cloud placeholders are rejected."""
    platform = FakePlatform()
    platform.add_file("C:/fake/cloud.txt", b"data", is_cloud=True)

    with open_journal(tmp_path / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn, platform_inst=platform)
        run = engine.begin_run(job_name="cloud_test")
        tx = engine.begin_transaction(run.run_id)

        with pytest.raises(CloudPlaceholderError):
            engine.execute_move("C:/fake/cloud.txt", "C:/fake/dst.txt", tx_id=tx.tx_id, run_id=run.run_id)

        assert conn.fetchall("SELECT 1 FROM operations") == []
        engine.finish_run(run.run_id)


@pytest.mark.unit
def test_cross_volume_move_is_refused_before_any_journal_row() -> None:
    """Moves between volumes are not supported: nothing is journaled and nothing moves."""
    platform = FakePlatform()
    platform.add_file("C:/data/report.pdf", b"payload", zone_id=3)

    with open_journal(Path(tempfile.mkdtemp()) / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn, platform_inst=platform)
        run = engine.begin_run(job_name="cross_vol_job")
        tx = engine.begin_transaction(run.run_id)

        with pytest.raises(CrossVolumeMoveError):
            engine.execute_move("C:/data/report.pdf", "D:/archive/report.pdf", tx_id=tx.tx_id, run_id=run.run_id)

        assert conn.fetchall("SELECT 1 FROM operations") == []
        assert "c:\\data\\report.pdf" in platform.nodes
        assert "d:\\archive\\report.pdf" not in platform.nodes
        engine.finish_run(run.run_id, status="aborted")


@pytest.mark.unit
def test_prepared_row_records_real_size_mtime_and_file_id(tmp_path: Path) -> None:
    """The journal row carries the identity data that recovery and rollback rely on."""
    with open_journal(tmp_path / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn)
        run = engine.begin_run(job_name="identity")
        tx = engine.begin_transaction(run.run_id)
        src = tmp_path / "a.txt"
        src.write_bytes(b"12345")
        mtime = src.stat().st_mtime
        file_id = str(engine.platform.get_file_id(src))

        op = engine.execute_move(src, tmp_path / "sub" / "a.txt", tx_id=tx.tx_id, run_id=run.run_id)

        assert op.file_size == 5
        assert op.src_mtime == pytest.approx(mtime, abs=1e-3)
        assert op.src_file_id == file_id
        engine.finish_run(run.run_id)


@pytest.mark.unit
def test_journal_write_failure_leaves_disk_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the PREPARED row cannot be written, the file is not moved."""
    with open_journal(tmp_path / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn)
        run = engine.begin_run(job_name="journal-write-failure")
        tx = engine.begin_transaction(run.run_id)
        src, dst = tmp_path / "source.txt", tmp_path / "target.txt"
        src.write_text("keep me", encoding="utf-8")

        def broken(_op: object) -> None:
            raise OSError("disk I/O error")

        monkeypatch.setattr(engine.repository, "create_operation", broken)
        with pytest.raises(JournalWriteError):
            engine.execute_move(src, dst, tx_id=tx.tx_id, run_id=run.run_id)

        assert src.read_text(encoding="utf-8") == "keep me"
        assert not dst.exists()
        engine.finish_run(run.run_id, status="aborted")


@pytest.mark.unit
def test_failed_filesystem_move_marks_row_aborted(tmp_path: Path) -> None:
    """A move that fails on disk leaves the source in place and an ABORTED row."""
    platform = FakePlatform()
    platform.add_file("C:/docs/file.txt", b"data")

    def fail(_args: object) -> None:
        raise OSError("simulated I/O failure")

    platform.fault_hooks["move_file_atomic"] = fail
    with open_journal(tmp_path / "journal.db", auto_migrate=True) as conn:
        engine = TransactionEngine(repository=conn, platform_inst=platform)
        run = engine.begin_run(job_name="failed_move")
        tx = engine.begin_transaction(run.run_id)

        with pytest.raises(OSError, match="simulated"):
            engine.execute_move("C:/docs/file.txt", "C:/docs/out/file.txt", tx_id=tx.tx_id, run_id=run.run_id)

        assert "c:\\docs\\file.txt" in platform.nodes
        rows = conn.fetchall("SELECT state FROM operations WHERE tx_id = ?", (tx.tx_id,))
        assert [r[0] for r in rows] == ["ABORTED"]
        engine.finish_run(run.run_id, status="aborted")
