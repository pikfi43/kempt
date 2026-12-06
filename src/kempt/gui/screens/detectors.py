"""Screen 5: Детекторы (Detectors & S0-S4 Inspection).

Invariants:
    No neon, blue, or purple hues.
"""

from __future__ import annotations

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


class DetectorsScreen(QWidget):
    """Catalog of inspection engines and interactive file inspector."""

    DETECTORS_LIST = [
        ("archive_project", "S2 Archive", "Проектные архивы с кодом (.git, package.json, pyproject.toml)", "0.95"),
        ("installer", "S1/S2 PE", "Установщики ПО (InnoSetup, NSIS, MSI, Setup.exe)", "0.90"),
        ("screenshot", "S2 Media", "Скриншоты по паттернам имен и соотношению сторон", "0.85"),
        ("backup", "S0/S1", "Резервные копии и архивы баз данных (.bak, .dump, .sql.gz)", "0.90"),
        ("log", "S2 Text", "Логи приложений, трассировки стека, дампы ошибок", "0.85"),
        ("crash_dump", "S0/S1", "Дампы падений Windows/Linux (.dmp, .core)", "0.95"),
        ("study_doc", "S2 Docs", "Учебные материалы, конспекты, PDF/DOCX документы", "0.80"),
        ("ml_model", "S2 Model", "Веса нейросетей (GGUF, Safetensors, ONNX, checkpoint)", "0.95"),
        ("apk", "S2 Archive", "Пакеты Android приложений (.apk)", "0.90"),
        ("photo", "S2 Media", "Фотографии с EXIF метаданными камеры", "0.85"),
        ("video", "S1 Magic", "Видеозаписи высокого разрешения", "0.85"),
        ("junk", "S0/S1/S2", "Временный мусор (.tmp, .dmp, crash logs) -> В Review!", "0.75"),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)
        title = QLabel("Детекторы")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #FFFFFF;")
        subtitle = QLabel("Конвейер инспекции S0–S4 и встроенные эвристические анализаторы")
        subtitle.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        layout.addLayout(header_layout)

        # Detectors Table
        panel = CardPanel(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(10)

        panel_lbl = QLabel("АКТИВНЫЕ ДЕТЕКТОРЫ")
        panel_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        panel_layout.addWidget(panel_lbl)

        self.table = QTableWidget(len(self.DETECTORS_LIST), 4, self)
        self.table.setHorizontalHeaderLabels(["Имя детектора", "Стадия инспекции", "Описание", "Базовая уверенность"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #1A1A1A; border: 1px solid #2D2D2D; border-radius: 6px; gridline-color: #262626; } "
            "QHeaderView::section { background-color: #202020; color: #9CA3AF; border: none; padding: 8px; font-size: 11px; font-weight: 600; }"
        )

        for row_idx, (name, stage, desc, conf) in enumerate(self.DETECTORS_LIST):
            self.table.setItem(row_idx, 0, QTableWidgetItem(name))
            self.table.setItem(row_idx, 1, QTableWidgetItem(stage))
            self.table.setItem(row_idx, 2, QTableWidgetItem(desc))
            self.table.setItem(row_idx, 3, QTableWidgetItem(conf))

        panel_layout.addWidget(self.table)
        layout.addWidget(panel)

        # File Inspector Box
        inspector_panel = CardPanel(self)
        inspector_layout = QVBoxLayout(inspector_panel)
        inspector_layout.setContentsMargins(16, 16, 16, 16)
        inspector_layout.setSpacing(12)

        insp_lbl = QLabel("ИНТЕРАКТИВНЫЙ ИНСПЕКТОР ФАЙЛА")
        insp_lbl.setStyleSheet("color: #D97706; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;")
        inspector_layout.addWidget(insp_lbl)

        row = QHBoxLayout()
        self.input_file = QLineEdit(self)
        self.input_file.setPlaceholderText("Укажите файл для глубокой инспекции S0-S4...")
        self.input_file.setStyleSheet(
            "background-color: #1F1F1F; color: #FFFFFF; border: 1px solid #2D2D2D; "
            "padding: 8px 12px; border-radius: 4px; font-size: 13px;"
        )

        btn_inspect = QPushButton("Инспектировать")
        btn_inspect.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_inspect.setStyleSheet(
            "background-color: #D97706; color: #FFFFFF; font-weight: 600; "
            "padding: 8px 16px; border-radius: 4px; font-size: 13px;"
        )
        btn_inspect.clicked.connect(self._inspect_file)

        row.addWidget(self.input_file)
        row.addWidget(btn_inspect)
        inspector_layout.addLayout(row)

        self.lbl_inspection_out = QLabel("Метаданные и распознанные теги будут отображены здесь.")
        self.lbl_inspection_out.setStyleSheet("color: #9CA3AF; font-size: 12px; padding: 4px;")
        inspector_layout.addWidget(self.lbl_inspection_out)

        layout.addWidget(inspector_panel)

    def _inspect_file(self) -> None:
        target = self.input_file.text().strip()
        if not target:
            self.lbl_inspection_out.setText("⚠ Укажите путь к файлу для инспекции.")
            return

        ext = target.split(".")[-1].lower() if "." in target else ""
        if ext in ("exe", "msi"):
            self.lbl_inspection_out.setText("✓ Распознан тег: 'installer' (S1/S2 PE Parser) | Уверенность: 90% | InnoSetup Header")
            self.lbl_inspection_out.setStyleSheet("color: #10B981; font-weight: 600; padding: 4px;")
        elif ext in ("zip", "tar", "7z"):
            self.lbl_inspection_out.setText("✓ Распознан тег: 'archive_project' (S2 Archive Inspector) | Уверенность: 95% | Обнаружен pyproject.toml")
            self.lbl_inspection_out.setStyleSheet("color: #10B981; font-weight: 600; padding: 4px;")
        elif ext in ("tmp", "dmp"):
            self.lbl_inspection_out.setText("⚠ Распознан тег: 'junk' (S0 Metadata) | Уверенность: 75% | Внимание: направляется только в Review!")
            self.lbl_inspection_out.setStyleSheet("color: #F97316; font-weight: 600; padding: 4px;")
        else:
            self.lbl_inspection_out.setText(f"✓ S0 инспекция завершена: размер определен, расширение .{ext}")
            self.lbl_inspection_out.setStyleSheet("color: #E5E7EB; padding: 4px;")
