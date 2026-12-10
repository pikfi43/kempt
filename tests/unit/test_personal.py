"""Regression coverage for the personal inbox job through the CLI."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime
from pathlib import Path

from click.testing import CliRunner

from kempt.cli.app import cli
from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.document_sort import default_document_folders
from kempt.core.models.records import (
    OperationRecord,
    RunRecord,
    TransactionRecord,
)
from kempt.core.personal import (
    Inbox,
    PersonalSettings,
    ProjectRoute,
    save_personal,
)
from kempt.core.personal_review import pending_review
from kempt.core.runner import ExitCode, KemptRunner, RunEvent
from kempt.platform.scheduler import next_daily_boundary


def test_personal_preview_cleanup_and_rollback(tmp_path: Path) -> None:
    downloads = tmp_path / "Downloads"
    desktop = tmp_path / "Desktop"
    for directory in (downloads / "Documents", desktop / "Reports", desktop / "Project"):
        directory.mkdir(parents=True)
    samples = {
        downloads / "report.pdf": b"original",
        desktop / "report.pdf": b"report for desktop",
        desktop / "unknown.xyz": b"to review",
        desktop / "Project" / "keep.pdf": b"already organized",
        downloads / "downloading.crdownload": b"incomplete",
        desktop / "locked-name.txt": b"excluded",
        desktop / "Shortcut.lnk": b"shortcut",
        downloads / "copy.pdf": b"same data",
    }
    for path, content in samples.items():
        path.write_bytes(content)
    existing = downloads / "Documents" / "report.pdf"
    existing.write_bytes(b"existing")
    (downloads / "Documents" / "copy.pdf").write_bytes(samples[downloads / "copy.pdf"])

    config_dir, data_dir = tmp_path / "settings" / "config", tmp_path / "settings" / "data"
    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[
            Inbox(
                name="Downloads",
                path=str(downloads),
                routes={"documents": "Documents", "review": "Review"},
            ),
            Inbox(
                name="Desktop",
                path=str(desktop),
                routes={"documents": "Reports", "review": "Review"},
                exclude=["locked-*"],
            ),
        ],
    )
    save_personal(config_dir, settings)
    client = CliRunner()
    command = [
        "run",
        "--events",
        "jsonl",
        "--config-dir",
        str(config_dir),
        "--data-dir",
        str(data_dir),
    ]
    preview = client.invoke(cli, [*command, "--mode", "dry-run"])
    assert preview.exit_code == 0, preview.output
    assert all(path.read_bytes() == content for path, content in samples.items())
    assert not (desktop / "Review").exists()
    assert not (data_dir / "Organized").exists()
    preview_events = [json.loads(line) for line in preview.output.splitlines()]
    assert next(evt for evt in preview_events if evt["type"] == "run_finished")["to_review"] == 2

    disabled = client.invoke(cli, [*command, "--scheduled"])
    assert disabled.exit_code == 0 and not disabled.output
    assert all(path.exists() for path in samples)
    paused = data_dir.parent / "PAUSE"
    paused.touch()
    blocked = client.invoke(cli, [*command, "--mode", "auto"])
    assert blocked.exit_code == 20, blocked.output
    paused.unlink()

    settings.enabled = True
    settings.mode = "auto"
    save_personal(config_dir, settings)
    cleanup = client.invoke(cli, [*command, "--scheduled"])
    assert cleanup.exit_code == 0, cleanup.output
    assert existing.read_bytes() == b"existing"
    assert (downloads / "Documents" / "report (2).pdf").read_bytes() == samples[
        downloads / "report.pdf"
    ]
    assert (desktop / "Reports" / "report.pdf").read_bytes() == samples[desktop / "report.pdf"]
    assert (desktop / "Review" / "unknown.xyz").read_bytes() == samples[desktop / "unknown.xyz"]
    assert (downloads / "Review" / "copy.pdf").read_bytes() == samples[downloads / "copy.pdf"]
    assert all(
        path.exists()
        for path in (
            desktop / "Project" / "keep.pdf",
            desktop / "Shortcut.lnk",
            downloads / "downloading.crdownload",
            desktop / "locked-name.txt",
        )
    )
    summary = next(
        json.loads(line) for line in cleanup.output.splitlines() if '"type": "run_finished"' in line
    )
    rolled_back = client.invoke(
        cli, ["rollback", "--run", summary["run_id"], "--data-dir", str(data_dir)]
    )
    assert rolled_back.exit_code == 0, rolled_back.output
    assert "Returned: 4" in rolled_back.output
    assert all(path.read_bytes() == content for path, content in samples.items())
    again = client.invoke(cli, [*command, "--mode", "dry-run"])
    assert again.exit_code == 0, again.output
    events = [json.loads(line) for line in again.output.splitlines()]
    assert not [event for event in events if event["type"] == "decision"]


def test_rollback_leaves_edited_file_in_place(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    original = inbox / "report.pdf"
    original.write_bytes(b"original")
    config, data = tmp_path / "config", tmp_path / "data"
    save_personal(
        config,
        PersonalSettings(
            min_age_minutes=0,
            inboxes=[
                Inbox(name="Inbox", path=str(inbox), routes={"documents": "Docs"}),
            ],
        ),
    )
    client = CliRunner()
    run = client.invoke(
        cli,
        [
            "run",
            "--events",
            "jsonl",
            "--config-dir",
            str(config),
            "--data-dir",
            str(data),
        ],
    )
    assert run.exit_code == 0, run.output
    summary = next(
        json.loads(line) for line in run.output.splitlines() if '"type": "run_finished"' in line
    )
    moved = inbox / "Docs" / "report.pdf"
    moved.write_bytes(b"edited after sorting")
    rollback = client.invoke(cli, ["rollback", "--run", summary["run_id"], "--data-dir", str(data)])
    assert rollback.exit_code == 1
    assert moved.read_bytes() == b"edited after sorting"
    assert not original.exists()


def test_schedule_boundary_uses_next_local_occurrence() -> None:
    before = datetime(2026, 12, 6, 9)
    after = datetime(2026, 12, 6, 20)
    assert next_daily_boundary("19:30", before) == datetime(2026, 12, 6, 19, 30)
    assert next_daily_boundary("19:30", after) == datetime(2026, 12, 7, 19, 30)


def test_pause_stops_after_current_file(tmp_path: Path) -> None:
    inbox = tmp_path / "Inbox"
    inbox.mkdir()
    for name in ("a.pdf", "b.pdf"):
        (inbox / name).write_bytes(name.encode())
    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[Inbox(name="Inbox", path=str(inbox), routes={"documents": "Docs"})],
    )
    events: list[RunEvent] = []

    def pause_after_move(event: RunEvent) -> None:
        events.append(event)
        if event.type == "tx_state" and event.data["state"] == "COMMITTED":
            (tmp_path / "PAUSE").touch()

    runner = KemptRunner(tmp_path / "data", event_callback=pause_after_move)
    try:
        assert runner.execute(settings, mode="auto") == ExitCode.SUCCESS
        assert (inbox / "Docs" / "a.pdf").is_file()
        assert (inbox / "b.pdf").is_file()
        assert events[-1].data["paused"] and events[-1].data["deferred"] == 1
    finally:
        runner.journal_conn.close()


def test_download_document_topics_and_review_actions(tmp_path: Path) -> None:
    downloads, desktop, config, data = (
        tmp_path / name for name in ("Downloads", "Desktop", "config", "data")
    )
    desktop.mkdir()
    (downloads / "Documents" / "Existing").mkdir(parents=True)
    (downloads / "Documents" / "Existing" / "report.txt").write_text("nested")
    (downloads / "Documents" / "neutral.txt").write_text("neutral")
    (downloads / "report-contract.txt").write_text("uncertain subject")
    (downloads / "Documents" / "report-2026.txt").write_text("old report")
    (downloads / "report-current.txt").write_text("new report")
    (desktop / "report-desktop.txt").write_text("desktop report")
    with zipfile.ZipFile(downloads / "scan.docx", "w") as archive:
        archive.writestr(
            "docProps/core.xml",
            '<properties xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Project ORION</dc:title></properties>',
        )
    for name in ("confirm.xyz", "restore.xyz"):
        (downloads / name).write_text(name)
    inbox = Inbox(
        name="Downloads",
        path=str(downloads),
        document_folders=default_document_folders(),
        routes={"documents": "Documents", "review": "Review"},
    )
    save_personal(
        config,
        PersonalSettings(
            min_age_minutes=0,
            inboxes=[
                inbox,
                Inbox(name="Desktop", path=str(desktop), routes={"documents": "Documents"}),
            ],
        ),
    )
    client = CliRunner()
    flags = ["--config-dir", str(config), "--data-dir", str(data)]
    command = ["run", "--events", "jsonl", *flags]
    preview = client.invoke(cli, [*command, "--mode", "dry-run"])
    assert preview.exit_code == 0, preview.output
    assert not (downloads / "Review").exists()
    moved = client.invoke(cli, command)
    # Two unknown files went to the review folder.
    assert moved.exit_code == ExitCode.REVIEW_PENDING, moved.output
    reports = downloads / "Documents" / default_document_folders()["reports"]
    assert (reports / "report-2026.txt").read_text() == "old report"
    assert (reports / "report-current.txt").read_text() == "new report"
    assert (downloads / "Documents" / default_document_folders()["projects"] / "scan.docx").is_file()
    assert (downloads / "Documents" / "neutral.txt").is_file()
    assert (downloads / "Documents" / "report-contract.txt").is_file()
    assert (downloads / "Documents" / "Existing" / "report.txt").is_file()
    assert (desktop / "Documents" / "report-desktop.txt").is_file()
    for action, name in (("confirm", "confirm.xyz"), ("return", "restore.xyz")):
        reviewed = downloads / "Review" / name
        with open_journal(data / "journal.db") as db:
            item = pending_review(db.raw, inbox, reviewed)
            assert item and item.original == downloads / name
        result = client.invoke(
            cli,
            [
                "review",
                "personal-action",
                action,
                *flags,
                "--source-root",
                str(downloads),
                "--file",
                str(reviewed),
                "--key",
                item.key,
            ],
        )
        assert result.exit_code == 0, result.output
        with open_journal(data / "journal.db") as db:
            assert pending_review(db.raw, inbox, reviewed) is None
    rerun = client.invoke(cli, command)
    assert rerun.exit_code == 0, rerun.output
    assert (downloads / "Review" / "confirm.xyz").is_file()
    assert (downloads / "restore.xyz").is_file()


def test_explicit_project_routes_and_ambiguous_names(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for name in ("ORION budget.txt", "ORION-ASTRA plan.txt", "neutral.txt"):
        (inbox / name).write_text("Some contents", encoding="utf-8")
    config, data = tmp_path / "config", tmp_path / "data"
    save_personal(
        config,
        PersonalSettings(
            min_age_minutes=0,
            inboxes=[
                Inbox(
                    name="Inbox",
                    path=str(inbox),
                    routes={"documents": "Documents"},
                    document_folders=default_document_folders(),
                    projects=[
                        ProjectRoute(name="ORION", keywords=["orion"]),
                        ProjectRoute(name="ASTRA", keywords=["astra"]),
                    ],
                ),
            ],
        ),
    )
    client = CliRunner()
    result = client.invoke(
        cli,
        [
            "run",
            "--events",
            "jsonl",
            "--config-dir",
            str(config),
            "--data-dir",
            str(data),
        ],
    )
    assert result.exit_code == 0, result.output
    assert (inbox / "Documents" / default_document_folders()["projects"] / "ORION" / "ORION budget.txt").is_file()
    assert (inbox / "Documents" / "ORION-ASTRA plan.txt").is_file()
    assert (inbox / "Documents" / "neutral.txt").is_file()


def test_recovery_conflict_blocks_every_run_until_acknowledged(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    candidate = inbox / "report.pdf"
    candidate.write_bytes(b"document")
    config, data = tmp_path / "config", tmp_path / "data"
    data.mkdir()
    save_personal(config, PersonalSettings(min_age_minutes=0, inboxes=[
        Inbox(name="Inbox", path=str(inbox), routes={"documents": "Docs"}),
    ]))
    with open_journal(data / "journal.db") as conn:
        repo = JournalRepository(conn)
        repo.create_run(RunRecord(run_id="old", job_name="personal-sort"))
        repo.create_transaction(TransactionRecord(tx_id="old-tx", run_id="old"))
        repo.create_operation(OperationRecord(
            op_id="old-conflict", tx_id="old-tx", run_id="old",
            src_path=str(inbox / "missing-source"),
            dst_path=str(inbox / "missing-target"), state="DESYNC",
        ))
    client = CliRunner()
    args = ["run", "--events", "jsonl", "--config-dir", str(config), "--data-dir", str(data)]
    for _ in range(2):
        blocked = client.invoke(cli, args)
        assert blocked.exit_code == 30, blocked.output
        assert candidate.exists()
    resolved = client.invoke(cli, [
        "review", "resolve-recovery", "old-conflict", "--data-dir", str(data),
    ])
    assert resolved.exit_code == 0, resolved.output
    completed = client.invoke(cli, args)
    assert completed.exit_code == 0, completed.output
    assert (inbox / "Docs" / "report.pdf").read_bytes() == b"document"


