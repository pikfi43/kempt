from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from kempt.cli.commands import run


@pytest.mark.parametrize(
    ("enabled", "saved", "args", "expected"),
    [
        (True, "auto", ["--mode", "dry-run"], "dry-run"),
        (True, "auto", [], "auto"),
        (True, "dry-run", [], "dry-run"),
        (True, "dry-run", ["--mode", "auto"], "dry-run"),
        (False, "auto", ["--mode", "dry-run"], None),
    ],
)
def test_schedule_cannot_promote_preview(monkeypatch, tmp_path, enabled, saved, args, expected):
    (tmp_path / run.CONFIG_FILE).touch()
    cfg = SimpleNamespace(language="en", enabled=enabled, mode=saved)
    monkeypatch.setattr(run, "load_personal", lambda _: cfg)
    runner = Mock()
    runner.execute.return_value = 0
    monkeypatch.setattr(run, "KemptRunner", lambda **kw: runner)
    result = CliRunner().invoke(run.run_cmd, [
        "--scheduled", "--config-dir", str(tmp_path), "--data-dir", str(tmp_path), *args,
    ])
    assert result.exit_code == 0, result.output
    if expected is None:
        runner.execute.assert_not_called()
    else:
        runner.execute.assert_called_once()
        assert runner.execute.call_args.kwargs["mode"] == expected
