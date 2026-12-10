"""CLI 'run' command executing the personal sorting job."""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import UUID

import click

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.personal import CONFIG_FILE, PERSONAL_JOB, load_personal
from kempt.core.runner import ExitCode, KemptRunner, RunEvent
from kempt.platform.notifications import notify_run_completed


def format_event_text(event: RunEvent) -> str | None:
    """Human-readable rendering of a runner event; ``None`` hides the event."""
    data = event.data or {}
    kind = event.type
    if kind == "run_started":
        mode = "проверка без перемещений" if data.get("mode") == "dry-run" else "уборка"
        return f"Запуск {data.get('run_id', '')}: {mode}"
    if kind == "decision":
        return f"  {data.get('file')} -> {data.get('destination')}  ({data.get('reason', '')})"
    if kind == "tx_state":
        if data.get("state") == "FAILED":
            return f"  Ошибка: {data.get('src', '')} — {data.get('error', '')}"
        return None
    if kind == "dry_run_summary":
        return None
    if kind == "run_finished":
        return (
            f"Готово: перемещено {data.get('moves', 0)}, на проверку {data.get('to_review', 0)}, "
            f"пропущено {data.get('skipped', 0)}, ошибок {data.get('errors', 0)}, "
            f"отложено {data.get('deferred', 0)}."
        )
    if kind in ("warning", "error", "run_skipped"):
        label = {"warning": "Предупреждение", "error": "Ошибка", "run_skipped": "Пропущено"}[kind]
        return f"{label}: {data.get('message') or data.get('reason', '')}"
    if kind == "crash_recovery":
        return f"Восстановлено прерванных операций: {data.get('count', 0)}"
    return None


@click.command(name="run")
@click.option(
    "--mode",
    "-m",
    type=click.Choice(["auto", "dry-run"]),
    default="auto",
    help="auto moves files, dry-run only shows the plan (default: auto).",
)
@click.option(
    "--events",
    type=click.Choice(["jsonl", "text"]),
    default="text",
    help="Output format: human-readable text or JSONL for the GUI (default: text).",
)
@click.option(
    "--config-dir",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding personal.toml.",
)
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Directory holding the journal database and state.",
)
@click.option("--scheduled", is_flag=True, help="Honor the enabled setting and mode for daily cleanup.")
@click.option("--cancel-token", type=click.UUID, default=None, hidden=True)
# Accepted only so that scheduled tasks created by older versions keep working.
@click.option("--job", "job_name", type=click.Choice([PERSONAL_JOB]), default=None, hidden=True)
def run_cmd(
    mode: str,
    events: str,
    config_dir: Path | None,
    data_dir: Path | None,
    scheduled: bool,
    cancel_token: UUID | None,
    job_name: str | None,
) -> None:
    """Sort files in the configured folders according to personal.toml."""
    cfg_dir = config_dir or get_default_config_dir()
    dt_dir = data_dir or get_default_data_dir()

    if not (cfg_dir / CONFIG_FILE).exists():
        click.echo(f"Настройки не найдены: {cfg_dir / CONFIG_FILE}. Откройте Kempt и выберите папки.", err=True)
        sys.exit(ExitCode.ERROR)
    try:
        personal = load_personal(cfg_dir)
    except Exception as e:
        click.echo(f"Ошибка в настройках: {e}", err=True)
        sys.exit(ExitCode.ERROR)

    if scheduled:
        if not personal.enabled:
            sys.exit(0)
        mode = personal.mode

    finished_stats: dict[str, int] = {}

    def _on_event(event: RunEvent) -> None:
        if event.type == "run_finished":
            data = event.data or {}
            finished_stats["moves"] = int(data.get("moves", 0) or 0)
            finished_stats["to_review"] = int(data.get("to_review", 0) or 0)
            finished_stats["errors"] = int(data.get("errors", 0) or 0)
        if events == "jsonl":
            click.echo(event.to_jsonl())
        elif (line := format_event_text(event)) is not None:
            click.echo(line)

    runner = KemptRunner(data_dir=dt_dir, event_callback=_on_event)
    exit_code = runner.execute(
        personal,
        mode=mode,
        cancel_token=cancel_token.hex if cancel_token is not None else None,
    )

    if scheduled and finished_stats:
        notify_run_completed(
            moved=finished_stats.get("moves", 0),
            to_review=finished_stats.get("to_review", 0),
            errors=finished_stats.get("errors", 0),
        )

    sys.exit(0 if scheduled and exit_code in (ExitCode.WARNING_SKIP, ExitCode.REVIEW_PENDING) else exit_code)
