"""S1 Fast Inspection: Zone.Identifier ADS and magic bytes signature sniffer.

Invariants:
    I9: Offline core.
    I12: Cloud placeholder skip.
"""

from __future__ import annotations

import re
from pathlib import Path

from kempt.core.models.metadata import FileMetadata, InspectionStage, ZoneIdentifierInfo
from kempt.core.utils.hashing import compute_blake3_bytes
from kempt.platform import get_platform

# Common file signatures (magic bytes)
SIGNATURES: list[tuple[bytes, str, list[str]]] = [
    (b"PK\x03\x04", "application/zip", [".zip", ".docx", ".xlsx", ".pptx", ".jar", ".apk", ".xapk"]),
    (b"7z\xbc\xaf\x27\x1c", "application/x-7z-compressed", [".7z"]),
    (b"\x1f\x8b\x08", "application/gzip", [".gz", ".tgz"]),
    (b"Rar!\x1a\x07", "application/x-rar-compressed", [".rar"]),
    (b"\x89PNG\r\n\x1a\n", "image/png", [".png"]),
    (b"\xff\xd8\xff", "image/jpeg", [".jpg", ".jpeg"]),
    (b"GIF87a", "image/gif", [".gif"]),
    (b"GIF89a", "image/gif", [".gif"]),
    (b"%PDF-", "application/pdf", [".pdf"]),
    (b"MZ", "application/x-dosexec", [".exe", ".dll", ".sys", ".scr"]),
    (b"GGUF", "application/x-gguf", [".gguf"]),
    (b"SQLite format 3\x00", "application/x-sqlite3", [".db", ".sqlite", ".sqlite3"]),
    (b"BM", "image/bmp", [".bmp"]),
    (b"\x00\x00\x01\x00", "image/x-icon", [".ico"]),
    (b"ID3", "audio/mpeg", [".mp3"]),
    (b"\xff\xfb", "audio/mpeg", [".mp3"]),
    (b"OggS", "audio/ogg", [".ogg", ".oga"]),
    (b"fLaC", "audio/flac", [".flac"]),
]


def parse_zone_identifier_content(content: str) -> ZoneIdentifierInfo:
    """Parses INI format of Zone.Identifier alternate data stream."""
    zone_id = -1
    host_url: str | None = None
    referrer_url: str | None = None
    host_domain: str | None = None

    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("[") or line.startswith(";"):
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            key = key.strip().lower()
            val = val.strip()
            if key == "zoneid":
                try:
                    zone_id = int(val)
                except ValueError:
                    pass
            elif key == "hosturl":
                host_url = val
                try:
                    # Parse domain without importing urllib (Invariant I9)
                    match = re.search(r"^[a-zA-Z]+://([^/:]+)", val)
                    if match:
                        host_domain = match.group(1).lower()
                    elif "/" in val:
                        host_domain = val.split("/")[0].lower()
                except Exception:
                    pass
            elif key == "referrerurl":
                referrer_url = val

    return ZoneIdentifierInfo(
        zone_id=zone_id,
        host_url=host_url,
        referrer_url=referrer_url,
        host_domain=host_domain,
    )


def read_zone_identifier(path: Path) -> ZoneIdentifierInfo | None:
    """Reads NTFS :Zone.Identifier stream if present."""
    ads_path = Path(f"{path}:Zone.Identifier")
    try:
        if ads_path.exists():
            content = ads_path.read_text(encoding="utf-8", errors="replace")
            return parse_zone_identifier_content(content)
    except Exception:
        pass

    # Fallback to platform helper if available
    try:
        platform = get_platform()
        zid = platform.read_zone_identifier(path)
        if zid is not None:
            return ZoneIdentifierInfo(zone_id=zid)
    except Exception:
        pass

    return None


def inspect_s1(meta: FileMetadata) -> FileMetadata:
    """Performs S1 Fast Inspection: single open for Zone.Identifier and 512-byte header."""
    if meta.is_cloud_placeholder:
        # Never open offline cloud placeholders (Invariant I12)
        meta.current_stage = InspectionStage.S1
        return meta

    # 1. Read Zone.Identifier
    meta.zone = read_zone_identifier(meta.path)
    if meta.zone and meta.zone.host_domain:
        meta.add_tag(
            tag=f"from:{meta.zone.host_domain}",
            confidence=1.0,
            evidence=f"Zone.Identifier HostUrl: {meta.zone.host_url}",
            detector_id="sys:zone_identifier",
        )

    # 2. Open first 512 bytes
    try:
        with meta.path.open("rb") as f:
            header = f.read(512)
    except (PermissionError, FileNotFoundError, OSError) as e:
        meta.inspect_errors.append(f"s1_read_error: {e}")
        meta.current_stage = InspectionStage.S1
        return meta

    # Partial BLAKE3 hash
    meta.header_bytes = header
    meta.blake3_partial = compute_blake3_bytes(header)

    # Magic byte matching
    matched_mime: str | None = None
    for sig, mime, _exts in SIGNATURES:
        if header.startswith(sig):
            matched_mime = mime
            break

    # Safetensors detection: first 8 bytes is little-endian int, followed by JSON
    if not matched_mime and len(header) >= 8 and meta.extension in (".safetensors", ".bin"):
        try:
            import struct
            header_len = struct.unpack("<Q", header[:8])[0]
            if 0 < header_len < 100_000_000 and len(header) > 9 and header[8] == ord(b"{"):
                matched_mime = "application/x-safetensors"
        except Exception:
            pass

    meta.magic_mime = matched_mime

    # Extension spoofing detection (e.g. executable disguised as .pdf or .jpg)
    if matched_mime == "application/x-dosexec" and meta.extension not in (".exe", ".dll", ".sys", ".scr"):
        meta.extension_spoofed = True
        meta.add_tag(
            tag="spoofed_extension",
            confidence=1.0,
            evidence=f"MZ header detected in file with extension {meta.extension}",
            detector_id="sys:spoofing",
        )

    meta.current_stage = InspectionStage.S1
    return meta
