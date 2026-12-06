"""Screen 2: Review (Очередь подтверждения).

Invariants:
    I1: User files and junk are deleted ONLY after explicit human confirmation here.
    No neon, blue, or purple hues.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kempt.gui.widgets.card import CardPanel

if TYPE_CHECKING:
    from kempt.gui.state import GUIStateObserver


class ReviewScreen(QWidget):
    """Queue for human verification of ambiguous moves and destructive deletions."""

    approve_item_requested = Signal(str)  # item_id
    reject_item_requested = Signal(str)   # item_id
    refresh_requested = Signal()

    def __init__(
        self,
        observer: GUIStateObserver | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.observer = observer
        self._current_items: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("Очередь подтверждения (Review)")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Файлы, удаление или сортировка которых требуют вашего персонального одобрения")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Table Panel
        table_panel = CardPanel(self)
        table_layout = QVBoxLayout(table_panel)
        table_layout.setContentsMargins(12, 12, 12, 12)
        table_layout.setSpacing(10)

        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels([
            "ID", "Исходный файл", "Действие / Назначение", "Причина", "Уверенность", "Дата"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #1A1A1A; border: 1px solid #2D2D2D; border-radius: 6px; gridline-color: #262626; } "
            "QHeaderView::section { background-color: #202020; color: #9CA3AF; border: none; padding: 8px; font-size: 11px; font-weight: 600; }"
        )
        table_layout.addWidget(self.table)
        layout.addWidget(table_panel)

        # Action Bar
        actions_panel = CardPanel(self)
        actions_layout = QHBoxLayout(actions_panel)
        actions_layout.setContentsMargins(16, 12, 16, 12)
        actions_layout.setSpacing(12)

        self.btn_approve = QPushButton("✓ Подтвердить выбранное")
        self.btn_approve.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_approve.setStyleSheet(
            "background-color: #10B981; color: #FFFFFF; font-weight: 600; "
            "padding: 10px 18px; border-radius: 6px; font-size: 13px;"
        )
        self.btn_approve.clicked.connect(self._on_approve_clicked)

        self.btn_reject = QPushButton("✕ Отклонить выбранное")
        self.btn_reject.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reject.setStyleSheet(
            "background-color: #242424; color: #EF4444; border: 1px solid #374151; "
            "padding: 10px 18px; border-radius: 6px; font-size: 13px;"
        )
        self.btn_reject.clicked.connect(self._on_reject_clicked)

        self.btn_approve_all_safe = QPushButton("Подтвердить все безопасные (≥95%)")
        self.btn_approve_all_safe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_approve_all_safe.setStyleSheet(
            "background-color: #242424; color: #D97706; border: 1px solid #D97706; "
            "padding: 10px 18px; border-radius: 6px; font-size: 13px; font-weight: 600;"
        )
        self.btn_approve_all_safe.clicked.connect(self._on_approve_all_safe_clicked)

        self.btn_refresh = QPushButton("Обновить")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.setStyleSheet(
            "background-color: transparent; color: #9CA3AF; border: 1px solid #2D2D2D; "
            "padding: 10px 14px; border-radius: 6px; font-size: 12px;"
        )
        self.btn_refresh.clicked.connect(self.refresh_items)

        actions_layout.addWidget(self.btn_approve)
        actions_layout.addWidget(self.btn_reject)
        actions_layout.addWidget(self.btn_approve_all_safe)
        actions_layout.addStretch()
        actions_layout.addWidget(self.btn_refresh)
        layout.addWidget(actions_panel)

        self.refresh_items()

    def refresh_items(self) -> None:
        """Reloads pending items from database."""
        if not self.observer:
            return
        self._current_items = self.observer.get_pending_review_items()
        self.table.setRowCount(0)

        for row_idx, item in enumerate(self._current_items):
            self.table.insertRow(row_idx)
            item_id = str(item.get("item_id", ""))
            src = str(item.get("src_path", ""))
            dst = str(item.get("proposed_dst", ""))
            reason = str(item.get("reason", ""))
            conf = float(item.get("confidence", 0.0))
            created = str(item.get("created_at", ""))[:19]

            is_destructive = ("purge" in reason.lower()) or ("junk" in reason.lower()) or not dst

            item_id_cell = QTableWidgetItem(item_id)
            src_cell = QTableWidgetItem(src)
            action_text = "[УДАЛЕНИЕ В КОРЗИНУ]" if is_destructive else dst
            action_cell = QTableWidgetItem(action_text)
            reason_cell = QTableWidgetItem(reason)
            conf_cell = QTableWidgetItem(f"{conf * 100:.0f}%")
            date_cell = QTableWidgetItem(created)

            if is_destructive:
                action_cell.setForeground(Qt.GlobalColor.red)
                action_cell.setText(f"⚠ {action_text}")

            self.table.setItem(row_idx, 0, item_id_cell)
            self.table.setItem(row_idx, 1, src_cell)
            self.table.setItem(row_idx, 2, action_cell)
            self.table.setItem(row_idx, 3, reason_cell)
            self.table.setItem(row_idx, 4, conf_cell)
            self.table.setItem(row_idx, 5, date_cell)

    def _get_selected_item_id(self) -> str | None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        row = selected_rows[0].row()
        return self.table.item(row, 0).text()

    def _on_approve_clicked(self) -> None:
        item_id = self._get_selected_item_id()
        if not item_id:
            QMessageBox.information(self, "Выбор", "Пожалуйста, выберите элемент в таблице.")
            return
        self.approve_item_requested.emit(item_id)

    def _on_reject_clicked(self) -> None:
        item_id = self._get_selected_item_id()
        if not item_id:
            QMessageBox.information(self, "Выбор", "Пожалуйста, выберите элемент в таблице.")
            return
        self.reject_item_requested.emit(item_id)

    def _on_approve_all_safe_clicked(self) -> None:
        safe_items = [
            item["item_id"] for item in self._current_items
            if float(item.get("confidence", 0.0)) >= 0.95
            and "purge" not in str(item.get("reason", "")).lower()
        ]
        if not safe_items:
            QMessageBox.information(self, "Review", "Нет безопасных элементов с уверенностью ≥ 95%.")
            return

        reply = QMessageBox.question(
            self,
            "Подтверждение пакета",
            f"Одобрить {len(safe_items)} безопасных операций перемещения?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            for iid in safe_items:
                self.approve_item_requested.emit(str(iid))
