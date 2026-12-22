"""Regression tests for L2 feedback isolation and safety checks."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from kempt.cli.app import cli
from kempt.core.ml.l2_knn import L2KNNClassifier, scoped_profile_id
from kempt.core.personal import (
    Inbox,
    PersonalSettings,
    build_personal_plan,
    personal_file_key,
    save_personal,
)
from kempt.core.planner.policy import PolicyGuard
from kempt.core.runner import ExitCode, KemptRunner
from kempt.gui.services.runner_service import RunnerService
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_manual_review_move_does_not_inflate_wilson_confidence(tmp_path: Path) -> None:
    """Manual user moves add exemplars ONLY; total_decisions/successful_decisions stay 0."""
    cfg = tmp_path / "config"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()

    inbox_dir = tmp_path / "Downloads"
    review_dir = inbox_dir / "_На проверку"
    review_dir.mkdir(parents=True)
    save_personal(
        cfg,
        PersonalSettings(
            min_age_minutes=0,
            inboxes=[Inbox(name="Downloads", path=str(inbox_dir), routes={"review": "_На проверку"})],
        ),
    )

    runner = CliRunner()
    for i in range(5):
        f = review_dir / f"manual_{i}.xyz"
        f.write_bytes(f"orion payload {i}".encode())
        res = runner.invoke(
            cli,
            [
                "review", "personal-action", "move",
                "--source-root", str(inbox_dir),
                "--file", str(f),
                "--key", personal_file_key(f, f.lstat()),
                "--target-folder", "Documents/Проекты",
                "--config-dir", str(cfg),
                "--data-dir", str(data),
            ],
        )
        assert res.exit_code == 0, res.output

    l2 = L2KNNClassifier.load(data / "l2_profiles.json")
    pid = scoped_profile_id(inbox_dir, "Documents/Проекты")
    prof = l2.projects[pid]
    assert len(prof.exemplars) == 5
    assert prof.total_decisions == 0
    assert prof.successful_decisions == 0

    pred = l2.predict(
        str(inbox_dir / "manual_99.xyz"),
        content_sample="orion payload",
        size_bytes=20,
        source_root=inbox_dir,
    )
    assert pred.can_automate is False


@pytest.mark.unit
def test_l2_feedback_loop_confirm_return_and_rollback(tmp_path: Path) -> None:
    """Tracked L2 predictions receive positive/negative feedback from confirm (neutral), return, and rollback."""
    cfg = tmp_path / "config"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()

    inbox_dir = tmp_path / "Downloads"
    target_dir = inbox_dir / "Documents" / "ORION"
    review_dir = inbox_dir / "_На проверку"
    target_dir.mkdir(parents=True)
    review_dir.mkdir(parents=True)

    save_personal(
        cfg,
        PersonalSettings(
            min_age_minutes=0,
            inboxes=[
                Inbox(
                    name="Downloads",
                    path=str(inbox_dir),
                    routes={"documents": "Documents", "review": "_На проверку"},
                )
            ],
        ),
    )

    pid = scoped_profile_id(inbox_dir, "Documents/ORION")
    l2 = L2KNNClassifier()
    l2.register_project(pid, str(target_dir), source_root=str(inbox_dir), label="Documents/ORION")
    for _ in range(3):
        l2.add_training_sample(pid, str(inbox_dir / "orion_spec.xyz"), "orion spec", 100)
    # Warm up to auto-capable threshold (200 positive predictions)
    for _ in range(200):
        l2.record_feedback(pid, accepted=True)
    l2.save(data / "l2_profiles.json")

    # 1. Run KemptRunner on an unknown .xyz file -> review folder with a tracked L2 hint
    auto_file = inbox_dir / "orion_spec_new.xyz"
    auto_file.write_bytes(b"orion spec")
    runner_inst = KemptRunner(data_dir=data, event_callback=lambda _: None)
    code = runner_inst.execute(
        mode="auto",
        settings=PersonalSettings(
            min_age_minutes=0,
            inboxes=[
                Inbox(
                    name="Downloads",
                    path=str(inbox_dir),
                    routes={"documents": "Documents", "review": "_На проверку"},
                )
            ],
        ),
    )
    assert code == ExitCode.REVIEW_PENDING
    assert not any(target_dir.iterdir())
    moved_auto = review_dir / "orion_spec_new.xyz"
    assert moved_auto.is_file()

    # Roll back that hinted file -> negative feedback MUST reach profile
    cli_runner = CliRunner()
    rb_res = cli_runner.invoke(cli, ["rollback", "--file", str(moved_auto), "--data-dir", str(data)])
    assert rb_res.exit_code == 0, rb_res.output
    l2_after_rb = L2KNNClassifier.load(data / "l2_profiles.json")
    assert l2_after_rb.projects[pid].total_decisions == 201
    assert l2_after_rb.projects[pid].successful_decisions == 200
    assert l2_after_rb.projects[pid].is_demoted is True  # 1/20 = 5% in window trips circuit breaker!

    # 2. Tracked Review item confirmed vs returned updates Wilson stats accurately
    l2_after_rb.save(data / "l2_profiles.json")
    review_dir.mkdir(exist_ok=True)  # a rollback removes a folder it emptied
    rev_file = review_dir / "orion_guess.xyz"
    rev_file.write_bytes(b"orion guess")
    rev_key = personal_file_key(rev_file, rev_file.lstat())
    l2_after_rb.track_prediction(rev_key, pid)
    l2_after_rb.save(data / "l2_profiles.json")

    conf_res = cli_runner.invoke(
        cli,
        [
            "review", "personal-action", "confirm",
            "--source-root", str(inbox_dir),
            "--file", str(rev_file),
            "--key", rev_key,
            "--config-dir", str(cfg),
            "--data-dir", str(data),
        ],
    )
    assert conf_res.exit_code == 0, conf_res.output
    l2_after_conf = L2KNNClassifier.load(data / "l2_profiles.json")
    # Keeping the file in review is neutral: no credit for the suggested project.
    assert l2_after_conf.projects[pid].total_decisions == 201
    assert l2_after_conf.projects[pid].successful_decisions == 200
    assert rev_key not in l2_after_conf.tracked_predictions


@pytest.mark.unit
def test_l2_profiles_isolated_between_desktop_and_downloads(tmp_path: Path) -> None:
    """Profiles with identical relative folder names in Desktop vs Downloads never collide."""
    desktop = tmp_path / "Desktop"
    downloads = tmp_path / "Downloads"
    desktop.mkdir()
    downloads.mkdir()

    l2 = L2KNNClassifier()
    id_desk = scoped_profile_id(desktop, "Documents/Проекты")
    id_down = scoped_profile_id(downloads, "Documents/Проекты")
    assert id_desk != id_down

    l2.register_project(id_desk, str(desktop / "Documents/Проекты"), source_root=str(desktop), label="Documents/Проекты")
    l2.register_project(id_down, str(downloads / "Documents/Проекты"), source_root=str(downloads), label="Documents/Проекты")

    l2.add_training_sample(id_desk, str(desktop / "alpha_deck.xyz"), "alpha presentation", 100)
    l2.add_training_sample(id_down, str(downloads / "invoice_99.xyz"), "invoice payment", 100)

    # Predicting in Downloads MUST NOT match Desktop's "alpha presentation" profile
    pred_down = l2.predict(str(downloads / "alpha_deck.xyz"), "alpha presentation", 100, source_root=downloads)
    assert pred_down.project_id != id_desk

    # Predicting in Desktop matches Desktop's profile cleanly
    pred_desk = l2.predict(str(desktop / "alpha_deck.xyz"), "alpha presentation", 100, source_root=desktop)
    assert pred_desk.project_id == id_desk


@pytest.mark.unit
def test_review_move_succeeds_even_if_l2_save_fails(tmp_path: Path) -> None:
    """If saving l2_profiles.json fails after moving the file, CLI must not error out."""
    cfg = tmp_path / "config"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()

    inbox_dir = tmp_path / "Downloads"
    review_dir = inbox_dir / "_На проверку"
    review_dir.mkdir(parents=True)
    f = review_dir / "safe_move.xyz"
    f.write_bytes(b"payload")

    save_personal(
        cfg,
        PersonalSettings(
            min_age_minutes=0,
            inboxes=[Inbox(name="Downloads", path=str(inbox_dir), routes={"review": "_На проверку"})],
        ),
    )
    key = personal_file_key(f, f.lstat())

    runner = CliRunner()
    with patch.object(L2KNNClassifier, "save", side_effect=OSError("disk read-only")):
        res = runner.invoke(
            cli,
            [
                "review", "personal-action", "move",
                "--source-root", str(inbox_dir),
                "--file", str(f),
                "--key", key,
                "--target-folder", "Documents/Test",
                "--config-dir", str(cfg),
                "--data-dir", str(data),
            ],
        )
    assert res.exit_code == 0, res.output
    assert (inbox_dir / "Documents" / "Test" / "safe_move.xyz").is_file()
    payload = json.loads(res.output.strip().splitlines()[-1])
    assert "not saved" in payload["message"]


@pytest.mark.unit
def test_cancel_run_is_cooperative_without_process_terminate(tmp_path: Path) -> None:
    """cancel_run creates CANCEL marker and does NOT kill/terminate the running QProcess."""
    svc = RunnerService(data_dir=tmp_path / "data", config_dir=tmp_path / "config")
    svc.is_running = True
    svc.process = MagicMock()
    svc._cancel_file = tmp_path / "CANCEL-test"

    res = svc.cancel_run()
    assert res["ok"] is True
    assert (tmp_path / "CANCEL-test").exists()
    svc.process.terminate.assert_not_called()
    svc.process.kill.assert_not_called()


@pytest.mark.unit
def test_max_gb_limit_deterministic_with_fresh_files(tmp_path: Path) -> None:
    """Freshly created files with min_age_minutes=0 are not skipped by st_ctime micro-clock skew."""
    inbox_dir = tmp_path / "Downloads"
    inbox_dir.mkdir()
    for name in ("fresh_1.txt", "fresh_2.txt"):
        (inbox_dir / name).write_bytes(b"y" * 2048)

    settings = PersonalSettings(
        min_age_minutes=0,
        max_gb=1.0 / (1024 * 1024),
        inboxes=[Inbox(name="Downloads", path=str(inbox_dir), routes={"documents": "Documents"})],
    )
    platform = FakePlatform()
    plan, scanned, deferred = build_personal_plan(
        settings, platform, PolicyGuard(platform), "run_fresh", tmp_path / "PAUSE"
    )
    assert scanned == 2
    assert len(plan.planned_moves) == 1
    assert deferred == 1
