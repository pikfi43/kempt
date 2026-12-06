"""Unit tests for Phase Ф7: L3 Classifier (Structured GBNF and Invariant I8)."""

from __future__ import annotations

from kempt.core.ml.l3_classifier import L3Classifier


def test_invariant_i8_l3_never_automates():
    """Invariant I8: L3 predictions must NEVER set can_automate=True."""
    classifier = L3Classifier({
        "finance-analytics": "C:/Projects/Finance",
        "mobile-client": "C:/Projects/Mobile",
    })

    pred = classifier.classify_with_gbnf_grammar(
        filename="quarterly_finance_report.xlsx",
        content_snippet="Q3 finance analytics profit balance sheet",
    )

    assert pred.project_id == "finance-analytics"
    assert pred.confidence >= 0.80
    assert pred.can_automate is False  # CRITICAL INVARIANT I8
    assert pred.tier == "l3"


def test_l3_unknown_token_bounds():
    classifier = L3Classifier({"game-engine": "C:/Projects/Game"})

    pred = classifier.classify_with_gbnf_grammar(
        filename="random_notes.txt",
        content_snippet="unrelated content with zero keywords",
    )

    assert pred.project_id is None
    assert pred.confidence == 0.0
    assert pred.can_automate is False
