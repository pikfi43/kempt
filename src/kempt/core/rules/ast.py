"""Abstract Syntax Tree (AST) condition representation and evaluation.

Invariants:
    I9: Offline core.
    I14: Deterministic rule execution without eval().
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from kempt.core.models.metadata import FileMetadata
from kempt.core.rules.evaluators import evaluate_predicate


class ASTNode(ABC):
    """Base AST condition node."""

    @abstractmethod
    def evaluate(self, meta: FileMetadata) -> bool:
        """Evaluates node against file metadata."""


class PredicateNode(ASTNode):
    """Evaluates a leaf predicate function."""

    __slots__ = ("args", "name")

    def __init__(self, name: str, args: Any) -> None:
        self.name = name
        self.args = args

    def evaluate(self, meta: FileMetadata) -> bool:
        return evaluate_predicate(self.name, self.args, meta)


class AllNode(ASTNode):
    """Conjunction: all child nodes must evaluate to True."""

    __slots__ = ("children",)

    def __init__(self, children: list[ASTNode]) -> None:
        self.children = children

    def evaluate(self, meta: FileMetadata) -> bool:
        return all(child.evaluate(meta) for child in self.children)


class AnyNode(ASTNode):
    """Disjunction: at least one child node must evaluate to True."""

    __slots__ = ("children",)

    def __init__(self, children: list[ASTNode]) -> None:
        self.children = children

    def evaluate(self, meta: FileMetadata) -> bool:
        return any(child.evaluate(meta) for child in self.children)


class NotNode(ASTNode):
    """Negation: inverts the evaluation of its child node."""

    __slots__ = ("child",)

    def __init__(self, child: ASTNode) -> None:
        self.child = child

    def evaluate(self, meta: FileMetadata) -> bool:
        return not self.child.evaluate(meta)


def parse_condition_dict(cond: dict[str, Any]) -> ASTNode:
    """Parses a dictionary-based condition tree into an AST."""
    if not cond:
        return AllNode([])

    # Explicit conjunction 'all'
    if "all" in cond:
        items = cond["all"]
        children = [parse_condition_dict(it) if isinstance(it, dict) else it for it in items]
        return AllNode(children)

    # Explicit disjunction 'any'
    if "any" in cond:
        items = cond["any"]
        children = [parse_condition_dict(it) if isinstance(it, dict) else it for it in items]
        return AnyNode(children)

    # Explicit negation 'not'
    if "not" in cond:
        child_dict = cond["not"]
        child_node = parse_condition_dict(child_dict)
        return NotNode(child_node)

    # Implicit conjunction of multiple key-value predicates
    children: list[ASTNode] = []
    for k, v in cond.items():
        children.append(PredicateNode(name=k, args=v))

    return AllNode(children) if len(children) > 1 else children[0]
