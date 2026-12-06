"""Screen 7: История и откат (History & Reversible Transactions).

Invariants:
    I1: Rollback operations are performed through CLI runner subprocesses.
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


class HistoryScreen(QWidget):
    """Transaction history browser with granular multi-level rollback capabilities."""

    rollback_tx_requested = Signal(str)    # tx_id
    rollback_file_requested = Signal(str)  # file_path
    rollback_since_requested = Signal(str) # "1h", "24h"

    def __init__(
        self,
        observer: GUIStateObserver | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.observer = observer
        self._current_ops: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("История и откат")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Транзакционный журнал операций и мгновенный откат изменений")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Operations Table
        panel = CardPanel(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(10)

        panel_lbl = QLabel("ЗАФИКСИРОВАННЫЕ ОПЕРАЦИИ (COMMITTED)")
        panel_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        panel_layout.addWidget(panel_lbl)

        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels([
            "Tx ID", "Исходный путь", "Текущее размещение", "Размер (байт)", "Статус", "Время"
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
        panel_layout.addWidget(self.table)
        layout.addWidget(panel)

        # Action Buttons
        actions_panel = CardPanel(self)
        actions_layout = QHBoxLayout(actions_panel)
        actions_layout.setContentsMargins(16, 12, 16, 12)
        actions_layout.setSpacing(12)

        self.btn_rollback_tx = QPushButton("Откатить транзакцию (Tx)")
        self.btn_rollback_tx.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rollback_tx.setStyleSheet(
            "background-color: #242424; color: #F97316; border: 1px solid #F97316; "
            "padding: 10px 18px; border-radius: 6px; font-size: 13px; font-weight: 600;"
        )
        self.btn_rollback_tx.clicked.connect(self._on_rollback_tx_clicked)

        self.btn_rollback_file = QPushButton("Откатить файл")
        self.btn_rollback_file.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rollback_file.setStyleSheet(
            "background-color: #242424; color: #E5E7EB; border: 1px solid #374151; "
            "padding: 10px 18px; border-radius: 6px; font-size: 13px;"
        )
        self.btn_rollback_file.clicked.connect(self._on_rollback_file_clicked)

        self.btn_rollback_1h = QPushButton("Откатить за последний час")
        self.btn_rollback_1h.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rollback_1h.setStyleSheet(
            "background-color: #242424; color: #EF4444; border: 1px solid #EF4444; "
            "padding: 10px 18px; border-radius: 6px; font-size: 13px;"
        )
        self.btn_rollback_1h.clicked.connect(self._on_rollback_1h_clicked)

        self.btn_refresh = QPushButton("Обновить")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.setStyleSheet(
            "background-color: transparent; color: #9CA3AF; border: 1px solid #2D2D2D; "
            "padding: 10px 14px; border-radius: 6px; font-size: 12px;"
        )
        self.btn_refresh.clicked.connect(self.refresh_history)

        actions_layout.addWidget(self.btn_rollback_tx)
        actions_layout.addWidget(self.btn_rollback_file)
        actions_layout.addWidget(self.btn_rollback_1h)
        actions_layout.addStretch()
        actions_layout.addWidget(self.btn_refresh)
        layout.addWidget(actions_panel)

        self.refresh_history()

    def refresh_history(self) -> None:
        if not self.observer:
            return
        self._current_ops = self.observer.get_recent_transactions(limit=100)
        self.table.setRowCount(0)

        for row_idx, op in enumerate(self._current_ops):
            self.table.insertRow(row_idx)
            tx_id = str(op.get("tx_id", ""))
            src = str(op.get("src_path", ""))
            dst = str(op.get("dst_path", ""))
            size = str(op.get("file_size", 0))
            state = str(op.get("state", ""))
            created = str(op.get("created_at", ""))[:19]

            self.table.setItem(row_idx, 0, QTableWidgetItem(tx_id))
            self.table.setItem(row_idx, 1, QTableWidgetItem(src))
            self.table.setItem(row_idx, 2, QTableWidgetItem(dst))
            self.table.setItem(row_idx, 3, QTableWidgetItem(size))
            self.table.setItem(row_idx, 4, QTableWidgetItem(state))
            self.table.setItem(row_idx, 5, QTableWidgetItem(created))

    def _get_selected_row_data(self) -> tuple[str, str] | None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        row = selected_rows[0].row()
        tx_id = self.table.item(row, 0).text()
        src_path = self.table.item(row, 1).text()
        return tx_id, src_path

    def _on_rollback_tx_clicked(self) -> None:
        data = self._get_selected_row_data()
        if not data:
            QMessageBox.information(self, "Выбор", "Выберите операцию для отката транзакции.")
            return
        tx_id, _ = data
        reply = QMessageBox.question(
            self,
            "Подтверждение отката",
            f"Вернуть все файлы транзакции {tx_id} в исходное состояние?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.rollback_tx_requested.emit(tx_id)

    def _on_rollback_file_clicked(self) -> None:
        data = self._get_selected_row_data()
        if not data:
            QMessageBox.information(self, "Выбор", "Выберите операцию для отката файла.")
            return
        _, src_path = data
        reply = QMessageBox.question(
            self,
            "Подтверждение отката",
            f"Вернуть файл {src_path} на исходное место?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.rollback_file_requested.emit(src_path)

    def _on_rollback_1h_clicked(self) -> None:
        reply = QMessageBox.warning(
            self,
            "Внимание: Массовый откат",
            "Откатить все операции перемещения за последний 1 час?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.rollback_since_requested.emit("1h")
