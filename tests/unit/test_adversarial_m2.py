"""Adversarial stress harness for Milestone M2 (Phase Ф1: Transactional Core).

Covers:
1. Boundary fault injection B0-B6 (cross-volume and intra-volume) on real OS disk and mock platform.
2. Invariants I2 & I4: Non-overwrite destination checks and race condition immunity.
3. Invariant I5 & restored naming: User modification protection, multi-level LIFO chains, and cascading collision increments.
4. Invariant I1: AST deletion confinement and PurgeSecurityViolation enforcement.
"""

from __future__ import annotations

import ast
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
from kempt.core.tx.engine import (
    DestinationExistsError,
    TransactionEngine,
)
from kempt.core.tx.purge import PurgeManager, PurgeSecurityViolation
from kempt.core.tx.recovery import CrashRecoveryEngine, RecoveryDecision
from kempt.core.tx.rollback import RollbackManager
from kempt.core.utils.hashing import hash_bytes_blake3, hash_file_blake3
from kempt.platform.base import AlreadyExistsError
from kempt.platform.fake import FakePlatform

# =============================================================================
# Helper Utilities
# =============================================================================

def _init_repo(db_path: Path, run_id: str = "run_adv", tx_id: str = "tx_adv") -> JournalRepository:
    conn = open_journal(db_path=db_path, auto_migrate=True)
    repo = JournalRepository(conn)
    repo.create_run(RunRecord(run_id=run_id, job_name="adv_stress"))
    repo.create_transaction(TransactionRecord(tx_id=tx_id, run_id=run_id, status=TxStatus.ACTIVE))
    return repo


# =============================================================================
# Suite 1: Boundary Fault Injection B0-B6 & Intra-Volume Matrix
# =============================================================================

@pytest.mark.unit
def test_adversarial_b0_to_b6_mixed_batch_recovery(tmp_path: Path) -> None:
    """Stress test: 20 simultaneous operations crashed across boundaries B0-B6 in a single transaction.

    Verifies that CrashRecoveryEngine resolves all 20 operations deterministically
    with zero byte loss, no staging leaks, and consistent journal states.
    """
    platform = FakePlatform()
    repo = _init_repo(tmp_path / "journal.db", run_id="run_batch", tx_id="tx_batch")

    expected_outcomes: dict[str, str] = {}
    content_map: dict[str, bytes] = {}

    for i in range(21):
        op_id = f"op_batch_{i}"
        src_path = f"C:/data/file_{i}.bin"
        dst_path = f"D:/target/file_{i}.bin"
        staging_path = f"D:/target/.kempt_staging_batch_{i}.tmp"
        content = f"Batch Content {i} - {'X' * 500}".encode()
        h = hash_bytes_blake3(content)
        content_map[op_id] = content

        platform.add_file(src_path, content)
        b_type = i % 7

        if b_type == 0:
            # B0: PREPARED, no staging
            op = OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path, staging_path=staging_path,
                file_size=len(content), src_mtime=100.0, state=OpState.PREPARED.value,
                is_cross_volume=True, hash_blake3=h,
            )
            expected_outcomes[op_id] = "ABORTED"
        elif b_type == 1:
            # B1: COPYING, partial staging
            platform.add_file(staging_path, content[:100])
            op = OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path, staging_path=staging_path,
                file_size=len(content), src_mtime=100.0, state=OpState.COPYING.value,
                is_cross_volume=True, hash_blake3=h,
            )
            expected_outcomes[op_id] = "ABORTED"
        elif b_type == 2:
            # B2: COPYING on disk full staging, but crashed before COPIED logged
            platform.add_file(staging_path, content)
            op = OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path, staging_path=staging_path,
                file_size=len(content), src_mtime=100.0, state=OpState.COPYING.value,
                is_cross_volume=True, hash_blake3=h,
            )
            expected_outcomes[op_id] = "ABORTED"
        elif b_type == 3:
            # B3: COPIED logged, valid staging
            platform.add_file(staging_path, content)
            op = OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path, staging_path=staging_path,
                file_size=len(content), src_mtime=100.0, state=OpState.COPIED.value,
                is_cross_volume=True, hash_blake3=h,
            )
            expected_outcomes[op_id] = "COMMITTED"
        elif b_type == 4:
            # B4: COPIED logged, but staging corrupt
            platform.add_file(staging_path, b"CORRUPTED BYTES")
            op = OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path, staging_path=staging_path,
                file_size=len(content), src_mtime=100.0, state=OpState.COPIED.value,
                is_cross_volume=True, hash_blake3=h,
            )
            expected_outcomes[op_id] = "ABORTED"
        elif b_type == 5:
            # B5: VERIFIED logged, staging intact
            platform.add_file(staging_path, content)
            op = OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path, staging_path=staging_path,
                file_size=len(content), src_mtime=100.0, state=OpState.VERIFIED.value,
                is_cross_volume=True, hash_blake3=h,
            )
            expected_outcomes[op_id] = "COMMITTED"
        else:
            # B6: VERIFIED logged, staging already renamed to dst on disk
            platform.add_file(dst_path, content)
            op = OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path, staging_path=staging_path,
                file_size=len(content), src_mtime=100.0, state=OpState.VERIFIED.value,
                is_cross_volume=True, hash_blake3=h,
            )
            expected_outcomes[op_id] = "COMMITTED"

        repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    assert report.recovered_count == 21
    assert len(repo.list_active_operations()) == 0

    for i in range(21):
        op_id = f"op_batch_{i}"
        expected_state = expected_outcomes[op_id]
        rec = repo.get_operation(op_id)
        assert rec is not None
        assert rec.state == expected_state, f"{op_id} expected {expected_state}, got {rec.state}"

        # No staging files must survive in any node
        staging_key = platform._normalize_key(f"D:/target/.kempt_staging_batch_{i}.tmp")
        assert staging_key not in platform.nodes

        # Data integrity check
        if expected_state == "COMMITTED":
            dst_key = platform._normalize_key(f"D:/target/file_{i}.bin")
            assert dst_key in platform.nodes
            assert platform.nodes[dst_key].content == content_map[op_id]
        elif expected_state == "ABORTED":
            src_key = platform._normalize_key(f"C:/data/file_{i}.bin")
            assert src_key in platform.nodes
            assert platform.nodes[src_key].content == content_map[op_id]


