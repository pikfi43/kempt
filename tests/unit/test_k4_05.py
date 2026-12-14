from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kempt.gui.services import runner_service


@pytest.mark.parametrize("failure", ["command", "start"])
def test_failed_launch_leaves_no_phantom_process(monkeypatch, tmp_path, failure):
    service = SimpleNamespace(is_running=False, process=Mock(), _cancel_file=None)
    command = Mock(return_value=("worker", []))
    monkeypatch.setattr(runner_service, "cli_command", command)
    (command if failure == "command" else service.process.start).side_effect = OSError("start failed")
    with pytest.raises(OSError):
        runner_service.RunnerService._start(service, ["run"], tmp_path / "marker")
    assert not service.is_running
    assert service._cancel_file is None
