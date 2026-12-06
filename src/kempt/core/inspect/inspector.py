"""Unified progressive inspection pipeline orchestrator (S0 -> S4).

Invariants:
    I9: Offline core.
    I12: Cloud placeholder skip.
    Error containment: Any extractor failure is captured as inspect_failed, never crashing the run.
"""

from __future__ import annotations

from kempt.core.db.index_db import IndexDatabase
from kempt.core.inspect.detectors import DetectorEngine
from kempt.core.inspect.s1 import inspect_s1
from kempt.core.inspect.s2.archive import extract_archive_metadata
from kempt.core.inspect.s2.docs import extract_document_metadata
from kempt.core.inspect.s2.media import extract_image_metadata
from kempt.core.inspect.s2.model import extract_model_metadata
from kempt.core.inspect.s2.pe import extract_pe_metadata
from kempt.core.inspect.s2.text import inspect_text_content
from kempt.core.models.metadata import FileMetadata, InspectionStage, TagEvidence
from kempt.core.utils.hashing import compute_blake3_file


class FileInspector:
    """Orchestrates progressive inspection stages with caching and error isolation."""

    def __init__(
        self,
        index_db: IndexDatabase | None = None,
        detectors: DetectorEngine | None = None,
    ) -> None:
        self.index_db = index_db
        self.detectors = detectors or DetectorEngine()

    def inspect_file(
        self,
        meta: FileMetadata,
        target_stage: InspectionStage = InspectionStage.S2,
    ) -> FileMetadata:
        """Elevates FileMetadata to target_stage using caching where available."""
        # Check cache if available
        if self.index_db and meta.file_id:
            cached = self.index_db.get_cached_metadata(meta.file_id, meta.size_bytes, meta.mtime_ns)
            if cached and cached.get("stage") == target_stage.value:
                self._apply_cached_data(meta, cached)
                return meta

        # Stage S1
        if (
            target_stage in (InspectionStage.S1, InspectionStage.S2, InspectionStage.S3, InspectionStage.S4)
            and meta.current_stage == InspectionStage.S0
        ):
            inspect_s1(meta)

        # Stage S2 (Specialized extractors)
        if target_stage in (InspectionStage.S2, InspectionStage.S3, InspectionStage.S4):
            self._run_s2_extractors(meta)

        # Stage S3 (Text/logs)
        if target_stage in (InspectionStage.S3, InspectionStage.S4):
            self._run_s3_extractors(meta)

        # Stage S4 (Full BLAKE3)
        if target_stage == InspectionStage.S4 and not meta.blake3_full and not meta.is_cloud_placeholder:
            try:
                meta.blake3_full = compute_blake3_file(meta.path)
            except Exception as e:
                meta.inspect_errors.append(f"s4_hash_error: {e}")

        # Run tag detectors
        self.detectors.evaluate(meta)
        meta.current_stage = target_stage

        # Cache results in index.db
        if self.index_db:
            try:
                self.index_db.store_cached_metadata(meta)
            except Exception:
                pass

        return meta

    def _run_s2_extractors(self, meta: FileMetadata) -> None:
        """Executes safe S2 extractors based on file extension."""
        if meta.is_cloud_placeholder:
            return

        ext = meta.extension

        # Archive extractor
        if ext in (".zip", ".7z", ".tar", ".gz", ".tgz", ".jar", ".apk"):
            try:
                meta.archive = extract_archive_metadata(meta.path)
            except Exception as e:
                meta.inspect_errors.append(f"archive_inspect_failed: {e}")

        # PE binary extractor
        elif ext in (".exe", ".dll", ".sys"):
            try:
                meta.pe = extract_pe_metadata(meta.path)
            except Exception as e:
                meta.inspect_errors.append(f"pe_inspect_failed: {e}")

        # Document extractor
        elif ext in (".docx", ".xlsx", ".pptx", ".pdf"):
            try:
                meta.doc = extract_document_metadata(meta.path)
            except Exception as e:
                meta.inspect_errors.append(f"doc_inspect_failed: {e}")

        # ML Model extractor
        elif ext in (".gguf", ".safetensors", ".onnx"):
            try:
                meta.model = extract_model_metadata(meta.path)
            except Exception as e:
                meta.inspect_errors.append(f"model_inspect_failed: {e}")

        # Media extractor
        elif ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
            try:
                meta.media = extract_image_metadata(meta.path)
            except Exception as e:
                meta.inspect_errors.append(f"media_inspect_failed: {e}")

    def _run_s3_extractors(self, meta: FileMetadata) -> None:
        """Extracts text, head/tail, and error strings for text/code/log files."""
        if meta.is_cloud_placeholder:
            return

        text_exts = {
            ".txt", ".log", ".py", ".js", ".ts", ".html", ".css", ".json",
            ".xml", ".yaml", ".toml", ".md", ".rst", ".c", ".cpp", ".h",
            ".cs", ".rs", ".go", ".java", ".sql", ".sh", ".ps1", ".bat",
        }

        if meta.extension in text_exts:
            try:
                head, tail, enc, errs = inspect_text_content(meta.path)
                meta.head_text = head
                meta.tail_text = tail
                meta.text_encoding = enc
                meta.error_strings = errs
            except Exception as e:
                meta.inspect_errors.append(f"text_inspect_failed: {e}")

    def _apply_cached_data(self, meta: FileMetadata, cached: dict) -> None:
        """Reconstructs FileMetadata from cache entry."""
        meta.magic_mime = cached.get("magic_mime")
        meta.extension_spoofed = cached.get("extension_spoofed", False)
        meta.blake3_partial = cached.get("blake3_partial")
        meta.blake3_full = cached.get("blake3_full")
        meta.head_text = cached.get("head_text")
        meta.tail_text = cached.get("tail_text")
        meta.text_encoding = cached.get("text_encoding")
        meta.error_strings = cached.get("error_strings", [])

        tags_data = cached.get("tags", {})
        for tag_name, tag_info in tags_data.items():
            meta.tags[tag_name] = TagEvidence(
                tag=tag_name,
                confidence=tag_info.get("confidence", 1.0),
                evidence=tag_info.get("evidence", "cached"),
                detector_id=tag_info.get("detector_id", "cache"),
            )
        meta.current_stage = InspectionStage(cached.get("stage", InspectionStage.S2.value))
