"""Fault-injection and invariant tests for the transaction engine.

Covers:
1. Crash recovery of interrupted intra-volume moves on the real OS disk and the mock platform.
2. Invariants I2 & I4: Non-overwrite destination checks and race condition immunity.
3. Invariant I5 & restored naming: User modification protection, multi-level LIFO chains, and cascading collision increments.
4. Invariant I1: AST deletion confinement and PurgeSecurityViolation enforcement.
"""

from __future__ import annotations

import ast
from itertools import pairwise
from pathlib import Path

import pytest
from tx_helpers import forward_move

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
from kempt.core.tx.errors import DestinationExistsError, JournalUpdateError
from kempt.core.tx.purge import PurgeManager, PurgeSecurityViolation
from kempt.core.tx.recovery import CrashRecoveryEngine, RecoveryDecision
from kempt.core.tx.rollback import RollbackManager
from kempt.platform import get_platform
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
# Suite 1: Crash Recovery Matrix
# =============================================================================

@pytest.mark.unit
def test_adversarial_mixed_batch_recovery(tmp_path: Path) -> None:
    """Stress test: 20 operations interrupted at different points in a single transaction.

    Verifies that CrashRecoveryEngine resolves every operation deterministically from the
    journal alone, never touches a file, and leaves no unfinished rows behind.
    """
    platform = FakePlatform()
    repo = _init_repo(tmp_path / "journal.db", run_id="run_batch", tx_id="tx_batch")

    expected_outcomes: dict[str, str] = {}

    for i in range(20):
        op_id = f"op_batch_{i}"
        src_path = f"C:/data/file_{i}.bin"
        dst_path = f"C:/target/file_{i}.bin"
        content = f"Batch Content {i} - {'X' * 500}".encode()
        file_id: str | None = None
        kind = i % 5

        if kind == 0:  # crashed before the move: source only
            platform.add_file(src_path, content)
            expected = "ABORTED"
        elif kind == 1:  # moved, COMMITTED lost: file id proves identity
            platform.add_file(dst_path, content)
            file_id = str(platform.get_file_id(Path(dst_path)))
            expected = "COMMITTED"
        elif kind == 2:  # both present
            platform.add_file(src_path, content)
            platform.add_file(dst_path, b"someone else")
            expected = "CONFLICT"
        elif kind == 3:  # destination present but not provably the moved file
            platform.add_file(dst_path, content)
            file_id = "not:this"
            expected = "CONFLICT"
        else:  # nothing left
            expected = "DESYNC"

        repo.create_operation(
            OperationRecord(
                op_id=op_id, tx_id="tx_batch", run_id="run_batch",
                src_path=src_path, dst_path=dst_path,
                file_size=len(content), src_mtime=100.0, src_file_id=file_id,
                state=OpState.PREPARED.value,
            )
        )
        expected_outcomes[op_id] = expected
    snapshot = {k: bytes(n.content) for k, n in platform.nodes.items()}

    report = CrashRecoveryEngine(repository=repo, platform_inst=platform).recover()

    assert report.recovered_count == 20
    assert len(repo.list_active_operations()) == 0
    for op_id, expected_state in expected_outcomes.items():
        rec = repo.get_operation(op_id)
        assert rec is not None
        assert rec.state == expected_state, f"{op_id} expected {expected_state}, got {rec.state}"
    # Recovery is journal-only: the set of files and their bytes are unchanged
    assert {k: bytes(n.content) for k, n in platform.nodes.items()} == snapshot


