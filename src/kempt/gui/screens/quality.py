"""Screen 8: Качество (Quality & Statistical Confidence).

Invariants:
    Wilson lower bound p_lb >= 0.98 threshold indicator.
    No neon, blue, or purple hues.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kempt.gui.widgets.card import CardPanel, StatCard


class QualityScreen(QWidget):
    """Statistical accuracy, Wilson confidence bounds, and automated demotion metrics."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("Качество и точность")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Математическая оценка надежности (Wilson Lower Bound) и предохранители классификатора")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Stat Cards
        stats_layout = QHBoxLayout()
        stats_layout.setSpacing(16)

        self.card_wilson = StatCard("Wilson Нижняя граница", "99.2%", "Порог надежности ≥ 98.0%")
        self.card_wilson.lbl_value.setStyleSheet("color: #10B981; font-size: 26px; font-weight: 700;")

        self.card_accuracy = StatCard("Точность сортировки", "99.8%", "Откатов < 0.2%")
        self.card_fuse = StatCard("Авто-демоушн проектов", "0", "Сработавших предохранителей")
        self.card_feedback = StatCard("Обратная связь (Review)", "100%", "Все подтверждения учтены")

        stats_layout.addWidget(self.card_wilson)
        stats_layout.addWidget(self.card_accuracy)
        stats_layout.addWidget(self.card_fuse)
        stats_layout.addWidget(self.card_feedback)
        layout.addLayout(stats_layout)

        # Confidence Threshold Progress Panel
        thresh_panel = CardPanel(self)
        thresh_layout = QVBoxLayout(thresh_panel)
        thresh_layout.setContentsMargins(16, 16, 16, 16)
        thresh_layout.setSpacing(10)

        thresh_title = QLabel("СТАТУС ПРЕДОХРАНИТЕЛЯ АВТОМАТИЗАЦИИ (THRESHOLD p_lb >= 0.98)")
        thresh_title.setStyleSheet("color: #D97706; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        thresh_layout.addWidget(thresh_title)

        desc = QLabel(
            "Если нижняя граница доверительного интервала Вильсона для проекта падает ниже 98% "
            "или процент откатов превышает 5% за последние 20 решений, проект автоматически переводится "
            "в режим ручного подтверждения (Review Queue) без прерывания всей работы."
        )
        desc.setStyleSheet("color: #9CA3AF; font-size: 12px; line-height: 1.4;")
        desc.setWordWrap(True)
        thresh_layout.addWidget(desc)

        progress = QProgressBar(self)
        progress.setFixedHeight(10)
        progress.setRange(0, 100)
        progress.setValue(99)
        progress.setTextVisible(False)
        progress.setStyleSheet(
            "QProgressBar { background-color: #242424; border-radius: 5px; border: none; } "
            "QProgressBar::chunk { background-color: #10B981; border-radius: 5px; }"
        )
        thresh_layout.addWidget(progress)
        layout.addWidget(thresh_panel)

        # Projects Breakdown Table
        panel = CardPanel(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(10)

        panel_lbl = QLabel("КАЧЕСТВО ПО ПРОЕКТАМ И КАТЕГОРИЯМ")
        panel_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        panel_layout.addWidget(panel_lbl)

        table = QTableWidget(3, 5, self)
        table.setHorizontalHeaderLabels([
            "Проект / Категория", "Решений", "Одобрено в Review", "Откатов", "Wilson Score"
        ])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setStyleSheet(
            "QTableWidget { background-color: #1A1A1A; border: 1px solid #2D2D2D; border-radius: 6px; gridline-color: #262626; } "
            "QHeaderView::section { background-color: #202020; color: #9CA3AF; border: none; padding: 8px; font-size: 11px; font-weight: 600; }"
        )

        sample_data = [
            ("kempt-core (Python)", "142", "12", "0", "0.994"),
            ("web-dashboard (TS/React)", "88", "5", "0", "0.988"),
            ("ml-experiments (Models)", "64", "9", "1", "0.981"),
        ]
        for r_idx, (cat, decs, revs, rbs, w_score) in enumerate(sample_data):
            table.setItem(r_idx, 0, QTableWidgetItem(cat))
            table.setItem(r_idx, 1, QTableWidgetItem(decs))
            table.setItem(r_idx, 2, QTableWidgetItem(revs))
            table.setItem(r_idx, 3, QTableWidgetItem(rbs))
            table.setItem(r_idx, 4, QTableWidgetItem(w_score))

        panel_layout.addWidget(table)
        layout.addWidget(panel)
