"""CLI and planner UX regressions: text output, review counters, --since guard, AppData message."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from kempt.cli.app import cli
from kempt.cli.commands.rollback import parse_since
from kempt.core.personal import Inbox, PersonalSettings, check_inbox, save_personal
from kempt.core.planner.policy import PolicyGuard


def _setup(tmp_path: Path) -> tuple[Path, Path, Path]:
    inbox, config, data = tmp_path / "inbox", tmp_path / "config", tmp_path / "data"
    inbox.mkdir()
    (inbox / "a.pdf").write_bytes(b"a")
    (inbox / "mystery.xyz").write_bytes(b"x")
    save_personal(config, PersonalSettings(min_age_minutes=0, inboxes=[
        Inbox(name="Inbox", path=str(inbox), routes={"documents": "Docs", "review": "Review"}),
    ]))
    return inbox, config, data


@pytest.mark.unit
def test_text_events_are_human_readable(tmp_path: Path) -> None:
    _, config, data = _setup(tmp_path)
    result = CliRunner().invoke(cli, [
        "run", "--mode", "dry-run", "--config-dir", str(config), "--data-dir", str(data),
    ])
    assert result.exit_code == 0, result.output
    assert not any(line.startswith("{") for line in result.output.splitlines())
    assert "dry run without moves" in result.output
    assert "Done: moved 2, to review 1" in result.output


@pytest.mark.unit
def test_dry_run_and_finish_report_the_same_review_count(tmp_path: Path) -> None:
    _, config, data = _setup(tmp_path)
    result = CliRunner().invoke(cli, [
        "run", "--mode", "dry-run", "--events", "jsonl",
        "--config-dir", str(config), "--data-dir", str(data),
    ])
    events = {e["type"]: e for e in map(json.loads, result.output.splitlines())}
    assert events["dry_run_summary"]["to_review"] == events["run_finished"]["to_review"] == 1


@pytest.mark.unit
def test_old_scheduled_task_arguments_still_work(tmp_path: Path) -> None:
    _, config, data = _setup(tmp_path)
    result = CliRunner().invoke(cli, [
        "run", "--job", "personal-sort", "--mode", "dry-run",
        "--config-dir", str(config), "--data-dir", str(data),
    ])
    assert result.exit_code == 0, result.output
    rejected = CliRunner().invoke(cli, ["run", "--job", "daily-sort", "--config-dir", str(config)])
    assert rejected.exit_code != 0


@pytest.mark.unit
def test_since_rejects_garbage_future_and_unforced_long_ranges() -> None:
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    for raw in ("0", "yesterday", ""):
        with pytest.raises(click.BadParameter):
            parse_since(raw, force=False, now=now)
    with pytest.raises(click.BadParameter):
        parse_since("2026-12-12T12:00+00:00", force=False, now=now)
    with pytest.raises(click.BadParameter, match="--force"):
        parse_since("2026-12-01T12:00+00:00", force=False, now=now)
    assert parse_since("2026-12-01T12:00+00:00", force=True, now=now) == "2026-12-01T12:00:00+00:00"
    assert parse_since("2026-12-11T11:00+00:00", force=False, now=now) == "2026-12-11T11:00:00+00:00"


@pytest.mark.unit
def test_since_naive_time_is_local(monkeypatch) -> None:
    local = (datetime.now() - timedelta(hours=1)).replace(microsecond=0)
    parsed = datetime.fromisoformat(parse_since(local.isoformat(), force=False))
    assert parsed == local.astimezone(UTC)


@pytest.mark.unit
@pytest.mark.skipif(not os.environ.get("APPDATA"), reason="needs %APPDATA%")
def test_appdata_inbox_is_skipped_with_an_explanation() -> None:
    with pytest.raises(ValueError, match="AppData"):
        check_inbox(Path(os.environ["APPDATA"]), PolicyGuard())


@pytest.mark.unit
def test_lang_option_switches_cli_output_between_english_and_russian(tmp_path: Path) -> None:
    from kempt.core import i18n

    _, config, data = _setup(tmp_path)
    args = ["run", "--mode", "dry-run", "--config-dir", str(config), "--data-dir", str(data)]
    english = CliRunner().invoke(cli, args)
    assert "Done: moved 2, to review 1" in english.output
    assert "Готово" not in english.output

    i18n.reset()
    russian = CliRunner().invoke(cli, ["--lang", "ru", *args])
    assert russian.exit_code == 0, russian.output
    assert "Готово: перемещено 2, на проверку 1" in russian.output
    assert "Done:" not in russian.output


@pytest.mark.unit
def test_rollback_since_error_is_localized() -> None:
    from kempt.core import i18n

    with pytest.raises(click.BadParameter, match="specify a date and time"):
        parse_since("garbage", force=False)
    i18n.set_language("ru")
    with pytest.raises(click.BadParameter, match="укажите дату и время"):
        parse_since("garbage", force=False)


@pytest.mark.unit
def test_default_folders_follow_language_and_aliases_accept_both(tmp_path: Path) -> None:
    from kempt.core import i18n
    from kempt.core.document_sort import default_document_folders
    from kempt.gui.services.personal_service import suggested_inbox

    assert default_document_folders()["reports"] == "Reports"
    assert suggested_inbox(tmp_path, "Inbox").routes["review"] == "_Review"
    i18n.set_language("ru")
    assert default_document_folders()["reports"] == "Отчёты"
    assert suggested_inbox(tmp_path, "Inbox").routes["review"] == "_На проверку"
    i18n.set_language("en")
    (tmp_path / "Изображения").mkdir()
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "Договоры").mkdir()
    found = suggested_inbox(tmp_path, "Inbox", organize_documents=True)
    assert found.routes["images"] == "Изображения"
    assert found.document_folders["contracts"] == "Договоры"
    assert found.document_folders["reports"] == "Reports"
