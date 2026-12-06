"""CLI 'review' command group for inspecting and resolving staged review items."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import OpState, ReviewStatus, RunStatus, utc_now_iso
from kempt.core.personal import check_inbox, is_link, load_personal, personal_file_key
from kempt.core.personal_review import CONFIRMED, RECYCLED, RETURNED, pending_review
from kempt.core.planner.policy import PolicyGuard
from kempt.core.tx import TransactionEngine
from kempt.platform import get_platform


@click.group(name="review")
def review_group() -> None:
    """Inspect and resolve files staged in the Review queue (Invariant I1)."""


@review_group.command(name="resolve-recovery")
@click.argument("op_id")
@click.option("--data-dir", type=click.Path(path_type=Path))
def resolve_recovery(op_id: str, data_dir: Path | None) -> None:
    """Mark a manually inspected recovery conflict resolved without moving files."""
    journal = (data_dir or get_default_data_dir()) / "journal.db"
    if not journal.is_file():
        raise click.ClickException("Журнал не найден.")
    platform = get_platform()
    mutex = platform.acquire_runner_mutex(timeout_ms=500)
    try:
        with open_journal(journal) as conn, conn.transaction():
            result = conn.execute(
                """UPDATE operations SET state = 'ABORTED', updated_at = ?,
                       error_msg = COALESCE(error_msg, '') ||
                           ' [Пользователь проверил конфликт, исходное состояние: ' || state || ']'
                       WHERE op_id = ? AND state IN ('CONFLICT','DESYNC','CONFLICT_SRC_CHANGED')""",
                (utc_now_iso(), op_id),
            )
            if result.rowcount != 1:
                raise click.ClickException("Конфликт не найден или уже обработан.")
    finally:
        mutex.release()
    click.echo(json.dumps({"type": "review_done", "message": "Отметка о проверке сохранена."}, ensure_ascii=False))


@review_group.command(name="personal-action")
@click.argument("action", type=click.Choice(["confirm", "return", "trash"]))
@click.option("--source-root", type=click.Path(path_type=Path), required=True)
@click.option("--file", "path", type=click.Path(path_type=Path), required=True)
@click.option("--key", required=True)
@click.option("--config-dir", type=click.Path(path_type=Path))
@click.option("--data-dir", type=click.Path(path_type=Path))
def personal_action(
    action: str, source_root: Path, path: Path, key: str,
    config_dir: Path | None, data_dir: Path | None,
) -> None:
    """Resolve one pending personal review file at the user's request."""
    config = load_personal(config_dir or get_default_config_dir())
    inbox = next((inbox for inbox in config.inboxes if Path(inbox.path) == source_root), None)
    if inbox is None:
        raise click.ClickException("Источник больше не настроен.")
    data = data_dir or get_default_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    platform = get_platform()
    try:
        mutex = platform.acquire_runner_mutex(timeout_ms=500)
    except Exception as exc:
        raise click.ClickException("Сейчас выполняется другая операция Kempt. Повторите после её завершения.") from exc
    try:
        with open_journal(data / "journal.db") as conn:
            item = pending_review(conn.raw, inbox, path)
            if item is None or item.key != key:
                raise click.ClickException("Файл изменился или уже обработан. Обновите список.")
            records: list[tuple[str, str | None, str, str, str]] = []
            if action == "confirm":
                reason, status = CONFIRMED, "approved"
                message = "Перемещение подтверждено. Файл оставлен на месте."
            elif action == "return":
                dst = item.original
                if dst is None:
                    raise click.ClickException("Исходный путь отсутствует в журнале.")
                guard = PolicyGuard(platform_inst=platform)
                check_inbox(dst.parent, guard)
                if is_link(dst) or dst.exists():
                    raise click.ClickException(f"Исходное место занято: {dst}")
                if not guard.check_operation(path, dst, "move")[0] or not platform.is_same_volume(path, dst):
                    raise click.ClickException(f"Возврат в эту папку невозможен: {dst.parent}")
                repo = JournalRepository(conn)
                engine = TransactionEngine(repository=repo, platform_inst=platform)
                run = engine.begin_run(job_name="review-return", acquire_mutex=False)
                tx = engine.begin_transaction(run.run_id)
                try:
                    move = engine.execute_move(path, dst, tx.tx_id, run.run_id)
                    engine.commit_transaction(tx.tx_id)
                    if item.op_id:
                        repo.update_operation_state(item.op_id, OpState.ROLLED_BACK)
                    engine.finish_run(run.run_id, RunStatus.COMPLETED, stats_json='{"moves": 1}')
                except Exception as exc:
                    engine.abort_transaction(tx.tx_id)
                    engine.finish_run(run.run_id, RunStatus.ABORTED, error_msg=str(exc))
                    raise
                reason, status = RETURNED, "rejected"
                records.append((personal_file_key(dst, dst.lstat()), move.op_id, str(dst), reason, status))
                message = f"Файл возвращён: {dst}"
            else:
                if sys.platform != "win32":
                    raise click.ClickException("Отправка в Корзину доступна в Windows.")
                if platform.is_cloud_placeholder(path) or platform.is_file_locked(path):
                    raise click.ClickException("Файл занят или недоступен локально.")
                from send2trash.win.modern import send2trash

                send2trash(str(path))
                if path.exists():
                    raise click.ClickException("Windows не переместила файл в Корзину.")
                reason, status = RECYCLED, "rejected"
                message = "Файл перемещён в Корзину Windows."
            records.append((item.key, item.op_id, str(path), reason, status))
            now = utc_now_iso()
            with conn.transaction():
                conn.executemany(
                    """INSERT INTO review_queue (item_id,op_id,src_path,tier,reason,status,created_at,resolved_at)
                       VALUES (?,?,?,'L1',?,?,?,?)
                       ON CONFLICT(item_id) DO UPDATE SET
                         reason=excluded.reason,status=excluded.status,resolved_at=excluded.resolved_at""",
                    [(*record, now, now) for record in records],
                )
            click.echo(json.dumps({"type": "review_done", "message": message}, ensure_ascii=False))
    finally:
        mutex.release()


