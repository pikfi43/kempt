"""Rules engine evaluating ordered rules and producing rule match decisions.

Invariants:
    I9: Offline core.
    I14: Deterministic rule execution.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kempt.core.models.config import RuleConfig
from kempt.core.models.metadata import FileMetadata
from kempt.core.rules.ast import ASTNode, parse_condition_dict
from kempt.core.rules.templater import render_path_template


@dataclass(slots=True)
class RuleMatchDecision:
    """Decision produced by rule evaluation on a file."""

    matched: bool = False
    rule_id: str | None = None
    action: str = "leave"  # move, route_to_project, rename, archive, tag_only, leave, review
    destination_path: Path | None = None
    destination_template: str | None = None
    requires_review: bool = False
    review_reason: str | None = None
    priority: int = 0
    confidence: float = 1.0
    evidence: str = ""
    unit: str = "file"


class CompiledRule:
    """A compiled rule with its AST condition and action config."""

    def __init__(self, config: RuleConfig) -> None:
        self.config = config
        self.rule_id = config.id
        self.priority = config.priority
        action_obj = getattr(config, "then", None) or getattr(config, "action", None)
        if hasattr(action_obj, "action"):
            self.action = action_obj.action
        else:
            self.action = getattr(action_obj, "type", "move")
        self.destination_template = (
            getattr(action_obj, "to", None)
            or getattr(action_obj, "template", None)
            or getattr(action_obj, "destination", None)
        )
        self.terminal = config.terminal
        self.unit = config.unit
        self.enabled = config.enabled

        # Compile condition tree to AST
        when_dict = config.when if isinstance(config.when, dict) else {}
        self.ast_root: ASTNode = parse_condition_dict(when_dict)

    def matches(self, meta: FileMetadata) -> bool:
        """Evaluates AST against file metadata."""
        if not self.enabled:
            return False
        return self.ast_root.evaluate(meta)


class RulesEngine:
    """Engine compiling rules and evaluating file decisions in priority order."""

    def __init__(self, rules: list[RuleConfig] | None = None) -> None:
        self.rules: list[CompiledRule] = []
        if rules:
            self.load_rules(rules)

    def load_rules(self, rules: list[RuleConfig]) -> None:
        """Loads and compiles rules, sorted by descending priority."""
        compiled = [CompiledRule(r) for r in rules if r.enabled]
        compiled.sort(key=lambda r: r.priority, reverse=True)
        self.rules = compiled

    def evaluate(
        self,
        meta: FileMetadata,
        destination_root: Path | str,
        context: dict[str, Any] | None = None,
    ) -> RuleMatchDecision:
        """Evaluates rules against FileMetadata and returns the winning decision."""
        matched_rules: list[CompiledRule] = []

        for rule in self.rules:
            if rule.matches(meta):
                matched_rules.append(rule)
                if rule.terminal:
                    break

        if not matched_rules:
            return RuleMatchDecision(
                matched=False,
                action="leave",
                requires_review=False,
                evidence="No rule matched conditions",
            )

        # Check for conflicts among equal-priority matches
        top_priority = matched_rules[0].priority
        top_candidates = [r for r in matched_rules if r.priority == top_priority]

        if len(top_candidates) > 1:
            # Check if candidates propose different destinations
            templates = {r.destination_template for r in top_candidates}
            if len(templates) > 1:
                # Conflict demotes to Review
                return RuleMatchDecision(
                    matched=True,
                    rule_id=f"conflict({','.join(r.rule_id for r in top_candidates)})",
                    action="review",
                    requires_review=True,
                    review_reason="Equal-priority rules produced conflicting destinations",
                    priority=top_priority,
                    confidence=0.5,
                    evidence=f"Rules {[r.rule_id for r in top_candidates]} matched with equal priority",
                )

        winning_rule = top_candidates[0]
        dest_path: Path | None = None
        if winning_rule.destination_template:
            dest_path = render_path_template(
                template=winning_rule.destination_template,
                meta=meta,
                destination_root=destination_root,
                context=context,
            )

        requires_review = winning_rule.action == "review"

        return RuleMatchDecision(
            matched=True,
            rule_id=winning_rule.rule_id,
            action=winning_rule.action,
            destination_path=dest_path,
            destination_template=winning_rule.destination_template,
            requires_review=requires_review,
            priority=winning_rule.priority,
            confidence=1.0,
            evidence=f"Rule '{winning_rule.rule_id}' matched conditions",
            unit=winning_rule.unit,
        )
