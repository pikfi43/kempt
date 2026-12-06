"""Main Window application for Kempt PySide6 Desktop GUI with WebEngine architecture.

Invariants:
    I1: Direct operations are performed only through CLI runner subprocesses.
    I9: Offline core enforced via OfflineRequestInterceptor (zero network sockets/URLs).
    Contract 1: GUI never imports Core TX.
    Strict prohibition of neon, blue, and purple hues.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QCloseEvent, QColor, QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QWidget

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.gui.bridge import KemptBridge


class OfflineRequestInterceptor(QWebEngineUrlRequestInterceptor):
    """Offline request interceptor enforcing Invariant I9.

    Blocks any network URL not belonging to local file:, qrc:, data:, or blob: schemes.
    """

    def interceptRequest(self, info) -> None:
        url = info.requestUrl()
        scheme = url.scheme().lower()
        if scheme not in ("file", "qrc", "data", "blob"):
            info.block(True)


class MainWindow(QMainWindow):
    """Kempt Desktop Main Window hosting WebEngine & QWebChannel bridge."""

    def __init__(
        self,
        config_dir: Path | str | None = None,
        data_dir: Path | str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Kempt — Умный планировщик файлов")
        self.resize(1280, 800)
        self.setMinimumSize(960, 600)

        # Set branded window icon
        icon_path = Path(__file__).resolve().parent.parent.parent.parent / "assets" / "icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        # Resolve default paths aligned with Windows APPDATA specification
        self.config_dir = Path(config_dir).resolve() if config_dir else get_default_config_dir()
        self.data_dir = Path(data_dir).resolve() if data_dir else get_default_data_dir()

        # Apply dark title bar on Windows 10/11 if possible
        self._enable_dark_title_bar()

        # Enforce Offline Core (Invariant I9)
        self.interceptor = OfflineRequestInterceptor(self)
        profile = QWebEngineProfile.defaultProfile()
        profile.setUrlRequestInterceptor(self.interceptor)

        # Create Bridge and WebChannel
        self.bridge = KemptBridge(config_dir=self.config_dir, data_dir=self.data_dir, parent=self)
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)

        # Create WebEngineView
        self.view = QWebEngineView(self)
        self.view.setStyleSheet("background-color: #0f0e0d;")
        self.view.page().setBackgroundColor(QColor("#0f0e0d"))

        # Configure WebEngine Settings
        settings = self.view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)

        self.view.page().setWebChannel(self.channel)

        # Load frontend/index.html
        frontend_index = Path(__file__).parent / "frontend" / "index.html"
        self.view.load(QUrl.fromLocalFile(str(frontend_index.resolve())))

        self.setCentralWidget(self.view)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.bridge.runner_svc.is_running:
            event.ignore()
            QMessageBox.information(self, "Kempt", "Дождитесь окончания операции перед закрытием окна.")
            return
        super().closeEvent(event)

    def _enable_dark_title_bar(self) -> None:
        """Enables dark mode title bar on Windows 10/11 using DWM API."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            # DWMWA_USE_IMMERSIVE_DARK_MODE: 20 on Win11/Win10 20H1+, 19 on older Win10
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
            )
        except Exception:
            pass


def run_gui(config_dir: Path | str | None = None, data_dir: Path | str | None = None) -> int:
    """Entry point for Kempt GUI."""
    app = QApplication.instance()
    if not app:
        app = QApplication(sys.argv)

    window = MainWindow(config_dir=config_dir, data_dir=data_dir)
    window.show()
    return app.exec()


def main() -> int:
    return run_gui()
