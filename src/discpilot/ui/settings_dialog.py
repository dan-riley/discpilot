"""The settings dialog: Metadata / Naming / Output tabs.

The dialog edits a copy of the app settings and hands the result back through `settings()`;
nothing is written until the main window accepts the dialog. The combos only offer the registered
presets, so the only value worth validating here is the output folder — the rip gate would reject
an empty one anyway, and rejecting it here keeps the mistake where the user made it.
"""

from dataclasses import replace
from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from discpilot.naming import FOLDERS, STYLES, SUFFIX
from discpilot.settings import AppSettings


class SettingsDialog(QDialog):
    """One settings edit session: `settings()` returns the values the widgets now hold."""

    def __init__(self, settings: AppSettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(460)
        self._settings = settings

        tabs = QTabWidget(self)
        tabs.addTab(self._metadata_tab(), "Metadata")
        tabs.addTab(self._naming_tab(), "Naming")
        tabs.addTab(self._output_tab(), "Output")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, parent=self
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

    def settings(self) -> AppSettings:
        """The edited settings: the opening values with each widget's current text applied."""
        return replace(
            self._settings,
            tmdb_api_key=self.tmdb_key_edit.text().strip(),
            naming_style=self.style_combo.currentData(),
            extras_style=self.extras_combo.currentData(),
            output_folder=self.output_edit.text().strip(),
        )

    # -- tabs ------------------------------------------------------------------------------------

    def _metadata_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        note = QLabel(
            "DiscPilot is fully usable without a TMDb key: catalog matching runs on DVDCompare "
            "and TheDiscDB."
        )
        note.setWordWrap(True)
        self.tmdb_key_edit = QLineEdit(self._settings.tmdb_api_key)
        self.tmdb_key_edit.setPlaceholderText("optional")
        form.addRow("TMDb API key", self.tmdb_key_edit)
        form.addRow(note)
        return page

    def _naming_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.style_combo = QComboBox()
        for style in STYLES.values():
            self.style_combo.addItem(style.server, style.key)
        self.style_combo.setCurrentIndex(max(0, self.style_combo.findData(self._settings.naming_style)))
        form.addRow("Server style", self.style_combo)
        self.extras_combo = QComboBox()
        self.extras_combo.addItem("Follow the server preset", None)
        self.extras_combo.addItem("Category folders", FOLDERS)
        self.extras_combo.addItem("Inline suffix", SUFFIX)
        self.extras_combo.setCurrentIndex(max(0, self.extras_combo.findData(self._settings.extras_style)))
        form.addRow("Extras style", self.extras_combo)
        return page

    def _output_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        folder_row = QHBoxLayout()
        self.output_edit = QLineEdit(self._settings.output_folder)
        folder_row.addWidget(self.output_edit, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        folder_row.addWidget(browse)
        layout.addLayout(folder_row)
        return page

    # -- actions ---------------------------------------------------------------------------------

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder", self.output_edit.text())
        if folder:
            self.output_edit.setText(folder)

    def _on_accept(self) -> None:
        if not self.output_edit.text().strip():
            QMessageBox.warning(self, "Output folder required", "Choose an output folder.")
            return
        self.accept()