@pytest.mark.unit
def test_adversarial_real_filesystem_crash_recovery(tmp_path: Path) -> None:
    """Tests crash recovery with the real Win32 filesystem and live SQLite journal."""
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    dst_dir.mkdir()

    src_file = src_dir / "crash_real.bin"
    content = b"Live Real Disk Byte Sequence" * 1024
    src_file.write_bytes(content)
    h = hash_file_blake3(src_file)

    staging = dst_dir / ".kempt_staging_real.tmp"
    staging.write_bytes(content)

    repo = _init_repo(tmp_path / "journal.db", run_id="run_real", tx_id="tx_real")
    op = OperationRecord(
        op_id="op_real_b3",
        tx_id="tx_real",
        run_id="run_real",
        src_path=str(src_file),
        dst_path=str(dst_dir / "crash_real.bin"),
        staging_path=str(staging),
        file_size=len(content),
        src_mtime=src_file.stat().st_mtime,
        state=OpState.COPIED.value,
        is_cross_volume=True,
        hash_blake3=h,
    )
    repo.create_operation(op)

    recovery = CrashRecoveryEngine(repository=repo)
    report = recovery.recover()

    assert report.recovered_count == 1
    assert report.actions[0].decision == RecoveryDecision.ROLL_FORWARD
    assert (dst_dir / "crash_real.bin").exists()
    assert (dst_dir / "crash_real.bin").read_bytes() == content
    assert not staging.exists()
    assert repo.get_operation("op_real_b3").state == "COMMITTED"


