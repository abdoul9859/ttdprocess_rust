"""
Module pour la boîte de dialogue de sélection des couleurs
"""
from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QGridLayout, QLabel, 
                            QPushButton, QDialogButtonBox, QColorDialog)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPalette
from typing import List, Dict


class ColumnColorDialog(QDialog):
    def __init__(self, column_names: List[str], current_colors: Dict[str, QColor], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choisir les couleurs des colonnes")
        self.column_names = column_names
        self.selected_colors = current_colors.copy()  # Work on a copy
        
        self.layout = QVBoxLayout(self)
        self.grid_layout = QGridLayout()

        self.color_buttons: Dict[str, QPushButton] = {}
        self.color_swatches: Dict[str, QLabel] = {}

        default_pyqtgraph_colors = ['b', 'r', 'g', 'c', 'm', 'y', 'k']  # pyqtgraph default shorthand

        for i, name in enumerate(self.column_names):
            label = QLabel(name)
            self.grid_layout.addWidget(label, i, 0)

            swatch = QLabel()
            swatch.setMinimumSize(20, 20)
            swatch.setAutoFillBackground(True)
            self.color_swatches[name] = swatch
            self.grid_layout.addWidget(swatch, i, 1)
            
            # Get current color or assign a default from the cycle if not set
            current_color = self.selected_colors.get(name)
            if current_color is None:
                # Cycle through pyqtgraph default colors if not set
                current_color = QColor(default_pyqtgraph_colors[i % len(default_pyqtgraph_colors)])
                self.selected_colors[name] = current_color  # Store default if newly assigned
            self._update_swatch(name, current_color)

            button = QPushButton("Changer...")
            button.clicked.connect(lambda checked, n=name: self._change_color(n))
            self.color_buttons[name] = button
            self.grid_layout.addWidget(button, i, 2)

        self.layout.addLayout(self.grid_layout)

        # OK and Cancel buttons
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, Qt.Horizontal, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)

    def _update_swatch(self, column_name: str, color: QColor):
        palette = self.color_swatches[column_name].palette()
        palette.setColor(QPalette.Background, color)
        self.color_swatches[column_name].setPalette(palette)

    def _change_color(self, column_name: str):
        current_color = self.selected_colors.get(column_name, QColor("black"))  # Default to black if somehow not set
        color = QColorDialog.getColor(current_color, self, f"Choisir la couleur pour {column_name}")
        if color.isValid():
            self.selected_colors[column_name] = color
            self._update_swatch(column_name, color)

    def get_selected_colors(self) -> Dict[str, QColor]:
        return self.selected_colors
