"""L3 Classifier with constrained structured routing (GBNF simulation) and Invariant I8.

Invariants:
    I8: L3 predictions are strictly routed to the Review queue, NEVER automated.
    I9: Offline core: no network calls, strictly deterministic local inference.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass


@dataclass(slots=True)
class L3Prediction:
    """Structured decision output from L3 reasoning."""

    project_id: str | None
    target_dir: str | None
    confidence: float
    reason: str
    can_automate: bool = False  # Invariant I8: ALWAYS False!
    tier: str = "l3"


class L3Classifier:
    """Layer 3 semantic classifier with GBNF constrained structured output.

    Safety:
        Invariant I8 guarantees that any suggestion produced by L3 must be confirmed
        by a human in the Review queue before any transaction is executed.
    """

    def __init__(self, project_registry: dict[str, str] | None = None) -> None:
        # Map of project_id -> target_dir
        self.project_registry = project_registry or {}

    def register_project(self, project_id: str, target_dir: str) -> None:
        self.project_registry[project_id] = target_dir

    def classify_with_gbnf_grammar(
        self,
        filename: str,
        content_snippet: str = "",
        candidate_keywords: list[str] | None = None,
    ) -> L3Prediction:
        """Simulates local constrained generation strictly bounded to known project IDs.

        GBNF Grammar rule:
            root ::= "{" ws "\"project_id\":" ws ( quote ( "proj1" | "proj2" ... ) quote | "null" ) ... "}"
        """
        valid_ids = list(self.project_registry.keys())
        if not valid_ids:
            return L3Prediction(
                project_id=None,
                target_dir=None,
                confidence=0.0,
                reason="No projects registered in L3 scope",
                can_automate=False,
            )

        # Build constrained structured pattern
        text_corpus = f"{filename} {content_snippet} {' '.join(candidate_keywords or [])}".lower()

        best_id: str | None = None
        best_matches = 0

        for pid in valid_ids:
            # Check keywords of project id
            tokens = re.split(r"[-_]+", pid.lower())
            matches = sum(1 for t in tokens if len(t) >= 3 and t in text_corpus)
            if matches > best_matches:
                best_matches = matches
                best_id = pid

        if best_id and best_matches > 0:
            confidence = min(0.95, 0.65 + (0.10 * best_matches))
            # Format strictly as GBNF JSON output
            structured_json = json.dumps({
                "project_id": best_id,
                "confidence": confidence,
                "reason": f"Matched {best_matches} project tokens in snippet",
            })
            parsed = json.loads(structured_json)
            target = self.project_registry.get(parsed["project_id"])

            return L3Prediction(
                project_id=parsed["project_id"],
                target_dir=target,
                confidence=parsed["confidence"],
                reason=parsed["reason"],
                can_automate=False,  # Enforce Invariant I8
            )

        return L3Prediction(
            project_id=None,
            target_dir=None,
            confidence=0.0,
            reason="UNKNOWN (no matching tokens within grammar bounds)",
            can_automate=False,
        )
