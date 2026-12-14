"""Document metadata extractor (PDF, Office docx/xlsx/pptx).

Reads metadata and bounded text previews from OpenXML zip structures and PDFs
without external heavyweight dependencies.
"""

from __future__ import annotations

import os
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from xml.etree.ElementTree import ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_fromstring

from kempt.core.models.metadata import DocumentMetadata

MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
MAX_CORE_XML_BYTES = 65_536
MAX_BODY_XML_BYTES = 512 * 1024  # 512 KiB zip-bomb guard per XML entry
MAX_TEXT_PREVIEW_CHARS = 4_000


def _read_bounded_zip_entry(zf: zipfile.ZipFile, name: str, max_bytes: int) -> bytes | None:
    try:
        info = zf.getinfo(name)
    except KeyError:
        return None
    if info.file_size > max_bytes:
        return None
    with zf.open(info) as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        return None
    return data


def _extract_xml_text(xml_bytes: bytes, max_chars: int = MAX_TEXT_PREVIEW_CHARS) -> str:
    try:
        # Office files come from Downloads: refuse DTDs and entity expansion.
        root = safe_fromstring(xml_bytes, forbid_dtd=True)
    except (ParseError, DefusedXmlException):
        return ""
    chunks: list[str] = []
    total = 0
    for text in root.itertext():
        cleaned = text.strip()
        if not cleaned:
            continue
        chunks.append(cleaned)
        total += len(cleaned) + 1
        if total >= max_chars:
            break
    return " ".join(chunks)[:max_chars].strip()


def _extract_office_text_preview(zf: zipfile.ZipFile, ext: str) -> str | None:
    parts: list[str] = []
    remaining = MAX_TEXT_PREVIEW_CHARS
    if ext in (".docx", ".docm"):
        entries = ["word/document.xml"]
    elif ext in (".xlsx", ".xlsm"):
        entries = ["xl/sharedStrings.xml"]
    elif ext in (".pptx", ".pptm"):
        slides = sorted(
            name for name in zf.namelist()
            if name.startswith("ppt/slides/slide") and name.endswith(".xml")
        )[:3]
        entries = slides
    else:
        entries = []

    for entry in entries:
        if remaining <= 0:
            break
        raw = _read_bounded_zip_entry(zf, entry, MAX_BODY_XML_BYTES)
        if not raw:
            continue
        text = _extract_xml_text(raw, max_chars=remaining)
        if text:
            parts.append(text)
            remaining -= len(text) + 1

    joined = "\n".join(parts).strip()
    return joined[:MAX_TEXT_PREVIEW_CHARS] if joined else None


@contextmanager
def _office_archive(path: Path) -> Iterator[zipfile.ZipFile]:
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size > MAX_DOCUMENT_BYTES:
            raise ValueError("Office document exceeds the preview budget")
        with zipfile.ZipFile(stream) as archive:
            yield archive


def extract_office_metadata(path: Path) -> DocumentMetadata | None:
    """Reads core.xml metadata and bounded body text from Office OpenXML files."""
    try:
        with _office_archive(path) as zf:
            title: str | None = None
            author: str | None = None
            core_xml_data = _read_bounded_zip_entry(zf, "docProps/core.xml", MAX_CORE_XML_BYTES)
            if core_xml_data:
                root = safe_fromstring(core_xml_data, forbid_dtd=True)
                ns = {
                    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
                    "dc": "http://purl.org/dc/elements/1.1/",
                    "dcterms": "http://purl.org/dc/terms/",
                }
                title_elem = root.find("dc:title", ns)
                author_elem = root.find("dc:creator", ns)
                title = title_elem.text if title_elem is not None and title_elem.text else None
                author = author_elem.text if author_elem is not None and author_elem.text else None

            ext = path.suffix.lower()
            doc_type_map = {
                ".docx": "word",
                ".docm": "word",
                ".xlsx": "excel",
                ".xlsm": "excel",
                ".pptx": "powerpoint",
            }
            preview = _extract_office_text_preview(zf, ext)

            return DocumentMetadata(
                doc_type=doc_type_map.get(ext, "office"),
                title=title,
                author=author,
                text_preview=preview,
            )
    except Exception:
        return None


def extract_pdf_metadata(path: Path) -> DocumentMetadata | None:
    """Extracts PDF metadata (Title, Author, page count) and multi-page text preview."""
    stream = None
    try:
        from pypdf import PdfReader

        stream = path.open("rb")
        if os.fstat(stream.fileno()).st_size > MAX_DOCUMENT_BYTES:
            return None
        reader = PdfReader(stream)
        num_pages = len(reader.pages)
        title = None
        author = None
        metadata = reader.metadata
        if metadata:
            title = metadata.title
            author = metadata.author

        # Extract text preview from up to first 3 pages (bounded to 4000 chars)
        chunks: list[str] = []
        total = 0
        for page in reader.pages[:3]:
            page_text = page.extract_text() or ""
            cleaned = page_text.strip()
            if cleaned:
                chunks.append(cleaned[: MAX_TEXT_PREVIEW_CHARS - total])
                total += len(cleaned) + 1
                if total >= MAX_TEXT_PREVIEW_CHARS:
                    break
        preview = "\n".join(chunks)[:MAX_TEXT_PREVIEW_CHARS].strip() if chunks else None

        return DocumentMetadata(
            doc_type="pdf",
            title=title,
            author=author,
            page_count=num_pages,
            text_preview=preview,
        )
    except Exception:
        pass

    finally:
        if stream is not None:
            stream.close()

    # Fast fallback: verify PDF header directly
    try:
        with path.open("rb") as f:
            header = f.read(1024)
            if not header.startswith(b"%PDF-"):
                return None
            return DocumentMetadata(doc_type="pdf")
    except Exception:
        return None


def extract_document_metadata(path: Path) -> DocumentMetadata | None:
    """Dispatches document extraction based on extension."""
    ext = path.suffix.lower()
    if ext in (".docx", ".docm", ".xlsx", ".xlsm", ".pptx"):
        return extract_office_metadata(path)
    if ext == ".pdf":
        return extract_pdf_metadata(path)
    return None
