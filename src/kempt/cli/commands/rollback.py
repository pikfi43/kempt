"""CLI 'rollback' command for reversing executed file transactions."""

from __future__ import annotations

import sys
from pathlib import Path

import click

from kempt.core.config.loader import get_default_data_dir
from kempt.core.db.connection import open_journal
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.models.records import RollbackTarget, utc_now_iso
from kempt.core.personal import personal_file_key
from kempt.core.personal_review import RETURNED
from kempt.core.tx import RollbackManager
from kempt.platform import get_platform


@click.command(name="rollback")
@click.option("--tx", "tx_id", help="Rollback specific transaction ID.")
@click.option("--run", "run_id", help="Rollback entire run ID.")
@click.option("--file", "file_path", help="Rollback operations involving a specific file path.")
@click.option("--since", "since_time", help="Rollback operations since an ISO-8601 timestamp.")
@click.option(
    "--relocate-modified",
    is_flag=True,
    default=False,
    help="Safely relocate user-modified destination files back to source rather than skipping.",
)
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases.",
)
def rollback_cmd(
    tx_id: str | None,
    run_id: str | None,
    file_path: str | None,
    since_time: str | None,
    relocate_modified: bool,
    data_dir: Path | None,
) -> None:
    """Roll back previous file reorganization operations."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    if not journal_path.exists():
        click.echo("No journal database found to roll back.", err=True)
        sys.exit(1)

    # Determine scope
    scope: RollbackTarget
    target_val: str

    if tx_id:
        scope = RollbackTarget.TX
        target_val = tx_id
    elif run_id:
        scope = RollbackTarget.RUN
        target_val = run_id
    elif file_path:
        scope = RollbackTarget.FILE
        target_val = file_path
    elif since_time:
        scope = RollbackTarget.SINCE
        target_val = since_time
    else:
        click.echo("Error: Please specify one of --tx, --run, --file, or --since.", err=True)
        sys.exit(1)

    conn = open_journal(journal_path)
    platform = get_platform()
    mgr = RollbackManager(repository=conn, platform_inst=platform)

    try:
        mutex = platform.acquire_runner_mutex(timeout_ms=500)
    except Exception as exc:
        raise click.ClickException(f"Kempt is busy: {exc}") from exc
    try:
        summary = mgr.rollback(
            scope=scope,
            target_value=target_val,
            relocate_modified=relocate_modified,
        )
        now = utc_now_iso()
        for result in summary.results:
            if result.status != "ROLLED_BACK" or not result.restored_to.is_file():
                continue
            key = personal_file_key(result.restored_to, result.restored_to.stat())
            conn.execute(
                """INSERT INTO review_queue
                   (item_id,src_path,tier,reason,status,created_at,resolved_at)
                   VALUES (?,?,'L1',?,'rejected',?,?)
                   ON CONFLICT(item_id) DO UPDATE SET reason=excluded.reason,
                   status=excluded.status,resolved_at=excluded.resolved_at""",
                (key, str(result.restored_to), RETURNED, now, now),
            )
        l2_path = dt_dir / "l2_profiles.json"
        if l2_path.is_file():
            try:
                l2 = L2KNNClassifier.load(l2_path)
                updated = False
                for result in summary.results:
                    if result.status == "ROLLED_BACK":
                        row = conn.fetchone(
                            "SELECT item_id FROM review_queue WHERE op_id = ? ORDER BY created_at DESC LIMIT 1",
                            (result.op_id,),
                        )
                        if row:
                            resolved = l2.resolve_review_feedback(row["item_id"], result.op_id, accepted=False)
                        else:
                            resolved = l2.resolve_prediction_feedback(result.op_id, accepted=False)
                        updated = resolved or updated
                if updated:
                    l2.save(l2_path)
            except Exception:
                pass
    finally:
        mutex.release()
        conn.close()

    click.echo(f"\nRollback Summary ({summary.scope.upper()}={summary.target_value}):")
    click.echo(f"  Operations Reverted: {summary.reverted_count}")
    click.echo(f"  Operations Skipped:  {summary.skipped_count}")
    for res in summary.results:
        click.echo(f"  - [{res.status}] {res.original_dst} -> {res.restored_to}")
        if res.warning:
            click.echo(f"    Warning: {res.warning}")
    click.echo("")

    sys.exit(1 if summary.skipped_count else 0)
