from unittest.mock import Mock

import pytest

from kempt.core.db.connection import open_journal
from kempt.core.tx.engine import TransactionEngine
from kempt.core.tx.errors import TransactionEngineError
from kempt.platform.fake import FakePlatform


def test_identity_must_still_be_readable_after_prepare(tmp_path, monkeypatch):
    platform = FakePlatform()
    src, dst = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    platform.add_file(src, b"example")
    with open_journal(tmp_path / "journal.db") as db:
        engine = TransactionEngine(db, platform)
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        real_id = platform.get_file_id
        expected = str(real_id(src))

        def unavailable_after_prepare(path):
            if db.fetchone("SELECT count(*) FROM operations")[0]:
                raise OSError("temporary identity read failure")
            return real_id(path)

        monkeypatch.setattr(platform, "get_file_id", unavailable_after_prepare)
        with pytest.raises(TransactionEngineError):
            engine.execute_move(src, dst, tx.tx_id, run.run_id)
        assert db.fetchone("SELECT state FROM operations")[0] == "ABORTED"
        assert platform.path_exists(src) and not platform.path_exists(dst)
        monkeypatch.setattr(platform, "get_file_id", real_id)
        with pytest.raises(TransactionEngineError):
            engine.execute_move(src, dst, tx.tx_id, run.run_id, expected_file_id="stale")
        assert db.fetchone("SELECT count(*) FROM operations")[0] == 1
        engine.execute_move(src, dst, tx.tx_id, run.run_id, expected_file_id=expected)
        assert str(real_id(dst)) == expected


def test_failed_move_without_file_ids_is_aborted_not_unknown(tmp_path, monkeypatch):
    platform = FakePlatform()
    src, dst = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    platform.add_file(src, b"example")
    monkeypatch.setattr(platform, "get_file_id", Mock(side_effect=OSError("no file ids")))
    monkeypatch.setattr(platform, "move_file_atomic", Mock(side_effect=PermissionError("in use")))
    with open_journal(tmp_path / "journal.db") as db:
        engine = TransactionEngine(db, platform)
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        with pytest.raises(PermissionError):
            engine.execute_move(src, dst, tx.tx_id, run.run_id)
        assert db.fetchone("SELECT state FROM operations")[0] == "ABORTED"


def test_missing_ack_preserves_recoverable_intent(tmp_path, monkeypatch):
    platform = FakePlatform()
    src, dst = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    platform.add_file(src, b"example")
    with open_journal(tmp_path / "journal.db") as db:
        engine = TransactionEngine(db, platform)
        run = engine.begin_run(acquire_mutex=False)
        tx = engine.begin_transaction(run.run_id)
        move = platform.move_file_atomic

        def missing_ack(source, target):
            move(source, target)
            raise OSError("simulated missing acknowledgement")

        monkeypatch.setattr(platform, "move_file_atomic", missing_ack)
        from kempt.core.tx.errors import JournalUpdateError, MoveOutcomeUnknownError

        with pytest.raises((JournalUpdateError, OSError)) as caught:
            engine.execute_move(src, dst, tx.tx_id, run.run_id)
        assert platform.path_exists(dst) and not platform.path_exists(src)
        assert db.fetchone("SELECT state FROM operations")[0] == "PREPARED"
        assert isinstance(caught.value, MoveOutcomeUnknownError)