@pytest.mark.unit
def test_adversarial_intra_volume_crash_matrix(tmp_path: Path) -> None:
    """Empirically tests all 4 intra-volume recovery matrix rows."""
    platform = FakePlatform()
    repo = _init_repo(tmp_path / "journal.db", run_id="run_iv", tx_id="tx_iv")

    # Row 1: Move never started (src exists, dst missing)
    platform.add_file("C:/iv/f1.txt", b"F1")
    op1 = OperationRecord(
        op_id="op_iv_1", tx_id="tx_iv", run_id="run_iv",
        src_path="C:/iv/f1.txt", dst_path="C:/iv_dst/f1.txt",
        file_size=2, src_mtime=100.0, state=OpState.PREPARED.value,
        is_cross_volume=False,
    )
    repo.create_operation(op1)

    platform.add_file("C:/iv_dst/f2.txt", b"F2")
    op2 = OperationRecord(
        op_id="op_iv_2", tx_id="tx_iv", run_id="run_iv",
        src_path="C:/iv/f2.txt", dst_path="C:/iv_dst/f2.txt",
        file_size=2, src_mtime=100.0, src_file_id=str(platform.get_file_id(Path("C:/iv_dst/f2.txt"))),
        state=OpState.PREPARED.value, is_cross_volume=False,
    )
    repo.create_operation(op2)

    # Row 3: Destination occupied by foreign file (src exists, dst exists)
    platform.add_file("C:/iv/f3.txt", b"F3 original")
    platform.add_file("C:/iv_dst/f3.txt", b"F3 foreign")
    op3 = OperationRecord(
        op_id="op_iv_3", tx_id="tx_iv", run_id="run_iv",
        src_path="C:/iv/f3.txt", dst_path="C:/iv_dst/f3.txt",
        file_size=11, src_mtime=100.0, state=OpState.PREPARED.value,
        is_cross_volume=False,
    )
    repo.create_operation(op3)

    # Row 4: Both missing (src missing, dst missing)
    op4 = OperationRecord(
        op_id="op_iv_4", tx_id="tx_iv", run_id="run_iv",
        src_path="C:/iv/f4.txt", dst_path="C:/iv_dst/f4.txt",
        file_size=2, src_mtime=100.0, state=OpState.PREPARED.value,
        is_cross_volume=False,
    )
    repo.create_operation(op4)

    recovery = CrashRecoveryEngine(repository=repo, platform_inst=platform)
    report = recovery.recover()

    assert report.recovered_count == 4
    assert repo.get_operation("op_iv_1").state == "ABORTED"
    assert repo.get_operation("op_iv_2").state == "COMMITTED"
    assert repo.get_operation("op_iv_3").state == "CONFLICT"
    assert repo.get_operation("op_iv_4").state == "DESYNC"


# =============================================================================
# Suite 2: Invariants I2 & I4 (No Destination Overwrite)
# =============================================================================

@pytest.mark.unit
def test_adversarial_destination_exists_rejected_without_overwriting(tmp_path: Path) -> None:
    """Invariant I2 & I4: Moving to an existing destination MUST raise DestinationExistsError.

    Destination content and metadata must remain completely untouched.
    """
    platform = FakePlatform()
    src_content = b"Incoming Source File Content"
    dst_content = b"Pre-existing Destination File - MUST NOT BE OVERWRITTEN"

    platform.add_file("C:/src/target.doc", src_content)
    platform.add_file("C:/dst/target.doc", dst_content)
    orig_mtime = platform.nodes["c:\\dst\\target.doc"].mtime_ns

    repo = _init_repo(tmp_path / "journal.db")
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    run = engine.begin_run(job_name="overwrite_test", acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)

    # Intra-volume move attempt to existing destination
    with pytest.raises(DestinationExistsError, match="Destination already exists"):
        engine.execute_move(
            src="C:/src/target.doc",
            dst="C:/dst/target.doc",
            tx_id=tx.tx_id,
            run_id=run.run_id,
        )

    # Verify destination is 100% unaltered
    assert platform.nodes["c:\\dst\\target.doc"].content == dst_content
    assert platform.nodes["c:\\dst\\target.doc"].mtime_ns == orig_mtime
    # Verify source is 100% intact
    assert platform.nodes["c:\\src\\target.doc"].content == src_content

    # Cross-volume move attempt to existing destination
    platform.add_file("D:/cross/target.doc", dst_content)
    with pytest.raises(DestinationExistsError, match="Destination already exists"):
        engine.execute_move(
            src="C:/src/target.doc",
            dst="D:/cross/target.doc",
            tx_id=tx.tx_id,
            run_id=run.run_id,
        )

    assert platform.nodes["d:\\cross\\target.doc"].content == dst_content


