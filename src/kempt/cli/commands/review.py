"""CLI 'review' command group used by the GUI for review-folder actions."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.extraction import DocumentReader
from kempt.core.i18n import t
from kempt.core.ml.l2_knn import L2KNNClassifier, scoped_profile_id
from kempt.core.models.records import OpState, RunItemRecord, RunStatus, utc_now_iso
from kempt.core.personal import (
    check_inbox,
    extract_domain_from_url,
    is_link,
    load_personal,
    personal_file_key,
)
from kempt.core.personal_review import CONFIRMED, RECYCLED, pending_review
from kempt.core.planner.policy import PolicyGuard
from kempt.core.returned import RETURNED
from kempt.core.tx import CrashRecoveryEngine, TransactionEngine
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
        raise click.ClickException(t("review.journal_missing"))
    platform = get_platform()
    mutex = platform.acquire_runner_mutex(timeout_ms=500)
    try:
        with open_journal(journal) as conn, conn.transaction():
            result = conn.execute(
                """UPDATE operations SET state = 'ABORTED', updated_at = ?,
                       error_msg = COALESCE(error_msg, '') ||
                           ? || state || ']'
                       WHERE op_id = ? AND state IN ('CONFLICT','DESYNC','CONFLICT_SRC_CHANGED')""",
                (utc_now_iso(), t("review.conflict_note"), op_id),
            )
            if result.rowcount != 1:
                raise click.ClickException(t("review.conflict_missing"))
    finally:
        mutex.release()
    click.echo(json.dumps({"type": "review_done", "message": t("review.conflict_done")}, ensure_ascii=False))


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
        raise click.ClickException(t("review.source_missing"))
    data = data_dir or get_default_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    platform = get_platform()
    try:
        mutex = platform.acquire_runner_mutex(timeout_ms=500)
    except Exception as exc:
        raise click.ClickException(t("review.busy")) from exc
    try:
        with open_journal(data / "journal.db") as conn:
            CrashRecoveryEngine(conn, platform).recover()
            item = pending_review(conn.raw, inbox, path)
            if item is None or item.key != key:
                raise click.ClickException(t("review.item_changed"))
            expected_id = None
            if action in ("move", "return"):
                try:
                    expected_id = str(platform.get_file_id(path))
                except Exception:
                    expected_id = None  # volume without file ids, as in the engine
                if personal_file_key(path, path.lstat()) != item.key:
                    raise click.ClickException(t("review.item_changed"))
            records: list[tuple[str, str | None, str, str, str]] = []
            if action == "confirm":
                reason, status = CONFIRMED, "approved"
                message = t("review.confirmed")
                l2_path = data / "l2_profiles.json"
                if l2_path.is_file():
                    try:
                        # Keeping the file in the review folder is NOT a confirmation of the
                        # suggested project: record no outcome (neutral), just stop tracking.
                        l2 = L2KNNClassifier.load(l2_path)
                        if item.key in l2.tracked_predictions or (
                            item.op_id and item.op_id in l2.tracked_predictions
                        ):
                            l2.discard_prediction(item.key, item.op_id)
                            l2.save(l2_path)
                    except Exception as l2_exc:
                        message += t("review.learning_warning", error=l2_exc)
            elif action == "return":
                dst = item.original
                if dst is None:
                    raise click.ClickException(t("review.original_missing"))
                guard = PolicyGuard(platform_inst=platform)
                check_inbox(dst.parent, guard)
                if is_link(dst) or dst.exists():
                    raise click.ClickException(t("review.original_occupied", path=dst))
                if not guard.check_operation(path, dst, "move")[0] or not platform.is_same_volume(path, dst):
                    raise click.ClickException(t("review.return_blocked", path=dst.parent))
                repo = JournalRepository(conn)
                engine = TransactionEngine(repository=repo, platform_inst=platform)
                run = engine.begin_run(job_name="review-return", acquire_mutex=False)
                tx = engine.begin_transaction(run.run_id)
                try:
                    move = engine.execute_move(
                        path, dst, tx.tx_id, run.run_id, expected_file_id=expected_id,
                        reverses_op_id=item.op_id,
                    )
                    engine.commit_transaction(tx.tx_id)
                    engine.finish_run(run.run_id, RunStatus.COMPLETED, stats_json='{"moves": 1}')
                except Exception as exc:
                    engine.abort_transaction(tx.tx_id)
                    engine.finish_run(run.run_id, RunStatus.ABORTED, error_msg=str(exc))
                    raise
                reason, status = RETURNED, "rejected"
                records.append((personal_file_key(dst, dst.lstat()), move.op_id, str(dst), reason, status))
                message = t("review.returned", path=dst)
                l2_path = data / "l2_profiles.json"
                if l2_path.is_file():
                    try:
                        l2 = L2KNNClassifier.load(l2_path)
                        updated = l2.resolve_review_feedback(item.key, item.op_id, accepted=False)
                        if updated:
                            l2.save(l2_path)
                    except Exception as l2_exc:
                        message += t("review.learning_warning", error=l2_exc)
            elif action == "move":
                rel_parts = [p.strip() for p in target_folder.replace("\\", "/").split("/") if p.strip()]
                if not rel_parts or any(
                    part in (".", "..") or part.startswith(".") or sanitize_filename_component(part) != part
                    for part in rel_parts
                ):
                    raise click.ClickException(t("review.folder_invalid"))
                guard = PolicyGuard(platform_inst=platform)
                check_inbox(source_root, guard)
                target_dir = source_root.joinpath(*rel_parts)
                for part_path in (target_dir, *target_dir.parents):
                    if part_path == source_root:
                        break
                    if is_link(part_path) or (part_path.exists() and not part_path.is_dir()):
                        raise click.ClickException(t("review.target_unavailable", path=part_path))
                dst = target_dir / path.name
                stem, suffix = dst.stem, dst.suffix
                for idx in range(2, 502):
                    if not (dst.exists() or is_link(dst)):
                        break
                    dst = target_dir / f"{stem} ({idx}){suffix}"
                else:
                    raise click.ClickException(t("review.no_free_name", path=target_dir))
                if not guard.check_operation(path, dst, "move")[0] or not platform.is_same_volume(path, dst):
                    raise click.ClickException(t("review.move_blocked", path=target_dir))
                repo = JournalRepository(conn)
                engine = TransactionEngine(repository=repo, platform_inst=platform)
                run = engine.begin_run(job_name="review-move", acquire_mutex=False)
                tx = engine.begin_transaction(run.run_id)
                try:
                    move = engine.execute_move(
                        path, dst, tx.tx_id, run.run_id, expected_file_id=expected_id
                    )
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
                message = t("review.moved_learned", folder=rel_label)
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
                    title, body = None, ""
                    if config.read_content:
                        with DocumentReader() as reader:
                            title, body = reader(dst, dst.stat().st_size)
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
                    message = t("review.moved_learn_failed", folder=rel_label, error=l2_exc)
                reason, status = CONFIRMED, "approved"
                records.append((personal_file_key(dst, dst.lstat()), move.op_id, str(dst), reason, status))
            else:
                if sys.platform != "win32":
                    raise click.ClickException(t("review.recycle_windows_only"))
                if platform.is_cloud_placeholder(path) or platform.is_file_locked(path):
                    raise click.ClickException(t("review.file_busy"))
                from send2trash.win.modern import send2trash

                # The Recycle Bin has no journal of its own: record the intent first, then the result.
                repo = JournalRepository(conn)
                engine = TransactionEngine(repository=repo, platform_inst=platform)
                run = engine.begin_run(job_name="review-trash", acquire_mutex=False)
                info = path.lstat()
                repo.add_run_items([RunItemRecord(
                    run.run_id, 0, str(path), None, info.st_size, info.st_mtime_ns, status="recycling",
                )])
                try:
                    send2trash(str(path))
                    if path.exists():
                        raise click.ClickException(t("review.recycle_failed"))
                except Exception as exc:
                    repo.set_run_item(run.run_id, 0, "failed", str(exc))
                    engine.finish_run(run.run_id, RunStatus.ABORTED, error_msg=str(exc))
                    raise
                repo.set_run_item(run.run_id, 0, "recycled")
                engine.finish_run(run.run_id, RunStatus.COMPLETED, stats_json='{"recycled": 1}')
                reason, status = RECYCLED, "rejected"
                message = t("review.recycled")
            records.append((item.key, item.op_id, str(path), reason, status))
            now = utc_now_iso()
            with conn.transaction():
                if action == "return" and item.op_id:
                    JournalRepository(conn).update_operation_state(item.op_id, OpState.ROLLED_BACK)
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
