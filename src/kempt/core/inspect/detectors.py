"""Built-in and custom tag detectors for file classification.

Invariants:
    I1: Junk is tagged only, never deleted without human confirmation in Review.
    I8: Constrained classification.
"""

from __future__ import annotations

import re

from kempt.core.inspect.s2.archive import is_project_archive
from kempt.core.models.metadata import FileMetadata

STUDY_KEYWORDS = {
    "лабораторная",
    "лабораторный",
    "отчет",
    "отчёт",
    "тест-план",
    "чек-лист",
    "баг-репорт",
    "курсовая",
    "диплом",
    "реферат",
    "лекция",
    "семинар",
    "study",
    "homework",
    "syllabus",
}

SCREENSHOT_NAME_PATTERNS = [
    re.compile(r"^Screenshot_\d{8}[-_]\d{6}", re.IGNORECASE),
    re.compile(r"^Снимок экрана", re.IGNORECASE),
    re.compile(r"^Screenshot \d{4}-\d{2}-\d{2}", re.IGNORECASE),
    re.compile(r"^Screen Shot \d{4}-\d{2}-\d{2}", re.IGNORECASE),
    re.compile(r"^Captura de pantalla", re.IGNORECASE),
]


class DetectorEngine:
    """Evaluates built-in rules against FileMetadata to assign confidence-rated tags."""

    def __init__(self, screen_resolutions: list[tuple[int, int]] | None = None) -> None:
        self.screen_resolutions = screen_resolutions or [(1920, 1080), (2560, 1440), (3840, 2160)]

    def evaluate(self, meta: FileMetadata) -> None:
        """Runs all detectors on file metadata and adds tags."""
        name_lower = meta.name.lower()
        ext = meta.extension

        # 1. Junk detector (Invariant I1)
        if meta.size_bytes == 0:
            meta.add_tag("junk", 1.0, "Zero-byte empty file", "sys:junk_empty")
        elif meta.name.startswith("~$"):
            meta.add_tag("junk", 1.0, "Office temporary lock file", "sys:junk_office_lock")
        elif ext in (".tmp", ".temp", ".bak") and meta.age_days > 7:
            meta.add_tag("junk", 0.9, f"Stale temporary file ({ext}) older than 7 days", "sys:junk_stale_tmp")
        elif name_lower in ("thumbs.db", "desktop.ini"):
            meta.add_tag("junk", 1.0, "Windows OS thumbnail or folder cache", "sys:junk_os_cache")

        # 2. Screenshot detector
        is_screenshot_name = any(p.search(meta.name) for p in SCREENSHOT_NAME_PATTERNS)
        in_screenshots_folder = "screenshot" in str(meta.path).lower()
        if (is_screenshot_name or in_screenshots_folder) and ext in (".png", ".jpg", ".jpeg"):
            meta.add_tag("screenshot", 0.95, "Screenshot naming or directory pattern", "sys:screenshot_pattern")
        elif (
            meta.media
            and meta.media.media_type == "image"
            and not meta.media.has_exif_camera
            and (meta.media.width, meta.media.height) in self.screen_resolutions
        ):
            meta.add_tag("screenshot", 0.90, f"Image resolution {meta.media.width}x{meta.media.height} matches desktop screen", "sys:screenshot_res")

        # 3. Installer detector
        if ext in (".exe", ".msi", ".msix"):
            if any(term in name_lower for term in ("setup", "install", "installer", "upd", "update")):
                meta.add_tag("installer", 0.95, "Executable with installer/setup keyword in name", "sys:installer_name")
            elif meta.pe and not meta.pe.is_dll:
                meta.add_tag("installer", 0.70, "Windows executable binary", "sys:pe_executable")

        # 4. Archive project detector
        if meta.archive and is_project_archive(meta.archive):
            meta.add_tag("archive_project", 1.0, "Archive contains software project marker files", "sys:archive_project")

        # 5. Backup detector
        if meta.header_bytes and meta.header_bytes.startswith(b"ANDROID BACKUP"):
            meta.add_tag("backup", 1.0, "Android adb backup archive (header ANDROID BACKUP)", "sys:backup_android_ab")
        elif "twrp" in name_lower or (meta.path and "twrp" in str(meta.path).lower()):
            meta.add_tag("backup", 0.95, "TWRP recovery backup archive", "sys:backup_twrp")
        elif any(term in name_lower for term in ("backup", "bak", "резерв", "копия")) or ext in (".bak", ".ab", ".img"):
            meta.add_tag("backup", 0.90, "Backup file naming or extension", "sys:backup_pattern")

        # 6. Log & Crash Dump detector
        if ext in (".log", ".dmp") or "crash" in name_lower:
            meta.add_tag("log", 0.85, "Log or crash dump extension/name", "sys:log_ext")
        if meta.error_strings:
            meta.add_tag("crash_dump", 0.95, f"Contains critical runtime error signatures: {meta.error_strings[0]}", "sys:log_traceback")

        # 7. Study document detector
        if ext in (".docx", ".pdf", ".pptx", ".odt"):
            matched_kw = [kw for kw in STUDY_KEYWORDS if kw in name_lower]
            if matched_kw:
                meta.add_tag("study_doc", 0.90, f"Document matches study keywords: {matched_kw[0]}", "sys:study_doc_name")
            elif meta.doc and meta.doc.title:
                title_lower = meta.doc.title.lower()
                doc_matched = [kw for kw in STUDY_KEYWORDS if kw in title_lower]
                if doc_matched:
                    meta.add_tag("study_doc", 0.85, f"Document title matches keyword: {doc_matched[0]}", "sys:study_doc_title")

        # 8. Machine Learning model detector
        if ext in (".gguf", ".safetensors", ".onnx", ".ckpt", ".pt") or (meta.model is not None):
            meta.add_tag("ml_model", 1.0, f"ML weights format ({ext})", "sys:ml_model")

        # 9. Mobile app packages
        if ext in (".apk", ".xapk", ".aab"):
            meta.add_tag("apk", 1.0, "Android package binary", "sys:android_package")

        # 10. Media classification
        if ext in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".gif"):
            if meta.media and meta.media.has_exif_camera:
                meta.add_tag("photo", 0.95, f"Camera photo from {meta.media.camera_make} {meta.media.camera_model}", "sys:photo_exif")
            else:
                meta.add_tag("image", 0.90, "Image file", "sys:image_ext")
        elif ext in (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"):
            meta.add_tag("video", 0.95, "Video media file", "sys:video_ext")
        elif ext in (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"):
            meta.add_tag("audio", 0.95, "Audio media file", "sys:audio_ext")

        # 11. Firmware detector
        if any(name_lower.startswith(p) for p in ("ap_", "bl_", "cp_", "csc_")) and name_lower.endswith(".tar.md5"):
            meta.add_tag("firmware", 1.0, "Samsung firmware TAR package (AP/BL/CP/CSC)", "sys:firmware_samsung")
        elif meta.header_bytes and len(meta.header_bytes) > 0 and meta.header_bytes[0] == 0xE9 and ext in (".bin", ".img", ".rom"):
            meta.add_tag("firmware", 1.0, "ESP32/ESP8266 bootloader image (magic 0xE9)", "sys:firmware_esp32_magic")
        elif ext in (".uf2", ".hex", ".elf", ".bin") and any(w in name_lower for w in ("firmware", "esp32", "ota", "bootloader", "phoenix")):
            meta.add_tag("firmware", 0.95, "Embedded MCU/Firmware binary", "sys:firmware_mcu")
        elif ext == ".zip" and any(w in name_lower for w in ("ota", "firmware", "update_package")):
            meta.add_tag("firmware", 0.90, "OTA firmware update archive", "sys:firmware_ota")

        # 12. Zone.Identifier host origin detector
        if meta.zone and meta.zone.host_domain:
            meta.add_tag("zone.host", 1.0, f"Host origin domain: {meta.zone.host_domain}", "sys:zone_host")
