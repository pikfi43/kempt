"""Regressions for per-run cancellation, L2 feedback and packaged commands."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from click.testing import CliRunner
from PySide6.QtCore import QProcess

from kempt.cli.app import cli
from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.models.records import (
    OperationRecord,
    ReviewItemRecord,
    RunRecord,
    TransactionRecord,
)
from kempt.core.personal import Inbox, PersonalSettings, personal_file_key, save_personal
from kempt.core.runner import ExitCode, KemptRunner
from kempt.gui.services.runner_service import RunnerService
from kempt.platform.fake import FakePlatform
from kempt.platform.process import cli_command, gui_command


def test_auto_run_events_use_journal_run_id(tmp_path: Path) -> None:
    inbox, config, data = tmp_path / "inbox", tmp_path / "config", tmp_path / "data"
    inbox.mkdir()
    data.mkdir()
    (inbox / "sample.pdf").write_bytes(b"sample")
    save_personal(config, PersonalSettings(min_age_minutes=0, inboxes=[
        Inbox(name="Inbox", path=str(inbox), routes={"documents": "Documents"}),
    ]))
    result = CliRunner().invoke(cli, [
        "run", "--events", "jsonl", "--mode", "auto",
        "--config-dir", str(config), "--data-dir", str(data),
    ])
    assert result.exit_code == 0, result.output
    events = [json.loads(line) for line in result.output.splitlines() if line.startswith("{")]
    started = next(event for event in events if event["type"] == "run_started")
    finished = next(event for event in events if event["type"] == "run_finished")
    assert started["run_id"] == finished["run_id"]
    rolled_back = CliRunner().invoke(cli, ["rollback", "--run", started["run_id"], "--data-dir", str(data)])
    assert rolled_back.exit_code == 0, rolled_back.output
    assert (inbox / "sample.pdf").read_bytes() == b"sample"


def test_review_resolves_legacy_aliases_once(tmp_path: Path) -> None:
    root, data, config = tmp_path / "inbox", tmp_path / "data", tmp_path / "config"
    review = root / "Review"
    review.mkdir(parents=True)
    data.mkdir()
    file = review / "sample.abc"
    file.write_bytes(b"sample")
    save_personal(config, PersonalSettings(inboxes=[
        Inbox(name="Inbox", path=str(root), routes={"review": "Review"})
    ]))
    key = personal_file_key(file, file.lstat())
    with open_journal(data / "journal.db") as conn:
        repo = JournalRepository(conn)
        repo.create_run(RunRecord(run_id="r", job_name="personal-sort"))
        repo.create_transaction(TransactionRecord(tx_id="t", run_id="r"))
        repo.create_operation(OperationRecord(
            op_id="op", run_id="r", tx_id="t", src_path=str(root / file.name),
            dst_path=str(file), state="COMMITTED", file_size=file.stat().st_size,
            src_mtime=file.stat().st_mtime,
        ))
        repo.create_review_item(ReviewItemRecord(
            item_id=key, op_id="op", src_path=str(root / file.name),
            proposed_dst=str(file), reason="Suggested",
        ))
    classifier = L2KNNClassifier()
    classifier.register_project("project", str(root / "Target"))
    classifier.track_prediction(key, "project")
    classifier.track_prediction("op", "project")
    classifier.save(data / "l2_profiles.json")
    result = CliRunner().invoke(cli, [
        "review", "personal-action", "confirm", "--source-root", str(root), "--file", str(file),
        "--key", key, "--config-dir", str(config), "--data-dir", str(data),
    ])
    assert result.exit_code == 0, result.output
    loaded = L2KNNClassifier.load(data / "l2_profiles.json")
    # Confirming in place is neutral: no outcome recorded, both aliases dropped.
    assert loaded.projects["project"].total_decisions == 0
    assert loaded.projects["project"].successful_decisions == 0
    assert not loaded.tracked_predictions


def test_rollback_resolves_legacy_aliases_once(tmp_path: Path) -> None:
    root, data = tmp_path / "inbox", tmp_path / "data"
    review = root / "Review"
    review.mkdir(parents=True)
    data.mkdir()
    source, file = root / "sample.abc", review / "sample.abc"
    file.write_bytes(b"sample")
    key = personal_file_key(file, file.lstat())
    from kempt.platform import get_platform
    with open_journal(data / "journal.db") as conn:
        repo = JournalRepository(conn)
        repo.create_run(RunRecord(run_id="r", job_name="personal-sort"))
        repo.create_transaction(TransactionRecord(tx_id="t", run_id="r"))
        repo.create_operation(OperationRecord(
            op_id="op", run_id="r", tx_id="t", src_path=str(source),
            dst_path=str(file), state="COMMITTED", file_size=file.stat().st_size,
            src_mtime=file.stat().st_mtime, src_file_id=str(get_platform().get_file_id(file)),
        ))
        repo.create_review_item(ReviewItemRecord(
            item_id=key, op_id="op", src_path=str(source), proposed_dst=str(file), reason="Suggested",
        ))
    classifier = L2KNNClassifier()
    classifier.register_project("project", str(root / "Target"))
    classifier.track_prediction(key, "project")
    classifier.track_prediction("op", "project")
    classifier.save(data / "l2_profiles.json")
    result = CliRunner().invoke(cli, ["rollback", "--run", "r", "--data-dir", str(data)])
    assert result.exit_code == 0, result.output
    loaded = L2KNNClassifier.load(data / "l2_profiles.json")
    assert loaded.projects["project"].total_decisions == 1
    assert loaded.projects["project"].successful_decisions == 0
    assert not loaded.tracked_predictions
    assert source.read_bytes() == b"sample"


def test_review_move_to_different_folder_counts_one_rejection(tmp_path: Path) -> None:
    root, data, config = tmp_path / "inbox", tmp_path / "data", tmp_path / "config"
    review = root / "Review"
    review.mkdir(parents=True)
    data.mkdir()
    file = review / "sample.abc"
    file.write_bytes(b"sample")
    save_personal(config, PersonalSettings(inboxes=[
        Inbox(name="Inbox", path=str(root), routes={"review": "Review"})
    ]))
    key = personal_file_key(file, file.lstat())
    with open_journal(data / "journal.db") as conn:
        repo = JournalRepository(conn)
        repo.create_run(RunRecord(run_id="r", job_name="personal-sort"))
        repo.create_transaction(TransactionRecord(tx_id="t", run_id="r"))
        repo.create_operation(OperationRecord(
            op_id="op", run_id="r", tx_id="t", src_path=str(root / file.name),
            dst_path=str(file), state="COMMITTED", file_size=file.stat().st_size,
            src_mtime=file.stat().st_mtime,
        ))
        repo.create_review_item(ReviewItemRecord(
            item_id=key, op_id="op", src_path=str(root / file.name),
            proposed_dst=str(file), reason="Suggested",
        ))
    classifier = L2KNNClassifier()
    classifier.register_project("old", str(root / "Predicted"))
    classifier.track_prediction(key, "old")
    classifier.track_prediction("op", "old")
    classifier.save(data / "l2_profiles.json")
    result = CliRunner().invoke(cli, [
        "review", "personal-action", "move", "--source-root", str(root), "--file", str(file),
        "--key", key, "--target-folder", "Other", "--config-dir", str(config), "--data-dir", str(data),
    ])
    assert result.exit_code == 0, result.output
    loaded = L2KNNClassifier.load(data / "l2_profiles.json")
    assert loaded.projects["old"].total_decisions == 1
    assert loaded.projects["old"].successful_decisions == 0
    assert not loaded.tracked_predictions
    assert (root / "Other" / file.name).read_bytes() == b"sample"


def test_cancel_marker_isolated_from_competing_run(tmp_path: Path) -> None:
    platform = FakePlatform()
    data = tmp_path / "data"
    first_token, second_token = uuid4().hex, uuid4().hex
    marker = tmp_path / f"CANCEL-{first_token}"
    data.mkdir()
    marker.touch()
    lock = platform.acquire_runner_mutex()
    runner = KemptRunner(data, platform_inst=platform, event_callback=lambda _: None)
    try:
        result = runner.execute(PersonalSettings(), cancel_token=second_token)
        assert result == ExitCode.WARNING_SKIP
        assert marker.exists()
    finally:
        lock.release()
        runner.journal_conn.close()


def test_immediate_cancellation_is_not_lost(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    source = inbox / "document.txt"
    source.write_text("sample")
    config, data = tmp_path / "config", tmp_path / "data"
    save_personal(config, PersonalSettings(min_age_minutes=0, inboxes=[
        Inbox(name="Inbox", path=str(inbox), routes={"documents": "Documents"})
    ]))
    token = uuid4()
    marker = tmp_path / f"CANCEL-{token.hex}"
    marker.touch()
    result = CliRunner().invoke(cli, [
        "run", "--events", "jsonl", "--config-dir", str(config), "--data-dir", str(data),
        "--cancel-token", str(token),
    ])
    assert result.exit_code == ExitCode.WARNING_SKIP, result.output
    assert source.exists()
    assert not marker.exists()


def test_cancel_rejected_for_unsupported_action_and_marker_cleaned(tmp_path: Path) -> None:
    from unittest.mock import MagicMock

    service = RunnerService(tmp_path / "data", tmp_path / "config")
    service.is_running = True
    assert service.cancel_run()["ok"] is False
    service._cancel_file = tmp_path / f"CANCEL-{uuid4().hex}"
    marker = service._cancel_file
    assert service.cancel_run()["ok"] is True
    assert marker.exists()
    service.process = MagicMock()
    service.process.readAllStandardOutput.return_value = b""
    service.process.readAllStandardError.return_value = b""
    service._on_finished(0, QProcess.ExitStatus.NormalExit)
    assert not marker.exists()
    assert service._cancel_file is None


def test_packaged_commands_use_worker_and_gui(monkeypatch, tmp_path: Path) -> None:
    import sys
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Kempt.exe"))
    executable, args = cli_command(["run", "--mode", "dry-run"])
    assert Path(executable) == tmp_path / "worker" / "KemptCLI" / "KemptCLI.exe"
    assert args == ["run", "--mode", "dry-run"]
    executable, args = gui_command(["--minimized"])
    assert Path(executable) == tmp_path / "Kempt.exe"
    assert args == ["gui", "--minimized"]


def test_scheduled_task_runs_without_console_window(monkeypatch, tmp_path: Path) -> None:
    import sys

    from kempt.platform.scheduler import personal_task_action

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    for launched_from in (tmp_path / "Kempt.exe", tmp_path / "worker" / "KemptCLI" / "KemptCLI.exe"):
        monkeypatch.setattr(sys, "executable", str(launched_from))
        executable, args = personal_task_action(tmp_path / "config", tmp_path / "data")
        assert Path(executable) == tmp_path / "Kempt.exe"
        assert args.startswith("run --scheduled ")
        assert "--job" not in args

    monkeypatch.setattr(sys, "frozen", False)
    pythonw = tmp_path / "py" / "pythonw.exe"
    pythonw.parent.mkdir()
    pythonw.touch()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "py" / "python.exe"))
    executable, args = personal_task_action(tmp_path / "config", tmp_path / "data")
    assert Path(executable) == pythonw
    assert args.startswith("-m kempt run --scheduled ")
