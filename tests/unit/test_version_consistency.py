"""The version is declared in pyproject.toml; the literal in __init__ must not drift."""

from __future__ import annotations

import tomllib
from pathlib import Path

import kempt

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def test_package_version_matches_pyproject() -> None:
    with PYPROJECT.open("rb") as fh:
        declared = tomllib.load(fh)["project"]["version"]
    assert kempt.__version__ == declared