@review_group.command(name="list")
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases.",
)
def list_review_cmd(data_dir: Path | None) -> None:
    """List pending review items."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    if not journal_path.exists():
        click.echo("No journal database found. Review queue is empty.")
        sys.exit(0)

    conn = open_journal(journal_path)
    items = JournalRepository(conn).list_pending_reviews()

    if not items:
        click.echo("Review queue is clean! No items pending.")
        sys.exit(0)

    click.echo(f"\n{'ID':<10} | {'Tier':<8} | {'Source File':<40} | {'Reason'}")
    click.echo("-" * 80)
    for it in items:
        click.echo(f"{it.item_id[:8]:<10} | {it.tier:<8} | {it.src_path[-38:]:<40} | {it.reason}")
    click.echo(f"\nTotal: {len(items)} pending item(s).\n")


@review_group.command(name="approve")
@click.argument("item_id")
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases.",
)
def approve_review_cmd(item_id: str, data_dir: Path | None) -> None:
    """Approve a review item and execute the approved move or purge."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    if not journal_path.exists():
        click.echo("Journal database not found.", err=True)
        sys.exit(1)

    conn = open_journal(journal_path)
    repo = JournalRepository(conn)
    items = repo.list_pending_reviews()
    target_item = next((it for it in items if it.item_id.startswith(item_id)), None)

    if not target_item:
        click.echo(f"Review item '{item_id}' not found.", err=True)
        sys.exit(1)

    platform = get_platform()
    tx_engine = TransactionEngine(repository=repo, platform_inst=platform)

    src = Path(target_item.src_path)
    if not target_item.proposed_dst:
        raise click.ClickException("No destination is available for this item.")
    dst = Path(target_item.proposed_dst)
    allowed, reason = PolicyGuard(platform_inst=platform).check_operation(src, dst, "move")
    if not allowed:
        raise click.ClickException(reason or "Destination is not allowed.")
    mutex = platform.acquire_runner_mutex(timeout_ms=500)
    try:
        run = tx_engine.begin_run(job_name="review-manual", acquire_mutex=False)
        tx = tx_engine.begin_transaction(run.run_id)
        try:
            tx_engine.execute_move(src, dst, tx.tx_id, run.run_id)
            tx_engine.commit_transaction(tx.tx_id)
            repo.resolve_review_item(target_item.item_id, ReviewStatus.APPROVED)
            tx_engine.finish_run(run.run_id, RunStatus.COMPLETED)
        except Exception as exc:
            tx_engine.abort_transaction(tx.tx_id)
            tx_engine.finish_run(run.run_id, RunStatus.ABORTED, error_msg=str(exc))
            raise click.ClickException(str(exc)) from exc
    finally:
        mutex.release()
        conn.close()
    click.echo(f"Approved move: {src} -> {dst}")


@review_group.command(name="reject")
@click.argument("item_id")
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases.",
)
def reject_review_cmd(item_id: str, data_dir: Path | None) -> None:
    """Reject a review item and leave the file untouched."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    conn = open_journal(journal_path)
    repo = JournalRepository(conn)
    items = repo.list_pending_reviews()
    target_item = next((it for it in items if it.item_id.startswith(item_id)), None)

    if not target_item:
        click.echo(f"Review item '{item_id}' not found.", err=True)
        sys.exit(1)

    repo.resolve_review_item(target_item.item_id, ReviewStatus.REJECTED)
    conn.close()
    click.echo(f"Rejected review item: {target_item.src_path} (left in place)")
