import pytest

from kempt.core.db.connection import DatabaseError, open_journal


def test_interrupt_releases_writer_and_discards_uncommitted_change(tmp_path):
    with open_journal(tmp_path / "journal.db") as db:
        db.execute("CREATE TABLE sample(n INTEGER)")
        with pytest.raises(KeyboardInterrupt), db.transaction():
            db.execute("INSERT INTO sample VALUES (1)")
            raise KeyboardInterrupt
        assert not db.in_transaction
        assert db.fetchone("SELECT count(*) FROM sample")[0] == 0


def test_inner_interrupt_rolls_back_only_savepoint(tmp_path):
    with open_journal(tmp_path / "journal.db") as db:
        db.execute("CREATE TABLE sample(n INTEGER)")
        with db.transaction():
            db.execute("INSERT INTO sample VALUES (1)")
            with pytest.raises(KeyboardInterrupt), db.transaction():
                db.execute("INSERT INTO sample VALUES (2)")
                raise KeyboardInterrupt
        assert db.fetchone("SELECT sum(n) FROM sample")[0] == 1


def test_script_cannot_force_commit_of_outer_scope(tmp_path):
    with open_journal(tmp_path / "journal.db") as db:
        db.execute("CREATE TABLE sample(n INTEGER)")
        with pytest.raises(DatabaseError), db.transaction():
            db.execute("INSERT INTO sample VALUES (1)")
            db.executescript("SELECT 1;")
        assert db.fetchone("SELECT count(*) FROM sample")[0] == 0
