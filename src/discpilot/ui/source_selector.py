"""Source selector: pick a disc drive, an ISO/media file, or a folder of disc files.

The selector shows the source in a line edit plus a Browse… button. The Browse
menu offers the engine's detected drives (defaulting to the first drive with a
disc, else the first drive) and file pickers that build iso:, file:, or dev:
sources. Choosing a drive or a file starts the scan immediately; the source
can also still be typed or pasted by hand. File dialogs remember the last
folder opened while the application is running.
"""

import os
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from discpilot.engine.adapter import DiscDrive
from discpilot.paths import normalize_output_folder


def _normalize_source(source: str) -> str:
    """A source string with its path portion in one separator style.

    `disc:N` has no path and passes through unchanged. `iso:`, `file:` and `dev:`
    sources carry the platform's own separator style after the prefix, whatever
    style reached it from a file dialog, a paste or a previous platform.
    """
    for prefix in ("iso:", "file:", "dev:"):
        if source.startswith(prefix):
            path = normalize_output_folder(source[len(prefix) :])
            return source[: len(prefix)] + path
    return source


class SourceSelector(QWidget):
    """A widget for choosing a MakeMKV source without retyping it."""

    # Emitted when the user picks a drive or browses to a file/folder/device;
    # the main window starts a scan right away.
    source_chosen = Signal(str)
    source_selected = Signal(str)
    manual_entry_requested = Signal()
    refresh_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._drives: List[DiscDrive] = []
        self._source = ""
        self._last_folder = str(Path.home())
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        row = QHBoxLayout()
        self.source_edit = QLineEdit()
        sep = os.sep
        self.source_edit.setPlaceholderText(
            "disc:0, iso:{}path, file:{}path, or dev:{}device".format(sep, sep, sep)
        )
        self.source_edit.editingFinished.connect(self._source_edited)
        row.addWidget(self.source_edit, 1)

        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self._show_browse_menu)
        row.addWidget(self.browse_button)

        self.refresh_button = QPushButton("Refresh drives")
        self.refresh_button.setToolTip(
            "Rescan the engine for disc drives and update the drive list."
        )
        self.refresh_button.clicked.connect(self.refresh_requested)
        row.addWidget(self.refresh_button)
        layout.addLayout(row)

        self._menu = QMenu(self)
        self._build_browse_menu()

    def _build_browse_menu(self) -> None:
        self.drives_menu = self._menu.addMenu("Drives")
        self._menu.addSeparator()
        iso_action = self._menu.addAction("Open ISO image…")
        iso_action.triggered.connect(self._choose_iso)
        media_action = self._menu.addAction("Open media file…")
        media_action.triggered.connect(self._choose_media_file)
        folder_action = self._menu.addAction("Open folder of disc files…")
        folder_action.triggered.connect(self._choose_folder)
        device_action = self._menu.addAction("Open device…")
        device_action.triggered.connect(self._choose_device)
        self._menu.addSeparator()
        manual_action = self._menu.addAction("Enter source manually…")
        manual_action.triggered.connect(self.manual_entry_requested)

    def _show_browse_menu(self) -> None:
        self._refresh_drives_menu()
        button = self.browse_button
        self._menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _refresh_drives_menu(self) -> None:
        self.drives_menu.clear()
        if not self._drives:
            empty_action = self.drives_menu.addAction("(no drives detected)")
            empty_action.setEnabled(False)
            return
        for drive in self._drives:
            suffix = " (disc inserted)" if drive.has_disc else " (empty)"
            action = self.drives_menu.addAction(
                "disc:{} — {}{}".format(drive.number, drive.description, suffix)
            )
            action.triggered.connect(
                lambda checked=False, number=drive.number: self._choose(
                    "disc:{}".format(number)
                )
            )

    def _choose_iso(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose ISO image",
            self._last_folder,
            "Disc images (*.iso *.img);;All files (*)",
        )
        if path:
            self._remember_folder(path)
            self._choose("iso:{}".format(path))

    def _choose_media_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose media file",
            self._last_folder,
            "Media files (*.mkv *.mp4 *.m2ts *.ts *.mpls);;All files (*)",
        )
        if path:
            self._remember_folder(path)
            self._choose("file:{}".format(path))

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Choose folder of disc files", self._last_folder
        )
        if path:
            self._last_folder = path
            self._choose("file:{}".format(path))

    def _choose_device(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose device node",
            "/dev",
            "Device nodes (*);;All files (*)",
        )
        if path:
            self._choose("dev:{}".format(path))

    def _remember_folder(self, path: str) -> None:
        folder = str(Path(path).parent)
        if folder:
            self._last_folder = folder

    def _choose(self, source: str) -> None:
        """Set a source chosen through the menu and ask the window to scan it."""
        self._set_source(source)
        self.source_chosen.emit(source)

    def set_drives(self, drives: List[DiscDrive]) -> None:
        """Update the drive list from an engine scan and select the default.

        The default is only selected when nothing is chosen yet, so a source
        the user already typed or picked is never clobbered. Selecting the
        default starts a scan like any other choice.
        """
        self._drives = list(drives)
        self._refresh_drives_menu()
        default = self._default_drive()
        if default is not None and not self.source:
            self._choose("disc:{}".format(default.number))

    def _default_drive(self) -> Optional[DiscDrive]:
        for drive in self._drives:
            if drive.has_disc:
                return drive
        return self._drives[0] if self._drives else None

    def _source_edited(self) -> None:
        normalized = _normalize_source(self.source_edit.text().strip())
        if normalized != self.source_edit.text():
            self.source_edit.setText(normalized)
        self._source = normalized
        self.source_selected.emit(self._source)

    def _set_source(self, source: str) -> None:
        source = _normalize_source(source)
        self._source = source
        self.source_edit.setText(source)
        # setText() does not emit editingFinished, so emit the signal here as
        # well to keep listeners (like the window's status line) in sync.
        self.source_selected.emit(source)

    @property
    def source(self) -> str:
        return self._source

    def set_enabled(self, enabled: bool) -> None:
        self.source_edit.setEnabled(enabled)
        self.browse_button.setEnabled(enabled)
        self.refresh_button.setEnabled(enabled)