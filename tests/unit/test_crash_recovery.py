"""Unit tests for CrashRecoveryEngine: journal-only resolution of interrupted moves."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.db import JournalRepository, open_journal
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RunRecord,
    TransactionRecord,
)
from kempt.core.tx.recovery import CrashRecoveryEngine, RecoveryDecision
from kempt.platform.fake import FakePlatform


def _setup_run_and_tx(repo: JournalRepository, run_id: str = "run_1", tx_id: str = "tx_1") -> None:
    repo.create_run(RunRecord(run_id=run_id, job_name="test_job"))
    repo.create_transaction(TransactionRecord(tx_id=tx_id, run_id=run_id))


@pytest.mark.unit
def test_recovery_intra_volume_prepared_never_started(tmp_path: Path) -> None:
    """Row 1: PREPARED intra-volume, src exists & intact, dst absent -> ABORTED."""
    platform = FakePlatform()
    platform.add_file("C:/src/doc.txt", b"Intact Data")

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_1",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/doc.txt",
            dst_path="C:/dst/doc.txt",
            file_size=11,
            src_mtime=100.0,
            state=OpState.PREPARED.value,
            is_cross_volume=False,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.recovered_count == 1
        assert report.rolled_back == 1
        assert report.actions[0].decision == RecoveryDecision.ROLL_BACK
        assert report.actions[0].to_state == "ABORTED"

        updated = engine.repo.get_operation("op_1")
        assert updated is not None
        assert updated.state == "ABORTED"
        # Source file remains safe
        assert "c:\\src\\doc.txt" in platform.nodes
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_intra_volume_prepared_completed_on_disk(tmp_path: Path) -> None:
    """Row 2: PREPARED intra-volume, src absent, dst exists with matching file_id -> COMMITTED."""
    platform = FakePlatform()
    node = platform.add_file("C:/dst/doc.txt", b"Moved Content")
    node.file_index = 1234

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_2",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/doc.txt",
            dst_path="C:/dst/doc.txt",
            file_size=len(b"Moved Content"),
            src_mtime=100.0,
            src_file_id=str(platform.get_file_id(Path("C:/dst/doc.txt"))),
            state=OpState.PREPARED.value,
            is_cross_volume=False,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.recovered_count == 1
        assert report.rolled_forward == 1
        assert report.actions[0].to_state == "COMMITTED"

        updated = engine.repo.get_operation("op_2")
        assert updated is not None
        assert updated.state == "COMMITTED"
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_intra_volume_conflict(tmp_path: Path) -> None:
    """Row 3: PREPARED intra-volume, both src and dst exist -> CONFLICT."""
    platform = FakePlatform()
    platform.add_file("C:/src/doc.txt", b"Source File")
    platform.add_file("C:/dst/doc.txt", b"Foreign File")

    db = tmp_path / "journal.db"
    conn = open_journal(db_path=db, auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo, "run_1", "tx_1")

        op = OperationRecord(
            op_id="op_3",
            tx_id="tx_1",
            run_id="run_1",
            src_path="C:/src/doc.txt",
            dst_path="C:/dst/doc.txt",
            file_size=len(b"Source File"),
            src_mtime=100.0,
            state=OpState.PREPARED.value,
            is_cross_volume=False,
        )
        engine.repo.create_operation(op)

        report = engine.recover()
        assert report.conflicts == 1
        assert report.actions[0].decision == RecoveryDecision.CONFLICT

        updated = engine.repo.get_operation("op_3")
        assert updated is not None
        assert updated.state == "CONFLICT"
    finally:
        conn.close()


def test_recovery_does_not_accept_replaced_destination(tmp_path: Path) -> None:
    platform = FakePlatform()
    replacement = platform.add_file("C:/dst/doc.txt", b"same size")
    conn = open_journal(tmp_path / "journal.db")
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo)
        engine.repo.create_operation(OperationRecord(
            op_id="replacement", tx_id="tx_1", run_id="run_1",
            src_path="C:/src/doc.txt", dst_path="C:/dst/doc.txt",
            file_size=len(replacement.content), src_mtime=replacement.mtime_ns / 1e9,
            src_file_id="different file ID", state=OpState.PREPARED.value,
        ))
        report = engine.recover()
        assert report.conflicts == 1
        assert engine.repo.get_operation("replacement").state == OpState.CONFLICT.value
        assert platform.nodes["c:\\dst\\doc.txt"].content == b"same size"
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_destination_without_recorded_file_id_is_conflict_not_roll_forward(tmp_path: Path) -> None:
    """Size and mtime matching is no proof of identity: without a recorded file id the row is a CONFLICT."""
    platform = FakePlatform()
    node = platform.add_file("C:/dst/doc.txt", b"Moved Content")

    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo)
        engine.repo.create_operation(OperationRecord(
            op_id="op_no_id", tx_id="tx_1", run_id="run_1",
            src_path="C:/src/doc.txt", dst_path="C:/dst/doc.txt",
            file_size=len(node.content), src_mtime=node.mtime_ns / 1e9,
            src_file_id=None, state=OpState.PREPARED.value,
        ))

        report = engine.recover()

        assert report.rolled_forward == 0
        assert report.conflicts == 1
        assert engine.repo.get_operation("op_no_id").state == OpState.CONFLICT.value
        assert platform.nodes["c:\\dst\\doc.txt"].content == b"Moved Content"
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_source_and_destination_missing_is_desync(tmp_path: Path) -> None:
    platform = FakePlatform()
    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo)
        engine.repo.create_operation(OperationRecord(
            op_id="op_gone", tx_id="tx_1", run_id="run_1",
            src_path="C:/src/doc.txt", dst_path="C:/dst/doc.txt",
            file_size=3, src_mtime=100.0, state=OpState.PREPARED.value,
        ))

        report = engine.recover()

        assert report.desyncs == 1
        assert engine.repo.get_operation("op_gone").state == "DESYNC"
    finally:
        conn.close()


@pytest.mark.unit
@pytest.mark.parametrize("state", ["COPYING", "COPIED", "VERIFIED", "PUBLISHED"])
def test_recovery_legacy_cross_volume_rows_are_conflict_and_files_untouched(tmp_path: Path, state: str) -> None:
    """Rows of the removed copy protocol are never resolved by touching files."""
    platform = FakePlatform()
    platform.add_file("C:/src/data.bin", b"original")
    platform.add_file("D:/dst/data.bin", b"original")
    platform.add_file("D:/dst/.kempt_staging_part.tmp", b"partial")

    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo)
        engine.repo.create_operation(OperationRecord(
            op_id="op_legacy", tx_id="tx_1", run_id="run_1",
            src_path="C:/src/data.bin", dst_path="D:/dst/data.bin",
            staging_path="D:/dst/.kempt_staging_part.tmp",
            file_size=8, src_mtime=100.0, state=state, is_cross_volume=True,
        ))

        report = engine.recover()

        assert report.conflicts == 1
        assert report.actions[0].decision == RecoveryDecision.CONFLICT
        assert engine.repo.get_operation("op_legacy").state == OpState.CONFLICT.value
        assert len(platform.nodes) == 3
    finally:
        conn.close()


@pytest.mark.unit
def test_recovery_is_idempotent(tmp_path: Path) -> None:
    platform = FakePlatform()
    platform.add_file("C:/src/doc.txt", b"data")
    conn = open_journal(tmp_path / "journal.db", auto_migrate=True)
    try:
        engine = CrashRecoveryEngine(repository=conn, platform_inst=platform)
        _setup_run_and_tx(engine.repo)
        engine.repo.create_operation(OperationRecord(
            op_id="op_1", tx_id="tx_1", run_id="run_1",
            src_path="C:/src/doc.txt", dst_path="C:/dst/doc.txt",
            file_size=4, src_mtime=100.0, state=OpState.PREPARED.value,
        ))

        assert engine.recover().recovered_count == 1
        assert engine.recover().recovered_count == 0
    finally:
        conn.close()
