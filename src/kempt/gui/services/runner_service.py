"""Runner service managing CLI execution and streaming JSONL events to Qt signals.

Invariants:
    I1: Direct operations are performed only through CLI worker subprocesses.
    I10: Single writer governed by Global\\Kempt.Run mutex.
    Contract 1: GUI never imports Core TX.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal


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

    def start_run(self, job_id: str = "daily-evening", dry_run: bool = False, mode: str | None = None) -> dict[str, Any]:
        """Launches the CLI runner subprocess."""
        if self.is_running:
            return {"ok": False, "message": "Уже идёт выполнение другого задания."}

        run_mode = "dry-run" if dry_run else (mode or "shadow")
        args = [
            "-m", "kempt", "run",
            "--job", job_id,
            "--mode", run_mode,
            "--events", "jsonl",
            "--data-dir", str(self.data_dir),
            "--config-dir", str(self.config_dir),
        ]

        self._start(args)
        return {"ok": True, "mode": run_mode, "message": f"Запуск {job_id} в режиме {run_mode} начат."}

    def start_rollback(self, run_id: str) -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": "Уже идёт выполнение другого задания."}
        self._start(["-m", "kempt", "rollback", "--run", run_id, "--data-dir", str(self.data_dir)])
        return {"ok": True}

    def start_rollback_file(self, file_path: str) -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": "Уже идёт выполнение другого задания."}
        self._start(["-m", "kempt", "rollback", "--file", file_path, "--data-dir", str(self.data_dir)])
        return {"ok": True}

    def start_review(self, action: str, root: str, path: str, key: str, target_folder: str = "") -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": "Уже идёт выполнение другого задания."}
        args = [
            "-m", "kempt", "review", "personal-action", action, "--source-root", root,
            "--file", path, "--key", key, "--config-dir", str(self.config_dir), "--data-dir", str(self.data_dir),
        ]
        if target_folder:
            args.extend(["--target-folder", target_folder])
        self._start(args)
        return {"ok": True}

    def start_conflict_resolution(self, op_id: str) -> dict[str, Any]:
        if self.is_running:
            return {"ok": False, "message": "Уже идёт выполнение другого задания."}
        self._start(["-m", "kempt", "review", "resolve-recovery", op_id, "--data-dir", str(self.data_dir)])
        return {"ok": True}

    def _start(self, args: list[str]) -> None:
        self._stdout = b""
        self.is_running = True
        executable = Path(sys.executable)
        console = executable.with_name("python.exe")
        if executable.name.lower() == "pythonw.exe" and console.is_file():
            executable = console
        self.process.start(str(executable), args)

    def cancel_run(self) -> dict[str, Any]:
        """Requests cooperative cancellation after the current atomic file operation finishes."""
        if not self.is_running:
            return {"ok": True, "message": "Процесс не запущен."}
        cancel_marker = self.data_dir.parent / "CANCEL"
        try:
            cancel_marker.parent.mkdir(parents=True, exist_ok=True)
            cancel_marker.touch()
        except OSError as exc:
            return {"ok": False, "message": f"Не удалось создать сигнал остановки: {exc}"}
        return {
            "ok": True,
            "message": "Остановка запрошена. Текущая операция с файлом завершится безопасно.",
        }

    def _on_stdout(self, flush: bool = False) -> None:
        data = self._stdout + bytes(self.process.readAllStandardOutput())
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
                # Text log output
                self.eventReceived.emit({"type": "log", "message": line})

    def _on_stderr(self) -> None:
        raw = self.process.readAllStandardError()
        msg = str(raw, "utf-8", errors="replace").strip()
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
        if exit_status == QProcess.ExitStatus.CrashExit:
            exit_code = 30
        self.runFinished.emit({"type": "run_finished", "exit_code": exit_code})
