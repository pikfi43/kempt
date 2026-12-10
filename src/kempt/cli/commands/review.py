"""CLI 'review' command group used by the GUI for review-folder actions."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.document_sort import extract_document_text
from kempt.core.ml.l2_knn import L2KNNClassifier, scoped_profile_id
from kempt.core.models.records import OpState, RunStatus, utc_now_iso
from kempt.core.personal import (
    check_inbox,
    extract_domain_from_url,
    is_link,
    load_personal,
    personal_file_key,
)
from kempt.core.personal_review import CONFIRMED, RECYCLED, RETURNED, pending_review
from kempt.core.planner.policy import PolicyGuard
from kempt.core.tx import TransactionEngine
from kempt.core.utils.naming import sanitize_filename_component
from kempt.platform import get_platform


@click.group(name="review")
def review_group() -> None:
    """Resolve files in the review folder and interrupted operations."""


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
@click.argument("action", type=click.Choice(["confirm", "return", "trash", "move"]))
@click.option("--source-root", type=click.Path(path_type=Path), required=True)
@click.option("--file", "path", type=click.Path(path_type=Path), required=True)
@click.option("--key", required=True)
@click.option("--target-folder", default="", help="Relative subfolder inside source-root for 'move' + learn.")
@click.option("--config-dir", type=click.Path(path_type=Path))
@click.option("--data-dir", type=click.Path(path_type=Path))
def personal_action(
    action: str, source_root: Path, path: Path, key: str,
    target_folder: str, config_dir: Path | None, data_dir: Path | None,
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
                l2_path = data / "l2_profiles.json"
                if l2_path.is_file():
                    try:
                        l2 = L2KNNClassifier.load(l2_path)
                        updated = l2.resolve_review_feedback(item.key, item.op_id, accepted=True)
                        if updated:
                            l2.save(l2_path)
                    except Exception as l2_exc:
                        message += f" (Предупреждение обучения: {l2_exc})"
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
                l2_path = data / "l2_profiles.json"
                if l2_path.is_file():
                    try:
                        l2 = L2KNNClassifier.load(l2_path)
                        updated = l2.resolve_review_feedback(item.key, item.op_id, accepted=False)
                        if updated:
                            l2.save(l2_path)
                    except Exception as l2_exc:
                        message += f" (Предупреждение обучения: {l2_exc})"
            elif action == "move":
                rel_parts = [p.strip() for p in target_folder.replace("\\", "/").split("/") if p.strip()]
                if not rel_parts or any(
                    part in (".", "..") or part.startswith(".") or sanitize_filename_component(part) != part
                    for part in rel_parts
                ):
                    raise click.ClickException("Укажите корректное имя подпапки назначения.")
                guard = PolicyGuard(platform_inst=platform)
                check_inbox(source_root, guard)
                target_dir = source_root.joinpath(*rel_parts)
                for part_path in (target_dir, *target_dir.parents):
                    if part_path == source_root:
                        break
                    if is_link(part_path) or (part_path.exists() and not part_path.is_dir()):
                        raise click.ClickException(f"Папка назначения недоступна: {part_path}")
                dst = target_dir / path.name
                stem, suffix = dst.stem, dst.suffix
                for idx in range(2, 502):
                    if not (dst.exists() or is_link(dst)):
                        break
                    dst = target_dir / f"{stem} ({idx}){suffix}"
                else:
                    raise click.ClickException(f"Не найдено свободное имя в {target_dir}")
                if not guard.check_operation(path, dst, "move")[0] or not platform.is_same_volume(path, dst):
                    raise click.ClickException(f"Перемещение в эту папку невозможно: {target_dir}")
                repo = JournalRepository(conn)
                engine = TransactionEngine(repository=repo, platform_inst=platform)
                run = engine.begin_run(job_name="review-move", acquire_mutex=False)
                tx = engine.begin_transaction(run.run_id)
                try:
                    move = engine.execute_move(path, dst, tx.tx_id, run.run_id)
                    engine.commit_transaction(tx.tx_id)
                    engine.finish_run(run.run_id, RunStatus.COMPLETED, stats_json='{"moves": 1}')
                except Exception as exc:
                    engine.abort_transaction(tx.tx_id)
                    engine.finish_run(run.run_id, RunStatus.ABORTED, error_msg=str(exc))
                    raise
                # Train persistent L2 exemplar ONLY (no confidence inflation from manual moves).
                # Non-fatal try/except ensures an L2 persistence error never fails an already-committed move.
                rel_label = "/".join(rel_parts)
                profile_id = scoped_profile_id(source_root, rel_label)
                message = f"Файл перемещён в «{rel_label}» и добавлен как пример для обучения."
                try:
                    l2_path = data / "l2_profiles.json"
                    l2 = L2KNNClassifier.load(l2_path)
                    prediction_id = l2.tracked_predictions.get(item.key) or (
                        l2.tracked_predictions.get(item.op_id) if item.op_id else None
                    )
                    prediction = l2.projects.get(prediction_id) if prediction_id else None
                    if prediction:
                        accepted = Path(prediction.target_dir).resolve() == target_dir.resolve()
                        l2.resolve_review_feedback(item.key, item.op_id, accepted=accepted)
                    if profile_id not in l2.projects:
                        l2.register_project(
                            profile_id,
                            str(target_dir),
                            source_root=str(source_root.resolve()),
                            label=rel_label,
                        )
                    title, body = extract_document_text(dst, dst.stat().st_size)
                    zone = platform.read_zone_identifier(dst)
                    domain = extract_domain_from_url(zone.host_url or zone.referrer_url) if zone else ""
                    l2.add_training_sample(
                        profile_id,
                        str(dst),
                        content_sample=f"{title or ''} {body}".strip(),
                        size_bytes=dst.stat().st_size,
                        source_domain=domain,
                    )
                    l2.save(l2_path)
                except Exception as l2_exc:
                    message = (
                        f"Файл перемещён в «{rel_label}», но профиль обучения не сохранён: {l2_exc}"
                    )
                reason, status = CONFIRMED, "approved"
                records.append((personal_file_key(dst, dst.lstat()), move.op_id, str(dst), reason, status))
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
