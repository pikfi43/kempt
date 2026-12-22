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


def pdf_with_text(text: str) -> bytes:
    """A one-page PDF whose only topic signal is inside the page, not in its name."""
    stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def smoke(worker: Path) -> None:
    with TemporaryDirectory(prefix="kempt-") as folder:
        base = Path(folder).resolve()  # CI's TEMP is an 8.3 name, which the path policy refuses
        cfg, data, inbox = base / "cfg", base / "data", base / "Inbox"
        cfg.mkdir()
        inbox.mkdir()
        image, image_dst = inbox / "sample.jpg", inbox / "Images" / "sample.jpg"
        paper, paper_dst = inbox / "scan 001.pdf", inbox / "Documents" / "Finance" / "scan 001.pdf"
        payload = b"kempt smoke"
        image.write_bytes(payload)
        paper.write_bytes(pdf_with_text("Invoice 2026"))
        (cfg / "personal.toml").write_text(
            'language="en"\nmin_age_minutes=0\n[[inboxes]]\nname="Smoke"\nenabled=true\n'
            f'path={json.dumps(str(inbox), ensure_ascii=False)}\n'
            '[inboxes.routes]\nimages="Images"\ndocuments="Documents"\n'
            '[inboxes.document_folders]\nfinance="Finance"\n',
            encoding="utf-8",
        )
        db = data / "journal.db"
        env = dict(os.environ, KEMPT_CONFIG_DIR=str(cfg), KEMPT_DATA_DIR=str(data))

        def call(*args):
            return subprocess.run(
                [str(worker), "--lang", "en", *args, "--data-dir", str(data)],
                cwd=base, env=env, check=True, timeout=120, stdout=subprocess.PIPE, encoding="utf-8"
            ).stdout

        def events(*args):
            out = call("run", *args, "--config-dir", str(cfg), "--events", "jsonl")
            return [json.loads(line) for line in out.splitlines() if line.strip()]

        def states(run_id):
            with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                rows = conn.execute("SELECT state FROM operations WHERE run_id=?", (run_id,)).fetchall()
                check(conn.execute("PRAGMA integrity_check").fetchone() == ("ok",), "integrity")
            return sorted(row[0] for row in rows)

        check(not db.exists(), "dirty fixture")
        preview = events("--mode", "dry-run")
        plan, = [e for e in preview if e["type"] == "dry_run_summary"]
        check(plan["moves"] == 2 and image.exists() and paper.exists(), "preview")

        late = inbox / "late.jpg"  # appears after the preview and must not be moved
        late.write_bytes(payload)
        applied = events("--mode", "auto", "--plan", plan["plan_id"])
        start, = [e for e in applied if e["type"] == "run_started"]
        end, = [e for e in applied if e["type"] == "run_finished"]
        rid = start["run_id"]
        check(rid and end["run_id"] == rid and end["moves"] == 2 and end.get("errors", 0) == 0, "events")
        check(not image.exists() and image_dst.read_bytes() == payload, "move")
        check(paper_dst.is_file() and late.exists(), "PDF topic from content, plan only")
        check(states(rid) == ["COMMITTED", "COMMITTED"], "commit")

        call("rollback", "--run", rid)
        check(image.read_bytes() == payload and paper.is_file() and not image_dst.exists(), "rollback")
        check(states(rid) == ["ROLLED_BACK", "ROLLED_BACK"], "journal not reversed")
        print("OK: preview -> confirmed move (PDF read in the helper) -> rollback")


if __name__ == "__main__":
    smoke(Path(sys.argv[1]).resolve(strict=True))
