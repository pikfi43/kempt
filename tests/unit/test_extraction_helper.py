"""PDF parsing runs in a bounded helper process."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from kempt.core.extraction import DocumentReader
from kempt.core.utils.hashing import Stopped

SLEEPER = "import sys, time; print('{\"ready\": true}', flush=True); sys.stdin.readline(); time.sleep(60)"
HOG = "import sys; print('{\"ready\": true}', flush=True); sys.stdin.readline(); b = bytearray(2 << 30); print('{\"ok\": true}')"


def _pdf(tmp_path: Path, name: str = "doc.pdf") -> Path:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Title": "Quarterly report"})
    path = tmp_path / name
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def test_helper_reads_pdfs_and_is_reused(tmp_path: Path) -> None:
    first, second = _pdf(tmp_path), _pdf(tmp_path, "отчёт.pdf")
    with DocumentReader() as reader:
        assert reader(first, first.stat().st_size)[0] == "Quarterly report"
        helper = reader._process
        assert reader(second, second.stat().st_size)[0] == "Quarterly report"
        assert reader._process is helper
    assert helper is not None and helper.poll() is not None
    assert not reader.failures


def test_slow_document_is_abandoned_at_the_deadline(tmp_path: Path) -> None:
    path = _pdf(tmp_path)
    started = time.monotonic()
    with DocumentReader(deadline=1.0, command=[sys.executable, "-c", SLEEPER]) as reader:
        assert reader(path, path.stat().st_size) == (None, "")
        assert reader._process is None
    assert time.monotonic() - started < 15
    assert reader.failures == [path]


@pytest.mark.skipif(sys.platform != "win32", reason="needs Job Objects")
def test_memory_hungry_document_is_contained(tmp_path: Path) -> None:
    path = _pdf(tmp_path)
    with DocumentReader(command=[sys.executable, "-c", HOG]) as reader:
        assert reader(path, path.stat().st_size) == (None, "")
    assert reader.failures == [path]


def test_stop_request_interrupts_a_slow_document(tmp_path: Path) -> None:
    path = _pdf(tmp_path)
    flag = {"stop": False}

    def stop() -> bool:
        was, flag["stop"] = flag["stop"], True
        return was

    with DocumentReader(stop_requested=stop, command=[sys.executable, "-c", SLEEPER]) as reader, \
            pytest.raises(Stopped):
        reader(path, path.stat().st_size)
