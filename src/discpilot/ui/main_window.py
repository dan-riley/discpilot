"""Main review-and-rip window."""

from pathlib import Path
from typing import Dict, List, Tuple

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from discpilot.application.worker import EngineWorker, RipRequest
from discpilot.engine.adapter import (
    DiscDrive,
    EngineProgress,
    ScannedTitle,
    filename_from_title_name,
)
from discpilot.ui.source_selector import SourceSelector


class _NameColumnDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        if index.column() != 1:
            return None
        return super().createEditor(parent, option, index)


class MainWindow(QMainWindow):
    scan_requested = Signal(str)
    rip_requested = Signal(object)
    shutdown_requested = Signal()

    def __init__(self, auto_scan_drives: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("DiscPilot")
        self.resize(1120, 760)
        self._busy = False
        self._has_scan = False
        self._close_requested = False
        self._allow_close = False
        self._auto_scan_drives = auto_scan_drives
        self._auto_scan_on_choose = False
        self._list_drives_in_flight = False
        self._suppress_progress = auto_scan_drives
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
        self.source_selector = SourceSelector()
        self.source_selector.refresh_requested.connect(self._list_drives)
        self.source_selector.source_selected.connect(self._source_changed)
        self.source_selector.source_chosen.connect(self._source_chosen)
        source_row.addWidget(self.source_selector, 1)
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
        self.title_tree.setColumnCount(7)
        self.title_tree.setHeaderLabels(
            [
                "Title / track",
                "Name",
                "Duration",
                "Size",
                "Chapters",
                "Source",
                "Output filename",
            ]
        )
        self.title_tree.setAlternatingRowColors(True)
        self.title_tree.setItemDelegate(_NameColumnDelegate(self.title_tree))
        self.title_tree.setEditTriggers(
            QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.DoubleClicked
        )
        self.title_tree.itemChanged.connect(self._item_changed)
        self.title_tree.itemClicked.connect(self._edit_name_on_click)
        layout.addWidget(self.title_tree, 1)

        action_row = QHBoxLayout()
        self.select_all_button = QPushButton("Select all")
        self.select_all_button.clicked.connect(lambda: self._set_all_selected(True))
        self.select_none_button = QPushButton("Select none")
        self.select_none_button.clicked.connect(lambda: self._set_all_selected(False))
        self.expand_all_button = QPushButton("Expand all")
        self.expand_all_button.clicked.connect(self.title_tree.expandAll)
        self.collapse_all_button = QPushButton("Collapse all")
        self.collapse_all_button.clicked.connect(self.title_tree.collapseAll)
        action_row.addWidget(self.select_all_button)
        action_row.addWidget(self.select_none_button)
        action_row.addWidget(self.expand_all_button)
        action_row.addWidget(self.collapse_all_button)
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
        self._init_progress_bar()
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
        self._worker.drives_listed.connect(self._drives_listed)
        self._worker.scan_completed.connect(self._show_titles)
        self._worker.rip_completed.connect(self._rip_succeeded)
        self._worker.operation_failed.connect(self._operation_failed)
        self._worker.operation_finished.connect(self._operation_finished)
        self._worker.message_received.connect(self._append_message)
        self._worker.progress_changed.connect(self._show_progress)
        self._worker.shutdown_complete.connect(self._thread.quit)
        self._thread.finished.connect(self._thread_stopped)
        self._thread.start()
        if self._auto_scan_drives:
            self._list_drives()

    @Slot()
    def _list_drives(self) -> None:
        self.source_selector.set_enabled(False)
        self._list_drives_in_flight = True
        self._worker.list_drives()

    @Slot(object)
    def _drives_listed(self, drives: List[DiscDrive]) -> None:
        self._list_drives_in_flight = False
        self._suppress_progress = False
        self.source_selector.set_enabled(True)
        source_before = self.source_selector.source
        self.source_selector.set_drives(drives)
        source_after = self.source_selector.source
        if not drives:
            self.status_label.setText(
                "No disc drives detected; use Browse to open an ISO or file."
            )
        if self._busy:
            return
        # Scan when the user picked a source while the drive scan was running,
        # or when set_drives() selected the default disc for them.
        if source_after and source_after != source_before:
            self._scan()
        elif self._auto_scan_on_choose and source_after:
            self._auto_scan_on_choose = False
            self._scan()

    @Slot(str)
    def _source_changed(self, source: str) -> None:
        if source:
            self.status_label.setText("Source: {}".format(source))

    @Slot(str)
    def _source_chosen(self, source: str) -> None:
        """A drive or file was picked through Browse: scan it right away.

        While the startup drive scan is still running its result would call
        set_drives() and possibly re-select the default disc, so the scan is
        deferred until that result arrives (see _drives_listed).
        """
        if self._busy:
            return
        if self._list_drives_in_flight:
            self._auto_scan_on_choose = True
            return
        self._scan()

    @Slot()
    def _scan(self) -> None:
        source = self.source_selector.source
        if not source:
            QMessageBox.warning(self, "Source required", "Choose or enter a MakeMKV source to scan.")
            return
        self.title_tree.clear()
        self._has_scan = False
        self._suppress_progress = False
        self._reset_progress()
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
        try:
            track_selections, title_names, track_names, output_names = self._rip_edits(selected)
        except ValueError as error:
            QMessageBox.warning(self, "Invalid title name", str(error))
            return
        self._reset_progress()
        self.status_label.setText("Ripping {} selected title(s)…".format(len(selected)))
        self._set_busy(True)
        self.rip_requested.emit(
            RipRequest(
                title_numbers=selected,
                output_folder=str(folder),
                track_selections=track_selections,
                title_names=title_names,
                track_names=track_names,
                output_names=output_names,
            )
        )

    @Slot()
    def _cancel_operation(self) -> None:
        self._worker.request_cancel()
        self.status_label.setText("Cancellation requested…")
        self.cancel_button.setEnabled(False)

    @Slot(object)
    def _show_titles(self, titles: List[ScannedTitle]) -> None:
        # The bar stays where it is (100% after a scan) so the completed state
        # is visible; it is reset when the next operation starts.
        self.title_tree.clear()
        for title in titles:
            item = QTreeWidgetItem(
                [
                    title.tree_info or "Title {}".format(title.number),
                    title.name,
                    title.duration,
                    title.size,
                    title.chapters,
                    title.source,
                    title.output_name,
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, title.number)
            item.setData(1, Qt.ItemDataRole.UserRole, title.name)
            item.setData(6, Qt.ItemDataRole.UserRole, title.output_name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(0, Qt.CheckState.Checked if title.selected else Qt.CheckState.Unchecked)
            item.setToolTip(
                1,
                "This name is written as the title metadata; DiscPilot also derives an output filename from it.",
            )
            item.setToolTip(
                6,
                "The filename is derived from the title name; characters invalid in filenames are replaced with hyphens.",
            )
            for track in title.tracks:
                track_item = QTreeWidgetItem(
                    [
                        track.tree_info
                        or "{} track {}".format(track.kind or "Track", track.number + 1),
                        track.name,
                        "",
                        "",
                        "",
                        "",
                        "",
                    ]
                )
                track_item.setData(0, Qt.ItemDataRole.UserRole, title.number)
                track_item.setData(0, Qt.ItemDataRole.UserRole + 1, track.number)
                track_item.setData(1, Qt.ItemDataRole.UserRole, track.name)
                track_item.setFlags(
                    track_item.flags()
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEditable
                )
                track_item.setCheckState(0, Qt.CheckState.Checked if track.selected else Qt.CheckState.Unchecked)
                item.addChild(track_item)
            self.title_tree.addTopLevelItem(item)
        self.title_tree.resizeColumnToContents(0)
        self.title_tree.resizeColumnToContents(1)
        self.title_tree.resizeColumnToContents(6)
        if self.title_tree.topLevelItemCount():
            first_item = self.title_tree.topLevelItem(0)
            if first_item is not None:
                self.title_tree.setCurrentItem(first_item, 1)
                self.title_tree.setFocus(Qt.FocusReason.OtherFocusReason)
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
        if self._suppress_progress:
            return
        maximum = max(progress.maximum, 1)
        value = max(0, min(1000, int(progress.current * 1000 / maximum)))
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setValue(value)
        label = progress.current_name or progress.total_name or "MakeMKV"
        self.status_label.setText("{} — {}%".format(label, value // 10))

    def _init_progress_bar(self) -> None:
        """Start idle: the bar stays in the layout at 0% with no text, so the
        window never looks like a job already finished and its size never
        jumps when a job starts or ends."""
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("")

    def _reset_progress(self) -> None:
        """Stop any leftover animation and clear the bar for the next job."""
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("")

    def _selected_title_numbers(self) -> List[int]:
        selected: List[int] = []
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is not None and item.checkState(0) == Qt.CheckState.Checked:
                selected.append(int(item.data(0, Qt.ItemDataRole.UserRole)))
        return selected

    def _rip_edits(
        self, selected: List[int]
    ) -> Tuple[
        Dict[Tuple[int, int], bool],
        Dict[int, str],
        Dict[Tuple[int, int], str],
        Dict[int, str],
    ]:
        track_selections: Dict[Tuple[int, int], bool] = {}
        title_names: Dict[int, str] = {}
        track_names: Dict[Tuple[int, int], str] = {}
        output_names: Dict[int, str] = {}
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
            if title_number not in selected:
                continue
            if item.text(1) != item.data(1, Qt.ItemDataRole.UserRole):
                title_names[title_number] = item.text(1)
                output_names[title_number] = filename_from_title_name(item.text(1))
            for child_index in range(item.childCount()):
                child = item.child(child_index)
                if child is None:
                    continue
                track_number = int(child.data(0, Qt.ItemDataRole.UserRole + 1))
                key = (title_number, track_number)
                track_selections[key] = child.checkState(0) == Qt.CheckState.Checked
                if child.text(1) != child.data(1, Qt.ItemDataRole.UserRole):
                    track_names[key] = child.text(1)
        return track_selections, title_names, track_names, output_names

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 1 and item.parent() is None:
            if item.text(1) == item.data(1, Qt.ItemDataRole.UserRole):
                output_name = item.data(6, Qt.ItemDataRole.UserRole)
            else:
                try:
                    output_name = filename_from_title_name(item.text(1))
                except ValueError:
                    output_name = "(invalid title name)"
                    item.setToolTip(6, "Enter a non-empty title name to generate a filename.")
                else:
                    item.setToolTip(
                        6,
                        "The filename is derived from the title name; characters invalid in filenames are replaced with hyphens.",
                    )
            item.setText(6, str(output_name))
        self._update_actions()

    def _edit_name_on_click(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 1:
            self.title_tree.editItem(item, column)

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
        self.source_selector.set_enabled(not busy)
        self.output_edit.setEnabled(not busy)
        self.browse_button.setEnabled(not busy)
        self.title_tree.setEnabled(not busy)
        self.select_all_button.setEnabled(not busy and self._has_scan)
        self.select_none_button.setEnabled(not busy and self._has_scan)
        self.expand_all_button.setEnabled(not busy and self._has_scan)
        self.collapse_all_button.setEnabled(not busy and self._has_scan)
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