@pytest.mark.unit
def test_adversarial_real_filesystem_crash_recovery(tmp_path: Path) -> None:
    """Crash after the rename but before COMMITTED, on the real Win32 filesystem and a live SQLite journal."""
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    src_file = src_dir / "crash_real.bin"
    content = b"Live Real Disk Byte Sequence" * 1024
    src_file.write_bytes(content)

    repo = _init_repo(tmp_path / "journal.db", run_id="run_real", tx_id="tx_real")
    engine = TransactionEngine(repository=repo)
    real_update = repo.update_operation_state

    def crash_on_commit(op_id: str, state: object, **kwargs: object) -> None:
        if state == OpState.COMMITTED:
            raise OSError("process killed")
        real_update(op_id, state, **kwargs)  # type: ignore[arg-type]

    repo.update_operation_state = crash_on_commit  # type: ignore[method-assign]
    with pytest.raises(JournalUpdateError):
        engine.execute_move(src_file, dst_dir / "crash_real.bin", "tx_real", "run_real")
    repo.update_operation_state = real_update  # type: ignore[method-assign]
    assert not src_file.exists()
    assert repo.list_operations_by_tx("tx_real")[0].state == "PREPARED"

    report = CrashRecoveryEngine(repository=repo).recover()

    assert report.recovered_count == 1
    assert report.actions[0].decision == RecoveryDecision.ROLL_FORWARD
    assert (dst_dir / "crash_real.bin").read_bytes() == content
    assert repo.list_operations_by_tx("tx_real")[0].state == "COMMITTED"

    # The recovered move is reversible
    summary = RollbackManager(repository=repo).rollback(scope=RollbackTarget.TX, target_value="tx_real")
    assert summary.reverted_count == 1
    assert src_file.read_bytes() == content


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

    with pytest.raises(DestinationExistsError, match="Destination already exists"):
        engine.execute_move(
            src="C:/src/target.doc",
            dst="C:/dst/target.doc",
            tx_id=tx.tx_id,
            run_id=run.run_id,
        )

    # Verify destination is unaltered
    assert platform.nodes["c:\\dst\\target.doc"].content == dst_content
    assert platform.nodes["c:\\dst\\target.doc"].mtime_ns == orig_mtime
    # Verify source is intact
    assert platform.nodes["c:\\src\\target.doc"].content == src_content
    # The check happens before journaling: no row, in particular no ABORTED one
    assert repo.list_operations_by_tx(tx.tx_id) == []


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
    user_edited_content = b"User External Modifications - CRITICAL DATA"
    platform.add_file("C:/src/document.pdf", b"Original Content Pre-Move")

    repo = _init_repo(tmp_path / "journal.db", run_id="run_mod", tx_id="tx_mod")
    forward_move(repo, platform, "C:/src/document.pdf", "C:/dst/document.pdf", run_id="run_mod", tx_id="tx_mod")
    node = platform.nodes["c:\\dst\\document.pdf"]
    node.content = user_edited_content
    node.mtime_ns += 5_000_000_000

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

    platform.add_file("C:/src/data.csv", restoring_content)

    repo = _init_repo(tmp_path / "journal.db", run_id="run_casc", tx_id="tx_casc")
    forward_move(repo, platform, "C:/src/data.csv", "C:/dst/data.csv", run_id="run_casc", tx_id="tx_casc")
    platform.add_file("C:/src/data.csv", f_orig)
    platform.add_file("C:/src/data (restored 1).csv", f_r1)
    platform.add_file("C:/src/data (restored 2).csv", f_r2)
    platform.add_file("C:/src/data (restored 3).csv", f_r3)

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
    """Stress tests multi-step rename chain A -> B -> C -> D rolled back in strict LIFO order (real files)."""
    content = b"Chained Move History"
    dirs = [tmp_path / f"step{i}" for i in range(1, 5)]
    dirs[0].mkdir()
    files = [d / "chain.dat" for d in dirs]
    files[0].write_bytes(content)

    repo = _init_repo(tmp_path / "journal.db", run_id="run_chain", tx_id="tx_chain")
    platform = get_platform()
    for src, dst in pairwise(files):
        forward_move(repo, platform, src, dst, run_id="run_chain", tx_id="tx_chain")
    assert files[3].exists() and not files[0].exists()

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.RUN, target_value="run_chain")

    assert summary.reverted_count == 3
    # File must be back at original step1/chain.dat!
    assert files[0].read_bytes() == content
    assert not any(f.exists() for f in files[1:])


# =============================================================================
# Suite 4: Invariant I1 (Deletion Isolation AST & Purge Security)
# =============================================================================

