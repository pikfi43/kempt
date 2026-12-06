"""S2 Specialized Extractor for Documents (PDF, Office docx/xlsx/pptx).

Reads metadata from zip XML structures without external heavyweight dependencies.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from kempt.core.models.metadata import DocumentMetadata


def extract_office_metadata(path: Path) -> DocumentMetadata | None:
    """Reads core.xml metadata from Office OpenXML zip files (docx, xlsx, pptx)."""
    try:
        if not zipfile.is_zipfile(path):
            return None

        with zipfile.ZipFile(path, "r") as zf:
            core = zf.getinfo("docProps/core.xml")
            if core.file_size > 65536:
                return None
            with zf.open(core) as stream:
                core_xml_data = stream.read(65537)
            if len(core_xml_data) > 65536:
                return None
            root = ET.fromstring(core_xml_data)

            # XML namespaces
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
                ".xlsx": "excel",
                ".pptx": "powerpoint",
            }

            return DocumentMetadata(
                doc_type=doc_type_map.get(ext, "office"),
                title=title,
                author=author,
            )
    except Exception:
        return None


def extract_pdf_metadata(path: Path) -> DocumentMetadata | None:
    """Extracts basic PDF metadata (Title, Author, page count)."""
    # 1. Try pypdf if installed
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        num_pages = len(reader.pages)
        title = None
        author = None
        if reader.metadata:
            title = reader.metadata.title
            author = reader.metadata.author

        # Extract text preview from first page (up to 500 chars)
        preview = None
        if num_pages > 0:
            first_page_text = reader.pages[0].extract_text()
            if first_page_text:
                preview = first_page_text[:500].strip()

        return DocumentMetadata(
            doc_type="pdf",
            title=title,
            author=author,
            page_count=num_pages,
            text_preview=preview,
        )
    except Exception:
        pass

    # 2. Fast fallback: parse PDF trailer / header directly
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
    if ext in (".docx", ".xlsx", ".pptx"):
        return extract_office_metadata(path)
    if ext == ".pdf":
        return extract_pdf_metadata(path)
    return None
