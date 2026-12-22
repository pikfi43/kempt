from unittest.mock import Mock

from kempt.core import personal
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.models import FileMetadata


def test_learned_profile_only_hints_and_never_routes(tmp_path, monkeypatch):
    source = tmp_path / "report.xyz"
    source.write_bytes(b"abc")
    target = tmp_path / "Project"
    target.mkdir()
    (target / source.name).write_bytes(b"abc")
    scanner = Mock()
    scanner.scan_path.return_value = [FileMetadata(source, source.name, ".xyz", 3, 1, 1)]
    monkeypatch.setattr(personal, "FileScanner", lambda **kwargs: scanner)
    monkeypatch.setattr(personal, "hash_file_blake3", lambda p, **_: p.read_bytes())
    inbox = personal.Inbox(name="in", path=str(tmp_path), routes={"review": "Review"})
    settings = personal.PersonalSettings(inboxes=[inbox], min_age_minutes=0)
    guard, platform = Mock(), Mock()
    guard.check_operation.return_value = (True, None)
    platform.read_zone_identifier.return_value = None
    platform.is_cloud_placeholder.return_value = False
    model = L2KNNClassifier()
    profile = model.register_project("p", str(target), source_root=str(tmp_path))
    model.add_training_sample("p", str(source), size_bytes=3)
    for _ in range(200):
        profile.record_outcome(True)
    plan, _, _ = personal.build_personal_plan(
        settings, platform, guard, "run", tmp_path / "pause", l2_classifier=model
    )
    move, = plan.planned_moves
    # Even a perfect record does not move the file into the suggested folder by itself.
    assert move.dst.parent.name == "Review" and "p" in move.review_reason
    assert move.l2_profile_id == "p"
