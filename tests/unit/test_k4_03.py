from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from kempt.cli.commands import rollback
from kempt.gui.services.runner_service import RunnerService


def test_history_forwards_stable_id():
    svc = SimpleNamespace(is_running=False, data_dir="data", _start=Mock())
    RunnerService.start_rollback_file(svc, "a.txt", "op1")
    assert svc._start.call_args.args[0] == [
        "rollback", "--file", "a.txt", "--expect-op", "op1", "--data-dir", "data",
    ]


@pytest.mark.parametrize("ids", [[], ["op2"], ["op1", "op2"], ["op1"]])
def test_history_returns_only_the_selected_operation_under_lock(monkeypatch, tmp_path, ids):
    (tmp_path / "journal.db").touch()
    mgr, conn, platform = Mock(), Mock(), Mock()
    lock = platform.acquire_runner_mutex.return_value

    def find(path):
        assert path == "a.txt"
        platform.acquire_runner_mutex.assert_called_once()
        lock.release.assert_not_called()
        return [SimpleNamespace(op_id=item) for item in ids]

    mgr.repo.list_committed_operations_for_rollback_file.side_effect = find
    mgr.rollback.return_value = SimpleNamespace(
        scope="file", target_value="a.txt", results=[], reverted_count=0, skipped_count=0,
        total_operations=1,
    )
    monkeypatch.setattr(rollback, "get_platform", lambda: platform)
    monkeypatch.setattr(rollback, "open_journal", lambda _: conn)
    monkeypatch.setattr(rollback, "RollbackManager", lambda **kw: mgr)
    monkeypatch.setattr(rollback, "CrashRecoveryEngine", Mock())
    result = CliRunner().invoke(rollback.rollback_cmd, [
        "--file", "a.txt", "--expect-op", "op1", "--data-dir", str(tmp_path),
    ])
    lock.release.assert_called_once()
    conn.close.assert_called_once()
    if "op1" in ids:
        assert result.exit_code == 0, result.output
        assert mgr.rollback.call_args.kwargs["only_op_id"] == "op1"
    else:
        assert result.exit_code == 1
        assert "no longer available" in result.output
        mgr.rollback.assert_not_called()
