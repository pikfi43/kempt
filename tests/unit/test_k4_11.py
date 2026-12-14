from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from kempt.cli.commands import review


@pytest.mark.parametrize("action", ["move", "return"])
def test_review_passes_checked_file_id(monkeypatch, tmp_path, action):
    inbox = SimpleNamespace(path=str(tmp_path))
    file = tmp_path / "Review" / "sample.txt"
    file.parent.mkdir()
    file.write_text("sample", encoding="utf-8")
    platform, engine, guard = MagicMock(), MagicMock(), MagicMock()
    platform.get_file_id.return_value = "checked-id"
    guard.check_operation.return_value = (True, None)
    pending = SimpleNamespace(key="k", original=tmp_path / "sample.txt", op_id=None)
    engine.execute_move.side_effect = OSError("stop at boundary")
    monkeypatch.setattr(review, "load_personal", lambda _: SimpleNamespace(inboxes=[inbox]))
    monkeypatch.setattr(review, "get_platform", lambda: platform)
    monkeypatch.setattr(review, "open_journal", MagicMock())
    monkeypatch.setattr(review, "pending_review", lambda *_: pending)
    monkeypatch.setattr(review, "personal_file_key", lambda *_: "k")
    monkeypatch.setattr(review, "PolicyGuard", lambda **_: guard)
    monkeypatch.setattr(review, "is_link", lambda _: False)
    monkeypatch.setattr(review, "check_inbox", lambda *_: None)
    monkeypatch.setattr(review, "sanitize_filename_component", lambda v: v)
    monkeypatch.setattr(review, "JournalRepository", MagicMock())
    monkeypatch.setattr(review, "TransactionEngine", lambda **kw: engine)
    result = CliRunner().invoke(review.personal_action, [
        action, "--source-root", str(tmp_path), "--file", str(file),
        "--key", "k", "--target-folder", "Docs", "--data-dir", str(tmp_path),
    ])
    assert isinstance(result.exception, OSError)
    platform.get_file_id.assert_called_once_with(file)
    assert engine.execute_move.call_args.kwargs["expected_file_id"] == "checked-id"
    assert file.read_text(encoding="utf-8") == "sample"
