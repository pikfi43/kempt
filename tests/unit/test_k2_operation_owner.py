import pytest

from kempt.core.db.connection import open_journal
from kempt.core.tx.engine import TransactionEngine
from kempt.core.tx.errors import JournalWriteError
from kempt.platform.fake import FakePlatform


def test_operation_belongs_to_transaction_run(tmp_path):
    platform = FakePlatform()
    src, dst = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    platform.add_file(src, b"example")
    with open_journal(tmp_path / "journal.db") as db:
        engine = TransactionEngine(db, platform)
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        other = engine.begin_run(acquire_mutex=False)
        with pytest.raises(JournalWriteError):
            engine.execute_move(src, dst, tx.tx_id, other.run_id)
        assert platform.path_exists(src) and not platform.path_exists(dst)
        assert db.fetchone("SELECT count(*) FROM operations")[0] == 0


def test_missing_operation_is_not_confirmed(tmp_path):
    with open_journal(tmp_path / "journal.db") as db:
        engine = TransactionEngine(db, FakePlatform())
        with pytest.raises(ValueError, match="Operation not found"):
            engine.repository.update_operation_state("absent", "COMMITTED")
