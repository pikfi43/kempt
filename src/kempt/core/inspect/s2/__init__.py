"""S2 specialized extractors for archives, documents, binaries, models, and media."""

from kempt.core.inspect.s2.archive import extract_archive_metadata, is_project_archive
from kempt.core.inspect.s2.docs import extract_document_metadata
from kempt.core.inspect.s2.media import extract_image_metadata
from kempt.core.inspect.s2.model import extract_model_metadata
from kempt.core.inspect.s2.pe import extract_pe_metadata
from kempt.core.inspect.s2.text import inspect_text_content

__all__ = [
    "extract_archive_metadata",
    "extract_document_metadata",
    "extract_image_metadata",
    "extract_model_metadata",
    "extract_pe_metadata",
    "inspect_text_content",
    "is_project_archive",
]
