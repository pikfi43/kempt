"""Plan data structures produced by the personal planner and executed by the runner."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class PlannedMove:
    """A validated file relocation ready for transactional execution."""

    src: Path
    dst: Path
    file_size: int
    src_mtime: float
    file_id: str | None
    rule_id: str
    is_cross_volume: bool = False
    review_reason: str | None = None
    explanation: str = ""
    l2_profile_id: str | None = None
    mtime_ns: int | None = None


@dataclass(slots=True)
class ExecutionPlan:
    """The complete outcome of the planning stage."""

    run_id: str
    planned_moves: list[PlannedMove] = field(default_factory=list)
    skipped_count: int = 0
    total_bytes: int = 0
    policy_blocks: list[str] = field(default_factory=list)
