"""Headless integration tests for Kempt PySide6 WebEngine Desktop GUI and Offline Security."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Ensure headless Qt
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

from kempt.gui.app import (
    FRONTEND,
    FrontendPage,
    MainWindow,
    OfflineRequestInterceptor,
    icon_file,
)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if not app:
        app = QApplication([])
    return app


def test_main_window_instantiation_and_webengine(qapp, tmp_path):
    """Verifies MainWindow creates QWebEngineView, sets up WebChannel bridge, and loads index.html."""
    config_dir = tmp_path / ".kempt"
    data_dir = config_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    window = MainWindow(config_dir=config_dir, data_dir=data_dir)
    assert window is not None
    assert window.centralWidget() is None and window.tray_icon is None  # nothing loaded until shown
    window.load_page()
    assert isinstance(window.centralWidget(), QWebEngineView)
    assert window.bridge is not None
    assert window.interceptor is not None

    # Check that index.html exists and is loaded
    frontend_index = Path(__file__).parent.parent.parent / "src" / "kempt" / "gui" / "frontend" / "index.html"
    assert frontend_index.exists()


class DummyRequestInfo:
    """Mock for QWebEngineUrlRequestInfo to test OfflineRequestInterceptor."""

    def __init__(self, url_str: str) -> None:
        self._url = QUrl(url_str)
        self.blocked = False

    def requestUrl(self) -> QUrl:
        return self._url

    def block(self, should_block: bool) -> None:
        self.blocked = should_block


def test_offline_request_interceptor(qapp):
    """Verifies that Invariant I9 is enforced by OfflineRequestInterceptor."""
    interceptor = OfflineRequestInterceptor()

    # Allowed schemes: file, qrc, data, blob
    allowed_urls = [
        "file:///C:/Users/test/index.html",
        "file:///C:/app/static/js/app.js",
        "qrc:///qtwebchannel/qwebchannel.js",
        "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
        "blob:http://localhost/dummy-blob",
    ]
    for url in allowed_urls:
        info = DummyRequestInfo(url)
        interceptor.interceptRequest(info)
        assert info.blocked is False, f"Allowed URL was incorrectly blocked: {url}"

    # Prohibited schemes: http, https, ws, wss, ftp, etc.
    prohibited_urls = [
        "http://example.com/api",
        "https://telemetry.google.com/collect",
        "https://cdn.jsdelivr.net/npm/vue@3",
        "ws://localhost:8080/socket",
        "wss://api.kempt.io/stream",
        "ftp://mirror.yandex.ru/file",
    ]
    for url in prohibited_urls:
        info = DummyRequestInfo(url)
        interceptor.interceptRequest(info)
        assert info.blocked is True, f"Prohibited URL was NOT blocked: {url}"


def test_local_files_are_limited_to_the_packaged_frontend(qapp):
    interceptor = OfflineRequestInterceptor(root=FRONTEND)
    for url, blocked in (
        (QUrl.fromLocalFile(str(FRONTEND / "static" / "js" / "app.js")), False),
        (QUrl.fromLocalFile(str(FRONTEND / ".." / "bridge.py")), True),
        (QUrl.fromLocalFile("C:/Users/test/secret.txt"), True),
        (QUrl("file://server/share/page.html"), True),
    ):
        info = DummyRequestInfo(url.toString())
        interceptor.interceptRequest(info)
        assert info.blocked is blocked, url


def test_page_cannot_navigate_away(qapp):
    page = FrontendPage()
    kind = QWebEnginePage.NavigationType.NavigationTypeTyped
    assert page.acceptNavigationRequest(QUrl.fromLocalFile(str(FRONTEND / "index.html")), kind, True)
    for url in ("https://example.com/", "file:///C:/Windows/win.ini", "data:text/html,x"):
        assert not page.acceptNavigationRequest(QUrl(url), kind, True), url


def test_tray_setting_controls_the_icon_and_page_unloading(qapp, tmp_path):
    from kempt.core.personal import PersonalSettings, save_personal

    config_dir = tmp_path / "config"
    save_personal(config_dir, PersonalSettings(tray=True))
    window = MainWindow(config_dir=config_dir, data_dir=tmp_path / "data")
    if window.tray_icon is None:
        pytest.skip("no system tray in this session")
    window.show()
    assert window.view is not None
    window.close()
    assert window.view is None and not window.isVisible()
    window._restore_from_tray()
    assert window.view is not None

    save_personal(config_dir, PersonalSettings(tray=False))
    window.bridge.settings_saved.emit()
    assert window.tray_icon is None
    window.unload_page()
    window.hide()


def test_window_and_tray_have_an_icon(qapp):
    assert icon_file().is_file()
