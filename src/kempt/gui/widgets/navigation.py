"""Sidebar navigation widget for Kempt PySide6 desktop interface.

Invariants:
    Neutral graphite palette with warm amber active states.
    No neon, blue, or purple hues.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class NavItemButton(QPushButton):
    """Sidebar navigation button with optional badge counter."""

    def __init__(
        self,
        text: str,
        index: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.index = index
        self.setCheckable(True)
        self.setFixedHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("NavButton")
        self._badge_count = 0

    def set_badge(self, count: int) -> None:
        """Sets or hides a counter badge (e.g. for pending reviews)."""
        self._badge_count = count
        if count > 0:
            self.setText(f"{self.text().split(' (')[0]} ({count})")
        else:
            self.setText(self.text().split(" (")[0])


class SidebarNavigation(QFrame):
    """Left navigation panel with brand header and 9 screen buttons."""

    screen_selected = Signal(int)

    NAV_ITEMS = [
        ("Сегодня", 0),
        ("Review", 1),
        ("Правила", 2),
        ("Проекты", 3),
        ("Детекторы", 4),
        ("Расписание", 5),
        ("История", 6),
        ("Качество", 7),
        ("Настройки", 8),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(210)

        self._buttons: list[NavItemButton] = []
        self._active_index = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 20, 12, 16)
        layout.setSpacing(6)

        # Brand Header
        header_widget = QWidget()
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(8, 0, 8, 16)
        header_layout.setSpacing(10)

        brand_logo = QLabel("◈")
        brand_logo.setStyleSheet("color: #D97706; font-size: 20px; font-weight: bold;")
        brand_title = QLabel("KEMPT")
        brand_title.setStyleSheet(
            "color: #FFFFFF; font-size: 15px; font-weight: 700; letter-spacing: 1.5px;"
        )

        header_layout.addWidget(brand_logo)
        header_layout.addWidget(brand_title)
        header_layout.addStretch()
        layout.addWidget(header_widget)

        # Nav Buttons
        for label, idx in self.NAV_ITEMS:
            btn = NavItemButton(label, idx, self)
            btn.clicked.connect(lambda checked=False, i=idx: self.select_index(i))
            self._buttons.append(btn)
            layout.addWidget(btn)

        layout.addStretch()

        # Footer version indicator
        version_lbl = QLabel("Kempt v3.0 Enterprise\nSafe Core Active")
        version_lbl.setStyleSheet("color: #6B7280; font-size: 11px; padding: 8px;")
        version_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(version_lbl)

        # Select first item by default
        self.select_index(0)

    def select_index(self, index: int) -> None:
        """Sets the active navigation button and emits screen_selected."""
        self._active_index = index
        for btn in self._buttons:
            btn.setChecked(btn.index == index)
            if btn.index == index:
                btn.setStyleSheet(
                    "background-color: #242424; color: #D97706; font-weight: 600; "
                    "border-left: 3px solid #D97706; text-align: left; padding-left: 12px; border-radius: 4px;"
                )
            else:
                btn.setStyleSheet(
                    "background-color: transparent; color: #9CA3AF; text-align: left; "
                    "padding-left: 14px; border: none; border-radius: 4px;"
                )
        self.screen_selected.emit(index)

    def update_review_badge(self, count: int) -> None:
        """Updates the badge count on the Review nav button."""
        if len(self._buttons) > 1:
            self._buttons[1].set_badge(count)
