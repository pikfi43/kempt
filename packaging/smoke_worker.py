"""Exercise only a disposable local directory using the packaged CLI."""
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def smoke(worker: Path) -> None:
    with TemporaryDirectory(prefix="kempt-") as folder:
        base = Path(folder).resolve()  # CI's TEMP is an 8.3 name, which the path policy refuses
        cfg, data, inbox = base / "cfg", base / "data", base / "Inbox"
        cfg.mkdir()
        inbox.mkdir()
        src, dst = inbox / "sample.jpg", inbox / "Images" / "sample.jpg"
        payload = b"kempt smoke"
        src.write_bytes(payload)
        (cfg / "personal.toml").write_text(
            'language="en"\nmin_age_minutes=0\n[[inboxes]]\nname="Smoke"\nenabled=true\n'
            f'path={json.dumps(str(inbox), ensure_ascii=False)}\n[inboxes.routes]\nimages="Images"\n',
            encoding="utf-8",
        )
        db = data / "journal.db"
        env = dict(os.environ, KEMPT_CONFIG_DIR=str(cfg), KEMPT_DATA_DIR=str(data))

        def call(*args):
            return subprocess.run(
                [str(worker), "--lang", "en", *args, "--data-dir", str(data)],
                cwd=base, env=env, check=True, timeout=60, stdout=subprocess.PIPE, encoding="utf-8"
            ).stdout

        check(not db.exists(), "dirty fixture")
        events = [json.loads(line) for line in call(
            "run", "--mode", "auto", "--config-dir", str(cfg), "--events", "jsonl"
        ).splitlines() if line.strip()]
        start, = [e for e in events if e["type"] == "run_started"]
        end, = [e for e in events if e["type"] == "run_finished"]
        rid = start["run_id"]
        check(rid and end["run_id"] == rid and end["moves"] == 1 and end.get("errors", 0) == 0, "events")
        check(not src.exists() and dst.read_bytes() == payload, "move")
        check(db.is_file(), "missing journal")
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT state FROM operations WHERE run_id=?", (rid,)).fetchall()
            check(row == [("COMMITTED",)], "commit")
        call("rollback", "--run", rid)
        check(src.read_bytes() == payload and not dst.exists(), "rollback")
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT state FROM operations WHERE run_id=?", (rid,)).fetchall()
            check(row == [("ROLLED_BACK",)], "journal not reversed")
            check(conn.execute("PRAGMA integrity_check").fetchone() == ("ok",), "integrity")
        print("OK: fresh journal -> COMMITTED -> ROLLED_BACK")


if __name__ == "__main__":
    smoke(Path(sys.argv[1]).resolve(strict=True))
