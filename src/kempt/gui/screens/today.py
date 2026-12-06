"""Screen 1: Сегодня (Dashboard & Quick Run).

Invariants:
    I1: Direct operations are performed only through CLI runner subprocesses.
    I9: Offline core.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kempt.gui.widgets.card import CardPanel, StatCard

if TYPE_CHECKING:
    from kempt.gui.state import GUIStateObserver


class TodayScreen(QWidget):
    """Main dashboard showing live metrics, quick-start button, and event log."""

    start_run_requested = Signal(str)  # "auto" or "dry-run"

    def __init__(
        self,
        observer: GUIStateObserver | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.observer = observer

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(20)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("Сегодня")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Автоматическая организация файлов и оперативная сводка системы")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # KPI Stat Cards
        stats_layout = QHBoxLayout()
        stats_layout.setSpacing(16)

        self.card_moves = StatCard("Файлов перемещено", "0", "Успешно организовано")
        self.card_review = StatCard("В очереди Review", "0", "Ожидает подтверждения")
        self.card_runs = StatCard("Прогонов выполнено", "0", "Всего циклов")
        self.card_status = StatCard("Статус ядра", "Готов", "Система в ожидании")

        stats_layout.addWidget(self.card_moves)
        stats_layout.addWidget(self.card_review)
        stats_layout.addWidget(self.card_runs)
        stats_layout.addWidget(self.card_status)
        layout.addLayout(stats_layout)

        # Action Bar & Controls
        actions_panel = CardPanel(self)
        actions_layout = QHBoxLayout(actions_panel)
        actions_layout.setContentsMargins(16, 16, 16, 16)
        actions_layout.setSpacing(12)

        self.btn_auto = QPushButton("Запустить сортировку (Auto)")
        self.btn_auto.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto.setStyleSheet(
            "background-color: #D97706; color: #FFFFFF; font-weight: 600; "
            "padding: 10px 20px; border-radius: 6px; font-size: 13px;"
        )
        self.btn_auto.clicked.connect(lambda: self.start_run_requested.emit("auto"))

        self.btn_dry_run = QPushButton("Тестовый прогон (Dry-run)")
        self.btn_dry_run.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dry_run.setStyleSheet(
            "background-color: #242424; color: #E5E7EB; border: 1px solid #374151; "
            "padding: 10px 18px; border-radius: 6px; font-size: 13px;"
        )
        self.btn_dry_run.clicked.connect(lambda: self.start_run_requested.emit("dry-run"))

        self.btn_refresh = QPushButton("Обновить данные")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.setStyleSheet(
            "background-color: transparent; color: #9CA3AF; border: 1px solid #2D2D2D; "
            "padding: 10px 14px; border-radius: 6px; font-size: 12px;"
        )
        self.btn_refresh.clicked.connect(self.refresh_stats)

        actions_layout.addWidget(self.btn_auto)
        actions_layout.addWidget(self.btn_dry_run)
        actions_layout.addWidget(self.btn_refresh)
        actions_layout.addStretch()
        layout.addWidget(actions_panel)

        # Progress bar (hidden by default)
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background-color: #242424; border-radius: 4px; border: none; } "
            "QProgressBar::chunk { background-color: #D97706; border-radius: 4px; }"
        )
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        # Live Activity Log Table
        log_panel = CardPanel(self)
        log_layout = QVBoxLayout(log_panel)
        log_layout.setContentsMargins(16, 16, 16, 16)
        log_layout.setSpacing(10)

        log_title = QLabel("ПОТОК СОБЫТИЙ ОРГАНИЗАЦИИ")
        log_title.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        log_layout.addWidget(log_title)

        self.log_table = QTableWidget(0, 4, self)
        self.log_table.setHorizontalHeaderLabels(["Время", "Событие", "Файл / Действие", "Статус"])
        self.log_table.horizontalHeader().setStretchLastSection(True)
        self.log_table.verticalHeader().setVisible(False)
        self.log_table.setAlternatingRowColors(True)
        self.log_table.setStyleSheet(
            "QTableWidget { background-color: #1A1A1A; border: 1px solid #2D2D2D; border-radius: 6px; gridline-color: #262626; } "
            "QHeaderView::section { background-color: #202020; color: #9CA3AF; border: none; padding: 6px; font-size: 11px; font-weight: 600; }"
        )
        log_layout.addWidget(self.log_table)
        layout.addWidget(log_panel)

        self.refresh_stats()

    def refresh_stats(self) -> None:
        """Pulls latest metrics from journal.db."""
        if not self.observer:
            return
        stats = self.observer.get_dashboard_stats()
        self.card_moves.set_value(str(stats.total_moves_executed))
        self.card_review.set_value(str(stats.pending_reviews_count))
        self.card_runs.set_value(str(stats.total_runs_count))

        if stats.pending_reviews_count > 0:
            self.card_review.lbl_value.setStyleSheet("color: #F97316; font-size: 26px; font-weight: 700;")
        else:
            self.card_review.lbl_value.setStyleSheet("color: #FFFFFF; font-size: 26px; font-weight: 700;")

    def set_run_in_progress(self, running: bool) -> None:
        """Toggles controls and progress bar during background scan/run."""
        self.btn_auto.setEnabled(not running)
        self.btn_dry_run.setEnabled(not running)
        if running:
            self.card_status.set_value("Выполняется", "Идет сканирование и сортировка")
            self.card_status.lbl_value.setStyleSheet("color: #D97706; font-size: 26px; font-weight: 700;")
            self.progress_bar.setRange(0, 0)  # indeterminate animation
            self.progress_bar.show()
        else:
            self.card_status.set_value("Готов", "Система в ожидании")
            self.card_status.lbl_value.setStyleSheet("color: #FFFFFF; font-size: 26px; font-weight: 700;")
            self.progress_bar.hide()
            self.refresh_stats()

    def append_event(self, time_str: str, event_type: str, details: str, status: str) -> None:
        """Adds a line to the live event log."""
        row = self.log_table.rowCount()
        self.log_table.insertRow(row)
        self.log_table.setItem(row, 0, QTableWidgetItem(time_str))
        self.log_table.setItem(row, 1, QTableWidgetItem(event_type))
        self.log_table.setItem(row, 2, QTableWidgetItem(details))
        self.log_table.setItem(row, 3, QTableWidgetItem(status))
        self.log_table.scrollToBottom()
