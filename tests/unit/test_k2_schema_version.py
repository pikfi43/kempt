import pytest

from kempt.core.db.connection import open_journal
from kempt.core.db.schema import CURRENT_SCHEMA_VERSION, apply_migrations


def test_newer_schema_is_not_accepted_as_current(tmp_path):
    with open_journal(tmp_path / "journal.db", auto_migrate=False) as db:
        db.execute(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION + 1}")
        with pytest.raises(ValueError, match="Unsupported journal schema"):
            apply_migrations(db)
        assert db.fetchone("PRAGMA user_version")[0] == CURRENT_SCHEMA_VERSION + 1
        assert db.fetchone("SELECT count(*) FROM sqlite_master")[0] == 0
