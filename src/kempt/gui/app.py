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
from PySide6.QtGui import QAction, QCloseEvent, QColor, QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QWidget,
)

from kempt.core.config.loader import get_default_config_dir, get_default_data_dir
from kempt.core.i18n import t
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
        self.resize(1280, 800)
        self.setMinimumSize(960, 600)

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

        self.bridge = KemptBridge(config_dir=self.config_dir, data_dir=self.data_dir, parent=self)
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)
        # The bridge has applied the configured language; title and tray follow it.
        self.setWindowTitle(t("app.window_title"))
        self.bridge.language_changed.connect(lambda _language: self._retranslate())

        self.view = QWebEngineView(self)
        self.view.setStyleSheet("background-color: #0f0e0d;")
        self.view.page().setBackgroundColor(QColor("#0f0e0d"))

        settings = self.view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)

        self.view.page().setWebChannel(self.channel)

        frontend_index = Path(__file__).parent / "frontend" / "index.html"
        self.view.load(QUrl.fromLocalFile(str(frontend_index.resolve())))

        self.setCentralWidget(self.view)
        self._force_quit = False
        self.tray_icon: QSystemTrayIcon | None = None
        self._tray_actions: dict[str, QAction] = {}
        self._setup_tray(icon_path)

    def _setup_tray(self, icon_path: Path) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self)
        if icon_path.exists():
            tray.setIcon(QIcon(str(icon_path)))
        else:
            tray.setIcon(self.windowIcon())
        tray.setToolTip(t("tray.tooltip"))

        menu = QMenu(self)
        open_act = QAction(t("tray.open"), self)
        open_act.triggered.connect(self._restore_from_tray)
        menu.addAction(open_act)

        preview_act = QAction(t("tray.preview"), self)
        preview_act.triggered.connect(lambda: self._tray_run(True))
        menu.addAction(preview_act)

        cleanup_act = QAction(t("tray.cleanup"), self)
        cleanup_act.triggered.connect(lambda: self._tray_run(False))
        menu.addAction(cleanup_act)

        menu.addSeparator()
        quit_act = QAction(t("tray.quit"), self)
        quit_act.triggered.connect(self._quit_app)
        menu.addAction(quit_act)

        self._tray_actions = {
            "tray.open": open_act, "tray.preview": preview_act,
            "tray.cleanup": cleanup_act, "tray.quit": quit_act,
        }
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray

    def _retranslate(self) -> None:
        self.setWindowTitle(t("app.window_title"))
        if self.tray_icon is not None:
            self.tray_icon.setToolTip(t("tray.tooltip"))
        for key, action in self._tray_actions.items():
            action.setText(t(key))

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _tray_run(self, dry_run: bool) -> None:
        self._restore_from_tray()
        # Share the page's readiness, pause, confirmation and progress handling.
        button = "preview" if dry_run else "cleanup"
        self.view.page().runJavaScript(
            "if (!document.querySelector('dialog[open]')) { "
            "document.querySelector('[data-view=home]')?.click(); "
            f"document.getElementById('{button}')?.click(); }}"
        )

    def _quit_app(self) -> None:
        if self.bridge.runner_svc.is_running:
            self._restore_from_tray()
            QMessageBox.information(self, "Kempt", t("app.wait_exit"))
            return
        self._force_quit = True
        if self.tray_icon is not None:
            self.tray_icon.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.bridge.runner_svc.is_running:
            event.ignore()
            QMessageBox.information(self, "Kempt", t("app.wait_close"))
            return
        if self.tray_icon is not None and not self._force_quit and self.isVisible():
            event.ignore()
            self.hide()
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


def run_gui(
    config_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    minimized: bool = False,
) -> int:
    """Entry point for Kempt GUI."""
    app = QApplication.instance()
    if not app:
        app = QApplication(sys.argv)

    window = MainWindow(config_dir=config_dir, data_dir=data_dir)
    if minimized and window.tray_icon is not None:
        window.hide()
    else:
        window.show()
    return app.exec()


def main() -> int:
    return run_gui()
