"""S2 Specialized Extractor for Media files (Images, Audio).

Extracts dimensions and EXIF metadata without decoding heavy pixel arrays.
"""

from __future__ import annotations

import struct
from pathlib import Path

from kempt.core.models.metadata import MediaMetadata


def extract_image_metadata(path: Path) -> MediaMetadata | None:
    """Extracts image dimensions and EXIF camera info."""
    # 1. Try Pillow if installed
    try:
        from PIL import Image
        with Image.open(path) as img:
            width, height = img.size
            format_name = img.format.lower() if img.format else path.suffix[1:].lower()

            camera_make = None
            camera_model = None
            date_taken = None
            has_camera = False

            exif = img.getexif()
            if exif:
                # Standard EXIF tags: 271=Make, 272=Model, 306=DateTime
                make = exif.get(271)
                model = exif.get(272)
                dt = exif.get(306)
                if make or model:
                    has_camera = True
                    camera_make = str(make).strip() if make else None
                    camera_model = str(model).strip() if model else None
                if dt:
                    date_taken = str(dt).strip()

            return MediaMetadata(
                media_type="image",
                width=width,
                height=height,
                codec=format_name,
                camera_make=camera_make,
                camera_model=camera_model,
                date_taken=date_taken,
                has_exif_camera=has_camera,
            )
    except Exception:
        pass

    # 2. Fast pure-Python header sniffer for PNG
    ext = path.suffix.lower()
    if ext == ".png":
        try:
            with path.open("rb") as f:
                header = f.read(24)
                if header.startswith(b"\x89PNG\r\n\x1a\n") and len(header) >= 24:
                    width, height = struct.unpack(">II", header[16:24])
                    return MediaMetadata(
                        media_type="image",
                        width=width,
                        height=height,
                        codec="png",
                    )
        except Exception:
            pass

    return None
