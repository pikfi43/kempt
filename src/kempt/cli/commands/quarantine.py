"""CLI command group for quarantine inspection and safe restoration."""

from __future__ import annotations

import sys
from pathlib import Path

import click

from kempt.core.config.loader import get_default_data_dir
from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.tx.purge import PurgeManager
from kempt.core.utils.hashing import hash_file_blake3
from kempt.platform import get_platform


@click.group(name="quarantine")
def quarantine_group() -> None:
    """Manage quarantined files and safe expiration cleanups."""


@quarantine_group.command(name="list")
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases.",
)
def list_quarantine_cmd(data_dir: Path | None) -> None:
    """List active items in quarantine."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    if not journal_path.exists():
        click.echo("Journal database not found. Quarantine is empty.")
        return

    conn = open_journal(journal_path)
    repo = JournalRepository(conn)
    items = repo.list_quarantine_items("active")

    if not items:
        click.echo("Quarantine is clean. No active items.")
        return

    click.echo(f"\n{'ID':<12} | {'Size':<10} | {'Source':<35} | {'Expires'}")
    click.echo("-" * 80)
    for it in items:
        sz_kb = f"{it.file_size / 1024:.1f} KB"
        click.echo(f"{it.quarantine_id[:10]:<12} | {sz_kb:<10} | {it.source_path[-33:]:<35} | {it.expires_at[:19]}")
    click.echo(f"\nTotal: {len(items)} active item(s) in quarantine.\n")


@quarantine_group.command(name="restore")
@click.argument("quarantine_id")
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases.",
)
def restore_quarantine_cmd(quarantine_id: str, data_dir: Path | None) -> None:
    """Restore a quarantined file back to its original location."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    if not journal_path.exists():
        click.echo("Journal database not found.", err=True)
        sys.exit(1)

    conn = open_journal(journal_path)
    repo = JournalRepository(conn)
    items = repo.list_quarantine_items("active")
    item = next((it for it in items if it.quarantine_id.startswith(quarantine_id)), None)

    if not item:
        click.echo(f"Quarantine item '{quarantine_id}' not found.", err=True)
        sys.exit(1)

    q_path = Path(item.quarantine_path)
    src_path = Path(item.source_path)

    if not q_path.exists():
        click.echo(f"Quarantine file missing on disk: {q_path}", err=True)
        sys.exit(1)

    if src_path.exists():
        click.echo(f"Cannot restore: target location already occupied: {src_path}", err=True)
        sys.exit(1)

    platform = get_platform()
    platform.move_file_atomic(q_path, src_path)
    repo.update_quarantine_status(item.quarantine_id, "restored")
    click.echo(f"✓ Restored: {q_path} -> {src_path}")


@quarantine_group.command(name="purge-expired")
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding SQLite databases.",
)
def purge_expired_quarantine_cmd(data_dir: Path | None) -> None:
    """Purge expired quarantine items after verifying destination copy BLAKE3 hash."""
    dt_dir = data_dir or get_default_data_dir()
    journal_path = dt_dir / "journal.db"

    if not journal_path.exists():
        click.echo("No journal database found.")
        return

    conn = open_journal(journal_path)
    repo = JournalRepository(conn)
    expired = repo.get_expired_quarantine_items()

    if not expired:
        click.echo("No expired quarantine items.")
        return

    platform = get_platform()
    purge_mgr = PurgeManager(platform_inst=platform)
    purged_count = 0

    for item in expired:
        target_copy = Path(item.target_copy_path)
        q_file = Path(item.quarantine_path)

        # Verification step: Target copy must exist and BLAKE3 hash must match
        if not target_copy.exists():
            click.echo(f"Skipping {item.quarantine_id}: destination copy missing at {target_copy}", err=True)
            continue

        try:
            target_hash = hash_file_blake3(target_copy)
            if target_hash != item.hash_blake3:
                click.echo(f"Hash mismatch on {target_copy}: skipping purge", err=True)
                continue

            if q_file.exists():
                purge_mgr.purge_file(q_file, confirmed=True)
            repo.update_quarantine_status(item.quarantine_id, "purged")
            purged_count += 1
        except Exception as e:
            click.echo(f"Failed to purge {q_file}: {e}", err=True)

    click.echo(f"Cleaned up {purged_count} expired quarantine item(s).")
