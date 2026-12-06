"""Reusable modern card and badge widgets for Kempt UI."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QVBoxLayout,
    QWidget,
)


class CardPanel(QFrame):
    """Container panel with rounded borders, dark graphite surface, and padding."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardPanel")


class StatCard(CardPanel):
    """Dashboard KPI card showing a large metric value, label, and subtitle."""

    def __init__(
        self,
        title: str,
        value: str = "0",
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(16, 16, 16, 16)
        self.layout.setSpacing(6)

        self.lbl_title = QLabel(title.upper())
        self.lbl_title.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")

        self.lbl_value = QLabel(value)
        self.lbl_value.setStyleSheet("color: #FFFFFF; font-size: 26px; font-weight: 700;")

        self.lbl_subtitle = QLabel(subtitle)
        self.lbl_subtitle.setStyleSheet("color: #6B7280; font-size: 12px;")

        self.layout.addWidget(self.lbl_title)
        self.layout.addWidget(self.lbl_value)
        self.layout.addWidget(self.lbl_subtitle)

    def set_value(self, val: str, subtitle: str | None = None) -> None:
        self.lbl_value.setText(val)
        if subtitle is not None:
            self.lbl_subtitle.setText(subtitle)
