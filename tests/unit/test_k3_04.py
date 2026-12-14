import json

import pytest

from kempt.core.ml.l2_knn import L2KNNClassifier, cosine_similarity


@pytest.mark.parametrize(("positive", "history"), [
    (201, []), (200, [True] * 19 + [False]), (200, ["False"]),
])
def test_inconsistent_feedback_cannot_authorize(tmp_path, positive, history):
    model = L2KNNClassifier()
    model.register_project("p", "P")
    model.add_training_sample("p", "items.map")
    data = model.to_dict()
    data["projects"]["p"].update(total_decisions=200, successful_decisions=positive,
                                history_window=history)
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    loaded = L2KNNClassifier.load(path)
    assert "p" in loaded.projects
    assert not loaded.predict("items.map").can_automate
    original = path.read_bytes()
    loaded.save(path)
    backup, = tmp_path.glob("profiles.damaged-*.json")
    assert backup.read_bytes() == original
    assert L2KNNClassifier.load(path).projects["p"].is_demoted


@pytest.mark.parametrize("invalid", ["{", "null"])
def test_invalid_file_survives_save(tmp_path, invalid):
    path = tmp_path / "profiles.json"
    path.write_text(invalid, encoding="utf-8")
    loaded = L2KNNClassifier.load(path)
    loaded.save(path)
    backup, = tmp_path.glob("profiles.damaged-*.json")
    assert backup.read_text(encoding="utf-8") == invalid


def test_unreadable_file_is_never_overwritten(tmp_path, monkeypatch):
    path = tmp_path / "profiles.json"
    path.write_text("keep me", encoding="utf-8")
    with monkeypatch.context() as broken:
        broken.setattr(type(path), "read_text", lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
        loaded = L2KNNClassifier.load(path)
    loaded.save(path)
    assert path.read_text(encoding="utf-8") == "keep me"


def test_nonfinite_dot_is_not_perfect():
    assert cosine_similarity({"a": 1.0}, {"a": float("nan")}) == 0.0
