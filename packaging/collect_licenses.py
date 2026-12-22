"""Puts the licence texts of everything bundled into the portable build next to it."""
from __future__ import annotations

import shutil
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Pinned for the build itself, not shipped (the PyInstaller bootloader is noted separately).
BUILD_ONLY = {"altgraph", "pefile", "pyinstaller", "pyinstaller-hooks-contrib", "pywin32-ctypes", "setuptools", "packaging"}
QT = {"pyside6", "pyside6-addons", "pyside6-essentials", "pyside6-pdf", "pyside6-webengine", "shiboken6"}


def shipped_packages() -> list[str]:
    lines = (ROOT / "packaging" / "constraints.txt").read_text(encoding="utf-8").splitlines()
    names = [line.split("==")[0] for line in lines if "==" in line and not line.startswith("#")]
    return [name for name in names if name not in BUILD_ONLY]


def collect(target: Path) -> None:
    licenses = target / "licenses"
    shutil.rmtree(licenses, ignore_errors=True)
    licenses.mkdir(parents=True)
    rows = []
    for name in shipped_packages():
        dist = metadata.distribution(name)
        declared = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        if name in QT:
            declared = "LGPL-3.0-only (see LGPL-3.0.txt)"
        elif not declared or "\n" in declared:
            declared = next(
                (c.split("::")[-1].strip() for c in dist.metadata.get_all("Classifier", []) if c.startswith("License ::")),
                "see the licence file",
            )
        rows.append(f"{name} {dist.version} - {declared}")
        for item in dist.files or []:
            upper = item.name.upper()
            if upper.startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE")) and item.suffix not in (".py", ".pyc"):
                source = Path(str(dist.locate_file(item)))
                if source.is_file() and "Commercial" not in source.name:
                    (licenses / name).mkdir(exist_ok=True)
                    shutil.copy2(source, licenses / name / source.name)
    for text in (ROOT / "packaging" / "licenses").iterdir():
        shutil.copy2(text, licenses / text.name)
    shutil.copy2(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    shutil.copy2(ROOT / "LICENSE", target / "LICENSE.txt")

    notices = (ROOT / "packaging" / "third_party_notices.txt").read_text(encoding="utf-8")
    (target / "THIRD-PARTY-NOTICES.txt").write_text(notices + "\n".join(rows) + "\n", encoding="utf-8")


if __name__ == "__main__":
    collect(Path(sys.argv[1]).resolve(strict=True))
