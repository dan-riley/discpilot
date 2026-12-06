"""Main review-and-rip window."""

from pathlib import Path
from typing import List

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from discpilot.application.worker import EngineWorker
from discpilot.engine.adapter import EngineProgress, ScannedTitle


class MainWindow(QMainWindow):
    scan_requested = Signal(str)
    rip_requested = Signal(list, str)
    shutdown_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("DiscPilot")
        self.resize(1120, 760)
        self._busy = False
        self._has_scan = False
        self._close_requested = False
        self._allow_close = False
        self._build_ui()
        self._start_worker()
        self._update_actions()

    def _build_ui(self) -> None:
        root = QWidget(self)
        layout = QVBoxLayout(root)

        heading = QLabel("DiscPilot")
        heading.setObjectName("appHeading")
        subtitle = QLabel("Scan once. Review titles. Rip only what you select.")
        layout.addWidget(heading)
        layout.addWidget(subtitle)

        source_row = QHBoxLayout()
        source_row.addWidget(QLabel("Source"))
        self.source_edit = QLineEdit("disc:0")
        self.source_edit.setPlaceholderText("disc:0, iso:/path, file:/path, or dev:/device")
        source_row.addWidget(self.source_edit, 1)
        self.scan_button = QPushButton("Scan")
        self.scan_button.clicked.connect(self._scan)
        source_row.addWidget(self.scan_button)
        layout.addLayout(source_row)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("Output folder"))
        self.output_edit = QLineEdit(str(Path.home() / "Videos"))
        output_row.addWidget(self.output_edit, 1)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self._browse_output)
        output_row.addWidget(self.browse_button)
        layout.addLayout(output_row)

        self.title_tree = QTreeWidget()
        self.title_tree.setColumnCount(6)
        self.title_tree.setHeaderLabels(
            ["Title", "Duration", "Size", "Chapters", "Source", "Output filename"]
        )
        self.title_tree.setAlternatingRowColors(True)
        self.title_tree.setRootIsDecorated(False)
        self.title_tree.itemChanged.connect(self._update_actions)
        layout.addWidget(self.title_tree, 1)

        action_row = QHBoxLayout()
        self.select_all_button = QPushButton("Select all")
        self.select_all_button.clicked.connect(lambda: self._set_all_selected(True))
        self.select_none_button = QPushButton("Select none")
        self.select_none_button.clicked.connect(lambda: self._set_all_selected(False))
        action_row.addWidget(self.select_all_button)
        action_row.addWidget(self.select_none_button)
        action_row.addStretch(1)
        self.cancel_button = QPushButton("Cancel operation")
        self.cancel_button.clicked.connect(self._cancel_operation)
        self.rip_button = QPushButton("Rip selected")
        self.rip_button.clicked.connect(self._rip)
        action_row.addWidget(self.cancel_button)
        action_row.addWidget(self.rip_button)
        layout.addLayout(action_row)

        self.status_label = QLabel("Ready. Enter a MakeMKV source and scan.")
        layout.addWidget(self.status_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("MakeMKV messages will appear here.")
        self.log_view.setMaximumBlockCount(2000)
        self.log_view.setMaximumHeight(180)
        layout.addWidget(self.log_view)
        self.setCentralWidget(root)
        self.setStyleSheet(
            "QLabel#appHeading { font-size: 24px; font-weight: 600; }"
            "QTreeWidget { selection-background-color: #315b83; }"
        )

    def _start_worker(self) -> None:
        self._thread = QThread(self)
        self._worker = EngineWorker()
        self._worker.moveToThread(self._thread)
        self.scan_requested.connect(self._worker.scan, Qt.ConnectionType.QueuedConnection)
        self.rip_requested.connect(self._worker.rip, Qt.ConnectionType.QueuedConnection)
        self.shutdown_requested.connect(self._worker.shutdown, Qt.ConnectionType.QueuedConnection)
        self._worker.scan_completed.connect(self._show_titles)
        self._worker.rip_completed.connect(self._rip_succeeded)
        self._worker.operation_failed.connect(self._operation_failed)
        self._worker.operation_finished.connect(self._operation_finished)
        self._worker.message_received.connect(self._append_message)
        self._worker.progress_changed.connect(self._show_progress)
        self._worker.shutdown_complete.connect(self._thread.quit)
        self._thread.finished.connect(self._thread_stopped)
        self._thread.start()

    @Slot()
    def _scan(self) -> None:
        source = self.source_edit.text().strip()
        if not source:
            QMessageBox.warning(self, "Source required", "Enter a MakeMKV source to scan.")
            return
        self.title_tree.clear()
        self._has_scan = False
        self.progress_bar.setValue(0)
        self.status_label.setText("Scanning {}…".format(source))
        self._set_busy(True)
        self.scan_requested.emit(source)

    @Slot()
    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose output folder", self.output_edit.text()
        )
        if folder:
            self.output_edit.setText(folder)

    @Slot()
    def _rip(self) -> None:
        selected = self._selected_title_numbers()
        output_folder = self.output_edit.text().strip()
        if not selected:
            QMessageBox.warning(self, "No titles selected", "Select at least one title to rip.")
            return
        if not output_folder:
            QMessageBox.warning(self, "Output folder required", "Choose an output folder.")
            return
        folder = Path(output_folder).expanduser()
        if folder.exists() and not folder.is_dir():
            QMessageBox.warning(self, "Invalid output folder", "The output path is not a folder.")
            return
        self.progress_bar.setValue(0)
        self.status_label.setText("Ripping {} selected title(s)…".format(len(selected)))
        self._set_busy(True)
        self.rip_requested.emit(selected, str(folder))

    @Slot()
    def _cancel_operation(self) -> None:
        self._worker.request_cancel()
        self.status_label.setText("Cancellation requested…")
        self.cancel_button.setEnabled(False)

    @Slot(object)
    def _show_titles(self, titles: List[ScannedTitle]) -> None:
        self.title_tree.clear()
        for title in titles:
            item = QTreeWidgetItem(
                [
                    "Title {}".format(title.number),
                    title.duration,
                    title.size,
                    title.chapters,
                    title.source,
                    title.output_name,
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, title.number)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                0, Qt.CheckState.Checked if title.selected else Qt.CheckState.Unchecked
            )
            item.setToolTip(0, title.name)
            self.title_tree.addTopLevelItem(item)
        self.title_tree.resizeColumnToContents(0)
        self._has_scan = True
        self.status_label.setText(
            "Scan complete. {} title(s) found; review selection before ripping.".format(
                len(titles)
            )
        )
        self._update_actions()

    @Slot(object)
    def _rip_succeeded(self, paths: List[str]) -> None:
        self.status_label.setText("Rip complete. {} file(s) saved.".format(len(paths)))
        self._append_message("Saved: {}".format(", ".join(paths)))

    @Slot(str)
    def _operation_failed(self, error: str) -> None:
        self.status_label.setText("Operation failed.")
        self._append_message("ERROR: {}".format(error))
        QMessageBox.critical(self, "MakeMKV operation failed", error)

    @Slot()
    def _operation_finished(self) -> None:
        self._set_busy(False)
        if self._close_requested:
            self.shutdown_requested.emit()
        self._update_actions()

    @Slot(str)
    def _append_message(self, message: str) -> None:
        self.log_view.appendPlainText(message)

    @Slot(object)
    def _show_progress(self, progress: EngineProgress) -> None:
        maximum = max(progress.maximum, 1)
        value = max(0, min(1000, int(progress.current * 1000 / maximum)))
        self.progress_bar.setValue(value)
        label = progress.current_name or progress.total_name or "MakeMKV"
        self.status_label.setText("{} — {}%".format(label, value // 10))

    def _selected_title_numbers(self) -> List[int]:
        selected: List[int] = []
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is not None and item.checkState(0) == Qt.CheckState.Checked:
                selected.append(int(item.data(0, Qt.ItemDataRole.UserRole)))
        return selected

    def _set_all_selected(self, selected: bool) -> None:
        state = Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is not None:
                item.setCheckState(0, state)
        self._update_actions()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.scan_button.setEnabled(not busy)
        self.source_edit.setEnabled(not busy)
        self.output_edit.setEnabled(not busy)
        self.browse_button.setEnabled(not busy)
        self.title_tree.setEnabled(not busy)
        self.select_all_button.setEnabled(not busy and self._has_scan)
        self.select_none_button.setEnabled(not busy and self._has_scan)
        self.cancel_button.setEnabled(busy)
        self._update_actions()

    @Slot()
    def _update_actions(self, *_args: object) -> None:
        self.rip_button.setEnabled(
            self._has_scan and not self._busy and bool(self._selected_title_numbers())
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        self._close_requested = True
        if self._busy:
            self._worker.request_cancel()
            self.status_label.setText("Cancelling before exit…")
        else:
            self.shutdown_requested.emit()

    @Slot()
    def _thread_stopped(self) -> None:
        self._allow_close = True
        self.close()
