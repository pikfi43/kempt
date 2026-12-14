import json
import runpy
import sqlite3
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_release_roundtrip_is_mandatory():
    yml = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert yml.index("Expand-Archive") < yml.index("python packaging/smoke_worker.py")
    assert yml.index("python packaging/smoke_worker.py") < yml.index("action-gh-release")


@pytest.mark.parametrize("broken", [False, True])
def test_smoke_checks_content_not_only_exit(monkeypatch, broken):
    smoke = runpy.run_path(str(ROOT / "packaging/smoke_worker.py"))["smoke"]

    def worker(args, *, cwd, **kw):
        cfg = tomllib.loads((cwd / "cfg/personal.toml").read_text(encoding="utf-8"))
        root = Path(cfg["inboxes"][0]["path"])
        src, dst = root / "sample.jpg", root / "Images" / "sample.jpg"
        data = cwd / "data"
        data.mkdir(exist_ok=True)
        with closing(sqlite3.connect(data / "journal.db", isolation_level=None)) as conn:
            if "run" in args:
                dst.parent.mkdir()
                src.rename(dst)
                conn.execute("CREATE TABLE operations (run_id TEXT, state TEXT)")
                conn.execute("INSERT INTO operations VALUES ('r','COMMITTED')")
                events = [{"type": "run_started", "run_id": "r"},
                          {"type": "run_finished", "run_id": "r", "moves": 1}]
                return SimpleNamespace(stdout="\n".join(map(json.dumps, events)))
            assert args[3:6] == ["rollback", "--run", "r"]
            dst.rename(src)
            if broken:
                src.write_bytes(b"not original")
            conn.execute("UPDATE operations SET state='ROLLED_BACK'")
            return SimpleNamespace(stdout="")

    monkeypatch.setattr(subprocess, "run", worker)
    if broken:
        with pytest.raises(RuntimeError, match="rollback"):
            smoke(Path("test-worker"))
    else:
        smoke(Path("test-worker"))