@pytest.mark.unit
def test_adversarial_destination_race_condition_simulation(tmp_path: Path) -> None:
    """Simulates a race condition where dst did not exist during pre-check, but was created before atomic move.

    Win32 MoveFileExW without MOVEFILE_REPLACE_EXISTING must fail-closed with AlreadyExistsError,
    leaving the concurrent file intact and aborting the transaction.
    """
    platform = FakePlatform()
    src_content = b"Source Content"
    intruder_content = b"Concurrent Intruder File"

    platform.add_file("C:/src/race.txt", src_content)

    repo = _init_repo(tmp_path / "journal.db")
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    run = engine.begin_run(job_name="race_test", acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)

    # Hook into platform.move_file_atomic: inject an intruder file at dst right before move
    def _intruder_hook(args: tuple[Path, Path]) -> None:
        _src, dst = args
        platform.nodes[platform._normalize_key(dst)] = platform.add_file(dst, intruder_content)

    platform.fault_hooks["move_file_atomic"] = _intruder_hook

    with pytest.raises(AlreadyExistsError):
        engine.execute_move(
            src="C:/src/race.txt",
            dst="C:/dst/race.txt",
            tx_id=tx.tx_id,
            run_id=run.run_id,
        )

    # Invariant I2: Intruder file preserved, source preserved
    assert platform.nodes["c:\\dst\\race.txt"].content == intruder_content
    assert platform.nodes["c:\\src\\race.txt"].content == src_content


# =============================================================================
# Suite 3: Invariant I5 (Rollback Protection & Cascading Collisions)
# =============================================================================

@pytest.mark.unit
def test_adversarial_rollback_user_modified_protection(tmp_path: Path) -> None:
    """Invariant I5: If destination was modified by user externally, rollback MUST NOT overwrite it.

    Checks:
    - Without relocate_modified: skips with SKIPPED_MODIFIED status and leaves user content untouched.
    - User content retains integrity.
    """
    platform = FakePlatform()
    orig_content = b"Original Content Pre-Move"
    user_edited_content = b"User External Modifications - CRITICAL DATA"

    platform.add_file("C:/dst/document.pdf", user_edited_content)

    repo = _init_repo(tmp_path / "journal.db", run_id="run_mod", tx_id="tx_mod")
    op = OperationRecord(
        op_id="op_mod_1",
        tx_id="tx_mod",
        run_id="run_mod",
        src_path="C:/src/document.pdf",
        dst_path="C:/dst/document.pdf",
        file_size=len(orig_content),
        src_mtime=100.0,
        state=OpState.COMMITTED.value,
        hash_blake3=hash_bytes_blake3(orig_content),
    )
    repo.create_operation(op)

    mgr = RollbackManager(repository=repo, platform_inst=platform)

    # Attempt rollback without relocate_modified
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_mod", relocate_modified=False)

    assert summary.reverted_count == 0
    assert summary.skipped_count == 1
    assert summary.results[0].status == "SKIPPED_MODIFIED"

    # User changes are completely preserved at destination!
    assert platform.nodes["c:\\dst\\document.pdf"].content == user_edited_content
    assert "c:\\src\\document.pdf" not in platform.nodes


@pytest.mark.unit
def test_adversarial_rollback_cascading_collision_naming(tmp_path: Path) -> None:
    """Invariant I2 Restored Naming: When source path is reoccupied, restores to 'name (restored {i}).ext'.

    Stress-tests cascading collisions where original path AND restored 1, 2, 3 already exist.
    Rollback MUST safely find 'name (restored 4).ext' without overwriting any existing file.
    """
    platform = FakePlatform()
    restoring_content = b"Rolling Back Payload"
    f_orig = b"Foreign File At Original Src"
    f_r1 = b"Foreign File At Restored 1"
    f_r2 = b"Foreign File At Restored 2"
    f_r3 = b"Foreign File At Restored 3"

    platform.add_file("C:/dst/data.csv", restoring_content)
    platform.add_file("C:/src/data.csv", f_orig)
    platform.add_file("C:/src/data (restored 1).csv", f_r1)
    platform.add_file("C:/src/data (restored 2).csv", f_r2)
    platform.add_file("C:/src/data (restored 3).csv", f_r3)

    repo = _init_repo(tmp_path / "journal.db", run_id="run_casc", tx_id="tx_casc")
    op = OperationRecord(
        op_id="op_casc",
        tx_id="tx_casc",
        run_id="run_casc",
        src_path="C:/src/data.csv",
        dst_path="C:/dst/data.csv",
        file_size=len(restoring_content),
        src_mtime=100.0,
        state=OpState.COMMITTED.value,
        hash_blake3=hash_bytes_blake3(restoring_content),
    )
    repo.create_operation(op)

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_casc")

    assert summary.reverted_count == 1
    res = summary.results[0]
    assert res.collision_renamed
    assert res.restored_to.name == "data (restored 4).csv"

    # Verify all 4 pre-existing files + new restored file exist untouched
    assert platform.nodes["c:\\src\\data.csv"].content == f_orig
    assert platform.nodes["c:\\src\\data (restored 1).csv"].content == f_r1
    assert platform.nodes["c:\\src\\data (restored 2).csv"].content == f_r2
    assert platform.nodes["c:\\src\\data (restored 3).csv"].content == f_r3
    r4_key = platform._normalize_key(res.restored_to)
    assert platform.nodes[r4_key].content == restoring_content


