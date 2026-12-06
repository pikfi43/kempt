"""S2 Specialized Extractor for Windows Portable Executable (PE) binaries.

Safely parses headers without ever executing the binary.
"""

from __future__ import annotations

import struct
from pathlib import Path

from kempt.core.models.metadata import PEMetadata


def extract_pe_metadata(path: Path) -> PEMetadata | None:
    """Extracts machine type, DLL flag, and basic characteristics from PE header."""
    try:
        with path.open("rb") as f:
            # Check DOS header
            dos_hdr = f.read(64)
            if len(dos_hdr) < 64 or dos_hdr[:2] != b"MZ":
                return None

            e_lfanew = struct.unpack("<I", dos_hdr[60:64])[0]
            if e_lfanew > 10_000_000:
                return None

            # Seek to PE signature
            f.seek(e_lfanew)
            pe_sig = f.read(4)
            if pe_sig != b"PE\x00\x00":
                return None

            # Read COFF header (20 bytes)
            coff_hdr = f.read(20)
            if len(coff_hdr) < 20:
                return None

            machine_code, _num_sec, _stamp, _sym, _num_sym, _opt_size, characteristics = struct.unpack(
                "<HHIIIHH", coff_hdr
            )

            is_dll = bool(characteristics & 0x2000)

            machine_map = {
                0x014C: "x86",
                0x8664: "x64",
                0xAA64: "ARM64",
                0x0200: "IA64",
            }
            machine = machine_map.get(machine_code, f"0x{machine_code:04X}")

            # Try to read basic strings if pefile is installed
            company_name: str | None = None
            product_name: str | None = None
            file_version: str | None = None

            try:
                import pefile  # optional offline dependency
                pe = pefile.PE(str(path), fast_load=True)
                pe.parse_data_directories(directories=[
                    pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"],
                ])
                if hasattr(pe, "FileInfo"):
                    for file_info in pe.FileInfo:
                        for entry in file_info:
                            if hasattr(entry, "StringTable"):
                                for st in entry.StringTable:
                                    for k, v in st.entries.items():
                                        key_str = k.decode() if isinstance(k, bytes) else str(k)
                                        val_str = v.decode() if isinstance(v, bytes) else str(v)
                                        if key_str == "CompanyName":
                                            company_name = val_str
                                        elif key_str == "ProductName":
                                            product_name = val_str
                                        elif key_str == "FileVersion":
                                            file_version = val_str
                pe.close()
            except Exception:
                pass

            return PEMetadata(
                machine=machine,
                is_dll=is_dll,
                company_name=company_name,
                product_name=product_name,
                file_version=file_version,
            )
    except Exception:
        return None
