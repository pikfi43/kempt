import sqlite3
from unittest.mock import Mock

import pytest

from kempt.core import personal_review
from kempt.core.personal import Inbox


@pytest.mark.parametrize("recorded", ["older", None])
def test_unknown_origin_is_not_a_return_target(tmp_path, monkeypatch, recorded):
    folder = tmp_path / "Review"
    folder.mkdir()
    path = folder / "note.txt"
    path.write_text("note", encoding="utf-8")
    inbox = Inbox(name="inbox", path=str(tmp_path), routes={"review": "Review"})
    monkeypatch.setattr(personal_review, "checked_review_folder", lambda _: folder)
    platform = Mock()
    platform.get_file_id.return_value = "current"
    monkeypatch.setattr(personal_review, "get_platform", lambda: platform, raising=False)
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE review_queue(item_id,status,reason);
            CREATE TABLE runs(run_id,job_name);
            CREATE TABLE operations(op_id,src_path,dst_path,run_id,state,file_size,src_mtime,
                                    created_at,src_file_id);
            INSERT INTO runs VALUES ('r','personal-sort');
        """)
        db.execute("INSERT INTO operations VALUES ('a',?,?,'r','COMMITTED',4,?,0,?)",
                   (str(tmp_path / "note.txt"), str(path), path.stat().st_mtime, recorded))
        item = personal_review.pending_review(db, inbox, path)
        assert item is not None and item.original is None
        assert item.op_id == ("a" if recorded is None else None)
    finally:
        db.close()
