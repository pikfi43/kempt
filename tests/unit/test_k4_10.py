from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kempt.gui.services import personal_service as ps


def test_refresh_failure_distinguishes_completed_save(monkeypatch, tmp_path):
    service = ps.PersonalService(tmp_path, tmp_path)
    saved = Mock()
    cfg = SimpleNamespace(inboxes=[], enabled=False, at="20:00", catch_up=False)
    monkeypatch.setattr(service, "settings", lambda: cfg)
    monkeypatch.setattr(service, "get", Mock(side_effect=OSError("busy")))
    monkeypatch.setattr(ps, "save_personal", saved)
    model = Mock()
    model.model_validate_json.return_value = cfg
    monkeypatch.setattr(ps, "PersonalSettings", model)
    with pytest.raises(RuntimeError, match=r"Settings saved.*busy"):
        service.save("{}")
    saved.assert_called_once_with(tmp_path, cfg)
