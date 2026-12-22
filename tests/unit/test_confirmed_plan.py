"""A manual cleanup applies the previewed list and nothing else."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.personal import Inbox, PersonalSettings
from kempt.core.runner import ExitCode, KemptRunner, RunEvent


def _settings(inbox: Path, **changes: object) -> PersonalSettings:
    routes = {"documents": "Documents", "images": "Images"}
    return PersonalSettings(
        min_age_minutes=0, inboxes=[Inbox(name="Inbox", path=str(inbox), routes=routes)]
    ).model_copy(update=changes)


class Session:
    def __init__(self, tmp_path: Path) -> None:
        self.inbox = tmp_path / "inbox"
        self.inbox.mkdir()
        self.events: list[RunEvent] = []
        self.runner = KemptRunner(tmp_path / "data", event_callback=self.events.append)

    def add(self, name: str, text: str = "sample") -> Path:
        path = self.inbox / name
        path.write_text(text, encoding="utf-8")
        return path

    def preview(self, settings: PersonalSettings) -> str:
        self.events.clear()
        assert self.runner.execute(settings, mode="dry-run") == ExitCode.SUCCESS
        return next(e.data["plan_id"] for e in self.events if e.type == "dry_run_summary")

    def apply(self, settings: PersonalSettings, plan_id: str) -> ExitCode:
        self.events.clear()
        return self.runner.execute(settings, mode="auto", plan_id=plan_id)

    def items(self) -> dict[str, str]:
        run = self.runner.journal_conn.fetchone(
            "SELECT run_id FROM runs WHERE mode = 'auto' ORDER BY started_at DESC LIMIT 1"
        )
        return {
            Path(item.src_path).name: item.status
            for item in self.runner.repo.list_run_items(run["run_id"])
        }


@pytest.fixture
def session(tmp_path: Path):
    value = Session(tmp_path)
    yield value
    value.runner.journal_conn.close()


def test_file_added_after_preview_is_left_alone(session: Session) -> None:
    session.add("first.txt")
    settings = _settings(session.inbox)
    plan_id = session.preview(settings)
    late = session.add("late.txt")

    assert session.apply(settings, plan_id) == ExitCode.SUCCESS
    assert (session.inbox / "Documents" / "first.txt").is_file()
    assert late.is_file()
    assert session.items() == {"first.txt": "moved"}


def test_changed_and_occupied_files_are_skipped_with_a_reason(session: Session) -> None:
    changed = session.add("changed.txt")
    blocked = session.add("blocked.txt", "mine")
    gone = session.add("gone.txt")
    session.add("fine.txt")
    settings = _settings(session.inbox)
    plan_id = session.preview(settings)

    changed.write_text("edited after the preview", encoding="utf-8")
    (session.inbox / "Documents").mkdir()
    (session.inbox / "Documents" / "blocked.txt").write_text("someone else", encoding="utf-8")
    gone.unlink()

    assert session.apply(settings, plan_id) == ExitCode.ERROR
    assert changed.read_text(encoding="utf-8") == "edited after the preview"
    assert blocked.read_text(encoding="utf-8") == "mine"
    assert (session.inbox / "Documents" / "blocked.txt").read_text(encoding="utf-8") == "someone else"
    assert sorted(p.name for p in (session.inbox / "Documents").iterdir()) == ["blocked.txt", "fine.txt"]
    assert session.items() == {
        "changed.txt": "blocked", "blocked.txt": "blocked", "gone.txt": "blocked", "fine.txt": "moved",
    }
    run = session.runner.journal_conn.fetchone(
        "SELECT status, outcome FROM runs WHERE mode = 'auto'"
    )
    assert (run["status"], run["outcome"]) == ("completed", "partial")


def test_plan_is_refused_after_rules_change_or_reuse(session: Session) -> None:
    source = session.add("note.txt")
    settings = _settings(session.inbox)
    plan_id = session.preview(settings)

    edited = _settings(session.inbox)
    edited.inboxes[0].routes["documents"] = "Elsewhere"
    assert session.apply(edited, plan_id) == ExitCode.ERROR
    assert source.is_file() and not (session.inbox / "Elsewhere").exists()
    assert any(e.type == "plan_rejected" for e in session.events)

    # A schedule-only change does not invalidate the confirmed list.
    assert session.apply(settings.model_copy(update={"at": "07:00"}), plan_id) == ExitCode.SUCCESS
    assert session.apply(settings, plan_id) == ExitCode.ERROR


def test_only_the_newest_preview_can_be_applied(session: Session) -> None:
    session.add("note.txt")
    settings = _settings(session.inbox)
    older = session.preview(settings)
    newer = session.preview(settings)

    assert session.apply(settings, older) == ExitCode.ERROR
    assert session.apply(settings, newer) == ExitCode.SUCCESS


def test_stopping_midway_records_what_was_left(session: Session, tmp_path: Path) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        session.add(name)
    settings = _settings(session.inbox)
    plan_id = session.preview(settings)

    def stop_after_first(event: RunEvent) -> None:
        session.events.append(event)
        if event.type == "tx_state":
            (tmp_path / "CANCEL-stop").touch()

    session.runner.event_callback = stop_after_first
    session.events.clear()
    assert session.runner.execute(settings, cancel_token="stop", plan_id=plan_id) == ExitCode.SUCCESS
    assert session.items() == {"a.txt": "moved", "b.txt": "cancelled", "c.txt": "cancelled"}
    finished = next(e.data for e in session.events if e.type == "run_finished")
    assert (finished["status"], finished["deferred"]) == ("STOPPED", 2)
    run = session.runner.journal_conn.fetchone("SELECT outcome FROM runs WHERE mode = 'auto'")
    assert run["outcome"] == "stopped"
