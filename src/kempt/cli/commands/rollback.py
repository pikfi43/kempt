"""CLI 'rollback' command for reversing executed file transactions."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import click

from kempt.core.config.loader import get_default_data_dir
from kempt.core.db.connection import open_journal
from kempt.core.i18n import t
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.models.records import RollbackTarget, utc_now_iso
from kempt.core.personal import personal_file_key
from kempt.core.personal_review import RETURNED
from kempt.core.tx import RollbackManager
from kempt.platform import get_platform


def parse_since(raw: str, *, force: bool, now: datetime | None = None) -> str:
    """Validates ``--since`` and returns it as a UTC ISO-8601 string comparable with the journal."""
    try:
        moment = datetime.fromisoformat(raw.strip())
    except ValueError as exc:
        raise click.BadParameter(
            t("rollback.since_invalid"), param_hint="--since"
        ) from exc
    if moment.tzinfo is None:
        moment = moment.astimezone()  # the user types local Windows time
    moment = moment.astimezone(UTC)
    current = now or datetime.now(UTC)
    if moment > current:
        raise click.BadParameter(t("rollback.since_future"), param_hint="--since")
    if current - moment > timedelta(hours=24) and not force:
        raise click.BadParameter(
            t("rollback.since_too_old"),
            param_hint="--since",
        )
    return moment.isoformat()


@click.command(name="rollback")
@click.option("--tx", "tx_id", help="Rollback specific transaction ID.")
@click.option("--run", "run_id", help="Rollback entire run ID.")
@click.option("--expect-op", hidden=True)
@click.option("--file", "file_path", help="Rollback operations involving a specific file path.")
@click.option(
    "--since",
    "since_time",
    help="Rollback operations since a local date and time, e.g. 2026-12-10T18:00.",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Required with --since when it reaches more than 24 hours back.",
)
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
    expect_op: str | None,
    since_time: str | None,
    relocate_modified: bool,
    force: bool,
    data_dir: Path | None,
) -> None:
    """Roll back previous file reorganization operations."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    if not journal_path.exists():
        click.echo(t("rollback.no_journal"), err=True)
        sys.exit(1)

    scope: RollbackTarget
    target_val: str

    scopes = [value for value in (tx_id, run_id, file_path, since_time) if value is not None]
    if len(scopes) != 1 or not scopes[0].strip():
        raise click.UsageError(t("rollback.no_scope"))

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
        target_val = parse_since(since_time, force=force)
    else:
        click.echo(t("rollback.no_scope"), err=True)
        sys.exit(1)

    platform = get_platform()
    conn = None

    try:
        mutex = platform.acquire_runner_mutex(timeout_ms=500)
    except Exception as exc:
        raise click.ClickException(t("rollback.busy", error=exc)) from exc
    try:
        conn = open_journal(journal_path)
        mgr = RollbackManager(repository=conn, platform_inst=platform)
        if expect_op is not None:
            if not expect_op or scope != RollbackTarget.FILE:
                raise click.UsageError(t("rollback.no_scope"))
            candidates = mgr.repo.list_committed_operations_for_rollback_file(target_val)
            if expect_op not in [op.op_id for op in candidates]:
                raise click.ClickException(t("rollback.changed"))
        summary = mgr.rollback(
            scope=scope,
            target_value=target_val,
            relocate_modified=relocate_modified,
            only_op_id=expect_op,
        )
        now = utc_now_iso()
        for result in summary.results:
            returned = result.status == "ROLLED_BACK" or result.file_returned
            if not returned or not result.restored_to.is_file():
                continue
            key = personal_file_key(result.restored_to, result.restored_to.stat())
            try:
                conn.execute(
                    """INSERT INTO review_queue
                       (item_id,src_path,tier,reason,status,created_at,resolved_at)
                       VALUES (?,?,'L1',?,'rejected',?,?)
                       ON CONFLICT(item_id) DO UPDATE SET reason=excluded.reason,
                       status=excluded.status,resolved_at=excluded.resolved_at""",
                    (key, str(result.restored_to), RETURNED, now, now),
                )
            except Exception as exc:
                # The file is already back; still print the summary.
                click.echo(t("rollback.warning", warning=exc), err=True)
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
        try:
            if conn is not None:
                conn.close()
        finally:
            mutex.release()

    click.echo("\n" + t("rollback.summary", scope=summary.scope.upper(), target=summary.target_value))
    click.echo(t("rollback.reverted", count=summary.reverted_count))
    click.echo(t("rollback.skipped", count=summary.skipped_count))
    for res in summary.results:
        click.echo(f"  - [{res.status}] {res.original_dst} -> {res.restored_to}")
        if res.warning:
            click.echo(t("rollback.warning", warning=res.warning))
    click.echo("")

    sys.exit(1 if summary.skipped_count else 0)
