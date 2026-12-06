"""Detector schemas and models for rule-based file tagging.

Invariants:
    I8: Constrained classification.
    I9: Offline core.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class DetectorDefinition:
    """Definition of a tag detector loaded from detectors/*.toml."""

    id: str
    tag: str
    confidence: float = 1.0
    description: str = ""
    evidence_template: str = "{rule}"
    when: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
