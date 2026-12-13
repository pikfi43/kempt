"""Shared helpers: record realistic journal rows by performing real moves through the engine."""

from __future__ import annotations

from pathlib import Path

from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import OperationRecord, RunRecord, TransactionRecord, TxStatus
from kempt.core.tx.engine import TransactionEngine
from kempt.platform import Platform
from kempt.platform.fake import FakePlatform


def forward_move(
    repo: JournalRepository,
    platform: Platform,
    src: Path | str,
    dst: Path | str,
    run_id: str = "run_1",
    tx_id: str = "tx_1",
) -> OperationRecord:
    """Moves src to dst via TransactionEngine so the row carries the real size, mtime and file id.

    Creates the run and transaction on first use. FakePlatform stamps a new mtime on every
    move, whereas a real rename keeps it; the helper restores it so the fake behaves alike.
    """
    if repo.get_run(run_id) is None:
        repo.create_run(RunRecord(run_id=run_id, job_name="test"))
    if repo.get_transaction(tx_id) is None:
        repo.create_transaction(TransactionRecord(tx_id=tx_id, run_id=run_id, status=TxStatus.ACTIVE))

    mtime_ns: int | None = None
    if isinstance(platform, FakePlatform):
        mtime_ns = platform.nodes[platform._normalize_key(src)].mtime_ns

    op = TransactionEngine(repository=repo, platform_inst=platform).execute_move(src, dst, tx_id, run_id)

    if isinstance(platform, FakePlatform) and mtime_ns is not None:
        platform.nodes[platform._normalize_key(dst)].mtime_ns = mtime_ns
    return op