@pytest.mark.unit
def test_adversarial_rollback_lifo_chain_reversal(tmp_path: Path) -> None:
    """Stress tests multi-step rename chain A -> B -> C -> D rolled back in strict LIFO order."""
    platform = FakePlatform()
    content = b"Chained Move History"
    platform.add_file("C:/step4/chain.dat", content)

    repo = _init_repo(tmp_path / "journal.db", run_id="run_chain", tx_id="tx_chain")

    steps = [
        ("op_1", "C:/step1/chain.dat", "C:/step2/chain.dat", "2026-11-10T01:00:00Z"),
        ("op_2", "C:/step2/chain.dat", "C:/step3/chain.dat", "2026-11-10T01:01:00Z"),
        ("op_3", "C:/step3/chain.dat", "C:/step4/chain.dat", "2026-11-10T01:02:00Z"),
    ]
    for op_id, src, dst, ts in steps:
        repo.create_operation(OperationRecord(
            op_id=op_id, tx_id="tx_chain", run_id="run_chain",
            src_path=src, dst_path=dst, file_size=len(content), src_mtime=100.0,
            state=OpState.COMMITTED.value, hash_blake3=hash_bytes_blake3(content),
            created_at=ts,
        ))

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.RUN, target_value="run_chain")

    assert summary.reverted_count == 3
    # File must be back at original step1/chain.dat!
    assert "c:\\step1\\chain.dat" in platform.nodes
    assert platform.nodes["c:\\step1\\chain.dat"].content == content
    assert "c:\\step2\\chain.dat" not in platform.nodes
    assert "c:\\step3\\chain.dat" not in platform.nodes
    assert "c:\\step4\\chain.dat" not in platform.nodes


# =============================================================================
# Suite 4: Invariant I1 (Deletion Isolation AST & Purge Security)
# =============================================================================

