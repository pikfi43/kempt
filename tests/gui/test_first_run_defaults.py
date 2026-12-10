"""First-run defaults: Downloads sorted into category folders, Desktop offered but off."""

from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QStandardPaths

from kempt.core import i18n
from kempt.core.personal import PersonalSettings
from kempt.gui.services import personal_service
from kempt.gui.services.personal_service import PersonalService, suggested_inbox


def test_default_routes_cover_core_categories(tmp_path):
    inbox = suggested_inbox(tmp_path, "Downloads", organize_documents=True)
    routes = inbox.routes
    assert routes["documents"] == "Documents"
    assert routes["images"] == "Images"
    assert routes["archives"] == "Archives"
    assert routes["installers"] == "Installers"
    assert routes["video"] == routes["audio"] == "Media"
    assert routes["review"] == "_Review"
    assert not routes.get("firmware")


def test_existing_russian_folders_are_reused(tmp_path):
    (tmp_path / "Документы").mkdir()
    (tmp_path / "Видео").mkdir()
    routes = suggested_inbox(tmp_path, "Загрузки").routes
    assert routes["documents"] == "Документы"
    assert routes["video"] == "Видео"


def test_first_run_enables_downloads_only_and_keeps_schedule_off(tmp_path, monkeypatch):
    downloads, desktop = tmp_path / "Downloads", tmp_path / "Desktop"
    downloads.mkdir()
    desktop.mkdir()
    places = {
        QStandardPaths.StandardLocation.DownloadLocation: str(downloads),
        QStandardPaths.StandardLocation.DesktopLocation: str(desktop),
    }
    monkeypatch.setattr(QStandardPaths, "writableLocation", lambda location: places[location])
    monkeypatch.setattr(personal_service, "system_language", lambda: "en")

    settings = PersonalService(tmp_path / "config", tmp_path / "data").settings()

    assert [(inbox.path, inbox.enabled) for inbox in settings.inboxes] == [
        (str(downloads), True),
        (str(desktop), False),
    ]
    assert settings.enabled is False
    assert settings.at == "20:00"
    assert not (tmp_path / "config").exists(), "defaults are only written when the user saves"


def test_config_from_russian_only_versions_stays_russian(tmp_path):
    from kempt.core import personal

    (tmp_path / "personal.toml").write_text("enabled = false\n", encoding="utf-8")
    assert personal.load_personal(tmp_path).language == "ru"
    assert PersonalSettings().language == i18n.DEFAULT_LANGUAGE == "en"


def test_enabling_topics_reuses_existing_russian_topic_folders(tmp_path):
    from kempt.gui.services.personal_service import existing_document_folders

    (tmp_path / "Documents" / "Отчёты").mkdir(parents=True)
    folders = existing_document_folders(tmp_path, "Documents")
    assert folders["reports"] == "Отчёты"
    assert folders["contracts"] == "Contracts"
