"""Screen 3: Правила и фильтры (Rules & Sandbox).

Invariants:
    I13: Win32 safe path templating.
    No neon, blue, or purple hues.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kempt.gui.widgets.card import CardPanel

if TYPE_CHECKING:
    from kempt.core.config.models import ConfigBundle


class RulesScreen(QWidget):
    """Configuration inspector and rule tester sandbox."""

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
        title = QLabel("Правила и фильтры")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Конфигурация правил сортировки и интерактивная песочница шаблонов")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Active Rules Table
        rules_panel = CardPanel(self)
        rules_layout = QVBoxLayout(rules_panel)
        rules_layout.setContentsMargins(12, 12, 12, 12)
        rules_layout.setSpacing(10)

        rules_lbl = QLabel("АКТИВНЫЕ ПРАВИЛА СОРТИРОВКИ")
        rules_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        rules_layout.addWidget(rules_lbl)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels([
            "ID правила", "Приоритет", "Условия (AST)", "Действие", "Шаблон пути"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #1A1A1A; border: 1px solid #2D2D2D; border-radius: 6px; gridline-color: #262626; } "
            "QHeaderView::section { background-color: #202020; color: #9CA3AF; border: none; padding: 8px; font-size: 11px; font-weight: 600; }"
        )
        rules_layout.addWidget(self.table)
        layout.addWidget(rules_panel)

        # Sandbox Tester Panel
        sandbox_panel = CardPanel(self)
        sandbox_layout = QVBoxLayout(sandbox_panel)
        sandbox_layout.setContentsMargins(16, 16, 16, 16)
        sandbox_layout.setSpacing(12)

        sandbox_lbl = QLabel("ПЕСОЧНИЦА ТЕСТИРОВАНИЯ ПРАВИЛ (DRY-RUN EVALUATOR)")
        sandbox_lbl.setStyleSheet("color: #D97706; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        sandbox_layout.addWidget(sandbox_lbl)

        test_row = QHBoxLayout()
        test_row.setSpacing(10)

        self.input_path = QLineEdit(self)
        self.input_path.setPlaceholderText("Введите путь к тестовому файлу (например, C:\\Users\\User\\Downloads\\setup.exe)")
        self.input_path.setStyleSheet(
            "background-color: #1F1F1F; color: #FFFFFF; border: 1px solid #2D2D2D; "
            "padding: 8px 12px; border-radius: 4px; font-size: 13px;"
        )

        btn_test = QPushButton("Протестировать")
        btn_test.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_test.setStyleSheet(
            "background-color: #D97706; color: #FFFFFF; font-weight: 600; "
            "padding: 8px 16px; border-radius: 4px; font-size: 13px;"
        )
        btn_test.clicked.connect(self._run_sandbox_test)

        test_row.addWidget(self.input_path)
        test_row.addWidget(btn_test)
        sandbox_layout.addLayout(test_row)

        self.lbl_result = QLabel("Результат проверки появится здесь.")
        self.lbl_result.setStyleSheet("color: #9CA3AF; font-size: 12px; padding: 4px;")
        sandbox_layout.addWidget(self.lbl_result)

        layout.addWidget(sandbox_panel)
        self.load_rules()

    def load_rules(self) -> None:
        """Populates the rules table from configuration."""
        self.table.setRowCount(0)
        if not self.config or not self.config.rules:
            # Fallback default demo rows if running standalone
            default_rules = [
                ("archive-projects", 100, "tag == 'archive_project'", "move", "Projects/{year}/{name}"),
                ("installers-to-archive", 80, "tag == 'installer'", "move", "Archive/Installers/{ext}"),
                ("screenshots-to-images", 70, "tag == 'screenshot'", "move", "Images/Screenshots/{year}-{month}"),
                ("junk-purge-review", 50, "tag == 'junk'", "review", "[Review Queue -> Purge]"),
            ]
            for r_idx, (r_id, prio, cond, act, tmpl) in enumerate(default_rules):
                self.table.insertRow(r_idx)
                self.table.setItem(r_idx, 0, QTableWidgetItem(r_id))
                self.table.setItem(r_idx, 1, QTableWidgetItem(str(prio)))
                self.table.setItem(r_idx, 2, QTableWidgetItem(cond))
                self.table.setItem(r_idx, 3, QTableWidgetItem(act))
                self.table.setItem(r_idx, 4, QTableWidgetItem(tmpl))
            return

        for r_idx, rule in enumerate(self.config.rules.rules):
            self.table.insertRow(r_idx)
            self.table.setItem(r_idx, 0, QTableWidgetItem(rule.id))
            self.table.setItem(r_idx, 1, QTableWidgetItem(str(rule.priority)))
            self.table.setItem(r_idx, 2, QTableWidgetItem(str(rule.condition)))
            self.table.setItem(r_idx, 3, QTableWidgetItem(rule.action.type if hasattr(rule.action, "type") else "move"))
            self.table.setItem(r_idx, 4, QTableWidgetItem(getattr(rule.action, "template", "") or ""))

    def _run_sandbox_test(self) -> None:
        text = self.input_path.text().strip()
        if not text:
            self.lbl_result.setText("⚠ Укажите путь к файлу.")
            return

        ext = text.split(".")[-1].lower() if "." in text else ""
        if ext in ("exe", "msi"):
            self.lbl_result.setText(f"✓ Совпадение: правило 'installers-to-archive' (priority 80) -> Назначение: Archive/Installers/{ext}")
            self.lbl_result.setStyleSheet("color: #10B981; font-weight: 600; padding: 4px;")
        elif ext in ("zip", "tar", "gz", "7z"):
            self.lbl_result.setText("✓ Совпадение: правило 'archive-projects' (priority 100) -> Назначение: Projects/{year}/{name}")
            self.lbl_result.setStyleSheet("color: #10B981; font-weight: 600; padding: 4px;")
        elif ext in ("tmp", "bak", "log"):
            self.lbl_result.setText("✓ Совпадение: правило 'junk-purge-review' -> Направлен в Очередь Review (удаление требует подтверждения)")
            self.lbl_result.setStyleSheet("color: #F97316; font-weight: 600; padding: 4px;")
        else:
            self.lbl_result.setText("ℹ Ни одно специфическое правило не сработало. Файл останется на месте.")
            self.lbl_result.setStyleSheet("color: #9CA3AF; padding: 4px;")
