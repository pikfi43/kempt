"""Choices the user makes must not destroy the history or be ignored."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from kempt.cli.app import cli
from kempt.core.db import open_journal
from kempt.core.personal import Inbox, PersonalSettings, personal_file_key, save_personal
from kempt.gui.services.personal_service import PersonalService


@pytest.mark.parametrize("save", ["backup_history", "export_history"])
def test_a_history_copy_cannot_replace_kempts_own_files(tmp_path: Path, save: str) -> None:
    config, data = tmp_path / "config", tmp_path / "data"
    save_personal(config, PersonalSettings())
    open_journal(data / "journal.db").close()
    before = (data / "journal.db").read_bytes()
    service = PersonalService(config, data)

    for target in (data / "journal.db", data / "JOURNAL.DB", data / "journal.db-wal"):
        with pytest.raises(ValueError):
            getattr(service, save)(str(target))
    assert (data / "journal.db").read_bytes() == before

    getattr(service, save)(str(tmp_path / "copy"))
    assert (tmp_path / "copy").stat().st_size > 0


@pytest.mark.parametrize("read_content", [False, True])
def test_review_learning_opens_documents_only_when_allowed(
    tmp_path: Path, read_content: bool
) -> None:
    inbox, config, data = tmp_path / "inbox", tmp_path / "config", tmp_path / "data"
    held = inbox / "_Review" / "paper.txt"
    held.parent.mkdir(parents=True)
    held.write_text("zebrafish genome", encoding="utf-8")
    save_personal(config, PersonalSettings(
        read_content=read_content,
        inboxes=[Inbox(name="Inbox", path=str(inbox), routes={"review": "_Review"})],
    ))

    result = CliRunner().invoke(cli, [
        "review", "personal-action", "move", "--source-root", str(inbox), "--file", str(held),
        "--key", personal_file_key(held, held.lstat()), "--target-folder", "Science",
        "--config-dir", str(config), "--data-dir", str(data),
    ])

    assert result.exit_code == 0, result.output
    learned = (data / "l2_profiles.json").read_text(encoding="utf-8")
    assert ("zebrafish" in learned) is read_content