@pytest.mark.unit
def test_adversarial_ast_no_unauthorized_deletion_calls() -> None:
    """Strict AST check: verifies that platform.delete_file calls are strictly confined to purge.py."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    src_dir = repo_root / "src"

    unauthorized_calls: list[str] = []

    for py_file in src_dir.rglob("*.py"):
        rel_posix = py_file.relative_to(repo_root).as_posix()
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "delete_file"
                and not rel_posix.endswith("core/tx/purge.py")
            ):
                unauthorized_calls.append(f"{rel_posix}:{node.lineno}")

    assert not unauthorized_calls, (
        "Found unauthorized delete_file calls outside purge.py:\n" + "\n".join(unauthorized_calls)
    )


@pytest.mark.unit
def test_adversarial_purge_manager_unconfirmed_blocks(tmp_path: Path) -> None:
    """Invariant I1: Calling PurgeManager.purge_file with confirmed=False MUST raise PurgeSecurityViolation."""
    platform = FakePlatform()
    platform.add_file("C:/safe/file.txt", b"Safe data")
    mgr = PurgeManager(platform_inst=platform)

    with pytest.raises(PurgeSecurityViolation, match="Invariant I1 Violation"):
        mgr.purge_file("C:/safe/file.txt", confirmed=False)

    # File must remain untouched
    assert "c:\\safe\\file.txt" in platform.nodes


# =============================================================================
# Suite 5: Extended Edge Cases & Normalization Diagnostics
# =============================================================================

@pytest.mark.unit
def test_adversarial_zero_byte_file_cross_volume(tmp_path: Path) -> None:
    """Tests cross-volume move and rollback of an empty (0-byte) file."""
    platform = FakePlatform()
    platform.add_file("C:/src/empty.txt", b"")

    repo = _init_repo(tmp_path / "journal.db")
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    run = engine.begin_run(job_name="empty_test", acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)

    op = engine.execute_move(
        src="C:/src/empty.txt",
        dst="D:/dst/empty.txt",
        tx_id=tx.tx_id,
        run_id=run.run_id,
    )
    assert op.state == "COMMITTED"
    assert "d:\\dst\\empty.txt" in platform.nodes
    assert len(platform.nodes["d:\\dst\\empty.txt"].content) == 0

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value=tx.tx_id)
    assert summary.reverted_count == 1
    assert "c:\\src\\empty.txt" in platform.nodes


@pytest.mark.unit
def test_adversarial_unicode_and_deep_paths(tmp_path: Path) -> None:
    """Tests move and rollback on Unicode filenames (Cyrillic, spaces, symbols)."""
    platform = FakePlatform()
    content = "Данные отчёта 2026 года 🚀".encode()
    src = "C:/Документы/Проекты/Годовой отчёт 2026.docx"
    dst = "D:/Архив/2026/Годовой отчёт 2026.docx"

    platform.add_file(src, content)

    repo = _init_repo(tmp_path / "journal.db")
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    run = engine.begin_run(job_name="unicode_test", acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)

    op = engine.execute_move(src=src, dst=dst, tx_id=tx.tx_id, run_id=run.run_id)
    assert op.state == "COMMITTED"
    assert platform._normalize_key(dst) in platform.nodes
    assert platform.nodes[platform._normalize_key(dst)].content == content

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value=tx.tx_id)
    assert summary.reverted_count == 1
    assert platform._normalize_key(src) in platform.nodes


@pytest.mark.unit
def test_adversarial_rollback_dotfiles_and_no_extension(tmp_path: Path) -> None:
    """Verifies restored collision naming on files without extension (LICENSE) and dotfiles (.env)."""
    platform = FakePlatform()
    platform.add_file("C:/dst/LICENSE", b"MIT License")
    platform.add_file("C:/src/LICENSE", b"GPL License")

    platform.add_file("C:/dst/.env", b"NEW_KEY=1")
    platform.add_file("C:/src/.env", b"OLD_KEY=2")

    repo = _init_repo(tmp_path / "journal.db", run_id="run_dot", tx_id="tx_dot")
    repo.create_operation(OperationRecord(
        op_id="op_lic", tx_id="tx_dot", run_id="run_dot",
        src_path="C:/src/LICENSE", dst_path="C:/dst/LICENSE",
        file_size=11, src_mtime=100.0, state=OpState.COMMITTED.value,
        hash_blake3=hash_bytes_blake3(b"MIT License"),
    ))
    repo.create_operation(OperationRecord(
        op_id="op_env", tx_id="tx_dot", run_id="run_dot",
        src_path="C:/src/.env", dst_path="C:/dst/.env",
        file_size=9, src_mtime=100.0, state=OpState.COMMITTED.value,
        hash_blake3=hash_bytes_blake3(b"NEW_KEY=1"),
    ))

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_dot")
    assert summary.reverted_count == 2

    # Check restored file names
    res_lic = next(r for r in summary.results if r.op_id == "op_lic")
    res_env = next(r for r in summary.results if r.op_id == "op_env")

    assert res_lic.collision_renamed
    assert res_lic.restored_to.name == "LICENSE (restored 1)"

    assert res_env.collision_renamed
    assert res_env.restored_to.name == ".env (restored 1)"


@pytest.mark.unit
def test_adversarial_rollback_cross_volume_fallback_when_quarantine_missing(tmp_path: Path) -> None:
    """Verifies that if quarantine copy is missing on source volume, rollback falls back to copy from dst."""
    platform = FakePlatform()
    content = b"Cross volume without quarantine"
    platform.add_file("D:/dst/video.mp4", content)
    # Notice: quarantine file is missing!

    repo = _init_repo(tmp_path / "journal.db", run_id="run_no_q", tx_id="tx_no_q")
    op = OperationRecord(
        op_id="op_no_q",
        tx_id="tx_no_q",
        run_id="run_no_q",
        src_path="C:/src/video.mp4",
        dst_path="D:/dst/video.mp4",
        file_size=len(content),
        src_mtime=100.0,
        state=OpState.COMMITTED.value,
        is_cross_volume=True,
        hash_blake3=hash_bytes_blake3(content),
    )
    repo.create_operation(op)

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_no_q")

    assert summary.reverted_count == 1
    assert "c:\\src\\video.mp4" in platform.nodes
    assert platform.nodes["c:\\src\\video.mp4"].content == content
    assert "d:\\dst\\video.mp4" not in platform.nodes
