"""Screen 6: Задания и расписание (Schedule & Automated Jobs).

Invariants:
    No neon, blue, or purple hues.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kempt.gui.widgets.card import CardPanel


class ScheduleScreen(QWidget):
    """Background jobs configuration and system power condition toggles."""

    job_run_requested = Signal(str, str)  # job_name, mode ("auto" or "dry-run")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("Задания и расписание")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Автономный фоновый планировщик и системные триггеры активности")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Jobs Table Panel
        panel = CardPanel(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(10)

        panel_lbl = QLabel("АКТИВНЫЕ ПЛАНОВЫЕ ЗАДАНИЯ")
        panel_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        panel_layout.addWidget(panel_lbl)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels([
            "Имя задания", "Режим", "Расписание", "Возраст файлов (мин)", "Состояние"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #1A1A1A; border: 1px solid #2D2D2D; border-radius: 6px; gridline-color: #262626; } "
            "QHeaderView::section { background-color: #202020; color: #9CA3AF; border: none; padding: 8px; font-size: 11px; font-weight: 600; }"
        )
        panel_layout.addWidget(self.table)
        layout.addWidget(panel)

        # Host System Safety Conditions
        cond_panel = CardPanel(self)
        cond_layout = QVBoxLayout(cond_panel)
        cond_layout.setContentsMargins(16, 16, 16, 16)
        cond_layout.setSpacing(12)

        cond_lbl = QLabel("УСЛОВИЯ БЕЗОПАСНОСТИ СИСТЕМЫ ПЕРЕД ЗАПУСКОМ")
        cond_lbl.setStyleSheet("color: #D97706; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        cond_layout.addWidget(cond_lbl)

        self.chk_ac = QCheckBox("Требовать питание от сети (блокировать при работе от батареи)", self)
        self.chk_ac.setChecked(True)
        self.chk_ac.setStyleSheet("color: #E5E7EB; font-size: 13px;")

        self.chk_fullscreen = QCheckBox("Блокировать запуск при полноэкранных приложениях / играх", self)
        self.chk_fullscreen.setChecked(True)
        self.chk_fullscreen.setStyleSheet("color: #E5E7EB; font-size: 13px;")

        idle_row = QHBoxLayout()
        idle_lbl = QLabel("Минимальное время простоя пользователя перед стартом (минут):", self)
        idle_lbl.setStyleSheet("color: #E5E7EB; font-size: 13px;")
        self.spin_idle = QSpinBox(self)
        self.spin_idle.setRange(0, 120)
        self.spin_idle.setValue(10)
        self.spin_idle.setStyleSheet(
            "background-color: #1F1F1F; color: #FFFFFF; border: 1px solid #2D2D2D; "
            "padding: 4px 8px; border-radius: 4px;"
        )
        idle_row.addWidget(idle_lbl)
        idle_row.addWidget(self.spin_idle)
        idle_row.addStretch()

        cond_layout.addWidget(self.chk_ac)
        cond_layout.addWidget(self.chk_fullscreen)
        cond_layout.addLayout(idle_row)
        layout.addWidget(cond_panel)

        # Action Buttons
        actions_panel = CardPanel(self)
        actions_layout = QHBoxLayout(actions_panel)
        actions_layout.setContentsMargins(16, 12, 16, 12)
        actions_layout.setSpacing(12)

        btn_run_now = QPushButton("Запустить задание сейчас")
        btn_run_now.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_run_now.setStyleSheet(
            "background-color: #D97706; color: #FFFFFF; font-weight: 600; "
            "padding: 8px 16px; border-radius: 4px; font-size: 13px;"
        )
        btn_run_now.clicked.connect(lambda: self.job_run_requested.emit("daily-sort", "auto"))

        btn_test_dry = QPushButton("Тест без изменений (Dry-run)")
        btn_test_dry.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_test_dry.setStyleSheet(
            "background-color: #242424; color: #E5E7EB; border: 1px solid #374151; "
            "padding: 8px 16px; border-radius: 4px; font-size: 13px;"
        )
        btn_test_dry.clicked.connect(lambda: self.job_run_requested.emit("daily-sort", "dry-run"))

        actions_layout.addWidget(btn_run_now)
        actions_layout.addWidget(btn_test_dry)
        actions_layout.addStretch()
        layout.addWidget(actions_panel)

        self.load_jobs()

    def load_jobs(self) -> None:
        self.table.setRowCount(0)
        default_jobs = [
            ("daily-sort", "auto", "Каждые 4 часа при простое", "30", "Активно"),
            ("weekly-deep-clean", "shadow", "Каждое воскресенье в 03:00", "1440", "В ожидании"),
        ]
        for idx, (name, mode, sched, age, status) in enumerate(default_jobs):
            self.table.insertRow(idx)
            self.table.setItem(idx, 0, QTableWidgetItem(name))
            self.table.setItem(idx, 1, QTableWidgetItem(mode))
            self.table.setItem(idx, 2, QTableWidgetItem(sched))
            self.table.setItem(idx, 3, QTableWidgetItem(age))
            self.table.setItem(idx, 4, QTableWidgetItem(status))
