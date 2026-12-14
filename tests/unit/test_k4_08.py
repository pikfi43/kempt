from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kempt.gui.services import personal_service as ps


@pytest.mark.parametrize(("bound", "pct"), [(0.9799, 97), (0.98, 98)])
def test_profile_badge_does_not_promote_by_rounding(monkeypatch, tmp_path, bound, pct):
    service = ps.PersonalService(tmp_path, tmp_path)
    service.settings = lambda: SimpleNamespace(inboxes=[], model_dump=lambda **kwargs: {})
    task = dict.fromkeys(["registered", "matches_config", "next_run", "state"])
    monkeypatch.setattr(ps, "personal_task_status", lambda *_: task)
    monkeypatch.setattr(ps, "startup_enabled", lambda *_: False)
    monkeypatch.setattr(ps, "default_document_folders", lambda: {})
    monkeypatch.setattr(ps, "CATEGORY_ALIASES", {})
    monkeypatch.setattr(ps, "wilson_lower_bound", lambda *_: bound)
    model = Mock()
    model.load.return_value.projects = {"p": SimpleNamespace(
        exemplars=[], label="", source_root="", total_decisions=200, successful_decisions=200,
        is_demoted=False,
    )}
    monkeypatch.setattr(ps, "L2KNNClassifier", model)
    assert service.get()["l2_profile_list"][0]["wilson_pct"] == pct
