"""Dialog wyboru rozszerzeń wykrytych w zarchiwizowanym temacie."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QVBoxLayout,
)

from ..utils import human_size


class FormatSelectionDialog(QDialog):
    def __init__(self, formats, selected: set[str] | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Formaty do pobrania")
        self.resize(560, 440)
        self.list = QListWidget()
        for row in formats:
            extension = row["extension"]
            text = (
                f".{extension} — {row['file_count']} plików, "
                f"{human_size(row['total_size'])}; pobrane: {row['completed_count']}"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, extension)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if selected is None or extension in selected
                else Qt.CheckState.Unchecked
            )
            self.list.addItem(item)

        select_all = QPushButton("Zaznacz wszystkie")
        select_none = QPushButton("Odznacz wszystkie")
        select_all.clicked.connect(lambda: self._set_all(Qt.CheckState.Checked))
        select_none.clicked.connect(lambda: self._set_all(Qt.CheckState.Unchecked))
        choices = QHBoxLayout()
        choices.addWidget(select_all)
        choices.addWidget(select_none)
        choices.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Wybierz formaty, które mają być pobrane w tym zakresie:"))
        layout.addWidget(self.list, 1)
        layout.addLayout(choices)
        layout.addWidget(buttons)

    def _set_all(self, state: Qt.CheckState) -> None:
        for index in range(self.list.count()):
            self.list.item(index).setCheckState(state)

    def selected_extensions(self) -> set[str]:
        return {
            self.list.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.list.count())
            if self.list.item(index).checkState() == Qt.CheckState.Checked
        }

    def accept(self) -> None:
        if not self.selected_extensions():
            QMessageBox.information(
                self, "Brak formatów", "Zaznacz przynajmniej jeden format albo anuluj."
            )
            return
        super().accept()
