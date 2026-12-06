"""File and folder inspection metadata models for progressive extraction (S0-S4).

Invariants:
    I8: Constrained classification.
    I9: Offline core.
    I11: Reparse points / symlink skip.
    I12: Cloud placeholder skip.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class InspectionStage(StrEnum):
    """Progressive inspection stages as defined in Specification §5."""

    S0 = "S0"  # Fast stat without open: name, size, timestamps, cloud attributes
    S1 = "S1"  # Fast open: Zone.Identifier ADS + first 512 bytes magic sniff
    S2 = "S2"  # Full specialized extractors (archives, PE, docx, PDF, etc.)
    S3 = "S3"  # Text extraction (up to 64KB head + 4KB tail) for L2/L3
    S4 = "S4"  # Full BLAKE3 streaming hash for deduplication/cross-volume


@dataclass(slots=True)
class ZoneIdentifierInfo:
    """NTFS :Zone.Identifier Alternate Data Stream metadata."""

    zone_id: int = -1
    host_url: str | None = None
    referrer_url: str | None = None
    host_domain: str | None = None


@dataclass(slots=True)
class ArchiveMetadata:
    """S2 Archive extractor metadata (never extracted to disk)."""

    format: str = ""
    file_count: int = 0
    total_uncompressed_size: int = 0
    filenames: list[str] = field(default_factory=list)
    is_encrypted: bool = False
    compression_ratio: float = 0.0


@dataclass(slots=True)
class DocumentMetadata:
    """S2 Document extractor metadata (Office, PDF)."""

    doc_type: str = ""
    title: str | None = None
    author: str | None = None
    page_count: int | None = None
    text_preview: str | None = None


@dataclass(slots=True)
class MediaMetadata:
    """S2 Image/Audio/Video extractor metadata."""

    media_type: str = ""  # image, audio, video
    width: int | None = None
    height: int | None = None
    duration_sec: float | None = None
    codec: str | None = None
    camera_make: str | None = None
    camera_model: str | None = None
    date_taken: str | None = None
    has_exif_camera: bool = False


@dataclass(slots=True)
class PEMetadata:
    """S2 Windows PE (exe/dll) metadata."""

    machine: str | None = None
    is_dll: bool = False
    company_name: str | None = None
    product_name: str | None = None
    file_version: str | None = None
    is_signed: bool = False


@dataclass(slots=True)
class ModelMetadata:
    """S2 Machine Learning model metadata (GGUF, Safetensors, ONNX)."""

    format: str = ""
    architecture: str | None = None
    quantization: str | None = None
    tensor_count: int | None = None


@dataclass(slots=True)
class TagEvidence:
    """Detailed evidence for an assigned detector tag."""

    tag: str
    confidence: float
    evidence: str
    detector_id: str
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC).isoformat()
    )


@dataclass(slots=True)
class FileMetadata:
    """Unified file metadata accumulating features across S0–S4 inspection stages."""

    path: Path
    name: str
    extension: str
    size_bytes: int
    mtime: float
    ctime: float
    mtime_ns: int = 0
    file_id: str | None = None

    # Flags from S0
    is_cloud_placeholder: bool = False
    is_reparse_point: bool = False
    is_hidden: bool = False
    is_readonly: bool = False
    is_directory: bool = False

    current_stage: InspectionStage = InspectionStage.S0

    # S1 Features
    zone: ZoneIdentifierInfo | None = None
    magic_mime: str | None = None
    header_bytes: bytes | None = None
    extension_spoofed: bool = False
    blake3_partial: str | None = None

    # S2 Specialized Extractors
    archive: ArchiveMetadata | None = None
    doc: DocumentMetadata | None = None
    media: MediaMetadata | None = None
    pe: PEMetadata | None = None
    model: ModelMetadata | None = None

    # S3 Text
    head_text: str | None = None
    tail_text: str | None = None
    text_encoding: str | None = None
    error_strings: list[str] = field(default_factory=list)

    # S4 Full Hash
    blake3_full: str | None = None

    # Errors & Tags
    inspect_errors: list[str] = field(default_factory=list)
    tags: dict[str, TagEvidence] = field(default_factory=dict)

    @property
    def age_days(self) -> float:
        """Age in days relative to current UTC time."""
        now = datetime.datetime.now(datetime.UTC).timestamp()
        return max(0.0, (now - self.mtime) / 86400.0)

    @property
    def age_hours(self) -> float:
        """Age in hours relative to current UTC time."""
        now = datetime.datetime.now(datetime.UTC).timestamp()
        return max(0.0, (now - self.mtime) / 3600.0)

    def has_tag(self, tag: str) -> bool:
        """Checks if a given tag is attached."""
        return tag in self.tags

    def tag_confidence(self, tag: str) -> float:
        """Returns tag confidence or 0.0 if not present."""
        ev = self.tags.get(tag)
        return ev.confidence if ev else 0.0

    def add_tag(self, tag: str, confidence: float, evidence: str, detector_id: str) -> None:
        """Adds or updates a tag, maintaining the highest confidence."""
        existing = self.tags.get(tag)
        if existing is None or confidence > existing.confidence:
            self.tags[tag] = TagEvidence(
                tag=tag,
                confidence=confidence,
                evidence=evidence,
                detector_id=detector_id,
            )
