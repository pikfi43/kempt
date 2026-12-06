"""Corporate luxury design system & palette for Kempt PySide6 GUI.

Invariants:
    Strict prohibition of neon, blue, and purple hues (§11.1).
    Neutral graphite/charcoal tones with warm amber/golden sand accents.
"""

from __future__ import annotations

# Color Palette Constants
BG_PRIMARY = "#121212"      # Matte black / deepest background
BG_SURFACE = "#1A1A1A"      # Cards & content containers
BG_SURFACE_HOVER = "#222222" # Hovered card state
BG_INPUT = "#1F1F1F"        # Input fields and textboxes
BORDER_DEFAULT = "#2D2D2D"  # Crisp slate borders
BORDER_FOCUS = "#D97706"    # Warm amber focus border

# Typography & Text
TEXT_PRIMARY = "#E5E7EB"    # Crisp soft white (contrast ratio > 7:1)
TEXT_SECONDARY = "#9CA3AF"  # Cool gray subtitle
TEXT_MUTED = "#6B7280"      # Subtle metadata

# Warm Amber Accents (Corporate Sand / Gold)
ACCENT_PRIMARY = "#D97706"   # Warm amber button / active element
ACCENT_HOVER = "#F59E0B"     # Lighter amber hover state
ACCENT_ACTIVE = "#B45309"    # Pressed state
ACCENT_BG = "rgba(217, 119, 6, 0.12)" # Amber translucent badge background

# Semantic Accents (Strictly non-blue/non-purple)
COLOR_SUCCESS = "#10B981"    # Muted olive/emerald
COLOR_WARNING = "#F97316"    # Terracotta orange
COLOR_DANGER = "#EF4444"     # Crimson alert
COLOR_JUNK = "#78716C"       # Stone gray for junk tag

MAIN_STYLESHEET = f"""
QMainWindow, QDialog {{
    background-color: {BG_PRIMARY};
    color: {TEXT_PRIMARY};
    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, sans-serif;
    font-size: 13px;
}}

QWidget {{
    color: {TEXT_PRIMARY};
    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, sans-serif;
    font-size: 13px;
}}

/* Sidebar & Navigation */
#Sidebar {{
    background-color: #161616;
    border-right: 1px solid {BORDER_DEFAULT};
    min-width: 220px;
    max-width: 240px;
}}

#NavButton {{
    background-color: transparent;
    color: {TEXT_SECONDARY};
    text-align: left;
    padding: 10px 16px;
    border: none;
    border-radius: 6px;
    font-size: 13px;
    font-weight: 500;
}}

#NavButton:hover {{
    background-color: {BG_SURFACE_HOVER};
    color: {TEXT_PRIMARY};
}}

#NavButton[active="true"] {{
    background-color: {ACCENT_BG};
    color: {ACCENT_HOVER};
    font-weight: 600;
    border-left: 3px solid {ACCENT_PRIMARY};
}}

/* Content Card Containers */
#CardPanel {{
    background-color: {BG_SURFACE};
    border: 1px solid {BORDER_DEFAULT};
    border-radius: 8px;
    padding: 16px;
}}

#CardPanel:hover {{
    border: 1px solid #383838;
}}

/* Buttons */
QPushButton {{
    background-color: {BG_SURFACE_HOVER};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_DEFAULT};
    border-radius: 6px;
    padding: 8px 16px;
    font-weight: 500;
    font-size: 13px;
}}

QPushButton:hover {{
    background-color: #2A2A2A;
    border-color: #404040;
}}

QPushButton:pressed {{
    background-color: #1F1F1F;
}}

QPushButton#PrimaryButton {{
    background-color: {ACCENT_PRIMARY};
    color: #FFFFFF;
    border: none;
    font-weight: 600;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {ACCENT_HOVER};
}}

QPushButton#PrimaryButton:pressed {{
    background-color: {ACCENT_ACTIVE};
}}

QPushButton#DangerButton {{
    background-color: rgba(239, 68, 68, 0.15);
    color: {COLOR_DANGER};
    border: 1px solid rgba(239, 68, 68, 0.3);
    font-weight: 600;
}}

QPushButton#DangerButton:hover {{
    background-color: rgba(239, 68, 68, 0.25);
    border-color: {COLOR_DANGER};
}}

/* Inputs & Text Fields */
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QComboBox {{
    background-color: {BG_INPUT};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_DEFAULT};
    border-radius: 6px;
    padding: 8px 12px;
    selection-background-color: {ACCENT_PRIMARY};
}}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border: 1px solid {BORDER_FOCUS};
}}

/* Tables and Lists */
QTableWidget, QTreeWidget, QListWidget {{
    background-color: {BG_SURFACE};
    border: 1px solid {BORDER_DEFAULT};
    border-radius: 8px;
    gridline-color: #262626;
    color: {TEXT_PRIMARY};
    outline: none;
}}

QTableWidget::item, QTreeWidget::item, QListWidget::item {{
    padding: 8px;
    border-bottom: 1px solid #222222;
}}

QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {{
    background-color: {ACCENT_BG};
    color: {TEXT_PRIMARY};
}}

QHeaderView::section {{
    background-color: #181818;
    color: {TEXT_SECONDARY};
    padding: 8px;
    border: none;
    border-bottom: 1px solid {BORDER_DEFAULT};
    font-weight: 600;
}}

/* Progress Bar */
QProgressBar {{
    background-color: {BG_INPUT};
    border: 1px solid {BORDER_DEFAULT};
    border-radius: 4px;
    height: 8px;
    text-align: center;
}}

QProgressBar::chunk {{
    background-color: {ACCENT_PRIMARY};
    border-radius: 4px;
}}

/* Scrollbars */
QScrollBar:vertical {{
    background-color: {BG_PRIMARY};
    width: 8px;
    margin: 0px;
}}

QScrollBar::handle:vertical {{
    background-color: #333333;
    border-radius: 4px;
    min-height: 20px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: #4A4A4A;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
"""
