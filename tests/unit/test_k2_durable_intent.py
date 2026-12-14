import pytest

from kempt.core.db.connection import open_journal
from kempt.core.tx.engine import TransactionEngine
from kempt.core.tx.errors import JournalWriteError
from kempt.platform.fake import FakePlatform


def test_refuse_move_inside_sql_transaction(tmp_path):
    platform = FakePlatform()
    src, dst = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    platform.add_file(src, b"example")
    with open_journal(tmp_path / "journal.db") as db:
        engine = TransactionEngine(db, platform)
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        with db.transaction(), pytest.raises(JournalWriteError):
            engine.execute_move(src, dst, tx.tx_id, run.run_id)
        assert platform.path_exists(src) and not platform.path_exists(dst)
        assert db.fetchone("SELECT count(*) FROM operations")[0] == 0
        engine.execute_move(src, dst, tx.tx_id, run.run_id)
        assert db.fetchone("SELECT state FROM operations")[0] == "COMMITTED"
