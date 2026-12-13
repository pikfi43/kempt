"""Fault injection and crash recovery tests across the boundaries of one intra-volume move (Invariant I3).

Boundaries of a move:
    B0  PREPARED written, nothing moved yet
    B1  file moved, COMMITTED not written
    B2  PREPARED written, the destination was taken by another file meanwhile
    B3  file moved, but the destination cannot be proven to be the moved file
    B4  neither source nor destination exists any more
    B5  row left by the removed cross-volume protocol
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.db import JournalRepository, open_journal
from kempt.core.models.records import (
    OperationRecord,
    OpState,
    RollbackTarget,
    RunRecord,
    TransactionRecord,
    TxStatus,
)
from kempt.core.tx.engine import TransactionEngine
from kempt.core.tx.errors import JournalUpdateError
from kempt.core.tx.recovery import CrashRecoveryEngine, RecoveryDecision
from kempt.core.tx.rollback import RollbackManager
from kempt.platform.fake import FakePlatform


def _init_journal_and_tx(db_path: Path, run_id: str = "run_crash", tx_id: str = "tx_crash") -> JournalRepository:
    conn = open_journal(db_path=db_path, auto_migrate=True)
    repo = JournalRepository(conn)
    repo.create_run(RunRecord(run_id=run_id, job_name="crash_test"))
    repo.create_transaction(TransactionRecord(tx_id=tx_id, run_id=run_id, status=TxStatus.ACTIVE))
    return repo


def _prepared_row(
    op_id: str, src: str, dst: str, size: int, file_id: str | None = None, state: str = OpState.PREPARED.value,
    is_cross_volume: bool = False,
) -> OperationRecord:
    return OperationRecord(
        op_id=op_id,
        tx_id="tx_crash",
        run_id="run_crash",
        src_path=src,
        dst_path=dst,
        file_size=size,
        src_mtime=100.0,
        src_file_id=file_id,
        state=state,
        is_cross_volume=is_cross_volume,
    )


@pytest.mark.property
def test_boundary_b0_crash_after_prepared_before_filesystem_mutation(tmp_path: Path) -> None:
    """B0: PREPARED is logged, nothing moved: recovery aborts and leaves the source alone."""
    platform = FakePlatform()
    content = b"Boundary B0 Content"
    platform.add_file("C:/files/document.docx", content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    repo.create_operation(_prepared_row("op_b0", "C:/files/document.docx", "C:/files/Docs/document.docx", len(content)))

    report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()

    assert report.recovered_count == 1
    assert report.actions[0].decision == RecoveryDecision.ROLL_BACK
    assert report.actions[0].to_state == "ABORTED"
    assert platform.nodes["c:\\files\\document.docx"].content == content
    assert "c:\\files\\docs\\document.docx" not in platform.nodes
    assert len(repo.list_active_operations()) == 0


@pytest.mark.property
def test_boundary_b1_crash_after_move_before_committed_rolls_forward_and_is_reversible(tmp_path: Path) -> None:
    """B1: the file moved but COMMITTED was not written. The file id proves identity, so recovery
    commits the row, and the move can then be rolled back (Invariant I5)."""
    platform = FakePlatform()
    content = b"Golden Byte Payload"
    platform.add_file("C:/src/golden.tar", content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    real_update = repo.update_operation_state

    def crash_on_commit(op_id: str, state: object, **kwargs: object) -> None:
        if state == OpState.COMMITTED:
            raise OSError("process killed")
        real_update(op_id, state, **kwargs)  # type: ignore[arg-type]

    repo.update_operation_state = crash_on_commit  # type: ignore[method-assign]
    with pytest.raises(JournalUpdateError):
        engine.execute_move("C:/src/golden.tar", "C:/src/Archives/golden.tar", "tx_crash", "run_crash")
    repo.update_operation_state = real_update  # type: ignore[method-assign]
    assert "c:\\src\\archives\\golden.tar" in platform.nodes
    assert "c:\\src\\golden.tar" not in platform.nodes

    report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()

    assert report.actions[0].decision == RecoveryDecision.ROLL_FORWARD
    assert report.actions[0].to_state == "COMMITTED"
    assert platform.nodes["c:\\src\\archives\\golden.tar"].content == content

    # Rename keeps the mtime on a real filesystem; mirror that in the fake before comparing.
    platform.nodes["c:\\src\\archives\\golden.tar"].mtime_ns = int(
        repo.list_committed_operations_for_rollback_tx("tx_crash")[0].src_mtime * 1e9
    )
    summary = RollbackManager(repository=repo, platform_inst=platform).rollback(
        scope=RollbackTarget.TX, target_value="tx_crash"
    )
    assert summary.reverted_count == 1
    assert platform.nodes["c:\\src\\golden.tar"].content == content


@pytest.mark.property
def test_boundary_b2_destination_taken_by_other_file_is_conflict(tmp_path: Path) -> None:
    """B2: source and destination both exist after a crash: conflict, both files untouched."""
    platform = FakePlatform()
    platform.add_file("C:/src/data.bin", b"mine")
    platform.add_file("C:/src/Bin/data.bin", b"someone else")

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    repo.create_operation(_prepared_row("op_b2", "C:/src/data.bin", "C:/src/Bin/data.bin", 4))

    report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()

    assert report.actions[0].decision == RecoveryDecision.CONFLICT
    assert report.actions[0].to_state == "CONFLICT"
    assert platform.nodes["c:\\src\\data.bin"].content == b"mine"
    assert platform.nodes["c:\\src\\bin\\data.bin"].content == b"someone else"


@pytest.mark.property
def test_boundary_b3_destination_with_foreign_file_id_is_conflict(tmp_path: Path) -> None:
    """B3: only the destination exists, but its file id is not the recorded one: never committed."""
    platform = FakePlatform()
    content = b"Same size and content, different file"
    platform.add_file("C:/dst/secure.doc", content)

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    repo.create_operation(
        _prepared_row("op_b3", "C:/src/secure.doc", "C:/dst/secure.doc", len(content), file_id="999:999")
    )

    report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()

    assert report.actions[0].decision == RecoveryDecision.CONFLICT
    assert report.actions[0].to_state == "CONFLICT"
    assert platform.nodes["c:\\dst\\secure.doc"].content == content


@pytest.mark.property
def test_boundary_b4_source_and_destination_both_missing_is_desync(tmp_path: Path) -> None:
    """B4: the file vanished: DESYNC, nothing is created or touched."""
    platform = FakePlatform()
    repo = _init_journal_and_tx(tmp_path / "journal.db")
    repo.create_operation(_prepared_row("op_b4", "C:/src/gone.txt", "C:/dst/gone.txt", 3))

    report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()

    assert report.actions[0].decision == RecoveryDecision.DESYNC
    assert report.actions[0].to_state == "DESYNC"
    assert platform.nodes == {}


@pytest.mark.property
@pytest.mark.parametrize("state", ["COPYING", "COPIED", "VERIFIED", "PUBLISHED"])
def test_boundary_b5_rows_of_removed_cross_volume_protocol_are_conflict(tmp_path: Path, state: str) -> None:
    """B5: rows from the removed copy protocol are reported, and no file is moved or deleted."""
    platform = FakePlatform()
    platform.add_file("C:/src/video.mp4", b"original")
    platform.add_file("D:/dst/video.mp4", b"original")

    repo = _init_journal_and_tx(tmp_path / "journal.db")
    repo.create_operation(
        _prepared_row("op_b5", "C:/src/video.mp4", "D:/dst/video.mp4", 8, state=state, is_cross_volume=True)
    )

    report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()

    assert report.actions[0].decision == RecoveryDecision.CONFLICT
    assert report.actions[0].to_state == "CONFLICT"
    assert set(platform.nodes) == {"c:\\src\\video.mp4", "d:\\dst\\video.mp4"}
