from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from kempt.cli.commands import rollback


@pytest.mark.parametrize("failure", ["lock", "open", "manager", "close"])
def test_rollback_respects_writer_lifetime(monkeypatch, tmp_path, failure):
    (tmp_path / "journal.db").touch()
    platform, conn, manager = Mock(), Mock(), Mock()
    lock = platform.acquire_runner_mutex.return_value
    opened = Mock(return_value=conn)
    if failure == "lock":
        platform.acquire_runner_mutex.side_effect = OSError("busy")
    elif failure == "open":
        opened.side_effect = OSError("opening")
    elif failure == "manager":
        manager.side_effect = OSError("manager")
    else:
        manager.return_value.rollback.side_effect = OSError("rollback")
        conn.close.side_effect = OSError("close")
    monkeypatch.setattr(rollback, "get_platform", lambda: platform)
    monkeypatch.setattr(rollback, "open_journal", opened)
    monkeypatch.setattr(rollback, "RollbackManager", manager)
    result = CliRunner().invoke(rollback.rollback_cmd, ["--run", "r", "--data-dir", str(tmp_path)])
    assert result.exit_code != 0
    if failure == "lock":
        opened.assert_not_called()
    else:
        lock.release.assert_called_once()
    if failure in {"manager", "close"}:
        conn.close.assert_called_once()