@pytest.mark.unit
def test_adversarial_ast_no_unauthorized_deletion_calls() -> None:
    """AST check: platform.delete_file calls must stay inside purge.py."""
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
def test_adversarial_zero_byte_file_move_and_rollback(tmp_path: Path) -> None:
    """Tests move and rollback of an empty (0-byte) file."""
    platform = FakePlatform()
    platform.add_file("C:/src/empty.txt", b"")

    repo = _init_repo(tmp_path / "journal.db")
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    run = engine.begin_run(job_name="empty_test", acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)

    op = engine.execute_move(
        src="C:/src/empty.txt",
        dst="C:/dst/empty.txt",
        tx_id=tx.tx_id,
        run_id=run.run_id,
    )
    assert op.state == "COMMITTED"
    assert op.file_size == 0
    assert "c:\\dst\\empty.txt" in platform.nodes
    assert len(platform.nodes["c:\\dst\\empty.txt"].content) == 0
    platform.nodes["c:\\dst\\empty.txt"].mtime_ns = int(op.src_mtime * 1e9)  # a rename keeps the mtime

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value=tx.tx_id)
    assert summary.reverted_count == 1
    assert "c:\\src\\empty.txt" in platform.nodes
    assert "c:\\dst\\empty.txt" not in platform.nodes


@pytest.mark.unit
def test_adversarial_unicode_and_deep_paths(tmp_path: Path) -> None:
    """Tests move and rollback on Unicode filenames (Cyrillic, spaces, symbols)."""
    platform = FakePlatform()
    content = "Данные отчёта 2026 года 🚀".encode()
    src = "C:/Документы/Проекты/Годовой отчёт 2026.docx"
    dst = "C:/Архив/2026/Годовой отчёт 2026.docx"

    platform.add_file(src, content)

    repo = _init_repo(tmp_path / "journal.db")
    engine = TransactionEngine(repository=repo, platform_inst=platform)
    run = engine.begin_run(job_name="unicode_test", acquire_mutex=False)
    tx = engine.begin_transaction(run.run_id)

    op = engine.execute_move(src=src, dst=dst, tx_id=tx.tx_id, run_id=run.run_id)
    assert op.state == "COMMITTED"
    assert platform._normalize_key(dst) in platform.nodes
    assert platform.nodes[platform._normalize_key(dst)].content == content
    platform.nodes[platform._normalize_key(dst)].mtime_ns = int(op.src_mtime * 1e9)  # a rename keeps the mtime

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value=tx.tx_id)
    assert summary.reverted_count == 1
    assert platform._normalize_key(src) in platform.nodes


@pytest.mark.unit
def test_adversarial_rollback_dotfiles_and_no_extension(tmp_path: Path) -> None:
    """Verifies restored collision naming on files without extension (LICENSE) and dotfiles (.env)."""
    platform = FakePlatform()
    platform.add_file("C:/src/LICENSE", b"MIT License")
    platform.add_file("C:/src/.env", b"NEW_KEY=1")

    repo = _init_repo(tmp_path / "journal.db", run_id="run_dot", tx_id="tx_dot")
    op_lic = forward_move(repo, platform, "C:/src/LICENSE", "C:/dst/LICENSE", run_id="run_dot", tx_id="tx_dot")
    op_env = forward_move(repo, platform, "C:/src/.env", "C:/dst/.env", run_id="run_dot", tx_id="tx_dot")
    platform.add_file("C:/src/LICENSE", b"GPL License")
    platform.add_file("C:/src/.env", b"OLD_KEY=2")

    mgr = RollbackManager(repository=repo, platform_inst=platform)
    summary = mgr.rollback(scope=RollbackTarget.TX, target_value="tx_dot")
    assert summary.reverted_count == 2

    # Check restored file names
    res_lic = next(r for r in summary.results if r.op_id == op_lic.op_id)
    res_env = next(r for r in summary.results if r.op_id == op_env.op_id)

    assert res_lic.collision_renamed
    assert res_lic.restored_to.name == "LICENSE (restored 1)"

    assert res_env.collision_renamed
    assert res_env.restored_to.name == ".env (restored 1)"
