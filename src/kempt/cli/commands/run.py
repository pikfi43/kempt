"""CLI 'run' command executing the personal sorting job."""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import UUID

import click

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.i18n import t, use_configured_language
from kempt.core.personal import CONFIG_FILE, PERSONAL_JOB, load_personal
from kempt.core.runner import ExitCode, KemptRunner, RunEvent
from kempt.platform.notifications import notify_run_completed


def format_event_text(event: RunEvent) -> str | None:
    """Human-readable rendering of a runner event; ``None`` hides the event."""
    data = event.data or {}
    kind = event.type
    if kind == "run_started":
        mode = t("run.mode_dry") if data.get("mode") == "dry-run" else t("run.mode_auto")
        return t("run.started", run_id=data.get("run_id", ""), mode=mode)
    if kind == "decision":
        return f"  {data.get('file')} -> {data.get('destination')}  ({data.get('reason', '')})"
    if kind == "tx_state":
        if data.get("state") == "FAILED":
            return t("run.tx_failed", src=data.get("src", ""), error=data.get("error", ""))
        return None
    if kind == "dry_run_summary":
        if data.get("plan_id") and data.get("moves"):
            return t("run.plan_hint", plan_id=data["plan_id"])
        return None
    if kind == "plan_rejected":
        return f"{t('run.label_skipped')}: {data.get('message', '')}"
    if kind == "run_finished":
        return t(
            "run.finished",
            moves=data.get("moves", 0),
            to_review=data.get("to_review", 0),
            skipped=data.get("skipped", 0),
            errors=data.get("errors", 0),
            deferred=data.get("deferred", 0),
        )
    if kind in ("warning", "error", "run_skipped"):
        label = t({"warning": "run.label_warning", "error": "run.label_error", "run_skipped": "run.label_skipped"}[kind])
        return f"{label}: {data.get('message') or data.get('reason', '')}"
    if kind == "crash_recovery":
        return t("run.recovered", count=data.get("count", 0))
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
@click.option("--scheduled", is_flag=True, help="Honor the schedule. Explicit dry-run can only narrow it to a preview.")
@click.option("--cancel-token", type=click.UUID, default=None, hidden=True)
@click.option(
    "--plan",
    "plan_id",
    type=click.UUID,
    default=None,
    help="Move exactly the files listed by this preview (its plan id).",
)
# Accepted only so that scheduled tasks created by older versions keep working.
@click.option("--job", "job_name", type=click.Choice([PERSONAL_JOB]), default=None, hidden=True)
def run_cmd(
    mode: str,
    events: str,
    config_dir: Path | None,
    data_dir: Path | None,
    scheduled: bool,
    cancel_token: UUID | None,
    plan_id: UUID | None,
    job_name: str | None,
) -> None:
    """Sort files in the configured folders according to personal.toml."""
    cfg_dir = config_dir or get_default_config_dir()
    dt_dir = data_dir or get_default_data_dir()

    if not (cfg_dir / CONFIG_FILE).exists():
        click.echo(t("run.config_missing", path=cfg_dir / CONFIG_FILE), err=True)
        sys.exit(ExitCode.ERROR)
    try:
        personal = load_personal(cfg_dir)
    except Exception as e:
        click.echo(t("run.config_invalid", error=e), err=True)
        sys.exit(ExitCode.ERROR)

    use_configured_language(personal.language)

    if plan_id is not None and (scheduled or mode != "auto"):
        click.echo(t("run.plan_needs_auto"), err=True)
        sys.exit(ExitCode.ERROR)
    if scheduled:
        if not personal.enabled:
            sys.exit(0)
        if mode != "dry-run":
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

    if mode == "auto" and plan_id is None and not scheduled and events == "text":
        click.echo(t("run.without_preview"), err=True)

    runner = KemptRunner(data_dir=dt_dir, event_callback=_on_event)
    exit_code = runner.execute(
        personal,
        mode=mode,
        cancel_token=cancel_token.hex if cancel_token is not None else None,
        plan_id=plan_id.hex if plan_id is not None else None,
    )

    if scheduled and finished_stats:
        notify_run_completed(
            moved=finished_stats.get("moves", 0),
            to_review=finished_stats.get("to_review", 0),
            errors=finished_stats.get("errors", 0),
        )

    sys.exit(0 if scheduled and exit_code in (ExitCode.WARNING_SKIP, ExitCode.REVIEW_PENDING) else exit_code)
