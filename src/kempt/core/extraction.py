"""PDF text extraction in a separate process with a deadline and a memory cap.

Parsing cost is not bounded by file size, so a slow or memory-hungry document must not be able
to hold up a whole run. The helper is started on the first PDF, reused for the next ones and
killed when a document exceeds its budget. It never takes part in moving files.
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from kempt.core.document_meta import extract_pdf_metadata
from kempt.core.document_sort import extract_document_text
from kempt.core.utils.hashing import Stopped
from kempt.platform.jobs import confine_process
from kempt.platform.process import cli_command

HELPER_COMMAND = "extract-helper"
DEADLINE_SECONDS = 8.0
STARTUP_SECONDS = 20.0  # the first start of a packaged helper is slower than a parse
MEMORY_BYTES = 384 * 1024 * 1024
MAX_PDF_BYTES = 16 * 1024 * 1024
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ExtractionFailed(Exception):
    """The document could not be read within its budget."""


def serve(source: TextIO, sink: TextIO) -> None:
    """Helper side: one JSON request per line, one JSON answer per line."""
    sink.write('{"ready": true}\n')
    sink.flush()
    for line in source:
        try:
            metadata = extract_pdf_metadata(Path(json.loads(line)["path"]))
            answer = {
                "ok": metadata is not None,
                "title": metadata.title if metadata else None,
                "text": (metadata.text_preview or "") if metadata else "",
            }
        except BaseException as exc:  # includes MemoryError raised by the cap
            answer = {"ok": False, "title": None, "text": "", "error": type(exc).__name__}
        sink.write(json.dumps(answer) + "\n")  # ASCII-only, safe in any code page
        sink.flush()


class DocumentReader:
    """``extract_document_text`` with PDFs handled by the helper process."""

    def __init__(
        self,
        stop_requested: Callable[[], bool] | None = None,
        deadline: float = DEADLINE_SECONDS,
        command: list[str] | None = None,
    ) -> None:
        self.stop_requested = stop_requested
        self.deadline = deadline
        self.command = command
        self.failures: list[Path] = []
        self._process: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str] = queue.Queue()
        self._release: Callable[[], None] = lambda: None

    def __enter__(self) -> DocumentReader:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __call__(self, path: Path, size: int) -> tuple[str | None, str]:
        if path.suffix.casefold() != ".pdf":
            return extract_document_text(path, size)
        if size > MAX_PDF_BYTES:
            return None, ""
        try:
            return self._read_pdf(path)
        except (ExtractionFailed, OSError) as exc:
            logging.getLogger(__name__).warning("PDF skipped: %s", exc)
            self.failures.append(path)
            return None, ""

    def _read_pdf(self, path: Path) -> tuple[str | None, str]:
        process = self._process or self._start()
        try:
            assert process.stdin is not None
            process.stdin.write(json.dumps({"path": str(path)}) + "\n")
            process.stdin.flush()
            answer = self._receive(self.deadline)
        except BaseException:
            self.close()
            raise
        if not answer.get("ok"):
            raise ExtractionFailed(str(answer.get("error") or "unreadable"))
        title = answer.get("title")
        return (None if title is None else str(title)), str(answer.get("text") or "")

    def _start(self) -> subprocess.Popen[str]:
        command = self.command
        if command is None:
            executable, arguments = cli_command([HELPER_COMMAND])
            command = [executable, *arguments]
        process = subprocess.Popen(  # nosec B603: our own executable, no shell
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=_NO_WINDOW,
        )
        self._process = process
        self._lines = queue.Queue()
        threading.Thread(target=self._pump, args=(process, self._lines), daemon=True).start()
        try:
            if sys.platform == "win32":
                self._release = confine_process(process.pid, MEMORY_BYTES)
            if not self._receive(STARTUP_SECONDS).get("ready"):
                raise ExtractionFailed("helper did not start")
        except BaseException:
            self.close()
            raise
        return process

    @staticmethod
    def _pump(process: subprocess.Popen[str], lines: queue.Queue[str]) -> None:
        assert process.stdout is not None
        with contextlib.suppress(OSError, ValueError):
            for line in process.stdout:
                lines.put(line)
        lines.put("")  # end of stream

    def _receive(self, seconds: float) -> dict[str, object]:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.stop_requested is not None and self.stop_requested():
                raise Stopped
            try:
                line = self._lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if not line:
                raise ExtractionFailed("helper stopped unexpectedly")
            answer = json.loads(line)
            return answer if isinstance(answer, dict) else {}
        raise ExtractionFailed(f"no answer within {seconds:.0f} s")

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        with contextlib.suppress(OSError):
            process.kill()
        with contextlib.suppress(Exception):
            process.wait(timeout=5)
        for stream in (process.stdin, process.stdout):
            with contextlib.suppress(Exception):
                if stream is not None:
                    stream.close()
        self._release()
        self._release = lambda: None
