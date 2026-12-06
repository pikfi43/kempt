"""S2 Specialized Extractor for Machine Learning models (GGUF, Safetensors, ONNX).

Reads only file headers without loading tensor weights into memory.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

from kempt.core.models.metadata import ModelMetadata


def extract_gguf_metadata(path: Path) -> ModelMetadata | None:
    """Parses GGUF binary header (magic 0x46554747)."""
    try:
        with path.open("rb") as f:
            magic = f.read(4)
            if magic != b"GGUF":
                return None

            version = struct.unpack("<I", f.read(4))[0]
            if version not in (1, 2, 3):
                return ModelMetadata(format="gguf")

            tensor_count, kv_count = struct.unpack("<QQ", f.read(16))

            architecture = None
            quantization = None

            # Read a few key-value pairs (limited to first 30)
            for _ in range(min(30, kv_count)):
                key_len_bytes = f.read(8)
                if len(key_len_bytes) < 8:
                    break
                key_len = struct.unpack("<Q", key_len_bytes)[0]
                if key_len > 256:
                    break
                key_str = f.read(key_len).decode("utf-8", errors="replace")

                val_type_bytes = f.read(4)
                if len(val_type_bytes) < 4:
                    break
                val_type = struct.unpack("<I", val_type_bytes)[0]

                # GGUF_TYPE_STRING = 8
                if val_type == 8:
                    s_len_bytes = f.read(8)
                    if len(s_len_bytes) < 8:
                        break
                    s_len = struct.unpack("<Q", s_len_bytes)[0]
                    if s_len > 1024:
                        f.seek(s_len, 1)
                        continue
                    s_val = f.read(s_len).decode("utf-8", errors="replace")
                    if key_str == "general.architecture":
                        architecture = s_val
                    elif "file_type" in key_str or "quantization" in key_str:
                        quantization = s_val
                else:
                    # Skip other scalar types if known size, or break
                    type_sizes = {
                        0: 1,  # UINT8
                        1: 1,  # INT8
                        2: 2,  # UINT16
                        3: 2,  # INT16
                        4: 4,  # UINT32
                        5: 4,  # INT32
                        6: 4,  # FLOAT32
                        7: 1,  # BOOL
                        10: 8,  # UINT64
                        11: 8,  # INT64
                        12: 8,  # FLOAT64
                    }
                    if val_type in type_sizes:
                        f.seek(type_sizes[val_type], 1)
                    else:
                        break

            return ModelMetadata(
                format="gguf",
                architecture=architecture,
                quantization=quantization,
                tensor_count=tensor_count,
            )
    except Exception:
        return None


def extract_safetensors_metadata(path: Path) -> ModelMetadata | None:
    """Parses Safetensors header (first 8 bytes uint64 JSON length + JSON)."""
    try:
        with path.open("rb") as f:
            len_bytes = f.read(8)
            if len(len_bytes) < 8:
                return None
            header_len = struct.unpack("<Q", len_bytes)[0]
            if header_len <= 0 or header_len > 25_000_000:
                return None

            header_json_bytes = f.read(header_len)
            header_dict = json.loads(header_json_bytes.decode("utf-8"))

            metadata_field = header_dict.get("__metadata__", {})
            format_name = metadata_field.get("format", "safetensors")
            quantization = metadata_field.get("quantization")

            # Count tensors (keys excluding __metadata__)
            tensor_count = len([k for k in header_dict if k != "__metadata__"])

            return ModelMetadata(
                format="safetensors",
                architecture=format_name,
                quantization=quantization,
                tensor_count=tensor_count,
            )
    except Exception:
        return None


def extract_model_metadata(path: Path) -> ModelMetadata | None:
    """Dispatches model metadata extraction."""
    ext = path.suffix.lower()
    if ext == ".gguf":
        return extract_gguf_metadata(path)
    if ext in (".safetensors", ".bin"):
        return extract_safetensors_metadata(path)
    if ext == ".onnx":
        return ModelMetadata(format="onnx")
    return None
