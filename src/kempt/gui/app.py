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

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QColor, QIcon, QShowEvent
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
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

FRONTEND = Path(__file__).resolve().parent / "frontend"


def icon_file() -> Path:
    """The packaged build keeps assets next to the kempt package, a source tree above ``src``."""
    parents = Path(__file__).resolve().parents
    bundled = parents[2] / "assets" / "icon.ico"
    return bundled if bundled.exists() else parents[3] / "assets" / "icon.ico"


class OfflineRequestInterceptor(QWebEngineUrlRequestInterceptor):
    """Offline request interceptor enforcing Invariant I9.

    Blocks any network URL. With ``root``, local files are limited to the packaged frontend.
    """

    def __init__(self, parent: QObject | None = None, root: Path | None = None) -> None:
        super().__init__(parent)
        self.root = root.resolve() if root else None

    def interceptRequest(self, info: QWebEngineUrlRequestInfo) -> None:
        url = info.requestUrl()
        scheme = url.scheme().lower()
        if scheme not in ("file", "qrc", "data", "blob") or (scheme == "file" and self.root is not None and (
            url.host() or not Path(url.toLocalFile()).resolve().is_relative_to(self.root)
        )):
            info.block(True)


class FrontendPage(QWebEnginePage):
    """A page that cannot leave the packaged interface."""

    def acceptNavigationRequest(
        self, url: QUrl | str, type: QWebEnginePage.NavigationType, isMainFrame: bool,
    ) -> bool:
        target = QUrl(url)
        return target.isLocalFile() and Path(target.toLocalFile()).resolve() == FRONTEND / "index.html"


class MainWindow(QMainWindow):
    """Kempt Desktop Main Window hosting WebEngine & QWebChannel bridge.

    Without the tray setting, closing the window ends the program and its WebEngine processes
    (after the current operation). With it, the page is unloaded until the window is reopened.
    """

    def __init__(
        self,
        config_dir: Path | str | None = None,
        data_dir: Path | str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.resize(1280, 800)
        self.setMinimumSize(960, 600)

        icon_path = icon_file()
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self._icon_path = icon_path

        # Resolve default paths aligned with Windows APPDATA specification
        self.config_dir = Path(config_dir).resolve() if config_dir else get_default_config_dir()
        self.data_dir = Path(data_dir).resolve() if data_dir else get_default_data_dir()

        # Apply dark title bar on Windows 10/11 if possible
        self._enable_dark_title_bar()

        # Enforce Offline Core (Invariant I9)
        self.interceptor = OfflineRequestInterceptor(self, root=FRONTEND)
        QWebEngineProfile.defaultProfile().setUrlRequestInterceptor(self.interceptor)

        self.bridge = KemptBridge(config_dir=self.config_dir, data_dir=self.data_dir, parent=self)
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)
        # The bridge has applied the configured language; title and tray follow it.
        self.setWindowTitle(t("app.window_title"))
        self.bridge.language_changed.connect(lambda _language: self._retranslate())
        self.bridge.settings_saved.connect(self._apply_tray_setting)
        self.bridge.runner_finished.connect(self._on_operation_finished)

        self.view: QWebEngineView | None = None
        self._force_quit = False
        self._quit_when_idle = False
        self.tray_icon: QSystemTrayIcon | None = None
        self._tray_actions: dict[str, QAction] = {}
        self._apply_tray_setting()

    # --- page -----------------------------------------------------------------
    def load_page(self) -> None:
        if self.view is not None:
            return
        view = QWebEngineView(self)
        page = FrontendPage(QWebEngineProfile.defaultProfile(), view)
        view.setPage(page)
        view.setStyleSheet("background-color: #0f0e0d;")
        page.setBackgroundColor(QColor("#0f0e0d"))

        settings = view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, False)

        page.setWebChannel(self.channel)
        view.load(QUrl.fromLocalFile(str(FRONTEND / "index.html")))
        self.setCentralWidget(view)
        self.view = view

    def unload_page(self) -> None:
        """Ends the renderer process; the page is built again when the window reopens."""
        if self.view is None:
            return
        view, self.view = self.view, None
        self.takeCentralWidget()
        view.deleteLater()

    def showEvent(self, event: QShowEvent) -> None:
        self.load_page()
        super().showEvent(event)

    # --- tray -----------------------------------------------------------------
    def _tray_wanted(self) -> bool:
        try:
            return self.bridge.personal_svc.settings().tray
        except Exception:
            return False  # an unreadable config is reported by the page

    def _apply_tray_setting(self) -> None:
        wanted = self._tray_wanted() and QSystemTrayIcon.isSystemTrayAvailable()
        if wanted and self.tray_icon is None:
            self._setup_tray(self._icon_path)
        elif not wanted and self.tray_icon is not None:
            self.tray_icon.hide()
            self.tray_icon.deleteLater()
            self.tray_icon, self._tray_actions = None, {}

    def _setup_tray(self, icon_path: Path) -> None:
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
        self.load_page()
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
        rebuild = self.view is None
        # Share the page's readiness, pause, confirmation and progress handling.
        button = "preview" if dry_run else "cleanup"
        if rebuild:
            self.bridge.pending_action = button
        self._restore_from_tray()
        if rebuild or self.view is None:
            return
        self.view.page().runJavaScript(
            "if (!document.querySelector('dialog[open]')) { "
            "document.querySelector('[data-view=home]')?.click(); "
            f"document.getElementById('{button}')?.click(); }}"
        )

    # --- closing --------------------------------------------------------------
    def _quit_app(self) -> None:
        if self.bridge.runner_svc.is_running:
            self._restore_from_tray()
            QMessageBox.information(self, "Kempt", t("app.wait_exit"))
            return
        self._force_quit = True
        self._finish()

    def _finish(self) -> None:
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.unload_page()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        running = self.bridge.runner_svc.is_running
        if self.tray_icon is not None and not self._force_quit:
            event.ignore()
            self.hide()
            if not running:
                self.unload_page()
            return
        if running:
            # Finish the current operation in the background, then exit.
            event.ignore()
            self._quit_when_idle = True
            self.hide()
            return
        super().closeEvent(event)
        self._finish()

    def _on_operation_finished(self, _code: int) -> None:
        if self._quit_when_idle:
            self._finish()
        elif self.tray_icon is not None and not self.isVisible():
            self.unload_page()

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
    if not (minimized and window.tray_icon is not None):
        window.show()
    return app.exec()


def main() -> int:
    return run_gui()
