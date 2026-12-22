"""Runner service managing CLI execution and streaming JSONL events to Qt signals.

Invariants:
    I1: Direct operations are performed only through CLI worker subprocesses.
    I10: Single writer governed by Global\\Kempt.Run mutex.
    Contract 1: GUI never imports Core TX.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from kempt.core.i18n import get_language, t
from kempt.platform.process import cli_command


class RunnerService(QObject):
    """Executes kempt CLI in the background and emits real events."""

    runStarted = Signal(dict)
    eventReceived = Signal(dict)
    runFinished = Signal(dict)
    errorOccurred = Signal(str)

    def __init__(self, data_dir: Path | str, config_dir: Path | str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self.config_dir = Path(config_dir) if config_dir else self.data_dir.parent / "config"
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._on_stdout)
        self.process.readyReadStandardError.connect(self._on_stderr)
        self.process.finished.connect(self._on_finished)
        self.process.errorOccurred.connect(self._on_error)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        self.process.setProcessEnvironment(env)
        self.is_running = False
        self._stdout = b""
        self._cancel_file: Path | None = None

    def start_run(self, dry_run: bool = False, plan_id: str | None = None) -> dict[str, Any]:
        """Launches the CLI runner subprocess for the personal sorting job."""
        if self.is_running:
            return {"ok": False, "message": t("service.busy")}

        run_mode = "dry-run" if dry_run else "auto"
        args = [
            "run",
            "--mode", run_mode,
            "--events", "jsonl",
            "--data-dir", str(self.data_dir),
            "--config-dir", str(self.config_dir),
        ]

        if plan_id:
            args.extend(["--plan", plan_id])

        token = uuid.uuid4()
        cancel_file = self.data_dir.parent / f"CANCEL-{token.hex}"
        args.extend(["--cancel-token", str(token)])
        self._start(args, cancel_file=cancel_file)
        return {"ok": True, "mode": run_mode}

    def start_rollback(self, run_id: str) -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": t("service.busy")}
        self._start(["rollback", "--run", run_id, "--data-dir", str(self.data_dir)])
        return {"ok": True}

    def start_rollback_file(self, file_path: str, op_id: str) -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": t("service.busy")}
        self._start(["rollback", "--file", file_path, "--expect-op", op_id, "--data-dir", str(self.data_dir)])
        return {"ok": True}

    def start_review(self, action: str, root: str, path: str, key: str, target_folder: str = "") -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": t("service.busy")}
        args = [
            "review", "personal-action", action, "--source-root", root,
            "--file", path, "--key", key, "--config-dir", str(self.config_dir), "--data-dir", str(self.data_dir),
        ]
        if target_folder:
            args.extend(["--target-folder", target_folder])
        self._start(args)
        return {"ok": True}

    def start_conflict_resolution(self, op_id: str) -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": t("service.busy")}
        self._start(["review", "resolve-recovery", op_id, "--data-dir", str(self.data_dir)])
        return {"ok": True}

    def _start(self, args: list[str], cancel_file: Path | None = None) -> None:
        executable, args = cli_command(["--lang", get_language(), *args])
        self._stdout = b""
        self._cancel_file = cancel_file
        self.is_running = True
        try:
            self.process.start(executable, args)
        except Exception:
            self.is_running = False
            self._cancel_file = None
            raise

    def cancel_run(self) -> dict[str, Any]:
        """Requests cooperative cancellation after the current atomic file operation finishes."""
        if not self.is_running:
            return {"ok": True, "message": t("service.not_running")}
        if self._cancel_file is None:
            return {"ok": False, "message": t("service.stop_unavailable")}
        cancel_marker = self._cancel_file
        try:
            cancel_marker.parent.mkdir(parents=True, exist_ok=True)
            cancel_marker.touch()
        except OSError as exc:
            return {"ok": False, "message": t("service.stop_signal_failed", error=exc)}
        return {
            "ok": True,
            "message": t("service.stop_requested"),
        }

    def _on_stdout(self, flush: bool = False) -> None:
        data = self._stdout + bytes(self.process.readAllStandardOutput())  # type: ignore[call-overload]
        lines = data.split(b"\n")
        self._stdout = b"" if flush else lines.pop()
        for raw in lines:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                evt_type = evt.get("type")
                if evt_type == "run_started":
                    self.runStarted.emit(evt)
                self.eventReceived.emit(evt)
            except Exception:
                self.eventReceived.emit({"type": "log", "message": line})

    def _on_stderr(self) -> None:
        raw = self.process.readAllStandardError()
        msg = bytes(raw).decode("utf-8", errors="replace").strip()  # type: ignore[call-overload]
        if msg:
            self.errorOccurred.emit(msg)
            self.eventReceived.emit({"type": "log", "message": msg})

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.eventReceived.emit({"type": "error", "message": self.process.errorString()})
            self._on_finished(30, QProcess.ExitStatus.CrashExit)

    def _on_finished(self, exit_code: int, exit_status: Any) -> None:
        self._on_stdout(flush=True)
        self._on_stderr()
        self.is_running = False
        if self._cancel_file:
            try:
                self._cancel_file.unlink(missing_ok=True)
            except OSError as exc:
                self.eventReceived.emit({"type": "warning", "message": t("service.stop_cleanup_failed", error=exc)})
            self._cancel_file = None
        if exit_status == QProcess.ExitStatus.CrashExit:
            exit_code = 30
        self.runFinished.emit({"type": "run_finished", "exit_code": exit_code})
