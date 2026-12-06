"""Screen 9: Настройки и защита (Settings & Safety Invariants).

Invariants:
    I1: Safe deletion only through PurgeManager with human confirmation.
    I4: Inviolable system paths.
    I6: Emergency circuit breakers.
    No neon, blue, or purple hues.
"""

from __future__ import annotations

import subprocess
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from kempt.gui.widgets.card import CardPanel


class SettingsScreen(QWidget):
    """System limits, protected directories, and self-diagnostic doctor tool."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("Настройки и защита")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Неприкосновенные системные каталоги, аварийные лимиты и диагностика ядра")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Emergency Fuse Limits Panel
        fuse_panel = CardPanel(self)
        fuse_layout = QVBoxLayout(fuse_panel)
        fuse_layout.setContentsMargins(16, 16, 16, 16)
        fuse_layout.setSpacing(12)

        fuse_title = QLabel("АВАРИЙНЫЕ ПРЕДОХРАНИТЕЛИ (EMERGENCY FUSE I6)")
        fuse_title.setStyleSheet("color: #D97706; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        fuse_layout.addWidget(fuse_title)

        row_limits = QHBoxLayout()
        row_limits.setSpacing(20)

        # Max moves spinner
        box_moves = QVBoxLayout()
        lbl_m = QLabel("Макс. перемещений за прогон:", self)
        lbl_m.setStyleSheet("color: #9CA3AF; font-size: 12px;")
        spin_moves = QSpinBox(self)
        spin_moves.setRange(10, 50000)
        spin_moves.setValue(1000)
        spin_moves.setStyleSheet(
            "background-color: #1F1F1F; color: #FFFFFF; border: 1px solid #2D2D2D; "
            "padding: 6px; border-radius: 4px;"
        )
        box_moves.addWidget(lbl_m)
        box_moves.addWidget(spin_moves)
        row_limits.addLayout(box_moves)

        # Max gigabytes spinner
        box_gb = QVBoxLayout()
        lbl_gb = QLabel("Макс. объем перемещения (ГБ):", self)
        lbl_gb.setStyleSheet("color: #9CA3AF; font-size: 12px;")
        spin_gb = QSpinBox(self)
        spin_gb.setRange(1, 1000)
        spin_gb.setValue(50)
        spin_gb.setStyleSheet(
            "background-color: #1F1F1F; color: #FFFFFF; border: 1px solid #2D2D2D; "
            "padding: 6px; border-radius: 4px;"
        )
        box_gb.addWidget(lbl_gb)
        box_gb.addWidget(spin_gb)
        row_limits.addLayout(box_gb)

        # Max error rate spinner
        box_err = QVBoxLayout()
        lbl_err = QLabel("Порог аварийной остановки ошибок (%):", self)
        lbl_err.setStyleSheet("color: #9CA3AF; font-size: 12px;")
        spin_err = QSpinBox(self)
        spin_err.setRange(1, 50)
        spin_err.setValue(10)
        spin_err.setStyleSheet(
            "background-color: #1F1F1F; color: #FFFFFF; border: 1px solid #2D2D2D; "
            "padding: 6px; border-radius: 4px;"
        )
        box_err.addWidget(lbl_err)
        box_err.addWidget(spin_err)
        row_limits.addLayout(box_err)

        fuse_layout.addLayout(row_limits)
        layout.addWidget(fuse_panel)

        # Protected Inviolable Directories (Invariant I4)
        prot_panel = CardPanel(self)
        prot_layout = QVBoxLayout(prot_panel)
        prot_layout.setContentsMargins(16, 16, 16, 16)
        prot_layout.setSpacing(8)

        prot_title = QLabel("НЕПРИКОСНОВЕННЫЕ КАТАЛОГИ СИСТЕМЫ (INVARIANT I4)")
        prot_title.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        prot_layout.addWidget(prot_title)

        prot_desc = QLabel(
            "C:\\Windows | C:\\Program Files | C:\\Program Files (x86) | %AppData% | %LocalAppData% | "
            "C:\\Recovery | $Recycle.Bin | System Volume Information | C:\\Boot\n\n"
            "Любые попытки сканирования, перемещения или модификации внутри этих путей физически "
            "блокируются на уровне PolicyGuard до выполнения транзакций."
        )
        prot_desc.setStyleSheet("color: #E5E7EB; font-size: 12px; line-height: 1.4;")
        prot_layout.addWidget(prot_desc)
        layout.addWidget(prot_panel)

        # Doctor Diagnostics Panel
        doc_panel = CardPanel(self)
        doc_layout = QVBoxLayout(doc_panel)
        doc_layout.setContentsMargins(16, 16, 16, 16)
        doc_layout.setSpacing(10)

        doc_header = QHBoxLayout()
        doc_title = QLabel("ДИАГНОСТИКА СИСТЕМЫ (KEMPT DOCTOR)")
        doc_title.setStyleSheet("color: #D97706; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        btn_doctor = QPushButton("Запустить Doctor")
        btn_doctor.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_doctor.setStyleSheet(
            "background-color: #D97706; color: #FFFFFF; font-weight: 600; "
            "padding: 6px 14px; border-radius: 4px; font-size: 12px;"
        )
        btn_doctor.clicked.connect(self._run_doctor)

        doc_header.addWidget(doc_title)
        doc_header.addStretch()
        doc_header.addWidget(btn_doctor)
        doc_layout.addLayout(doc_header)

        self.txt_doctor_out = QTextEdit(self)
        self.txt_doctor_out.setReadOnly(True)
        self.txt_doctor_out.setFixedHeight(120)
        self.txt_doctor_out.setStyleSheet(
            "background-color: #121212; color: #E5E7EB; border: 1px solid #2D2D2D; "
            "border-radius: 4px; font-family: Consolas, monospace; font-size: 11px;"
        )
        self.txt_doctor_out.setPlainText("Нажмите 'Запустить Doctor' для проверки целостности БД, Win32 API и инвариантов.")
        doc_layout.addWidget(self.txt_doctor_out)

        layout.addWidget(doc_panel)

    def _run_doctor(self) -> None:
        self.txt_doctor_out.setPlainText("Запуск диагностики kempt doctor...")
        try:
            res = subprocess.run(
                [sys.executable, "-m", "kempt", "doctor"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            out = res.stdout if res.stdout else res.stderr
            self.txt_doctor_out.setPlainText(out)
        except Exception as e:
            self.txt_doctor_out.setPlainText(f"Ошибка вызова doctor: {e}")
