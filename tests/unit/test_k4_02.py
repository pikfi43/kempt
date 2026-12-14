from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from kempt.cli.commands import rollback


@pytest.mark.parametrize("args", [
    ["--run", "r", "--file", "one.txt"],
    ["--tx", "t", "--since", "invalid"],
    ["--file", "", "--run", "r"],
])
def test_explicit_scopes_are_exclusive(monkeypatch, tmp_path, args):
    (tmp_path / "journal.db").touch()
    opened = Mock(side_effect=AssertionError("must not open the journal"))
    monkeypatch.setattr(rollback, "open_journal", opened)
    result = CliRunner().invoke(rollback.rollback_cmd, [*args, "--data-dir", str(tmp_path)])
    opened.assert_not_called()
    assert result.exit_code == 2
    assert "--file" in result.output
