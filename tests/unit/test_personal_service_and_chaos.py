"""Integration & chaos tests for PersonalService, Review move+learn, RunnerService, and crash safety."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from kempt.cli.app import cli
from kempt.core.db.connection import open_journal
from kempt.core.ml.l2_knn import L2KNNClassifier, scoped_profile_id
from kempt.core.personal import Inbox, PersonalSettings, personal_file_key, save_personal
from kempt.core.tx.recovery import CrashRecoveryEngine
from kempt.core.utils.hashing import hash_file_blake3
from kempt.gui.services.personal_service import PersonalService, suggested_inbox
from kempt.gui.services.runner_service import RunnerService


@pytest.mark.unit
def test_personal_service_lifecycle_get_save_review_history(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()

    inbox_dir = tmp_path / "Downloads"
    inbox_dir.mkdir()
    (inbox_dir / "Documents").mkdir()
    review_dir = inbox_dir / "_На проверку"
    review_dir.mkdir()
    sample = review_dir / "mystery.xyz"
    sample.write_bytes(b"opaque")

    svc = PersonalService(cfg, data)
    suggested = suggested_inbox(inbox_dir, "Загрузки", organize_documents=True)
    assert suggested.routes["documents"] == "Documents"
    assert suggested.document_folders["contracts"] == "Contracts"

    settings = PersonalSettings(
        enabled=False,
        min_age_minutes=0,
        on_ac_only=True,
        skip_fullscreen=True,
        inboxes=[suggested],
    )
    with patch("kempt.gui.services.personal_service.personal_task_status", return_value={
        "registered": False, "matches_config": True, "next_run": None, "state": "Unknown",
    }), patch("kempt.gui.services.personal_service.startup_enabled", return_value=False):
        saved = svc.save(settings.model_dump_json())
        assert saved["ok"] is True
        assert saved["review_count"] == 1
        assert saved["l2_profiles"] == 0
        assert svc.review_folder(str(inbox_dir)) == review_dir
        assert svc.history() == {"items": [], "next_cursor": None}
        assert svc.conflicts() == []
        assert svc.run_operations("nonexistent") == []


@pytest.mark.unit
def test_review_move_and_learn_cli_updates_l2_and_moves_file(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()

    inbox_dir = tmp_path / "Downloads"
    review_dir = inbox_dir / "_На проверку"
    review_dir.mkdir(parents=True)
    mystery = review_dir / "orion_draft.xyz"
    mystery.write_bytes(b"draft payload for orion")

    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[Inbox(name="Downloads", path=str(inbox_dir), routes={"review": "_На проверку"})],
    )
    save_personal(cfg, settings)
    key = personal_file_key(mystery, mystery.lstat())

    runner = CliRunner()
    res = runner.invoke(
        cli,
        [
            "review",
            "personal-action",
            "move",
            "--source-root",
            str(inbox_dir),
            "--file",
            str(mystery),
            "--key",
            key,
            "--target-folder",
            "Documents/Проекты/ORION",
            "--config-dir",
            str(cfg),
            "--data-dir",
            str(data),
        ],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output.strip().splitlines()[-1])
    assert payload["type"] == "review_done"

    moved = inbox_dir / "Documents" / "Проекты" / "ORION" / "orion_draft.xyz"
    assert moved.is_file()
    assert not mystery.exists()

    # Verify persistent L2 model learned an exemplar WITHOUT inflating Wilson decisions
    l2 = L2KNNClassifier.load(data / "l2_profiles.json")
    pid = scoped_profile_id(inbox_dir, "Documents/Проекты/ORION")
    assert pid in l2.projects
    prof = l2.projects[pid]
    assert prof.label == "Documents/Проекты/ORION"
    assert prof.total_decisions == 0
    assert prof.successful_decisions == 0
    assert len(prof.exemplars) == 1

    # Verify PersonalService.run_operations exposes the committed move
    svc = PersonalService(cfg, data)
    runs = svc.history()["items"]
    assert len(runs) >= 1
    ops = svc.run_operations(runs[0]["run_id"])
    assert any(Path(op["dst_path"]) == moved for op in ops)


@pytest.mark.unit
def test_runner_service_cancel_creates_cancel_marker(tmp_path: Path) -> None:
    svc = RunnerService(data_dir=tmp_path / "data", config_dir=tmp_path / "config")
    # Not running -> no-op
    assert svc.cancel_run()["ok"] is True

    # Simulate running -> touches CANCEL marker
    svc.is_running = True
    svc._cancel_file = tmp_path / "CANCEL-test"
    res = svc.cancel_run()
    assert res["ok"] is True
    assert (tmp_path / "CANCEL-test").exists()


@pytest.mark.integration
def test_chaos_real_subprocess_interrupt_preserves_every_file_hash(tmp_path: Path) -> None:
    """Real subprocess execution + crash recovery invariant: zero bytes lost, all BLAKE3 hashes intact."""
    cfg = tmp_path / "config"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()

    inbox_dir = tmp_path / "Downloads"
    inbox_dir.mkdir()
    old = time.time() - 7200

    expected_hashes: dict[str, str] = {}
    for idx in range(25):
        f = inbox_dir / f"doc_{idx:02d}.txt"
        f.write_text(f"Отчёт по проекту #{idx}\n" + ("данные " * 200), encoding="utf-8")
        os.utime(f, (old, old))
        expected_hashes[f.name] = hash_file_blake3(f)

    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[
            Inbox(
                name="Downloads",
                path=str(inbox_dir),
                routes={"documents": "Documents", "review": "_Review"},
            )
        ],
    )
    save_personal(cfg, settings)

    # Launch real CLI worker subprocess and interrupt mid-flight (or let it finish)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "kempt",
            "run",
            "--events",
            "jsonl",
            "--mode",
            "auto",
            "--events",
            "jsonl",
            "--config-dir",
            str(cfg),
            "--data-dir",
            str(data),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    time.sleep(0.15)
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)

    # Reconcile any interrupted operations with CrashRecoveryEngine
    journal_path = data / "journal.db"
    if journal_path.is_file():
        with open_journal(journal_path) as conn:
            CrashRecoveryEngine(repository=conn).recover(
                search_roots=[inbox_dir, inbox_dir / "Documents"]
            )

    # Strict Conservation Invariant: EVERY file must exist at src or dst with identical BLAKE3 hash
    found_hashes: dict[str, str] = {}
    for p in inbox_dir.rglob("doc_*.txt"):
        if ".kempt_quarantine" not in p.parts:
            found_hashes[p.name] = hash_file_blake3(p)

    assert found_hashes == expected_hashes
