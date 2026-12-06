"""Execution Planner synthesizing file inspection, rule decisions, and safety gates into an ExecutionPlan.

Invariants:
    I1: Deletion isolation & review staging.
    I4: Policy guard bounding.
    I6: Emergency limits fuse.
    I14: Deterministic planning.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kempt.core.models.metadata import FileMetadata
from kempt.core.models.records import (
    ReviewItemRecord,
    ReviewStatus,
    ReviewTier,
)
from kempt.core.planner.fuse import EmergencyFuse
from kempt.core.planner.policy import PolicyGuard
from kempt.core.rules.engine import RulesEngine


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


@dataclass(slots=True)
class ExecutionPlan:
    """The complete outcome of the planning stage."""

    run_id: str
    planned_moves: list[PlannedMove] = field(default_factory=list)
    review_items: list[ReviewItemRecord] = field(default_factory=list)
    skipped_count: int = 0
    total_bytes: int = 0
    policy_blocks: list[str] = field(default_factory=list)


class Planner:
    """Generates a deterministic ExecutionPlan from inspected files."""

    def __init__(
        self,
        rules_engine: RulesEngine,
        destination_root: Path | str,
        policy_guard: PolicyGuard | None = None,
        fuse: EmergencyFuse | None = None,
    ) -> None:
        self.rules_engine = rules_engine
        self.destination_root = Path(destination_root)
        self.policy_guard = policy_guard or PolicyGuard()
        self.fuse = fuse or EmergencyFuse()

    def build_plan(
        self,
        files: list[FileMetadata],
        run_id: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> ExecutionPlan:
        """Processes files through rules and policy gates to build the execution plan."""
        actual_run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        plan = ExecutionPlan(run_id=actual_run_id)

        for meta in files:
            decision = self.rules_engine.evaluate(
                meta=meta,
                destination_root=self.destination_root,
                context=context,
            )

            # Check if junk tag is attached (Invariant I1: User files never deleted; relocated to _Kempt_Trash)
            if meta.has_tag("junk"):
                trash_dst = self.destination_root / "_Kempt_Trash" / meta.name
                rev_item = ReviewItemRecord(
                    src_path=str(meta.path),
                    proposed_dst=str(trash_dst),
                    tier=ReviewTier.DELETION.value,
                    reason=f"Junk detector flagged file (relocate to _Kempt_Trash): {meta.tags['junk'].evidence}",
                    confidence=meta.tags["junk"].confidence,
                    status=ReviewStatus.PENDING.value,
                )
                plan.review_items.append(rev_item)
                continue

            if not decision.matched or decision.action == "leave":
                plan.skipped_count += 1
                continue

            # If rule explicitly targets Review
            if decision.requires_review or decision.action == "review":
                rev_item = ReviewItemRecord(
                    src_path=str(meta.path),
                    proposed_dst=str(decision.destination_path) if decision.destination_path else None,
                    tier=ReviewTier.L1.value,
                    reason=decision.review_reason or f"Rule '{decision.rule_id}' requested review",
                    confidence=decision.confidence,
                    status=ReviewStatus.PENDING.value,
                )
                plan.review_items.append(rev_item)
                continue

            # Validate against Policy Guard
            if decision.destination_path:
                allowed, violation = self.policy_guard.check_operation(
                    src=meta.path,
                    dst=decision.destination_path,
                    action=decision.action,
                )
                if not allowed:
                    plan.policy_blocks.append(f"{meta.path} -> {decision.destination_path}: {violation}")
                    plan.skipped_count += 1
                    continue

                # Check and record in Emergency Fuse (Invariant I6)
                self.fuse.record_move(meta.size_bytes)

                plan.planned_moves.append(
                    PlannedMove(
                        src=meta.path,
                        dst=decision.destination_path,
                        file_size=meta.size_bytes,
                        src_mtime=meta.mtime,
                        file_id=meta.file_id,
                        rule_id=decision.rule_id or "default",
                    )
                )
                plan.total_bytes += meta.size_bytes

        return plan
