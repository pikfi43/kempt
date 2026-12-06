"""Screen 4: Проекты (Projects Registry).

Invariants:
    No neon, blue, or purple hues.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kempt.gui.widgets.card import CardPanel

if TYPE_CHECKING:
    from kempt.core.config.models import ConfigBundle


class ProjectsScreen(QWidget):
    """Registered workspace and code project management screen."""

    def __init__(
        self,
        config: ConfigBundle | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("Проекты")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Реестр проектов разработки, сигнатуры маркеров и правила авто-архивации")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Projects Table Panel
        panel = CardPanel(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(10)

        panel_lbl = QLabel("ЗАРЕГИСТРИРОВАННЫЕ ПРОЕКТЫ")
        panel_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        panel_layout.addWidget(panel_lbl)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels([
            "ID Проекта", "Корневой каталог", "Файлы-маркеры", "Ключевые слова", "Порог архивации"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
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

        # Action Buttons
        actions_panel = CardPanel(self)
        actions_layout = QHBoxLayout(actions_panel)
        actions_layout.setContentsMargins(16, 12, 16, 12)
        actions_layout.setSpacing(12)

        btn_add = QPushButton("+ Добавить проект")
        btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add.setStyleSheet(
            "background-color: #D97706; color: #FFFFFF; font-weight: 600; "
            "padding: 8px 16px; border-radius: 4px; font-size: 13px;"
        )

        btn_scan_markers = QPushButton("Пересканировать маркеры")
        btn_scan_markers.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_scan_markers.setStyleSheet(
            "background-color: #242424; color: #E5E7EB; border: 1px solid #374151; "
            "padding: 8px 16px; border-radius: 4px; font-size: 13px;"
        )

        actions_layout.addWidget(btn_add)
        actions_layout.addWidget(btn_scan_markers)
        actions_layout.addStretch()
        layout.addWidget(actions_panel)

        self.load_projects()

    def load_projects(self) -> None:
        self.table.setRowCount(0)
        default_projects = [
            ("kempt-core", "C:\\Dev\\Kempt", "pyproject.toml, .git", "kempt, sorter, win32", "90 дней"),
            ("web-dashboard", "C:\\Dev\\Frontend", "package.json, tsconfig.json", "react, vite, ui", "60 дней"),
            ("ml-experiments", "C:\\Dev\\AI-Models", "requirements.txt, *.safetensors", "torch, llm, gguf", "45 дней"),
        ]
        for p_idx, (pid, root, markers, kw, arch) in enumerate(default_projects):
            self.table.insertRow(p_idx)
            self.table.setItem(p_idx, 0, QTableWidgetItem(pid))
            self.table.setItem(p_idx, 1, QTableWidgetItem(root))
            self.table.setItem(p_idx, 2, QTableWidgetItem(markers))
            self.table.setItem(p_idx, 3, QTableWidgetItem(kw))
            self.table.setItem(p_idx, 4, QTableWidgetItem(arch))
