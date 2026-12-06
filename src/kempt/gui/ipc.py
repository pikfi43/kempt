"""Async QProcess controller streaming JSONL events from CLI runner to PySide6 UI.

Invariants:
    I1: GUI never executes filesystem changes directly; all writes run in isolated CLI worker.
    I9: Offline core.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QProcess, Signal


class CLIProcessRunner(QObject):
    """Manages CLI subprocess execution and parses JSONL event stream."""

    # Qt Signals
    runStarted = Signal(dict)
    scanProgress = Signal(dict)
    decisionMade = Signal(dict)
    txStateChanged = Signal(dict)
    reviewAdded = Signal(dict)
    runFinished = Signal(dict)
    errorOccurred = Signal(str)
    processExited = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._handle_stdout)
        self.process.readyReadStandardError.connect(self._handle_stderr)
        self.process.finished.connect(self._handle_finished)
        self.is_running = False

    def start_job(
        self,
        job_name: str = "daily-sort",
        mode: str = "auto",
        config_dir: Path | str | None = None,
        data_dir: Path | str | None = None,
    ) -> bool:
        """Starts a background CLI run with streaming JSONL output."""
        if self.is_running:
            return False

        args = [
            "-m", "kempt", "run",
            "--job", job_name,
            "--mode", mode,
            "--events", "jsonl",
        ]
        if config_dir:
            args.extend(["--config-dir", str(config_dir)])
        if data_dir:
            args.extend(["--data-dir", str(data_dir)])

        self.is_running = True
        self.process.start(sys.executable, args)
        return True

    def _handle_stdout(self) -> None:
        raw_bytes = self.process.readAllStandardOutput()
        lines = str(raw_bytes, "utf-8", errors="replace").splitlines()

        for line in lines:
            line = line.strip()
            if not line:
                continue

            try:
                evt = json.loads(line)
                evt_type = evt.get("type")

                if evt_type == "run_started":
                    self.runStarted.emit(evt)
                elif evt_type == "scan_progress":
                    self.scanProgress.emit(evt)
                elif evt_type == "decision":
                    self.decisionMade.emit(evt)
                elif evt_type == "tx_state":
                    self.txStateChanged.emit(evt)
                elif evt_type == "review_added":
                    self.reviewAdded.emit(evt)
                elif evt_type == "run_finished":
                    self.runFinished.emit(evt)
                elif evt_type == "error":
                    self.errorOccurred.emit(evt.get("message", "Unknown error"))
            except Exception:
                # Non-JSON line from logging
                pass

    def _handle_stderr(self) -> None:
        raw_bytes = self.process.readAllStandardError()
        err_msg = str(raw_bytes, "utf-8", errors="replace").strip()
        if err_msg:
            self.errorOccurred.emit(err_msg)

    def _handle_finished(self, exit_code: int, exit_status: Any) -> None:
        self.is_running = False
        self.processExited.emit(exit_code)
