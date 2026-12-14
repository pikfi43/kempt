import pytest

from kempt.core.ml.l2_knn import L2KNNClassifier


@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
def test_equal_profiles_do_not_route_by_insertion_order(order):
    model = L2KNNClassifier()
    for label in order:
        profile = model.register_project(label, label)
        model.add_training_sample(label, "annual.map")
        for _ in range(200):
            profile.record_outcome(True)
    pred = model.predict("annual.map")
    assert pred.similarity_score > 0.99
    assert not pred.can_automate and pred.project_id is None
