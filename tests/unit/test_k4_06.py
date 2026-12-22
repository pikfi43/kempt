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
    assert yml.index("python packaging/smoke_worker.py") < yml.index("gh release create")


def test_only_the_publish_job_can_write():
    yml = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    build, publish = yml.split("\n  publish:\n")
    assert "permissions:" not in build.split("\njobs:\n")[1] and "contents: read" in build
    assert "contents: write" in publish and "pip install" not in publish
    for workflow in (ROOT / ".github/workflows").glob("*.yml"):
        for line in workflow.read_text(encoding="utf-8").splitlines():
            if "uses:" in line:
                assert len(line.split("@")[1].split()[0]) == 40, f"not pinned to a commit: {line}"


@pytest.mark.parametrize("broken", [False, True])
def test_smoke_checks_content_not_only_exit(monkeypatch, broken):
    smoke = runpy.run_path(str(ROOT / "packaging/smoke_worker.py"))["smoke"]

    def worker(args, *, cwd, **kw):
        cfg = tomllib.loads((cwd / "cfg/personal.toml").read_text(encoding="utf-8"))
        root = Path(cfg["inboxes"][0]["path"])
        moves = [
            (root / "sample.jpg", root / "Images" / "sample.jpg"),
            (root / "scan 001.pdf", root / "Documents" / "Finance" / "scan 001.pdf"),
        ]
        data = cwd / "data"
        data.mkdir(exist_ok=True)
        with closing(sqlite3.connect(data / "journal.db", isolation_level=None)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS operations (run_id TEXT, state TEXT)")
            if "dry-run" in args:
                return SimpleNamespace(stdout=json.dumps(
                    {"type": "dry_run_summary", "plan_id": "p", "moves": 2}
                ))
            if "run" in args:
                assert args[args.index("--plan") + 1] == "p"
                for src, dst in moves:
                    dst.parent.mkdir(parents=True)
                    src.rename(dst)
                    conn.execute("INSERT INTO operations VALUES ('r','COMMITTED')")
                events = [{"type": "run_started", "run_id": "r"},
                          {"type": "run_finished", "run_id": "r", "moves": 2}]
                return SimpleNamespace(stdout="\n".join(map(json.dumps, events)))
            assert args[3:6] == ["rollback", "--run", "r"]
            for src, dst in moves:
                dst.rename(src)
            if broken:
                moves[0][0].write_bytes(b"not original")
            conn.execute("UPDATE operations SET state='ROLLED_BACK'")
            return SimpleNamespace(stdout="")

    monkeypatch.setattr(subprocess, "run", worker)
    if broken:
        with pytest.raises(RuntimeError, match="rollback"):
            smoke(Path("test-worker"))
    else:
        smoke(Path("test-worker"))
