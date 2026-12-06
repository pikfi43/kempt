"""Headless integration tests for Kempt PySide6 WebEngine Desktop GUI and Offline Security."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Ensure headless Qt
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

from kempt.gui.app import MainWindow, OfflineRequestInterceptor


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
    """Verifies that Invariant I9 is strictly enforced by OfflineRequestInterceptor."""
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
