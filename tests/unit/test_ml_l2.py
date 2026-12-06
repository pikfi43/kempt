"""Unit tests for Phase Ф6: L2 Trainable Classifier (kNN, Centroid, Wilson confidence)."""

from __future__ import annotations

from kempt.core.ml.l2_knn import (
    L2KNNClassifier,
    cosine_similarity,
    extract_features,
    wilson_lower_bound,
)


def test_wilson_lower_bound_calculations():
    # Zero decisions
    assert wilson_lower_bound(0, 0) == 0.0

    # 10 successes out of 10 -> lower bound around ~0.722 (small sample uncertainty)
    w_10 = wilson_lower_bound(10, 10)
    assert 0.70 < w_10 < 0.85

    # 100 successes out of 100 -> lower bound ~0.963
    w_100 = wilson_lower_bound(100, 100)
    assert 0.95 < w_100 < 0.98

    # 1000 successes out of 1000 -> lower bound ~0.996 >= 0.98 (qualifies for automation)
    w_1000 = wilson_lower_bound(1000, 1000)
    assert w_1000 >= 0.98

    # Low accuracy (50 out of 100)
    w_50 = wilson_lower_bound(50, 100)
    assert 0.38 < w_50 < 0.45


def test_feature_extraction_and_cosine():
    feat1 = extract_features("C:/Dev/Kempt/engine.py", "import sqlite3\nclass Engine: pass")
    feat2 = extract_features("C:/Dev/Kempt/recovery.py", "import sqlite3\nclass Recovery: pass")
    feat3 = extract_features("C:/Users/Downloads/invoice.pdf", "Invoice details for payment")

    # Code files should be more similar to each other than to invoice PDF
    sim_1_2 = cosine_similarity(feat1, feat2)
    sim_1_3 = cosine_similarity(feat1, feat3)

    assert sim_1_2 > sim_1_3
    assert sim_1_2 > 0.40
    assert sim_1_3 < 0.20


def test_l2_classifier_training_and_prediction():
    clf = L2KNNClassifier()
    clf.register_project("kempt", "C:/Projects/Kempt")
    clf.register_project("web-app", "C:/Projects/WebApp")

    # Train kempt
    clf.add_training_sample("kempt", "src/kempt/core/tx.py", "transaction atomic wal")
    clf.add_training_sample("kempt", "src/kempt/core/scan.py", "scanner directory traversal")

    # Train web-app
    clf.add_training_sample("web-app", "frontend/src/App.tsx", "react component jsx button")
    clf.add_training_sample("web-app", "frontend/src/index.css", "tailwind flex grid border")

    # Predict candidate matching kempt
    pred = clf.predict("temp/test_tx_runner.py", "execute transaction wal database")
    assert pred.project_id == "kempt"
    assert pred.similarity_score >= 0.50
    # Because total_decisions is 0, can_automate must be False (safety first)
    assert pred.can_automate is False


def test_circuit_breaker_demotes_project_on_rejection():
    clf = L2KNNClassifier()
    clf.register_project("ml-model", "C:/Projects/ML")
    clf.add_training_sample("ml-model", "models/llama.safetensors", "transformer weights")

    # Bootstrap 1000 positive decisions to reach p_lb >= 0.98
    for _ in range(1000):
        clf.record_feedback("ml-model", accepted=True)

    profile = clf.projects["ml-model"]
    assert profile.is_demoted is False

    pred_before = clf.predict("candidate/llama3.safetensors", "transformer weights")
    assert pred_before.can_automate is True

    # Introduce 2 rejections out of 20 decisions (10% rejection rate >= 5% threshold)
    for _ in range(18):
        clf.record_feedback("ml-model", accepted=True)
    clf.record_feedback("ml-model", accepted=False)
    clf.record_feedback("ml-model", accepted=False)

    assert profile.is_demoted is True

    # Predict again: must NOT be automated because it is demoted!
    pred_after = clf.predict("candidate/llama3.safetensors", "transformer weights")
    assert pred_after.is_demoted is True
    assert pred_after.can_automate is False
