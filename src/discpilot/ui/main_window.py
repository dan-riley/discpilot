"""Main review-and-rip window."""

import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QStandardPaths,
    Qt,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QCloseEvent,
    QGuiApplication,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from discpilot.analysis import DiscAnalysis
from discpilot.application.worker import CatalogWorker, EngineWorker, RipRequest
from discpilot.catalog.base import Release, SearchResult
from discpilot.catalog.cache import FileCache, default_cache_dir
from discpilot.catalog.thediscdb import TheDiscDbMatch
from discpilot.classify import (
    BEHIND_THE_SCENES,
    CLUTTER,
    DELETED_SCENES,
    DUPLICATE,
    EXTRA,
    FEATURETTES,
    INTERVIEWS,
    KEEP,
    MAIN_FEATURE,
    REVIEW,
    SCENES,
    SelectionPreferences,
    SHORTS,
    TRAILERS,
    TitleAssessment,
)
from discpilot.commentary import entries_for_title
from discpilot.decision_log import RipRow, RipTrackRow, append_record, build_rip_record, find_rip_record, log_path_for
from discpilot.discinfo import TitleFacts, TrackFacts
from discpilot.matcher import (
    DiscMatch,
    MatchCandidate,
    MatchSelection,
    SOURCE_DVDIGNORE,
    first_title,
    resolve_disc_format,
)
from discpilot.naming import (
    AudioNameOptions,
    DiscNaming,
    NameProposal,
    NamingStyle,
    WorkInfo,
    apply_grouping,
    audio_track_name,
    dedupe_output_names,
    propose_names,
    reformat_version_suffix,
    rename_proposal,
    sanitize_stem,
    separate_label,
    split_version_label,
)
from discpilot.paths import normalize_output_folder, portable_data_dir
from discpilot.review import EDITED, PROPOSED, ReviewSession
from discpilot.settings import (
    DEFAULT_OUTPUT_FOLDER,
    AppSettings,
    load_settings,
    save_settings,
)
from discpilot.sheet import identify_row_track, resolution_note
from discpilot.soundtrack import ListedTrack, listed_tracks, pair_audio_lines
from discpilot.track_selection import (
    auto_default_tracks, auto_forced_tracks, fallback_audio_language, select_default_tracks,
)
from discpilot.ui.settings_dialog import SettingsDialog
from discpilot.engine.adapter import (
    DiscDrive,
    EngineProgress,
    PROGRESS_ROW_FREE_SPACE,
    PROGRESS_ROW_OUTPUT_FILE,
    PROGRESS_ROW_OUTPUT_SIZE,
    PROGRESS_ROW_READ_RATE,
    PROGRESS_ROW_SOURCE,
    PROGRESS_ROW_SOURCE_FILE,
    PROGRESS_ROW_SOURCE_SIZE,
    ScannedTitle,
    ScannedTrack,
    filename_from_title_name,
)
from discpilot.ui.source_selector import SourceSelector
from discpilot.ui.icons import CHECKBOX_SIZE, kind_icon, paint_checkbox, rip_icon, rip_icon_size
from discpilot.ui.progress import ProgressTiming
from discpilot.ui.theme import log_font, row_colors, semantic_ink, verdict_tint


# Row codes the progress frame renders in a dedicated place. Anything else the engine sends falls
# back to a generic wrapped line under the current bar.
_KNOWN_PROGRESS_ROW_CODES = frozenset({
    PROGRESS_ROW_SOURCE, PROGRESS_ROW_SOURCE_FILE, PROGRESS_ROW_SOURCE_SIZE,
    PROGRESS_ROW_READ_RATE, PROGRESS_ROW_OUTPUT_FILE, PROGRESS_ROW_OUTPUT_SIZE,
    PROGRESS_ROW_FREE_SPACE,
})


class _ScrollSafeComboBox(QComboBox):
    """A combo the wheel must not spin: a scroll over it changes the value and re-renders under
    the cursor, so the wheel is ignored and the pane's scroll area takes it instead."""

    def wheelEvent(self, event) -> None:
        event.ignore()


class _NameEditor(QLineEdit):
    """The Name editor for track rows; spans columns 1-4 by re-applying its geometry after view is positioned."""

    def __init__(self, item: "QTreeWidgetItem", tree: "QTreeWidget", parent=None) -> None:
        super().__init__(parent)
        self._item = item
        self._tree = tree
        # The view initializes editors from the index's model data; re-apply the Name text
        # after the event loop settles so the framework's initialization cannot win.
        self.setText(item.text(1))
        QTimer.singleShot(0, lambda: self.setText(item.text(1)))

    def showEvent(self, event):
        """The view positions widget editors to the index's cell rect (column 1 only, ~150px).
        Re-apply the full Name band width once the event loop settles, and select the whole value
        so a keystroke replaces it rather than appending."""
        super().showEvent(event)
        QTimer.singleShot(0, self._apply_band_geometry)
        QTimer.singleShot(0, self.selectAll)

    def _apply_band_geometry(self) -> None:
        """Span the editor across the row's Name band: column 1's left edge to the row's right
        edge, matching where the Name paints."""
        row_rect = self._tree.visualItemRect(self._item)
        if not row_rect.isValid():
            return
        name_left = band_left(self._tree, row_rect)
        self.setGeometry(
            QRect(name_left, row_rect.y(), row_rect.right() - name_left, row_rect.height())
        )

    def focusOutEvent(self, event):
        self._commit()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._commit()
        super().keyPressEvent(event)

    def _commit(self) -> None:
        """Write the typed text to the item's Name. itemChanged still fires, so the details panel and
        rip plan follow the new Name."""
        if self.text() == self._item.text(1):
            return
        self._item.setText(1, self.text())


# Set the baseline for the first column
_DEFAULT_COLUMN0_WIDTH = 250
_DEFAULT_COLUMN1_WIDTH = 250

# The checkbox's inset from the cell's left edge. The caret paints in the indent column beside it;
# any inset left a gap between the two that read as one empty slot, so the checkbox sits flush.
_CHECKBOX_LEFT = 0

# The release combo's fixed width: wide enough for the longest mainstream release names to read
# almost in full, so the combo holds one width across discs and matches instead of resizing with
# its contents; longer names ellipsize in the closed combo and read in full in the drop-down.
_RELEASE_COMBO_WIDTH = 360

# Sentinel page_combo itemData for the TheDiscDB entry: picking it re-matches on the TheDiscDB
# pairing alone (no film page), so it carries a marker instead of a film_id.
_THEDISCDB_ITEM = "thediscdb"
# Sentinel page_combo itemData for the combined-match entry: the default matching that rolls the
# precision layer and the DVDCompare funnel together; picking it re-runs that matching.
_COMBINED_ITEM = "combined"


def _selection_from_record(record: Dict[str, Any]) -> MatchSelection:
    """The version pick a decision-log record carries, or the combined default: a record with no
    pick is one whose rip never left the default matching."""
    pick = record.get("pick")
    if not isinstance(pick, dict):
        return MatchSelection()
    year = pick.get("release_year")
    disc = pick.get("disc")
    return MatchSelection(
        page_id=pick.get("page_id"),
        release=pick.get("release") or None,
        release_year=year if isinstance(year, int) else None,
        disc=disc if isinstance(disc, int) else None,
        thediscdb=bool(pick.get("thediscdb")),
    )


def band_left(tree: "QTreeWidget", row_rect) -> int:
    """The x where the track rows' Name band starts: column 1's left edge in viewport space.
    Falls back to row left plus column 0's width before the header has been laid out."""
    header = tree.header()
    if header is not None and header.sectionPosition(1) >= 0:
        return header.sectionPosition(1)
    return row_rect.left() + _DEFAULT_COLUMN0_WIDTH


def _display_row(tree, item):
    """The item's position in the tree's flat visual order: the number of visible rows above it. The
    alternating shade follows this, so striping continues across expanded track groups instead of
    restarting when titles resume (the flat model row ignores hidden children)."""

    def visible_order():
        """Yield every visible item in display order, depth-first."""

        def walk(node):
            yield node
            if tree.isExpanded(tree.indexFromItem(node, 0)):
                for index in range(node.childCount()):
                    yield from walk(node.child(index))

        for index in range(tree.topLevelItemCount()):
            yield from walk(tree.topLevelItem(index))

    for position, candidate in enumerate(visible_order()):
        if candidate is item:
            return position
    return 0


class _ClickTracker(QObject):
    """Records mouse clicks on the title tree's viewport in viewport coordinates."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            try:
                pos = event.position()
            except AttributeError:
                pos = event.pos()
            self._window._last_click_pos = QPoint(int(pos.x()), int(pos.y()))
        return super().eventFilter(watched, event)


class _TitleTreeDelegate(QStyledItemDelegate):
    """One delegate for the title tree. The editable Name lives in column 0 on title rows and column 1
    on track rows. Column 0 cells paint themselves — background, checkbox, icon, text — so the
    mandatory video track's row can omit the checkbox entirely."""

    def __init__(self, tree: "QTreeWidget") -> None:
        super().__init__(tree)
        self._tree = tree
        # The palette is fixed at startup, so the derived row colors resolve once here.
        self._palette = tree.palette()
        self._rows = row_colors(self._palette)
        self._semantic = semantic_ink(self._palette)

    def setModelData(self, editor, model, index):
        # The _NameEditor writes the track's Name directly on commit; the framework's default path
        # would write the typed text to the label instead.
        if isinstance(editor, _NameEditor):
            return
        if isinstance(editor, QComboBox):
            # Write the combo's current text — typed or picked — to the row's Name through the same
            # direct path, so itemChanged fires and the review decision follows. The dropdown's
            # runtime suffix is a viewing aid; the saved name is the candidate's label alone.
            item = self._tree.itemFromIndex(index)
            if item is not None:
                item.setText(0, _candidate_label(editor.currentText()))
            return
        super().setModelData(editor, model, index)

    def createEditor(self, parent, option, index):
        item = self._tree.itemFromIndex(index)
        if item is None:
            return None
        if item.parent() is not None:
            # Track rows keep their Name in column 1; the default editor would bind to the composed
            # label in column 0, so a dedicated editor shows and writes the Name directly.
            editor = _NameEditor(item, self._tree, parent)
            editor.installEventFilter(self)
            return editor
        if index.column() != self._name_column(item):
            return None
        labels = item.data(0, _MATCH_LABELS_ROLE)
        if labels:
            # A title with several ranked match candidates gets them as the dropdown's choices,
            # best first; the field stays freely editable on top of them.
            editor = QComboBox(parent)
            editor.setEditable(True)
            editor.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            editor.addItems(labels)
            editor.setCurrentText(item.text(0))
            # The completer Qt attaches to editable combos completes inline and rewrites typed text
            # to a candidate; these filter a popup instead, so the field keeps what was typed.
            completer = QCompleter(editor)
            completer.setModel(editor.model())
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            editor.setCompleter(completer)
            # As on the plain Name editor: the whole value stands selected, so a keystroke replaces
            # it. The view's own editor initialization runs before the event loop settles, so the
            # selection lands last and cannot win.
            QTimer.singleShot(0, editor.lineEdit().selectAll)
        else:
            editor = super().createEditor(parent, option, index)
        if editor is not None:
            editor.installEventFilter(self)
            # QTreeWidget defaults the editor geometry to the item's widget position (column 0); place
            # it over this cell instead, or the Name editor appears shifted left of the painted text.
            cell_rect = self._tree.visualRect(index)
            if cell_rect.isValid():
                editor.setGeometry(
                    QRect(
                        cell_rect.x(),
                        cell_rect.y(),
                        max(cell_rect.width(), editor.width()),
                        cell_rect.height(),
                    )
                )
        return editor

    @staticmethod
    def _name_column(item: "QTreeWidgetItem") -> int:
        """The column holding the editable Name: column 0 on title rows, column 1 on track rows."""
        return 1 if item.parent() is not None else 0

    def eventFilter(self, watched, event):
        """Up/Down in the Name editor move between editable rows, like Tab."""
        if event.type() != QEvent.Type.KeyPress or event.key() not in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            return super().eventFilter(watched, event)
        if isinstance(watched, QComboBox):
            # In the combo editor Up/Down belongs to the dropdown's own list, not to row navigation.
            return super().eventFilter(watched, event)
        current = self._tree.currentItem()
        if current is None:
            return super().eventFilter(watched, event)
        neighbour = self._next_editable_item(current, event.key() == Qt.Key.Key_Down)
        if neighbour is None:
            return super().eventFilter(watched, event)
        # Commit the in-progress edit, then edit the neighbour's Name. closeEditor's hint enum is not
        # exposed by PySide6, but the current-item change below removes the old editor anyway.
        self._tree.commitData(watched)
        self._tree.setCurrentItem(neighbour, self._name_column(neighbour))
        self._tree.editItem(neighbour, self._name_column(neighbour))
        return True

    def _next_editable_item(self, item: "QTreeWidgetItem", down: bool) -> Optional["QTreeWidgetItem"]:
        """The next editable row below/above the given item among the tree's visible rows."""
        rows = self._visible_editable_rows()
        for position, row in enumerate(rows):
            if row is item:
                target = position + 1 if down else position - 1
                if 0 <= target < len(rows):
                    return rows[target]
        return None

    def _visible_editable_rows(self):
        """Every visible row with an editable Name, in display order."""
        result = []

        def walk(item, visible):
            editable = bool(item.flags() & Qt.ItemFlag.ItemIsEditable)
            if visible and editable:
                result.append(item)
            child_visible = visible and item.isExpanded()
            for index in range(item.childCount()):
                walk(item.child(index), child_visible)

        for index in range(self._tree.topLevelItemCount()):
            top = self._tree.topLevelItem(index)
            if top is not None:
                walk(top, True)
        return result

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        if index.column() == 0:
            hint.setWidth(max(hint.width(), 260))
        return hint

    def _name_cell_rect(self, item: "QTreeWidgetItem"):
        """The item's full row rect."""
        return self._tree.visualItemRect(item)

    def _name_hit_rect(self, item: "QTreeWidgetItem"):
        """The row region a click may hit to start editing the Name. Title rows: column 0 after the
        checkbox and icon, ending at column 0's right edge (columns 1-4 clicks only select).
        Track rows: the whole columns 1-4 Name band. Coordinates are in viewport space."""
        rect = self._name_cell_rect(item)
        if not rect.isValid():
            return QRect()
        if item.parent() is None:
            cell = self._tree.visualRect(self._tree.indexFromItem(item, 0))
            if cell.isValid():
                text_left = cell.left() + _CHECKBOX_LEFT + CHECKBOX_SIZE + 6
                return QRect(text_left, rect.top(), cell.right() - text_left, rect.height())
            return rect
        name_left = band_left(self._tree, rect)
        return QRect(name_left + 4, rect.top(), rect.right() - name_left - 4, rect.height())

    def _row_is_selected(self, item: "QTreeWidgetItem") -> bool:
        index = self._tree.indexFromItem(item, 0)
        if not index.isValid():
            return False
        # A child row counts as selected only while its parent branch is expanded; a top-level row has no
        # valid parent index and isRowSelected(row, invalid) still answers correctly for it.
        parent = index.parent()
        if parent.isValid() and not self._tree.isExpanded(parent):
            return False
        return bool(self._tree.selectionModel().isRowSelected(index.row(), parent))

    def _row_ink(self, item):
        """The row's background and text colors for the current state: base, or — on track rows — the
        alternating stripe, each tinted toward the row's keep/review verdict; selection overrides the
        tint. Title rows take no stripe: the verdict's checked and unchecked weights read apart on one
        background, and a light separator tells one title from the next. A selected row paints its
        text in the highlight's own text color. A title row the catalog named nothing paints its text
        dimmed, unless selected."""
        rows = self._rows
        if self._row_is_selected(item):
            return rows.selected, rows.selected_text
        text = self._dim_text(item)
        checked = item.checkState(0) == Qt.CheckState.Checked
        if item.parent() is None:
            background = rows.base
        else:
            # Alternate by flat display position, not the model row: the model row ignores hidden children,
            # so stripe parity would restart after an expanded track group instead of continuing across it.
            background = rows.alternate if _display_row(self._tree, item) % 2 == 1 else rows.base
        return verdict_tint(background, self._verdict_accent(item), checked), text

    def _dim_text(self, item):
        """The dimmed text color for a title row the catalog named nothing — no match, or a pairing
        that names no title — and the plain text color for every other row: identified titles and
        the rows beneath them read at full strength."""
        if item.parent() is None and item.data(0, _UNIDENTIFIED_ROLE):
            return self._semantic.dim_text
        return self._rows.text

    def _verdict_accent(self, item):
        """The classifier's keep green or review amber for a title row's verdict, or None when the
        row is a track row or carries no keep/review verdict. Check state does not gate it: the row
        keeps its verdict color after the user drops the check."""
        if item.parent() is not None:
            return None
        verdict = item.data(0, _VERDICT_ROLE)
        if verdict == KEEP:
            return self._semantic.keep
        if verdict == REVIEW:
            return self._semantic.review
        return None

    def _checkbox_accent(self, item):
        """The accent a checked title row's checkbox paints: the row's verdict color, so the check
        itself reads at a glance. None when the row is unchecked or carries no keep/review verdict."""
        if item.checkState(0) != Qt.CheckState.Checked:
            return None
        return self._verdict_accent(item)

    def _paint_row_background(self, painter, option, item, color):
        """Paint the row background over the cell the view is painting. The view clips each cell's
        paint to that cell's own rect, so each cell fills its own slice with the same color; filling
        the whole row rect from every cell would leak past the row's painted region."""
        rect = option.rect
        if rect.isNull() or not rect.isValid():
            rect = self._tree.visualItemRect(item)
        painter.fillRect(rect, color)

    def _paint_row_separator(self, painter, option, item):
        """A light line along a title row's bottom edge: the view clips each cell's paint to that
        cell's rect, so each cell draws its own stretch and together they form one line across the
        row. Track rows keep their stripe and take no line."""
        if item.parent() is not None:
            return
        rect = option.rect
        row_rect = self._tree.visualItemRect(item)
        if not rect.isValid() or not row_rect.isValid():
            return
        painter.fillRect(QRect(rect.left(), row_rect.bottom(), rect.width(), 1), self._rows.separator)

    def paint(self, painter, option, index):
        item = self._tree.itemFromIndex(index)
        if item is None:
            super().paint(painter, option, index)
            return
        background, text = self._row_ink(item)
        mandatory = bool(item.data(0, _MANDATORY_VIDEO_ROLE))
        if item.parent() is not None and index.column() != 0:
            # Track rows' columns 1-4: no per-column data; the row's Name (column-1 text) paints as ONE
            # continuous string starting at column 1's left edge. Every cell must draw the FULL string at
            # that same band anchor and let the view's per-cell clip show its slice; anchoring per-cell
            # would restart the string in every column and duplicate it.
            self._paint_row_background(painter, option, item, background)
            name = item.text(1)
            if not name:
                return
            row_rect = self._tree.visualItemRect(item)
            anchor = band_left(self._tree, row_rect)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.setPen(text)
            painter.setFont(option.font)
            painter.setClipRect(option.rect)
            painter.drawText(
                QRectF(anchor + 4, row_rect.top(), row_rect.right() - anchor - 4, row_rect.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                name,
            )
            painter.restore()
            return
        if item.parent() is not None:
            # Track rows' column 0: shared row background, then checkbox, kind icon, and composed label.
            self._paint_row_background(painter, option, item, background)
            rect = self._tree.visualRect(index)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.setPen(text)
            painter.setFont(option.font)
            checkbox_rect, text_left = self._paint_leading(painter, rect, item)
            label = item.text(0)
            painter.drawText(
                QRectF(text_left, rect.top(), rect.right() - text_left, rect.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            painter.restore()
            if not mandatory:
                paint_checkbox(
                    painter,
                    checkbox_rect,
                    item.checkState(0),
                    bool(item.flags() & Qt.ItemFlag.ItemIsEnabled),
                    self._palette,
                )
            return
        if index.column() != 0:
            # Title rows: columns 1-4 hold the source/chapters/duration/size texts; paint them in the
            # uniform text color on the shared row background.
            self._paint_row_background(painter, option, item, background)
            self._paint_row_separator(painter, option, item)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.setPen(text)
            painter.setFont(option.font)
            rect = self._tree.visualRect(index)
            painter.drawText(
                QRectF(rect.adjusted(4, 0, -4, 0)),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                item.text(index.column()),
            )
            painter.restore()
            return
        # Title rows' column 0: shared row background, then the cell's checkbox, icon, and Name. Never take
        # the rect from the style option: initStyleOption can hand back a null/zero rect (and a style that
        # blanks the text); visualRect is the view's own per-cell geometry and is always valid here.
        self._paint_row_background(painter, option, item, background)
        self._paint_row_separator(painter, option, item)
        rect = self._tree.visualRect(index)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        checkbox_rect, text_left = self._paint_leading(painter, rect, item)
        painter.setPen(text)
        painter.setFont(option.font)
        painter.drawText(
            QRectF(text_left, rect.top(), rect.right() - text_left, rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            item.text(0),
        )
        painter.restore()
        if not mandatory:
            paint_checkbox(
                painter,
                checkbox_rect,
                item.checkState(0),
                bool(item.flags() & Qt.ItemFlag.ItemIsEnabled),
                self._palette,
                accent=self._checkbox_accent(item),
            )

    @staticmethod
    def _paint_leading(painter: QPainter, rect: QRect, item: "QTreeWidgetItem"):
        """Paint a row's checkbox slot and kind icon; returns (checkbox_rect, text_left) for the caller's
        label/Name text. The caller owns painter save/restore."""
        checkbox_rect = QRectF(rect.left() + _CHECKBOX_LEFT, rect.center().y() - CHECKBOX_SIZE / 2,
                               CHECKBOX_SIZE, CHECKBOX_SIZE)
        text_left = checkbox_rect.right() + 6
        icon = item.icon(0)
        if not icon.isNull():
            icon_rect = QRect(int(text_left), int(rect.center().y()) - 8, 16, 16)
            icon.paint(painter, icon_rect)
            text_left = icon_rect.right() + 6
        return checkbox_rect, text_left


# Item-data roles for the details panel: tracks stash their (label, value)
# detail pairs and title rows stash their (field, value) facts on column 0.
_DETAILS_ROLE = Qt.ItemDataRole.UserRole + 2
# The mandatory (main) video track is always ripped; its row shows no checkbox
_MANDATORY_VIDEO_ROLE = Qt.ItemDataRole.UserRole + 3
# A title row's analysis rows — what the pipeline classified it as and what it would be named
_ANALYSIS_ROLE = Qt.ItemDataRole.UserRole + 5
# A title row's key into the review session — the analysis's own scan_local_key
_REVIEW_KEY_ROLE = Qt.ItemDataRole.UserRole + 6
# A title row's ranked match-candidate labels — the Name editor's dropdown when there are several
_MATCH_LABELS_ROLE = Qt.ItemDataRole.UserRole + 7
# A title row's selection verdict — keep or review — which tints its row and its checked checkbox
# so the two ways a title reads apart at a glance
_VERDICT_ROLE = Qt.ItemDataRole.UserRole + 8
# A title row the catalog named nothing for — no match, or a pairing that names no title: its text
# paints dimmed so identified titles read apart
_UNIDENTIFIED_ROLE = Qt.ItemDataRole.UserRole + 9
# A track row's kind — video, audio, subtitle — which the decision record carries beside its name
_TRACK_KIND_ROLE = Qt.ItemDataRole.UserRole + 10
# The track name DiscPilot last wrote on a row — a seeded derived name or a commentary label — so
# a settings re-apply can tell it from a name the user edited by hand and spare the edit
_TRACK_SEEDED_ROLE = Qt.ItemDataRole.UserRole + 11

# The categories the Classification editor offers, in reading order: the feature, the catalog's
# extras categories, then the classifier's own verdicts.
_CLASSIFICATION_CHOICES = (
    MAIN_FEATURE,
    BEHIND_THE_SCENES,
    DELETED_SCENES,
    FEATURETTES,
    INTERVIEWS,
    SCENES,
    SHORTS,
    TRAILERS,
    EXTRA,
    DUPLICATE,
    CLUTTER,
)

# Object names the details pane's rows carry, so tests and anything else reading the pane can tell
# a field label from its value or editor. The name heads the pane as a centred line without a label.
_DETAIL_FIELD_OBJECT = "detailField"
_DETAIL_VALUE_OBJECT = "detailValue"
_DETAIL_EDITOR_OBJECT = "detailEditor"
_DETAIL_NAME_OBJECT = "detailName"
# A track's MKV-flag checkbox in the pane's flags row.
_DETAIL_FLAG_OBJECT = "detailFlag"

# The MKV flags the pane's track checkboxes offer, in display order: the two DiscPilot exposes.
# Each write replaces the track's whole flag set, so a track stands at exactly these names.
_MKV_FLAG_NAMES = ("default", "forced")

# Fields standing on one line — the bold label beside a short value — while the longer fields keep
# the label over its wrapped value. The classification joins them with its combo on the label's line.
_COMPACT_FIELDS = frozenset(
    {"Duration", "Size", "Chapters", "Source", "Segments", "Recommendation", "Confidence", "Classification"}
)

# The pane's field order after the name heading: the scan's facts, the pipeline's verdict, and the
# names the rip will carry.
_PANE_FIELD_ORDER = (
    "Duration",
    "Size",
    "Chapters",
    "Source",
    "Segments",
    "Recommendation",
    "Confidence",
    "Classification",
    "Comment",
    "Matches",
    "Commentary",
    "Filename",
    "Output path",
)


def _format_runtime(seconds: int) -> str:
    """Seconds as a clock reading: m:ss, or h:mm:ss past an hour."""
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "{:d}:{:02d}:{:02d}".format(hours, minutes, secs)
    return "{:d}:{:02d}".format(minutes, secs)


def _candidate_display(candidate: MatchCandidate, style: NamingStyle, classification: str) -> str:
    """A candidate as the Name editor's dropdown shows it: its label named the way naming names
    it — a catalog label's trailing bracket in the style's version-label form, the "Trailers - "
    prefix for a trailer, the parent heading for a listed feature — with the matched feature's
    runtime when the catalog recorded one; candidates under one name are told apart by it."""
    label, _ = apply_grouping(
        reformat_version_suffix(style.tag_separator, candidate.label),
        candidate.parent_title, classification, style,
    )
    if candidate.runtime_seconds is None:
        return label
    return "{} ({:s})".format(label, _format_runtime(candidate.runtime_seconds))


# The runtime suffix _candidate_display appends to a candidate's label.
_DISPLAY_RUNTIME = re.compile(r" \(\d{1,2}:\d{2}(?::\d{2})?\)$")


def _candidate_label(display: str) -> str:
    """The candidate's label behind the dropdown's display form: the runtime tells candidates
    apart while viewing, but the name that gets saved is the label alone."""
    return _DISPLAY_RUNTIME.sub("", display)


def _candidate_labels(assessment: Optional[TitleAssessment], style: NamingStyle) -> Tuple[str, ...]:
    """The match candidates a title's Name editor offers as a dropdown, ranked best-first, or ()
    when there is no choice to offer: fewer than two distinct entries is no choice. Unnamed
    TheDiscDB pairings are never offered — a row identified by index alone names no content — and
    the details pane's match list skips them the same way. The entries carry the grouping the
    style asks for, so a pick saves the name naming would propose."""
    if assessment is None:
        return ()
    labels: List[str] = []
    for candidate in assessment.match_candidates:
        if not candidate.named:
            continue
        display = _candidate_display(candidate, style, assessment.classification)
        if display not in labels:
            labels.append(display)
    return tuple(labels) if len(labels) > 1 else ()


def _match_entries(assessment: TitleAssessment, release_name: Optional[str] = None) -> List[Tuple[str, str]]:
    """Every named catalog match for one title as (line, hover tip) pairs in the order the pipeline
    ranked them — the candidates the Name dropdown offers, listed together so an ambiguous title's
    options stand at once. The line carries the label and the catalog's runtime when it recorded one;
    the source stands in the hover tip instead, with the release a DVDCompare match came from
    appended when the analysis names one. Unnamed pairings are skipped as in the dropdown — a row
    identified by index alone names no content."""
    ordered: List[MatchCandidate] = []
    for candidate in assessment.match_candidates:
        if candidate.named and candidate not in ordered:
            ordered.append(candidate)
    entries: List[Tuple[str, str]] = []
    for candidate in ordered:
        line = "• {:s}".format(candidate.label)
        if candidate.runtime_seconds is not None:
            line += ", {:s}".format(_format_runtime(candidate.runtime_seconds))
        tip = candidate.source
        if candidate.source == SOURCE_DVDIGNORE and release_name:
            tip += " — {:s}".format(release_name)
        entries.append((line, tip))
    return entries


def _analysis_pairs(
    assessment: Optional[TitleAssessment], proposal: Optional[NameProposal]
) -> Tuple[Tuple[str, str], ...]:
    """What the analysis decided about one title, as details-pane rows: what it is, what DiscPilot
    recommends, every match it considered, and the file the rip will write. Read-only — choosing
    among these is the review panel's job."""
    pairs: List[Tuple[str, str]] = []
    if assessment is not None:
        pairs.append(("Classification", assessment.classification))
        pairs.append(("Recommendation", assessment.selection_recommendation))
        if assessment.confidence:
            pairs.append(("Confidence", assessment.confidence))
        entries = _match_entries(assessment)
        if entries:
            pairs.append(("Matches", "\n".join(line for line, _tip in entries)))
        if assessment.commentary:
            # The text alone: which track carries the commentary is the tree's business now — the
            # identified track carries its label as the track Name.
            pairs.append(("Commentary", assessment.commentary))
    if proposal is not None:
        if proposal.filename_stem:
            pairs.append(("Filename", proposal.filename_stem + ".mkv"))
    return tuple(pairs)


def _release_audio_pairs(
    match: Optional[DiscMatch], title: Optional[TitleFacts]
) -> Tuple[Tuple[str, str], ...]:
    """The chosen release's commentary entries as a pane row, scoped to the ripped disc: the
    section's entries plus the matched disc's own, never a sibling disc's — and scoped to the
    title they belong: an extra's timed entry states the extra's runtime and never rides the main
    feature's row as one of the film's commentaries. A commentary is an audio track of the main
    feature's title, not a separate disc title, so it rides the main feature's rows; the
    Soundtrack(s) section stays model data for the deconfliction, never a pane row."""
    if match is None or title is None:
        return ()
    sources = (
        match.release.commentaries if match.release is not None else (),
        match.disc.commentaries if match.disc is not None else (),
    )
    stated = tuple(feature for entries in sources for feature in entries if feature.title)
    commentaries = [feature.title for feature in entries_for_title(stated, title)]
    if not commentaries:
        return ()
    return (("Commentary", "; ".join(commentaries)),)


def _with_release_audio(
    pairs: Tuple[Tuple[str, str], ...], release_pairs: Tuple[Tuple[str, str], ...]
) -> Tuple[Tuple[str, str], ...]:
    """The title's own pane rows with the release's audio facts appended; a field both carry — a
    feature's own commentary note beside the release's commentary entries — joins them."""
    if not release_pairs:
        return pairs
    values = dict(pairs)
    for field, value in release_pairs:
        values[field] = "{}; {}".format(values[field], value) if field in values else value
    return tuple(values.items())


# The title row's tooltip base: the Name-writing note the indicator appends to.
_TITLE_NAME_TOOLTIP = "This name is written as the title metadata; DiscPilot also derives an output filename from it."


def _audio_indicator(title: TitleFacts, assessment: TitleAssessment) -> int:
    """The English audio track count that earns an extra title the indicator, 0 when it does not:
    two or more English audio tracks means a commentary candidate or duplicates worth a look. The
    main feature and the structural skips are out — features almost all carry several tracks, and
    duplicates and clutter take no selection defaults. A derived core is a copy of its parent
    track, not a track of its own, and does not count."""
    if assessment.classification in (MAIN_FEATURE, DUPLICATE, CLUTTER):
        return 0
    count = sum(
        1
        for track in title.audio_tracks
        if not track.derived and track.language.strip().casefold() == "english"
    )
    return count if count >= 2 else 0


def _seed_checked(assessment: TitleAssessment, seed: str) -> bool:
    """Whether a title arrives checked when the analysis lands, under the seed selection setting:
    the classifier's keeps always; the review titles the catalog named under "named" as well;
    every title under "all"; none under "none"."""
    if seed == "all":
        return True
    if seed == "none":
        return False
    if assessment.selection_recommendation == KEEP:
        return True
    match = assessment.selected_match
    return seed == "named" and match is not None and match.named


def _apply_audio_defaults(
    item: QTreeWidgetItem, assessment: TitleAssessment, title: TitleFacts,
    listed: Optional[Tuple[ListedTrack, ...]] = None, naming: Optional[AudioNameOptions] = None,
    rename_commentary: bool = True,
) -> None:
    """What the analysis leaves on a title's rows: the audio indicator (icon and tooltip) on the
    title row when an extra carries two or more English audio tracks; the track Names through
    `_apply_track_names`; and, on an indicated extra, the first audio track plus any identified
    commentary as the only checked audio, the rest being duplicate junk. The engine's name stays in
    the row's data, the baseline comparisons and tooltips read."""
    count = _audio_indicator(title, assessment)
    if count:
        item.setIcon(0, kind_icon("Audio"))
        item.setToolTip(
            0, "{} {:d} English audio tracks — expand to look further.".format(_TITLE_NAME_TOOLTIP, count)
        )
    else:
        item.setIcon(0, QIcon())
        item.setToolTip(0, _TITLE_NAME_TOOLTIP)
    _apply_track_names(item, title, assessment, listed, naming, rename_commentary)
    identified = {ident.track_number for ident in assessment.commentary_tracks if not ident.text}
    audio_rows: List[QTreeWidgetItem] = []
    for index in range(item.childCount()):
        child = item.child(index)
        if child is not None and str(child.data(0, _TRACK_KIND_ROLE) or "") == "Audio":
            audio_rows.append(child)
    for position, row in enumerate(audio_rows):
        number = row.data(0, Qt.ItemDataRole.UserRole + 1)
        if count:
            keep = position == 0 or number in identified
            row.setCheckState(0, Qt.CheckState.Checked if keep else Qt.CheckState.Unchecked)
            if not keep:
                # A derived stream separated from its parent track would make no sense in the rip.
                for descendant in _all_descendants(row):
                    descendant.setCheckState(0, Qt.CheckState.Unchecked)


def _apply_track_names(
    item: QTreeWidgetItem, title: TitleFacts, assessment: TitleAssessment,
    listed: Optional[Tuple[ListedTrack, ...]], naming: Optional[AudioNameOptions],
    rename_commentary: bool = True, keep_edits: bool = False,
) -> None:
    """The track Names under the Audio tab's settings: every row stands at the engine's name again
    first — a re-render under another analysis must not leave a previous identification's label on a
    track that lost it, and a fresh analysis stands at a fresh review session, so no edit of the
    rows survives to weigh against it — then the derived name lands and an identified commentary's
    label stands over it. Rows reach the derived cores nested under their parent track. A text
    commentary rides a subtitle row like an audio row's. `keep_edits` spares a row whose Name is
    neither the engine's nor the one DiscPilot last wrote on it: that is the user's edit, and a
    settings re-apply must not overwrite it."""
    labels = {
        ident.track_number: ident.label
        for ident in assessment.commentary_tracks
        if ident.label and rename_commentary
    }
    for descendant in _all_descendants(item):
        if descendant.data(0, Qt.ItemDataRole.UserRole + 1) is None or _track_name_spared(descendant, keep_edits):
            continue
        descendant.setText(1, str(descendant.data(0, Qt.ItemDataRole.UserRole + 4) or ""))
        descendant.setData(0, _TRACK_SEEDED_ROLE, "")
    # The page's lines pair to the title's tracks in order — the derived cores sit nested under
    # their parent, so every descendant counts as a row.
    identified_audio = {ident.track_number for ident in assessment.commentary_tracks if not ident.text}
    paired = pair_audio_lines(title.audio_tracks, listed or (), identified_audio)
    audio_rows: List[QTreeWidgetItem] = []
    subtitle_rows: List[QTreeWidgetItem] = []
    for descendant in _all_descendants(item):
        kind = str(descendant.data(0, _TRACK_KIND_ROLE) or "")
        if kind == "Audio":
            audio_rows.append(descendant)
        elif kind.casefold().startswith("subtitle"):
            subtitle_rows.append(descendant)
    facts_by_number = {track.number: track for track in title.audio_tracks}
    for row in audio_rows:
        number = row.data(0, Qt.ItemDataRole.UserRole + 1)
        # The derived name lands first: an identified commentary's label stands over it.
        if _track_name_spared(row, keep_edits):
            continue
        _seed_track_name(row, facts_by_number.get(number), paired.get(number), naming)
        if labels.get(number):
            row.setText(1, labels[number])
            row.setData(0, _TRACK_SEEDED_ROLE, labels[number])
    # The check states stand — the other subtitles are real subtitles.
    for row in subtitle_rows:
        number = row.data(0, Qt.ItemDataRole.UserRole + 1)
        if labels.get(number) and not _track_name_spared(row, keep_edits):
            row.setText(1, labels[number])
            row.setData(0, _TRACK_SEEDED_ROLE, labels[number])


def _track_name_spared(row: QTreeWidgetItem, keep_edits: bool) -> bool:
    """Whether a re-apply spares the row's Name as a hand edit: it is neither the engine's nor the
    one DiscPilot last wrote on the row."""
    if not keep_edits:
        return False
    baseline = str(row.data(0, Qt.ItemDataRole.UserRole + 4) or "")
    return row.text(1) not in (baseline, str(row.data(0, _TRACK_SEEDED_ROLE) or ""))


def _seed_track_name(
    row: QTreeWidgetItem, facts: Optional[TrackFacts], entry: Optional[ListedTrack],
    naming: Optional[AudioNameOptions],
) -> None:
    """The derived default name on one audio track, standing over whatever the engine labeled it —
    the engine fills every Name with a bare layout word ("Stereo", "Surround 5.1") that says
    nothing about the codec. The track's paired page line names the formats the engine's codec
    shorts do not — Atmos, DTS:X — and a description line gives the track its fixed name
    ("Descriptive Audio"); a track no line paired with takes the name its own facts give. A
    `naming` of None (renaming off) seeds nothing. A derived core (a DTS core inside a DTS-HD
    track) is out of the pairing and reads "DTS 5.1" beside its parent. The seeded name differs
    from the engine's, so the rip carries it like any edit."""
    if naming is None or facts is None:
        return
    engine_name = str(row.data(0, Qt.ItemDataRole.UserRole + 4) or "")
    formats = entry.formats if entry is not None else frozenset()
    descriptive = entry is not None and entry.descriptive
    name = audio_track_name(facts, formats, naming, descriptive)
    if name and name != engine_name:
        row.setText(1, name)
        row.setToolTip(1, name)
        row.setData(0, _TRACK_SEEDED_ROLE, name)


def _all_descendants(item: QTreeWidgetItem):
    """Every descendant of a tree item, depth-first (nested tracks count)."""
    for index in range(item.childCount()):
        child = item.child(index)
        if child is None:
            continue
        yield child
        yield from _all_descendants(child)


def _default_settings_path() -> Path:
    """The settings file: `data/settings.json` next to the executable in a portable build, the
    platform's per-user config directory with the app's own subdirectory otherwise."""
    portable = portable_data_dir()
    if portable is not None:
        return portable / "settings.json"
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericConfigLocation)
    return Path(base) / "DiscPilot" / "settings.json"


def _overwrite_message(existing: List[str]) -> str:
    """The overwrite confirmation: the count first (the full list could run long), then up to
    five filenames and a count of the rest."""
    shown = existing[:5]
    plural = "" if len(existing) == 1 else "s"
    lines = ["{:d} existing file{:s} will be overwritten:".format(len(existing), plural)]
    lines.extend("  {:s}".format(name) for name in shown)
    if len(existing) > len(shown):
        lines.append("  …and {:d} more".format(len(existing) - len(shown)))
    return "\n".join(lines) + "\n\nRip anyway?"


# The window's size when nothing was saved, or the saved geometry is not usable any more.
DEFAULT_WINDOW_SIZE = (1120, 760)

# The tree/details split when nothing was saved, and what the reset button stands it back at.
DEFAULT_TREE_SPLIT = (820, 300)


class MainWindow(QMainWindow):
    scan_requested = Signal(str)
    rip_requested = Signal(object)
    rematch_requested = Signal(object)
    search_requested = Signal(str)
    # The scan's titles hand to the catalog worker, which runs the analysis on them
    # (source, titles, the drive's disc label).
    catalog_analyze_requested = Signal(str, object, str)
    shutdown_requested = Signal()

    def __init__(self, auto_scan_drives: bool = True, settings_path: Optional[Path] = None) -> None:
        super().__init__()
        self.setWindowTitle("DiscPilot")
        self._settings_path = settings_path if settings_path is not None else _default_settings_path()
        self._settings = load_settings(self._settings_path)
        self._restore_window_geometry()
        self._busy = False
        # Which worker an operation runs on. The engine's (a scan's engine phase, a rip) and the
        # catalog's (the analysis, a re-match, a search) are independent: controls stand down
        # while either runs, but a catalog job runs beside an engine one — a rip included — and
        # the window stands down only once both are idle.
        self._engine_job = False
        self._catalog_job = False
        # The source the running scan reads: its titles hand to the catalog worker when they land
        # (`_handoff_scan`), and the analysis runs under it.
        self._scan_source = ""
        self._has_scan = False
        # The scan on screen, kept for re-seeding the track checks when the settings are saved:
        # each title's tracks by title number, and the check state every track row last stood at.
        self._scan_tracks: Dict[int, List[ScannedTrack]] = {}
        self._seeded_track_checks: Dict[Tuple[int, int], bool] = {}
        # The MKV flag names the user set per (title, track) pair in the pane's flags row, standing
        # over the scan's own flags; only edited tracks enter it, and the rip writes those alone.
        self._track_flag_edits: Dict[Tuple[int, int], Set[str]] = {}
        # The page-ordered audio fallback per title — the first language the release's Soundtrack(s)
        # section lists that the disc carries — and the titles wearing the no-audio warning.
        self._audio_fallbacks: Dict[int, str] = {}
        self._audio_warning_titles: Set[int] = set()
        # The forced-subtitles sheet's note per title — what the title row wears when the
        # sheet carries the title; rebuilt by each analysis, dropped with the scan.
        self._sheet_notes: Dict[int, str] = {}
        # The track numbers the sheet's rows resolved to per title: checked for the rip and
        # carrying the forced flag into it. Rebuilt by each analysis, dropped with the scan.
        self._sheet_flagged_tracks: Dict[int, Set[int]] = {}
        # The current scan's review decisions; a fresh session per analysis, None without one
        self._review: Optional[ReviewSession] = None
        # User corrections over the classifier's verdicts, keyed by scan_local_key: a classification
        # override and an explicit output filename. Both die with the scan that set them.
        self._classification_overrides: Dict[str, str] = {}
        self._filename_overrides: Dict[str, str] = {}
        # The current scan's analysis; the rip plan reads its proposals and library folder from here
        self._analysis: Optional[DiscAnalysis] = None
        # The naming the rows and the rip stand under: the analysis's proposals, or re-rendered ones
        # after the Movie field overrides the detected work title. `_naming_by_key` indexes it.
        self._naming: Optional[DiscNaming] = None
        self._naming_by_key: Dict[str, NameProposal] = {}
        self._classified_count = 0
        # True while _show_analysis writes proposed names into the rows: those writes are the
        # analysis speaking, not the user editing, so they record no decisions
        self._applying_analysis = False
        # True while the selection combos are populated programmatically, so the fill does not read
        # as the user picking a new page or release
        self._applying_selection = False
        # The pick the current analysis was re-matched on: the page combo stands at it. None — a
        # fresh scan — stands at the combined entry, the default matching.
        self._pick: Optional[MatchSelection] = None
        # Every computed version of the scan, keyed by the pick that produced it: the combined
        # match, the TheDiscDB view, each page and release bias run so far. Switching a version
        # combo onto a keyed version is a read of this memo, never engine work. A fresh scan or
        # search drops it — those versions belonged to the candidates that went with them.
        self._analyses: Dict[MatchSelection, DiscAnalysis] = {}
        # The pick a running re-match was started on: its analysis memoizes under it and shows,
        # unless the user moved on to another version while it ran. None — the scan's own analysis
        # or a search's — memoizes under the combined entry.
        self._running: Optional[MatchSelection] = None
        # A pick for a version never computed yet, made while another catalog job runs: the
        # catalog worker takes one job at a time, so the pick waits here and fires when the
        # running job finishes. The last pick stands. An engine operation — a rip — never holds
        # a pick: the re-match runs beside it.
        self._pending_rematch: Optional[MatchSelection] = None
        # A rip-state restore queued for a version never computed yet: the record to re-apply and
        # the pick its decisions belong under. The re-match lands and `_maybe_apply_restore` puts
        # the decisions on top; a switch to another version drops the queue.
        self._restore_record: Optional[Dict[str, Any]] = None
        self._restore_selection: Optional[MatchSelection] = None
        # True once the current scan's first analysis has offered the decision log's match, so the
        # offer is made per scan and never per version switch.
        self._rip_offer_done = False
        # The decision-log record matching the current scan's disc, cached for the Reload button's
        # enablement: found at the scan's first analysis, refreshed after each rip is logged so the
        # button lights up on it, and dropped with the scan.
        self._rip_record: Optional[Dict[str, Any]] = None
        # The query a manual search last took to the catalog: the Movie field doubles as the search
        # input, and a search that finds no work keeps its query in the field for a corrected
        # retry instead of the field falling back to the disc label. A fresh scan drops it.
        self._search_query: Optional[str] = None
        # The Movie field text the current naming was rendered under. The rip re-renders only when
        # the field stands somewhere else, so an uncommitted Movie edit still reaches the rip while
        # an unconditional re-render would not re-parse an edited main feature and drop a
        # label-less edit.
        self._rendered_movie: str = ""
        # The scan's TheDiscDB hit, outliving the analyses that ride under it: a pinned-page result
        # carries no precision of its own, but the dropdown's TheDiscDB entry stays the disc's hit.
        # A fresh scan clears it.
        self._precision: Optional[TheDiscDbMatch] = None
        self._close_requested = False
        self._allow_close = False
        self._auto_scan_drives = auto_scan_drives
        self._auto_scan_on_choose = False
        self._list_drives_in_flight = False
        self._suppress_progress = auto_scan_drives
        # Last click position in title-tree viewport coordinates; the click-to-edit hit test reads it
        self._last_click_pos = QPoint()
        self._build_ui()
        self._restore_splitter_state()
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
        self.output_edit = QLineEdit(normalize_output_folder(self._settings.output_folder) or DEFAULT_OUTPUT_FOLDER)
        output_row.addWidget(self.output_edit, 1)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self._browse_output)
        output_row.addWidget(self.browse_button)
        self.settings_button = QPushButton("Settings…")
        self.settings_button.clicked.connect(self._open_settings)
        output_row.addWidget(self.settings_button)
        # What the user types here is the setting; the rip gate still validates it at rip time.
        self.output_edit.editingFinished.connect(self._output_folder_edited)
        layout.addLayout(output_row)

        # The work's name over every title: the detected main-feature name, editable. Changing it
        # re-renders the library folder and every row still standing at its proposal. The combos
        # beside it are the manual movie/release/disc selection: the page combo appears whenever a
        # DVDCompare page or a TheDiscDB entry exists to compare against the combined match, and
        # picking one re-matches against it; the disc combo appears when the release holds more than
        # one disc, and picking a disc isolates the match to that disc's own listing. The field
        # doubles as a search input: the Search button at the row's end (or Enter in the field)
        # takes its text to the catalog afresh.
        movie_row = QHBoxLayout()
        movie_row.addWidget(QLabel("Movie"))
        self.movie_edit = QLineEdit()
        self.movie_edit.setPlaceholderText("Detected after scan")
        self.movie_edit.setToolTip(
            "The detected movie name; editing it renames the library folder and the main feature's "
            "proposed names. Pressing Enter searches the catalog for it (the Search button does the same)."
        )
        self.movie_edit.setEnabled(False)
        self.movie_edit.setMinimumWidth(180)
        self.movie_edit.editingFinished.connect(self._movie_name_edited)
        self.movie_edit.returnPressed.connect(self._search)
        movie_row.addWidget(self.movie_edit)
        self.page_combo = QComboBox()
        self.page_combo.setToolTip(
            "What the disc matches: the combined match (the default, rolling TheDiscDB and the "
            "DVDCompare funnel together), the TheDiscDB pairing alone, or a DVDCompare film page; "
            "pick another to re-match the disc against it."
        )
        # The row's stretch item: the page combo takes whatever width the window leaves, so the row
        # spans the window at any width and the title selection gets the room. The floor keeps a
        # long matched title from widening the row's minimum — and the window with it — while the
        # full title stays in the item and the tooltip.
        self.page_combo.setMinimumWidth(160)
        self.page_combo.currentIndexChanged.connect(self._page_chosen)
        self.page_combo.setVisible(False)
        movie_row.addWidget(self.page_combo, 1)
        self.release_combo = QComboBox()
        self.release_combo.setToolTip(
            "The release on the film page the titles paired against; pick another to re-match against it. "
            "Pressings sharing a release name carry their year to tell them apart."
        )
        self.release_combo.setFixedWidth(_RELEASE_COMBO_WIDTH)
        self.release_combo.currentIndexChanged.connect(self._release_chosen)
        self.release_combo.setVisible(False)
        movie_row.addWidget(self.release_combo)
        self.disc_combo = QComboBox()
        self.disc_combo.setToolTip(
            "The disc of this release the titles paired against; pick another to re-match isolated to "
            "that disc's own listing — no other disc's or release's runtimes or extras stand in for it."
        )
        self.disc_combo.currentIndexChanged.connect(self._disc_chosen)
        self.disc_combo.setVisible(False)
        movie_row.addWidget(self.disc_combo)
        # The combo's items stand at positions into this list: two pressings can share a name, and
        # the name alone cannot say which one the pick meant.
        self._release_options: Tuple[Release, ...] = ()
        # The manual search: the Movie field's text goes to DVDCompare as a fresh search, and the
        # disc re-matches against the results. The scan's titles ride along and a TheDiscDB hit the
        # scan found is reused as-is; a search with no hit re-runs the TheDiscDB lookup, so the
        # typed title can reach its title search. An empty field re-runs the default matching.
        self.search_button = QPushButton("Search")
        self.search_button.setToolTip(
            "Search the catalog for the Movie field's title and re-match the disc against the results. "
            "The scan's titles are reused and a TheDiscDB hit the scan found rides along — the disc is "
            "not rescanned. Pressing Enter in the Movie field searches too."
        )
        self.search_button.clicked.connect(self._search)
        movie_row.addWidget(self.search_button)
        layout.addLayout(movie_row)

        self.title_tree = QTreeWidget()
        # Source and output filename live in the Details panel, not the tree.
        self.title_tree.setColumnCount(5)
        self.title_tree.setHeaderLabels(["Name", "Track / detail", "Chapters", "Duration", "Size"])
        # Size stretches last so spare width never lands dead past the columns; column 0 keeps the
        # width set per scan below — a Stretch mode on it silently overrides setColumnWidth.
        self.title_tree.header().setStretchLastSection(True)
        # The delegate paints every row background itself with uniform colors; keep the tree's
        # alternating rows off so the style does not layer a second shade underneath.
        self.title_tree.setAlternatingRowColors(False)
        self._title_delegate = _TitleTreeDelegate(self.title_tree)
        self.title_tree.setItemDelegate(self._title_delegate)
        # Re-assert the checked state if a click still lands on the mandatory video row's indicator area.
        self.title_tree.itemClicked.connect(self._guard_mandatory_video)
        self.title_tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.title_tree.itemChanged.connect(self._item_changed)
        self.title_tree.itemClicked.connect(self._edit_name_on_click)
        self.title_tree.currentItemChanged.connect(self._update_details_panel)
        # Expanding a title also expands the audio tracks beneath it that carry children, so the
        # derived streams (DTS cores) show without a second click; subtitle rows stay collapsed —
        # their derived forced variants would clutter the tree.
        self.title_tree.itemExpanded.connect(self._cascade_title_expansion)
        # Record every click's viewport position so the click-to-edit hit test can tell a Name click from
        # a checkbox/blank click; the global cursor does not move for synthesized clicks.
        self.title_tree.viewport().installEventFilter(_ClickTracker(self))
        # The details panel shows everything about the selected title or track that does not fit in the
        # tree's one-line rows: a stacked inspector — the name centred, short fields on one line
        # with their label beside the value, long fields over it — so names and filenames wrap
        # within the pane instead of scrolling sideways. Classification and the filename carry
        # their editors inline.
        self.details_view = QScrollArea()
        self.details_view.setWidgetResizable(True)
        self.details_view.setFrameShape(QFrame.Shape.StyledPanel)
        self._details_content = QWidget()
        self._details_layout = QVBoxLayout(self._details_content)
        self._details_layout.setContentsMargins(10, 10, 10, 10)
        self._details_layout.setSpacing(3)
        self.details_view.setWidget(self._details_content)

        tree_splitter = QSplitter(Qt.Orientation.Horizontal)
        tree_splitter.addWidget(self.title_tree)
        tree_splitter.addWidget(self.details_view)
        tree_splitter.setStretchFactor(0, 3)
        tree_splitter.setStretchFactor(1, 1)
        tree_splitter.setCollapsible(0, False)
        tree_splitter.setSizes(list(DEFAULT_TREE_SPLIT))
        layout.addWidget(tree_splitter, 1)
        self._tree_splitter = tree_splitter

        action_row = QHBoxLayout()
        self.select_all_button = QPushButton("Select all")
        self.select_all_button.clicked.connect(lambda: self._set_all_selected(True))
        self.select_none_button = QPushButton("Select none")
        self.select_none_button.clicked.connect(lambda: self._set_all_selected(False))
        self.expand_all_button = QPushButton("Expand all")
        self.expand_all_button.clicked.connect(self.title_tree.expandAll)
        self.collapse_all_button = QPushButton("Collapse all")
        self.collapse_all_button.clicked.connect(self.title_tree.collapseAll)
        self.reload_button = QPushButton("Reload rip state")
        self.reload_button.setToolTip(
            "Restore the decisions from this disc's most recent rip in the decision log: the tree's "
            "checks and names, match resolutions, the Movie field, and the output folder."
        )
        self.reload_button.clicked.connect(self._reload_rip_state)
        action_row.addWidget(self.select_all_button)
        action_row.addWidget(self.select_none_button)
        action_row.addWidget(self.expand_all_button)
        action_row.addWidget(self.collapse_all_button)
        action_row.addWidget(self.reload_button)
        action_row.addStretch(1)
        # The selection tally lives beside the commit action: what would rip, counted as the checks move.
        self.selection_label = QLabel("")
        action_row.addWidget(self.selection_label)
        self.cancel_button = QPushButton("Cancel operation")
        self.cancel_button.clicked.connect(self._cancel_operation)
        self.rip_button = QPushButton("Rip selected")
        self.rip_button.clicked.connect(self._rip)
        # The commit action should read as one: a touch larger and bolder than the utility buttons.
        rip_font = QFont(self.rip_button.font())
        rip_font.setBold(True)
        rip_font.setPointSizeF(rip_font.pointSizeF() + 1)
        self.rip_button.setFont(rip_font)
        self.rip_button.setMinimumHeight(32)
        self.rip_button.setIcon(rip_icon())
        self.rip_button.setIconSize(rip_icon_size())
        action_row.addWidget(self.cancel_button)
        action_row.addWidget(self.rip_button)
        layout.addLayout(action_row)

        self.status_label = QLabel("Ready. Enter a MakeMKV source and scan.")
        # A long matched title or stage line wraps within the window instead of setting a minimum
        # width the window would grow to; the analysis summary stays readable at any width.
        self.status_label.setWordWrap(True)
        # The read rate rides at the right of the status line, above the elapsed-time labels.
        self._read_rate_label = QLabel("")
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_label, 1)
        status_row.addWidget(self._read_rate_label)
        layout.addLayout(status_row)
        # The stock progress frame: a name and an elapsed/ETA line above each of two bars — the
        # current title and the whole rip. Info rows fold into compact lines: the file pair and
        # the size pair under the current bar, the source disc and free space under the total bar.
        progress_box = QVBoxLayout()
        progress_box.setContentsMargins(0, 0, 0, 0)
        self._current_name_label = QLabel("")
        self._current_time_label = QLabel("")
        self._total_name_label = QLabel("")
        self._total_time_label = QLabel("")
        self.progress_bar = QProgressBar()
        self.total_bar = QProgressBar()
        current_row = QHBoxLayout()
        current_row.addWidget(self._current_name_label, 1)
        current_row.addWidget(self._current_time_label)
        progress_box.addLayout(current_row)
        progress_box.addWidget(self.progress_bar)
        self._file_line_label = self._info_line()
        self._size_line_label = self._info_line()
        self._extra_line_label = self._info_line()
        progress_box.addWidget(self._file_line_label)
        progress_box.addWidget(self._size_line_label)
        progress_box.addWidget(self._extra_line_label)
        total_row = QHBoxLayout()
        total_row.addWidget(self._total_name_label, 1)
        total_row.addWidget(self._total_time_label)
        progress_box.addLayout(total_row)
        progress_box.addWidget(self.total_bar)
        self._source_line_label = self._info_line()
        self._free_space_label = self._info_line()
        # Each half of the total line stretches, so the source reads at the left and the free
        # space hugs the right edge instead of both collapsing to their wrap widths.
        self._free_space_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        total_info_row = QHBoxLayout()
        total_info_row.addWidget(self._source_line_label, 1)
        total_info_row.addWidget(self._free_space_label, 1)
        progress_box.addLayout(total_info_row)
        layout.addLayout(progress_box)
        self._init_progress_bar()

        self.log_view = QPlainTextEdit()
        self.log_view.setFont(log_font(self.font()))
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("MakeMKV messages will appear here.")
        self.log_view.setMaximumBlockCount(2000)
        self.log_view.setMaximumHeight(180)
        layout.addWidget(self.log_view)
        self.setCentralWidget(root)
        # Only the heading's size/weight. The tree's selection color is the palette's Highlight role
        # (theme.py); a selection-background-color rule here would override it and paint the branch/caret
        # area a different shade than the delegate's row background.
        self.setStyleSheet("QLabel#appHeading { font-size: 24px; font-weight: 600; }")

    def _start_worker(self) -> None:
        self._thread = QThread(self)
        self._worker = EngineWorker()
        self._worker.moveToThread(self._thread)
        # The catalog worker: every catalog job — the analysis, a re-match, a search — runs here,
        # on its own thread, so a version pick never waits behind a rip the engine is running.
        self._catalog_thread = QThread(self)
        self._catalog_worker = CatalogWorker()
        self._catalog_worker.moveToThread(self._catalog_thread)
        # The naming preset and selection preferences analyses follow; _apply_settings keeps them current.
        self._catalog_worker.naming_style = self._settings.resolved_style()
        self._catalog_worker.preferences = self._settings.selection_preferences()
        self._catalog_worker.rename_commentary = self._settings.rename_commentary
        self._catalog_worker.use_forced_subs_sheet = self._settings.use_forced_subs_sheet
        self._worker.min_title_length = self._settings.min_title_length
        self.scan_requested.connect(self._worker.scan, Qt.ConnectionType.QueuedConnection)
        self.rip_requested.connect(self._worker.rip, Qt.ConnectionType.QueuedConnection)
        self.rematch_requested.connect(self._catalog_worker.rematch, Qt.ConnectionType.QueuedConnection)
        self.search_requested.connect(self._catalog_worker.search, Qt.ConnectionType.QueuedConnection)
        self.catalog_analyze_requested.connect(
            self._catalog_worker.analyze, Qt.ConnectionType.QueuedConnection
        )
        self.shutdown_requested.connect(self._worker.shutdown, Qt.ConnectionType.QueuedConnection)
        self._worker.drives_listed.connect(self._drives_listed)
        self._worker.scan_completed.connect(self._show_titles)
        self._worker.scan_completed.connect(self._handoff_scan)
        self._catalog_worker.analysis_completed.connect(self._show_analysis)
        self._catalog_worker.version_ready.connect(self._memoize_version)
        self._worker.rip_completed.connect(self._rip_succeeded)
        self._worker.operation_failed.connect(self._operation_failed)
        self._catalog_worker.operation_failed.connect(self._operation_failed)
        self._worker.operation_finished.connect(self._engine_finished)
        self._catalog_worker.operation_finished.connect(self._catalog_finished)
        self._worker.message_received.connect(self._append_message)
        self._catalog_worker.message_received.connect(self._append_message)
        self._worker.progress_changed.connect(self._show_progress)
        self._catalog_worker.analysis_progress.connect(self._analysis_stage)
        self._worker.shutdown_complete.connect(self._thread.quit)
        self._thread.finished.connect(self._thread_stopped)
        self._thread.start()
        if self._auto_scan_drives:
            self._list_drives()

    def _ensure_catalog_thread(self) -> None:
        """The catalog thread starts with its first job: a session that never matches — or a test
        that never lets a job reach the worker — never pays for a second thread."""
        if not self._catalog_thread.isRunning():
            self._catalog_thread.start()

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
            self.status_label.setText("No disc drives detected; use Browse to open an ISO or file.")
        if self._busy:
            return
        # Scan when the user picked a source while the drive scan was running, or when set_drives()
        # selected the default disc for them.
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
        """A drive or file was picked through Browse: scan it right away. While the startup drive scan is
        still running its result would call set_drives() and possibly re-select the default disc, so the
        scan is deferred until that result arrives (see _drives_listed)."""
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
        self._scan_source = source
        self.title_tree.clear()
        self._has_scan = False
        self._scan_tracks = {}
        self._seeded_track_checks = {}
        self._track_flag_edits = {}
        self._audio_fallbacks = {}
        self._audio_warning_titles = set()
        self._sheet_notes = {}
        self._sheet_flagged_tracks = {}
        # Decisions attach to one scan: a new scan starts a new session, dropping the old verdicts.
        self._review = None
        self._analysis = None
        # So does a queued rip-state restore and the log's offer for the scan it was raised on.
        self._restore_record = None
        self._restore_selection = None
        self._rip_offer_done = False
        self._rip_record = None
        # The TheDiscDB hit attaches to one scan too: the next scan looks the layer up anew.
        self._precision = None
        # The memoized versions belong to this scan's candidates: a new scan starts a new set.
        self._analyses.clear()
        # A fresh scan drops any manual search's pending query: the field stands at the new
        # analysis's detection, not at what an old search typed.
        self._search_query = None
        self._set_naming(None)
        self.movie_edit.clear()
        self._rendered_movie = ""
        self.movie_edit.setEnabled(False)
        self._clear_selection_combos()
        self._suppress_progress = False
        self._reset_progress()
        self.status_label.setText("Scanning {}…".format(source))
        self._engine_job = True
        self._set_busy(True)
        self.scan_requested.emit(source)

    @Slot(object, str)
    def _handoff_scan(self, titles: List[ScannedTitle], disc_label: str) -> None:
        """The engine's scan is over and its titles hand to the catalog worker, which runs the
        analysis: one visible operation across two workers. The engine's own operation_finished
        lands against this catalog job, so the window stays busy over the handoff. The scan also
        carries the volume label it reported for the disc — the analysis runs under it."""
        self._catalog_job = True
        self._ensure_catalog_thread()
        self.catalog_analyze_requested.emit(self._scan_source, titles, disc_label)

    @Slot()
    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose output folder", self.output_edit.text()
        )
        if folder:
            self.output_edit.setText(folder)

    @Slot()
    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._settings, self)
        dialog.window_reset_requested.connect(self._reset_window_size)
        dialog.cache_clear_requested.connect(self._clear_catalog_cache)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_settings(dialog.settings())

    @Slot()
    def _output_folder_edited(self) -> None:
        """Persist the folder the user typed in the output row, like any other settings change."""
        folder = self.output_edit.text().strip()
        if folder and folder != self._settings.output_folder:
            self._apply_settings(replace(self._settings, output_folder=folder))

    def _apply_settings(self, settings: AppSettings) -> None:
        """Adopt and persist new settings. A naming change reaches the scan on screen at once: the
        folder, the proposed names and the rip stand under the new style; a scan under way picks
        the new style up when it lands."""
        previous = self._settings.resolved_style()
        # The folder is normalized here so the field, the saved settings and the rip all stand
        # at one separator style, whatever text reached the setting from. The window's layout is
        # no dialog value: the dialog hands back the layout it opened under, and the live one —
        # possibly just reset — stands.
        settings = replace(
            settings,
            output_folder=normalize_output_folder(settings.output_folder),
            window_geometry=self._settings.window_geometry,
            splitter_state=self._settings.splitter_state,
        )
        self._settings = settings
        try:
            save_settings(self._settings_path, settings)
        except OSError as error:
            self._append_message("Could not save settings: {:s}".format(str(error)))
        if settings.output_folder and settings.output_folder != self.output_edit.text().strip():
            self.output_edit.setText(settings.output_folder)
        self._catalog_worker.naming_style = settings.resolved_style()
        self._catalog_worker.preferences = settings.selection_preferences()
        self._catalog_worker.rename_commentary = settings.rename_commentary
        self._catalog_worker.use_forced_subs_sheet = settings.use_forced_subs_sheet
        self._worker.min_title_length = settings.min_title_length
        if settings.resolved_style() != previous:
            self._rerender_naming()
        # The Audio tab shapes the track Names on screen: re-seed them under the new values.
        self._reapply_track_names()
        # The Selection tab shapes the track checks on screen too: re-seed them the same way.
        self._reapply_track_selection()

    @Slot()
    def _rip(self) -> None:
        # A Movie-field edit may not have fired editingFinished yet (a click on this button need
        # not move focus first); re-render so the rip stands under what the field shows — but only
        # when the field stands somewhere the naming has not been rendered under yet. An
        # unconditional re-render re-parses an edited main feature around the unchanged title and
        # drops a label-less edit the user made after the analysis landed.
        if self.movie_edit.text().strip() != self._rendered_movie:
            self._movie_name_edited()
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
            (
                track_selections,
                title_names,
                track_names,
                output_names,
                title_folders,
                track_flags,
            ) = self._rip_edits(selected)
        except ValueError as error:
            QMessageBox.warning(self, "Invalid title name", str(error))
            return
        output_names = self._dedupe_grouped(output_names, title_folders)
        existing = self._existing_destinations(selected, output_names, title_folders, folder)
        if existing:
            answer = QMessageBox.question(
                self,
                "Overwrite files?",
                _overwrite_message(existing),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._log_rip_decision(str(folder), output_names, title_folders, selected)
        self._reset_progress()
        self.status_label.setText("Ripping {} selected title(s)…".format(len(selected)))
        self._engine_job = True
        self._set_busy(True)
        self.rip_requested.emit(
            RipRequest(
                title_numbers=selected,
                output_folder=str(folder),
                track_selections=track_selections,
                title_names=title_names,
                track_names=track_names,
                output_names=output_names,
                title_folders=title_folders,
                track_flags=track_flags,
            )
        )

    def _log_rip_decision(
        self,
        output_folder: str,
        output_names: Dict[int, str],
        title_folders: Dict[int, str],
        selected: List[int],
    ) -> None:
        """Append this rip's decision record — the pipeline's proposals against what the user
        finally chose. A failure is reported on the message log and never sinks the rip."""
        rows: List[RipRow] = []
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            number = int(item.data(0, Qt.ItemDataRole.UserRole))
            rows.append(
                RipRow(
                    number=number,
                    scan_local_key=item.data(0, _REVIEW_KEY_ROLE) or None,
                    final_name=item.text(0),
                    kept=number in selected,
                    filename=output_names.get(number),
                    folder=title_folders.get(number),
                    tracks=self._track_rows(item),
                )
            )
        record = build_rip_record(
            rows,
            analysis=self._analysis,
            naming=self._naming,
            review=self._review,
            pick=self._pick,
            precision=self._precision,
            movie_override=self._movie_override(),
            output_folder=output_folder,
            settings=self._settings,
            classification_overrides=self._classification_overrides,
        )
        path = log_path_for(self._settings_path)
        if not append_record(path, record):
            self._append_message("Decision log: could not write {}".format(path))
            return
        # The rip just gave the log a record for this disc: the Reload button lights up on it.
        if self._analysis is not None:
            self._rip_record = self._find_rip_record(self._analysis)
        self._update_actions()

    def _track_rows(self, item: QTreeWidgetItem) -> Tuple[RipTrackRow, ...]:
        """One title's track rows as the tree stands: the engine's track name against the tree's,
        and each track's check — the state the rip carries and the record reads back."""
        rows: List[RipTrackRow] = []
        for child in _all_descendants(item):
            track_number = child.data(0, Qt.ItemDataRole.UserRole + 1)
            if track_number is None:
                continue
            rows.append(
                RipTrackRow(
                    number=int(track_number),
                    kind=str(child.data(0, _TRACK_KIND_ROLE) or ""),
                    original_name=str(child.data(0, Qt.ItemDataRole.UserRole + 4) or ""),
                    final_name=child.text(1),
                    kept=child.checkState(0) == Qt.CheckState.Checked,
                )
            )
        return tuple(rows)

    def _movie_override(self) -> Optional[str]:
        """The Movie field's text when the user renamed the work away from what the analysis
        detected — the field standing at its seeded text is not an override."""
        field = self.movie_edit.text().strip()
        if not field:
            return None
        analysis = self._analysis
        seeded = ""
        if analysis is not None:
            work = analysis.work
            seeded = (work.title if work is not None and work.title else "") or analysis.facts.disc_label
        return field if field != seeded else None

    @Slot()
    def _reload_rip_state(self) -> None:
        """Restore the decisions from this disc's most recent rip in the decision log — the tree's
        checks and names, any match resolutions, the Movie field, and the output folder. The rip's
        version comes back with them: a pick already memoized switches at once, one never computed
        re-matches on the catalog worker and the decisions ride under that analysis. A running rip
        does not hold it — the rip's decisions are committed at its gate, and what a restore
        rewrites is the screen and the next rip."""
        if self._analysis is None:
            return
        # The scan's cached record stands; a re-search covers a log that grew without this window's
        # knowledge.
        record = self._rip_record if self._rip_record is not None else self._find_rip_record(self._analysis)
        if record is None:
            self._append_message("Reload rip state: no rip in the decision log matches this disc.")
            return
        selection = _selection_from_record(record)
        self._restore_record = record
        self._restore_selection = selection
        self._select_version(selection)

    def _maybe_apply_restore(self, selection: MatchSelection) -> None:
        """Apply the queued rip-state restore once the analysis it was queued for is on screen —
        a version never computed yet re-matches first, and a switch to another version drops it."""
        record = self._restore_record
        if record is None or selection != self._restore_selection:
            return
        self._restore_record = None
        self._restore_selection = None
        self._apply_rip_state(record)

    def _apply_rip_state(self, record: Dict[str, Any]) -> None:
        """Re-apply one log record's decisions to the analysis now on screen: the classification
        corrections first — they re-render the naming under the user's verdicts — then the Movie
        field and the output folder, and the rows' decisions land on top of both. Record rows pair
        to the tree by title content, not by MakeMKV number, which is not a durable identity: a
        different min-length setting renumbers the scan's titles. A rip title with no counterpart
        here is skipped, and the message notes it."""
        review = self._review
        if review is None or self._analysis is None:
            return
        record_rows = [row for row in record.get("titles") or [] if isinstance(row, dict)]
        pairs = self._pair_record_rows(record_rows)
        corrected = False
        for item, row in pairs:
            key = item.data(0, _REVIEW_KEY_ROLE)
            final = row.get("final_classification") if key is not None else None
            assessment = self._assessment_for(key) if key is not None else None
            # The record stands the user's verdict beside the classifier's; the correction stands
            # only where it differs — re-picking the classifier's own category drops the override.
            if isinstance(final, str) and assessment is not None and final != assessment.classification:
                self._classification_overrides[key] = final
                corrected = True
        override = record.get("movie_override")
        if isinstance(override, str) and override.strip():
            self.movie_edit.setText(override.strip())
            self._movie_name_edited()
        elif corrected:
            self._rerender_naming()
        folder = record.get("output_folder")
        if isinstance(folder, str) and folder:
            self.output_edit.setText(folder)
        for item, row in pairs:
            key = item.data(0, _REVIEW_KEY_ROLE)
            if key is not None:
                self._apply_row_decision(review, item, key, row)
        restored = len(pairs)
        self._update_analysis_status()
        self._update_details_panel(self.title_tree.currentItem(), None)
        missing = len(record_rows) - restored
        if missing > 0:
            self._append_message(
                "Reload rip state: restored {:d} of the rip's {:d} title(s) — {:d} had no counterpart "
                "in this scan, which reports a different number of titles.".format(
                    restored, len(record_rows), missing
                )
            )
        else:
            self._append_message("Reload rip state: restored {:d} title(s) from the log.".format(restored))

    def _pair_record_rows(
        self, record_rows: List[Dict[str, Any]]
    ) -> List[Tuple[QTreeWidgetItem, Dict[str, Any]]]:
        """Pair the tree's title rows to the record's rows by title content — original name,
        duration, and size — rather than by MakeMKV number, which shifts when the min-length
        setting changes which titles a scan reports. Duplicate content pairs in tree order; a row
        on either side without a counterpart stays unpaired."""
        if self._analysis is None:
            return []
        facts_by_number = {title.make_mkv_number: title for title in self._analysis.facts.titles}
        available: Dict[Tuple[str, Optional[int], Optional[int]], List[Dict[str, Any]]] = {}
        for row in record_rows:
            name = row.get("original_name")
            if not isinstance(name, str):
                continue
            duration = row.get("duration_seconds")
            size = row.get("size_bytes")
            key = (name, duration if isinstance(duration, int) else None, size if isinstance(size, int) else None)
            available.setdefault(key, []).append(row)
        pairs: List[Tuple[QTreeWidgetItem, Dict[str, Any]]] = []
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            facts = facts_by_number.get(int(item.data(0, Qt.ItemDataRole.UserRole)))
            if facts is None:
                continue
            queue = available.get((facts.original_name, facts.duration_seconds, facts.size_bytes))
            if not queue:
                continue
            pairs.append((item, queue.pop(0)))
        return pairs

    def _apply_row_decision(
        self, review: ReviewSession, item: QTreeWidgetItem, key: str, row: Dict[str, Any]
    ) -> None:
        """One title's restored decisions. The name goes in first — the tree's own edit path derives
        the review decision from it, renames among them — then any match resolution the record
        carries, then the check state last, so a rename's keep-intent check cannot stand over what
        the rip dropped."""
        final_name = row.get("final_name")
        if isinstance(final_name, str) and final_name.strip() and item.text(0) != final_name:
            item.setText(0, final_name)
        resolved = row.get("resolved_match")
        if isinstance(resolved, dict):
            # The record carries the resolution as the candidate in full; matching goes by its label.
            resolved = resolved.get("label")
        if isinstance(resolved, str) and resolved:
            self._resolve_match_by_label(review, key, resolved)
        tracks = row.get("tracks")
        if isinstance(tracks, list):
            self._apply_track_rows(item, tracks)
        state = Qt.CheckState.Checked if row.get("kept") else Qt.CheckState.Unchecked
        if item.checkState(0) != state:
            item.setCheckState(0, state)

    def _apply_track_rows(self, title_item: QTreeWidgetItem, tracks: List[Any]) -> None:
        """One title's restored track rows: the name edit in column 1 and the check state, matched
        by the engine's track number within the title — stable across scans for one disc, unlike
        the title number. A track the current scan does not carry is skipped, and the mandatory
        video track's fixed check stands."""
        by_number: Dict[int, Dict[str, Any]] = {}
        for track in tracks:
            if isinstance(track, dict) and isinstance(track.get("number"), int):
                by_number[int(track["number"])] = track
        for descendant in _all_descendants(title_item):
            number = descendant.data(0, Qt.ItemDataRole.UserRole + 1)
            if not isinstance(number, int):
                continue
            track = by_number.get(int(number))
            if track is None:
                continue
            name = track.get("final_name")
            if isinstance(name, str) and descendant.text(1) != name:
                descendant.setText(1, name)
                descendant.setToolTip(1, name)
            if descendant.data(0, _MANDATORY_VIDEO_ROLE):
                continue
            kept = track.get("kept")
            if isinstance(kept, bool):
                state = Qt.CheckState.Checked if kept else Qt.CheckState.Unchecked
                if descendant.checkState(0) != state:
                    descendant.setCheckState(0, state)

    def _resolve_match_by_label(self, review: ReviewSession, key: str, label: str) -> None:
        """Resolve a title's ambiguous match to the candidate the record named, by the same forms
        the Name field stands for a candidate (`_record_name_decision` matches these too). A
        candidate the current analysis no longer offers leaves the title undecided."""
        style = self._naming.style if self._naming is not None else self._settings.resolved_style()
        assessment = self._assessment_for(key)
        classification = assessment.classification if assessment is not None else ""
        for candidate in review.match_candidates(key):
            display = _candidate_display(candidate, style, classification)
            if label in (candidate.label, _candidate_label(display), display):
                review.resolve_match(key, candidate)
                return

    @Slot()
    def _cancel_operation(self) -> None:
        self._worker.request_cancel()
        self.status_label.setText("Cancellation requested…")
        self.cancel_button.setEnabled(False)

    @Slot(object)
    def _show_titles(self, titles: List[ScannedTitle]) -> None:
        self.title_tree.clear()
        # A fresh scan drops the previous scan's corrections with its rows.
        self._classification_overrides = {}
        self._filename_overrides = {}
        self._scan_tracks = {}
        self._seeded_track_checks = {}
        self._track_flag_edits = {}
        self._audio_fallbacks = {}
        self._audio_warning_titles = set()
        self._sheet_notes = {}
        self._sheet_flagged_tracks = {}
        selection = self._settings.track_selection()
        for title in titles:
            item = QTreeWidgetItem(
                [
                    title.name,
                    title.source,
                    title.chapters,
                    title.duration,
                    title.size,
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, title.number)
            item.setData(0, Qt.ItemDataRole.UserRole + 4, title.name)
            item.setData(4, Qt.ItemDataRole.UserRole, title.size)
            item.setData(
                0,
                _DETAILS_ROLE,
                (
                    ("Duration", title.duration),
                    ("Size", title.size),
                    ("Chapters", title.chapters),
                    ("Source", title.source),
                    # A segment map is comma-joined with no spaces; as one token it cannot wrap and
                    # drags a scrollbar across the pane, so the display joins with ", " instead.
                    ("Segments", ", ".join(part.strip() for part in title.segment_map.split(",") if part.strip())),
                    ("Comment", title.comment),
                    ("Output path", title.output_name),
                ),
            )
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(0, Qt.CheckState.Checked if title.selected else Qt.CheckState.Unchecked)
            item.setToolTip(0, _TITLE_NAME_TOOLTIP)
            # Track rows nest like the stock GUI: a derived stream (a DTS core inside a DTS-HD track, for
            # example) becomes a child of its parent track instead of a sibling.
            track_items: Dict[int, QTreeWidgetItem] = {}
            seen_video = False
            # The seed: the "default" choices defer to the engine's own selection, the rest
            # DiscPilot computes; the rip sends every checkbox explicitly anyway.
            preselected = select_default_tracks(title.tracks, selection)
            self._scan_tracks[title.number] = list(title.tracks)
            for position, track in enumerate(title.tracks):
                track_item = QTreeWidgetItem(
                    [
                        track.label
                        or "{} track {}".format(track.kind or "Track", track.number + 1),
                        track.name,
                        "",
                        "",
                        "",
                    ]
                )
                # The track's columns 2-4 stay empty; the delegate paints the Name across them.
                track_item.setToolTip(1, track.name)
                track_item.setData(0, Qt.ItemDataRole.UserRole, title.number)
                track_item.setData(0, Qt.ItemDataRole.UserRole + 1, track.number)
                track_item.setData(0, Qt.ItemDataRole.UserRole + 4, track.name)
                track_item.setData(0, _TRACK_KIND_ROLE, track.kind)
                track_item.setData(0, _DETAILS_ROLE, track.details)
                if track.kind:
                    track_item.setIcon(0, kind_icon(track.kind))
                    track_item.setToolTip(0, track.type or track.kind)
                track_item.setFlags(
                    track_item.flags()
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEditable
                )
                # MakeMKV will not rip without a video track, so the first video track's checkbox is
                # fixed checked; secondary video tracks (3D, for example) keep the normal toggle.
                is_primary_video = track.kind == "Video" and not seen_video
                if track.kind == "Video":
                    seen_video = True
                if is_primary_video:
                    track_item.setData(0, _MANDATORY_VIDEO_ROLE, True)
                    # No checkbox at all: the track is always in the rip. The delegate paints the row's
                    # text in a fixed color so it never reads as disabled/blanked by the style.
                    track_item.setToolTip(
                        0,
                        (track_item.toolTip(0) + " — " if track_item.toolTip(0) else "")
                        + "The main video track is always included.",
                    )
                    track_item.setFlags(track_item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                track_item.setCheckState(
                    0,
                    Qt.CheckState.Checked if track.number in preselected else Qt.CheckState.Unchecked,
                )
                self._seeded_track_checks[(title.number, track.number)] = track.number in preselected
                parent = track_items.get(track.parent) if track.parent is not None else None
                if parent is not None:
                    parent.addChild(track_item)
                else:
                    item.addChild(track_item)
                track_items[position] = track_item
            self.title_tree.addTopLevelItem(item)
            # Titles always start collapsed on every scan (one row per title, like the stock GUI);
            # expansion is never remembered across rescans, and nested tracks start collapsed too —
            # the user expands them to see the nesting.
            item.setExpanded(False)
        # Column 0 holds the title Name / track label and column 1 the detail band the track Names
        # paint across; the two match in width. Chapters/Duration/Size hold short values, sized
        # tightly to their headers, and Size stretches last.
        self.title_tree.setColumnWidth(0, _DEFAULT_COLUMN0_WIDTH)
        self.title_tree.setColumnWidth(1, _DEFAULT_COLUMN1_WIDTH)
        self.title_tree.setColumnWidth(2, 78)
        self.title_tree.setColumnWidth(3, 92)
        if self.title_tree.topLevelItemCount():
            first_item = self.title_tree.topLevelItem(0)
            if first_item is not None:
                self.title_tree.setCurrentItem(first_item, 0)
                self.title_tree.setFocus(Qt.FocusReason.OtherFocusReason)
        self._has_scan = True
        self.status_label.setText(
            "Scan complete. {} title(s) found; review selection before ripping.".format(len(titles))
        )
        self._update_actions()

    @Slot(object)
    def _show_analysis(self, analysis: DiscAnalysis) -> None:
        """The pipeline's analysis has landed: it memoizes under the version it was run on, and
        shows unless the user picked another version while it ran — then it stands memoized for a
        later switch and the screen keeps what it reads."""
        key = self._running if self._running is not None else MatchSelection()
        self._running = None
        self._analyses[key] = analysis
        if self._pick is not None and self._pick != key:
            return
        self._render_analysis(analysis)
        self._maybe_apply_restore(key)

    @Slot(object, object)
    def _memoize_version(self, selection: MatchSelection, analysis: DiscAnalysis) -> None:
        """A version the worker precomputed so a switch to it is a read: memoized, never shown —
        the screen stays at the version the user is reading."""
        self._analyses[selection] = analysis

    def _render_analysis(self, analysis: DiscAnalysis) -> None:
        """Put the pipeline's verdict on each title: its classification and proposal in the details
        pane, and the proposed name into the row's Name field.

        The Name field is the review surface: the proposal stands there by default and what is visible
        is what rips, until the user edits it — every edit records a decision in the review session.
        The Movie field above the tree seeds the detected work title; editing it re-renders the
        folder and the rows the naming governs (`_movie_name_edited`).
        The row's check state follows the seed selection setting: by default only the classifier's keep
        arrives checked — review titles wait unchecked for the user's own decision, their row tint already
        making the verdict visible. Titles
        are matched by their MakeMKV number, which is what the rows carry; the analysis keys its
        titles by a scan id of its own that the pane never sees. A rescan rebuilds the rows and so
        drops the old analysis with them. The rows' audio follows the commentary identification:
        the identified track carries its label as the track Name, and an extra with two or more
        English audio tracks arrives with the indicator and its first-track selection defaults.
        """
        # The analysis's catalog lookups are over: the busy bar stands down — unless an engine
        # operation owns it, a rip's progress riding on through the render.
        if not self._engine_job:
            self._reset_progress()
        # The scan's TheDiscDB hit is retained across the analyses that ride under it: a pinned-page
        # result carries none, yet the dropdown's TheDiscDB entry stays the disc's own hit.
        if analysis.match is not None and analysis.match.precision is not None:
            self._precision = analysis.match.precision
        self._populate_selection_combos(analysis)
        keys = {title.make_mkv_number: title.scan_local_key for title in analysis.facts.titles}
        facts_by_key = {title.scan_local_key: title for title in analysis.facts.titles}
        assessments = {assessment.scan_local_key: assessment for assessment in analysis.assessments}
        # Settings changed while the scan ran leave the analysis under the old style: the rows
        # stand under the current one.
        naming = analysis.naming
        if naming.style != self._settings.resolved_style():
            naming = propose_names(
                analysis.facts, analysis.assessments, self._settings.resolved_style(), work=analysis.work
            )
        proposals = {proposal.scan_local_key: proposal for proposal in naming.proposals}
        # A fresh session per analysis: the previous scan's decisions do not carry over.
        self._review = ReviewSession(analysis)
        self._classification_overrides = {}
        self._filename_overrides = {}
        self._analysis = analysis
        self._set_naming(naming)
        # The Movie field seeds the detected work title — the naming's own best authored name. A
        # manual search that found no work keeps the query it typed in the field instead, so the
        # title can be corrected and searched again; a detection ends the pending query.
        work = analysis.work
        if work is not None and work.title:
            seed = work.title
            self._search_query = None
        elif self._search_query:
            seed = self._search_query
        else:
            seed = analysis.facts.disc_label
        self.movie_edit.setText(seed)
        self._rendered_movie = self.movie_edit.text().strip()
        self.movie_edit.setEnabled(True)
        # The commentary rows are scoped per title: a commentary is an audio track of that title,
        # not a disc title of its own, and a timed entry states the runtime of the title it rides.
        titles_by_key = {title.scan_local_key: title for title in analysis.facts.titles}
        # The page's Soundtrack(s) lines name the formats the engine's codec shorts do not —
        # Atmos, DTS:X — so an audio track's derived name can read the way the page does. A combo
        # page's other layer's lines are dropped: they explain no track of the disc on screen.
        listed_audio = listed_tracks(
            analysis.match.release if analysis.match is not None else None,
            layer=resolve_disc_format(analysis.facts, None),
        )
        # The Audio tab gates the derived names: renaming off hands no options, so no track takes a
        # name beyond the engine's or an identification's label.
        audio_naming = self._settings.audio_name_options() if self._settings.rename_audio_tracks else None
        classified = 0
        self._applying_analysis = True
        try:
            # A previous analysis's warnings and sheet notes stand down: the loop below normalizes
            # each assessed title's icon, and this analysis builds its own state fresh at the end.
            self._audio_warning_titles.clear()
            self._sheet_notes.clear()
            for index in range(self.title_tree.topLevelItemCount()):
                item = self.title_tree.topLevelItem(index)
                if item is None:
                    continue
                key = keys.get(item.data(0, Qt.ItemDataRole.UserRole))
                if key is None:
                    continue
                assessment = assessments.get(key)
                pairs = _analysis_pairs(assessment, proposals.get(key))
                # The release's commentary entries ride the main feature's rows, scoped to the
                # entries belonging to that title; which track carries the commentary is the tree's
                # business — the track Name and the audio defaults.
                if assessment is not None and assessment.classification == MAIN_FEATURE:
                    pairs = _with_release_audio(
                        pairs, _release_audio_pairs(analysis.match, titles_by_key.get(key))
                    )
                item.setData(0, _ANALYSIS_ROLE, pairs)
                item.setData(0, _REVIEW_KEY_ROLE, key)
                item.setData(0, _MATCH_LABELS_ROLE, _candidate_labels(assessment, naming.style))
                # The row's look follows the assessment: the verdict tints the row (the checked state
                # strengthens the tint), and a title the catalog named nothing paints its text dimmed.
                item.setData(
                    0, _VERDICT_ROLE, assessment.selection_recommendation if assessment is not None else ""
                )
                matched = assessment.selected_match if assessment is not None else None
                item.setData(0, _UNIDENTIFIED_ROLE, matched is None or not matched.named)
                if assessment is not None:
                    checked = _seed_checked(assessment, self._settings.seed_selection)
                    item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                    title_facts = facts_by_key.get(key)
                    if title_facts is not None:
                        _apply_audio_defaults(
                            item, assessment, title_facts, listed_audio, audio_naming,
                            self._settings.rename_commentary,
                        )
                proposal = proposals.get(key)
                if proposal is not None:
                    item.setText(0, proposal.display_name)
                classified += 1
            # The analysis knows the release now: the page-ordered audio fallback seeds the titles
            # the preferred language matched no track on, and the rows left without audio warn. The
            # sheet's rows resolve against the tracks here too — the note is stored with them, and
            # the pass at the end paints it once the warnings know their titles.
            self._apply_audio_fallbacks(listed_audio, assessments, facts_by_key)
            self._apply_sheet_actions(assessments)
            self._refresh_audio_warnings()
            self._refresh_sheet_hints()
        finally:
            self._applying_analysis = False
        # The writes above invalidates only the cells they touched; repaint the whole viewport so
        # every row's tint spans all of its columns.
        self.title_tree.viewport().update()
        self._classified_count = classified
        self._update_analysis_status()
        self._update_details_panel(self.title_tree.currentItem(), None)
        if not self._rip_offer_done:
            # Once per scan, on the first analysis to land: say when the log holds a rip for this
            # disc, so the Reload button's value is visible without opening the log.
            self._rip_offer_done = True
            self._offer_rip_restore()
        self._update_actions()

    def _offer_rip_restore(self) -> None:
        """The decision log's offer for the analysis now on screen: cache the record matching the
        disc — the Reload button's enablement reads it — and say so in the message log when one
        stands. Silence otherwise: the button stays greyed for the disc the log never saw."""
        analysis = self._analysis
        if analysis is None:
            return
        self._rip_record = self._find_rip_record(analysis)
        if self._rip_record is not None:
            self._append_message(
                "Decision log: a previous rip matches this disc — Reload rip state restores its "
                "selection, names, and fields."
            )

    def _find_rip_record(self, analysis: DiscAnalysis) -> Optional[Dict[str, Any]]:
        """The most recent decision-log record describing `analysis`'s disc, or None. Identity is
        the source kind, the disc label, and the titles the two scans share by content — see
        `find_rip_record`."""
        facts = analysis.facts
        return find_rip_record(
            log_path_for(self._settings_path),
            source_kind=facts.source_kind,
            disc_label=facts.disc_label,
            titles=[(t.make_mkv_number, t.original_name, t.duration_seconds, t.size_bytes) for t in facts.titles],
        )

    def _set_naming(self, naming: Optional[DiscNaming]) -> None:
        """Make `naming` the naming the rows, folder and rip stand under, indexed for key lookups."""
        self._naming = naming
        self._naming_by_key = {proposal.scan_local_key: proposal for proposal in naming.proposals} if naming else {}

    def _effective_work(self) -> Optional[WorkInfo]:
        """The work info naming renders from: the analysis's own, with the Movie field's text as the
        title when it holds one. Empty field, no override — the detected title stands."""
        analysis = self._analysis
        if analysis is None:
            return None
        override = self.movie_edit.text().strip()
        if not override:
            return analysis.work
        if analysis.work is None:
            return WorkInfo(title=override)
        return replace(analysis.work, title=override)

    def _rerender_naming(self) -> None:
        """Re-run the analysis's proposals under the current settings' style and the Movie field's
        title, and put the result into the rows, the status line and the rip."""
        analysis = self._analysis
        if analysis is None:
            return
        naming = propose_names(
            analysis.facts,
            self._effective_assessments(),
            self._settings.resolved_style(),
            work=self._effective_work(),
        )
        self._set_naming(naming)
        self._rendered_movie = self.movie_edit.text().strip()
        self._refresh_rows_for_naming()
        self._update_analysis_status()
        self._update_details_panel(self.title_tree.currentItem(), None)

    def _reapply_track_names(self) -> None:
        """Re-seed the on-screen tree's track Names under the settings that just changed (the Audio
        tab): rows stand at the engine's baseline or at the name DiscPilot last wrote, and take the
        new derived name or commentary label; a row the user edited by hand stands as it is. The
        icons, check states and the rip plan do not move — only the Names."""
        analysis = self._analysis
        if analysis is None:
            return
        listed_audio = listed_tracks(
            analysis.match.release if analysis.match is not None else None,
            layer=resolve_disc_format(analysis.facts, None),
        )
        assessments = {assessment.scan_local_key: assessment for assessment in self._effective_assessments()}
        facts_by_key = {title.scan_local_key: title for title in analysis.facts.titles}
        keys = {title.make_mkv_number: title.scan_local_key for title in analysis.facts.titles}
        naming = self._settings.audio_name_options() if self._settings.rename_audio_tracks else None
        self._applying_analysis = True
        try:
            for index in range(self.title_tree.topLevelItemCount()):
                item = self.title_tree.topLevelItem(index)
                if item is None:
                    continue
                key = keys.get(item.data(0, Qt.ItemDataRole.UserRole))
                if key is None:
                    continue
                assessment = assessments.get(key)
                title_facts = facts_by_key.get(key)
                if assessment is None or title_facts is None:
                    continue
                _apply_track_names(
                    item, title_facts, assessment, listed_audio, naming,
                    self._settings.rename_commentary, keep_edits=True,
                )
        finally:
            self._applying_analysis = False
        self.title_tree.viewport().update()

    def _apply_audio_fallbacks(
        self,
        listed: Optional[Tuple[ListedTrack, ...]],
        assessments: Dict[str, TitleAssessment],
        facts_by_key: Dict[str, TitleFacts],
    ) -> None:
        """Seed the audio the page's ordering points at for the titles the preferred language
        matched no track on: the scan seeded them without audio, and the analysis now knows the
        release's soundtrack order. The fallback language's tracks are checked under the same
        preferences, rows the user moved stand as they are, and an indicated extra — whose audio
        defaults the analysis already set — keeps them. The rule's language stands per title for
        the forced and default flags (`_auto_forced_tracks` and `_auto_default_tracks` read it)."""
        selection = self._settings.track_selection()
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
            tracks = self._scan_tracks.get(title_number)
            if not tracks:
                continue
            key = item.data(0, _REVIEW_KEY_ROLE)
            assessment = assessments.get(key) if key else None
            title_facts = facts_by_key.get(key) if key else None
            if assessment is not None and title_facts is not None and _audio_indicator(title_facts, assessment):
                # The analysis gave this extra its audio defaults; the fallback stands aside.
                self._audio_fallbacks.pop(title_number, None)
                continue
            fallback = fallback_audio_language(tracks, listed or ())
            if not fallback:
                self._audio_fallbacks.pop(title_number, None)
                continue
            self._audio_fallbacks[title_number] = fallback
            added = (
                select_default_tracks(tracks, selection, fallback_language=fallback)
                - select_default_tracks(tracks, selection)
            )
            if not added:
                continue
            for row in _all_descendants(item):
                if not row.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    continue
                track_number = row.data(0, Qt.ItemDataRole.UserRole + 1)
                if track_number is None:
                    continue
                number = int(track_number)
                if number not in added:
                    continue
                row_key = (title_number, number)
                now = row.checkState(0) == Qt.CheckState.Checked
                if self._seeded_track_checks.get(row_key, now) != now:
                    # The row moved off the check state DiscPilot last wrote: the hand stands.
                    continue
                row.setCheckState(0, Qt.CheckState.Checked)
                self._seeded_track_checks[row_key] = True

    def _apply_sheet_actions(self, assessments: Dict[str, TitleAssessment]) -> None:
        """The forced-subtitles sheet's rows, matched against each title's tracks: the track a row names
        gets checked and carries the forced flag into the rip, and the title row's note says what
        was done — or, for the rows the sheet's Track# could not be matched to a track, that the
        subtitles stand for the user's own review. Rows the user moved stand as they are, the same
        hand the audio fallbacks respect."""
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
            key = item.data(0, _REVIEW_KEY_ROLE)
            assessment = assessments.get(key) if key else None
            tracks = self._scan_tracks.get(title_number)
            if assessment is None or not assessment.sheet_rows or not tracks:
                self._sheet_notes.pop(title_number, None)
                self._sheet_flagged_tracks.pop(title_number, None)
                continue
            targets = [identify_row_track(row, tracks) for row in assessment.sheet_rows]
            flagged: Set[int] = set()
            for track in targets:
                if track is not None:
                    flagged.add(track.number)
            self._sheet_flagged_tracks[title_number] = flagged
            self._sheet_notes[title_number] = resolution_note(assessment.sheet_rows, targets)
            if not flagged:
                continue
            for row in _all_descendants(item):
                if not row.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    continue
                track_number = row.data(0, Qt.ItemDataRole.UserRole + 1)
                if track_number is None:
                    continue
                number = int(track_number)
                if number not in flagged:
                    continue
                row_key = (title_number, number)
                now = row.checkState(0) == Qt.CheckState.Checked
                if self._seeded_track_checks.get(row_key, now) != now:
                    # The row moved off the check state DiscPilot last wrote: the hand stands.
                    continue
                row.setCheckState(0, Qt.CheckState.Checked)
                self._seeded_track_checks[row_key] = True

    def _refresh_audio_warnings(self) -> None:
        """The title row's no-audio warning: a title carrying audio the selection left unchecked —
        the preferred language matched no track and the page's ordering pointed at none either —
        wears the audio icon and says so, for the user to expand and choose. The warning stands
        only while nothing is checked; a toggle that checks audio lifts it."""
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
            tracks = self._scan_tracks.get(title_number) or ()
            has_audio = any(track.kind == "Audio" for track in tracks)
            checked = has_audio and any(
                row.data(0, _TRACK_KIND_ROLE) == "Audio" and row.checkState(0) == Qt.CheckState.Checked
                for row in _all_descendants(item)
            )
            # The icon and tooltip writes fire itemChanged back into the toggle hook: the set
            # membership stands as the guard, so a nested pass writes nothing again.
            if has_audio and not checked:
                if title_number in self._audio_warning_titles:
                    continue
                self._audio_warning_titles.add(title_number)
                item.setIcon(0, kind_icon("Audio"))
                item.setToolTip(
                    0, "{} — No audio is selected; expand the title and choose a language.".format(
                        _TITLE_NAME_TOOLTIP))
            elif title_number in self._audio_warning_titles:
                self._audio_warning_titles.discard(title_number)
                if title_number in self._sheet_notes:
                    self._decorate_title_row(item, title_number)
                else:
                    item.setIcon(0, QIcon())
                    item.setToolTip(0, _TITLE_NAME_TOOLTIP)

    def _refresh_sheet_hints(self) -> None:
        """The title row's forced-subtitles sheet note: a title the sheet carries wears
        the subtitles icon and says what the sheet notes. The no-audio warning stands over it —
        the urgent mark owns the row, and the warning's lift restores the note."""
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
            if title_number in self._audio_warning_titles:
                continue
            self._decorate_title_row(item, title_number)

    def _decorate_title_row(self, item: QTreeWidgetItem, title_number: int) -> None:
        """The sheet note's icon and tooltip on a title row; a row without a note stands plain."""
        note = self._sheet_notes.get(title_number)
        if note is None:
            return
        item.setIcon(0, kind_icon("Subtitles"))
        item.setToolTip(0, "{} — {:s}".format(_TITLE_NAME_TOOLTIP, note))

    def _reapply_track_selection(self) -> None:
        """Re-seed the on-screen tree's track checks under the settings that just changed (the
        Selection tab): a row stands at the check state DiscPilot last wrote it to, and a row the
        user toggled by hand — or the analysis moved, a duplicate audio track for instance — stands
        as it is. The title rows do not move: they seed from the engine's own title selection."""
        if not self._scan_tracks:
            return
        selection = self._settings.track_selection()
        for index in range(self.title_tree.topLevelItemCount()):
            title_item = self.title_tree.topLevelItem(index)
            if title_item is None:
                continue
            title_number = title_item.data(0, Qt.ItemDataRole.UserRole)
            tracks = self._scan_tracks.get(title_number)
            if not tracks:
                continue
            by_number = {track.number: track for track in tracks}
            preselected = select_default_tracks(
                tracks, selection, fallback_language=self._audio_fallbacks.get(title_number)
            )
            # The sheet's resolved tracks stay checked through the re-seed: what DiscPilot wrote
            # for them is the state a row standing at is measured against.
            sheet_flagged = self._sheet_flagged_tracks.get(title_number, ())
            for row in _all_descendants(title_item):
                if not row.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    continue
                track_number = row.data(0, Qt.ItemDataRole.UserRole + 1)
                track = by_number.get(track_number)
                if track is None:
                    continue
                key = (title_number, track_number)
                now = row.checkState(0) == Qt.CheckState.Checked
                if self._seeded_track_checks.get(key, now) != now:
                    # The row moved off the check state DiscPilot last wrote: the hand stands.
                    continue
                checked = track.number in preselected or track.number in sheet_flagged
                row.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                self._seeded_track_checks[key] = checked
        self._refresh_audio_warnings()
        self.title_tree.viewport().update()
        # The forced flag the selection rules set moves with the settings too, and a row whose
        # check stood still fires no itemChanged: refresh the pane so its boxes stand at the new state.
        current = self.title_tree.currentItem()
        if current is not None:
            self._update_details_panel(current, current)

    @Slot()
    def _movie_name_edited(self) -> None:
        """Re-render the analysis under the Movie field (`_rerender_naming`): the folder and every
        row still standing at its proposal follow the new title — the unnamed extras among them; an
        edited main feature re-parses so its title part takes the new name and its label stands.
        Other rows the user decided keep their text."""
        self._rerender_naming()

    @Slot()
    def _search(self) -> None:
        """Manual search: take the Movie field's title to DVDCompare afresh and re-match the disc
        against the results. The field doubles as the search input — what the scan detected stands
        there until the user types over it, and Search (or Enter) searches for exactly what it
        holds. The scan's titles ride along and a TheDiscDB hit the scan found is reused; a search
        with no hit re-runs the TheDiscDB lookup, so the typed title can reach its title search.
        An empty field re-runs the default matching: the query derives from the disc's label the
        way a scan's does."""
        if self._busy or not self._has_scan:
            return
        query = self.movie_edit.text().strip()
        self._search_query = query or None
        # The fresh search brings fresh candidates: the page combo stands at the combined entry,
        # not at a pick from the search's previous list. The memoized versions belonged to the
        # old candidates and drop with them.
        self._pick = None
        self._analyses.clear()
        if query:
            self.status_label.setText('Searching for "{:s}"…'.format(query))
        else:
            self.status_label.setText("Re-running the combined match…")
        self._catalog_job = True
        self._ensure_catalog_thread()
        self._set_busy(True)
        self.search_requested.emit(query)

    # -- movie/release selection -------------------------------------------------------------------

    @Slot(str)
    def _analysis_stage(self, stage: str) -> None:
        """One line of the catalog lookups' progress: the status label plus a busy bar, so the
        multi-second TheDiscDB/DVDCompare phase after a scan never reads as a frozen window. While
        an engine operation runs — a rip — it owns the label and the bar: the catalog's progress
        reads in the message log instead."""
        if self._engine_job:
            self._append_message(stage)
            return
        self.status_label.setText(stage)
        # The scan's frozen frame steps aside for the marquee, the way the stock GUI
        # clears its progress at the end of a job.
        self._reset_progress()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("")

    def _populate_selection_combos(self, analysis: DiscAnalysis) -> None:
        """Fill the Movie row's page, release and disc combos from the analysis, and show them only
        when the analysis left a choice to compare: the TheDiscDB entry beside the pages, or more
        than one page, or two or more releases on the page it matched, or more than one disc on the
        release it matched.

        The page combo leads with the combined match — the default matching that rolls the precision
        layer and the DVDCompare funnel together — then the TheDiscDB entry when the scan's retained
        hit names one (the entry survives a page pin: the pinned result carries no precision but the
        disc's hit is still the disc's), then the candidate film pages. It stands at the pick that
        produced this analysis, so a pinned source's raw result and the combined match sit one click
        apart for comparison. The release combo stands at the release the analysis settled on, by
        name and year; the disc combo stands at the disc it paired against. The
        search titles already carry their year (and often their format), so the page label is the
        title as-is; appending either would double it.
        """
        match = analysis.match
        candidates: Dict[int, SearchResult] = {}
        for candidate in match.candidates if match is not None else ():
            if candidate.film_id is not None:
                candidates.setdefault(candidate.film_id, candidate)
        releases = match.film.releases if match is not None and match.film is not None else ()
        matched = match.release if match is not None else None
        precision = self._precision
        precision_title = precision.item.title if precision is not None else ""
        self._applying_selection = True
        try:
            self.page_combo.clear()
            self.page_combo.addItem("Combined match", _COMBINED_ITEM)
            if precision is not None and precision_title:
                label = "TheDiscDB: {:s}".format(precision_title)
                if precision.item.year:
                    label += " ({:d})".format(precision.item.year)
                self.page_combo.addItem(label, _THEDISCDB_ITEM)
            for film_id, candidate in candidates.items():
                self.page_combo.addItem(candidate.title, film_id)
            self.page_combo.setCurrentIndex(self._pick_index())
            # Even a single page is worth offering: the user compares the combined match against
            # the page's raw result. Nothing but the combined entry alone hides the combo.
            self.page_combo.setVisible(bool(precision_title) or bool(candidates))

            self.release_combo.clear()
            self._release_options = tuple(releases)
            names = [release.name for release in releases]
            for position, release in enumerate(releases):
                # Two pressings can share a release name — a page listing a 2013 and a 2022
                # pressing under one title — and the year tells the identical labels apart.
                label = release.name
                if names.count(release.name) > 1 and release.year:
                    label += " ({:d})".format(release.year)
                self.release_combo.addItem(label, position)
            chosen = self._release_position(releases, matched)
            self.release_combo.setCurrentIndex(chosen if chosen >= 0 else 0)
            self.release_combo.setVisible(len(releases) > 1)

            self.disc_combo.clear()
            matched_discs = matched.discs if matched is not None else ()
            for disc in matched_discs:
                label = "Disc {:d}".format(disc.number)
                if disc.format:
                    label += " — {:s}".format(disc.format)
                if disc.title:
                    label += " — {:s}".format(disc.title)
                self.disc_combo.addItem(label, disc.number)
            standing = -1
            if matched is not None and match is not None and match.disc is not None:
                standing = next(
                    (position for position, disc in enumerate(matched_discs) if disc.number == match.disc.number),
                    -1,
                )
            self.disc_combo.setCurrentIndex(standing if standing >= 0 else 0)
            # A single-disc release has nothing to switch to, and the evidence already names the
            # disc it paired against; the combo appears when the release holds more than one.
            self.disc_combo.setVisible(len(matched_discs) > 1)
        finally:
            self._applying_selection = False

    @staticmethod
    def _release_position(releases: Tuple[Release, ...], matched: Optional[Release]) -> int:
        """Where the release combo stands for an analysis: the release it settled on, by name and
        year — two pressings can share a name, and the year is what tells them apart, so the combo
        stands at the pressing the pairing actually used. The name alone falls back to the first
        of that name when the year matches none (the page changed under the pick)."""
        if matched is None:
            return -1
        positions = [position for position, release in enumerate(releases) if release.name == matched.name]
        if not positions:
            return -1
        exact = [position for position in positions if releases[position].year == matched.year]
        return (exact or positions)[0]

    def _pick_index(self) -> int:
        """Where the page combo stands: the pick that produced the current analysis — a TheDiscDB
        pick at its entry, a page pick at its page — else the combined entry, the default matching."""
        pick = self._pick
        if pick is not None and pick.thediscdb:
            chosen = self.page_combo.findData(_THEDISCDB_ITEM)
        elif pick is not None and pick.page_id is not None:
            chosen = self.page_combo.findData(pick.page_id)
        else:
            chosen = self.page_combo.findData(_COMBINED_ITEM)
        return chosen if chosen >= 0 else 0

    def _clear_selection_combos(self) -> None:
        self._pick = None
        self._release_options = ()
        self._applying_selection = True
        try:
            self.page_combo.clear()
            self.page_combo.setVisible(False)
            self.release_combo.clear()
            self.release_combo.setVisible(False)
            self.disc_combo.clear()
            self.disc_combo.setVisible(False)
        finally:
            self._applying_selection = False

    @Slot(int)
    def _page_chosen(self, index: int) -> None:
        """The user picked a different catalog entry: the combined match, the TheDiscDB pairing
        alone, or a DVDCompare film page — show it (see `_select_version`)."""
        if self._applying_selection or index < 0:
            return
        data = self.page_combo.itemData(index)
        if data == _COMBINED_ITEM:
            self._select_version(MatchSelection())
        elif data == _THEDISCDB_ITEM:
            self._select_version(MatchSelection(thediscdb=True))
        elif isinstance(data, int):
            self._select_version(MatchSelection(page_id=data))

    @Slot(int)
    def _release_chosen(self, index: int) -> None:
        """The user picked a different release: on the combined entry it biases the combined
        match's release choice; on a film page it re-pairs against that release alone."""
        if self._applying_selection or index < 0:
            return
        position = self.release_combo.itemData(index)
        if not isinstance(position, int) or position >= len(self._release_options):
            return
        release = self._release_options[position]
        data = self.page_combo.currentData()
        if data == _COMBINED_ITEM:
            self._select_version(MatchSelection(release=release.name, release_year=release.year))
        elif isinstance(data, int):
            self._select_version(MatchSelection(page_id=data, release=release.name, release_year=release.year))

    @Slot(int)
    def _disc_chosen(self, index: int) -> None:
        """The user picked a different disc: re-match isolated to that disc of the release this
        analysis paired against — page and release pinned, the match confined to the disc's own
        listing. The pin names the analysis's film and release, whatever the page combo stands at:
        the disc belongs to them, not to the entry currently displayed."""
        if self._applying_selection or index < 0:
            return
        number = self.disc_combo.itemData(index)
        match = self._analysis.match if self._analysis is not None else None
        if not isinstance(number, int) or match is None or match.film is None or match.release is None:
            return
        if match.film.film_id is None:
            return
        self._select_version(
            MatchSelection(
                page_id=match.film.film_id,
                release=match.release.name,
                release_year=match.release.year,
                disc=number,
            )
        )

    def _select_version(self, selection: MatchSelection) -> None:
        """Show the version the user picked. One already computed — the combined match, the
        TheDiscDB view, a page the app has read — applies at once: a read of the memo, never
        engine work, live through a running operation too. Only a version never computed yet runs
        the pipeline on the catalog worker; one picked while another catalog job runs queues
        behind it. An engine operation — a rip — never holds a pick: the re-match runs beside it."""
        if self._restore_record is not None and selection != self._restore_selection:
            # A switch to another version abandons a queued rip-state restore: its decisions
            # belong under the version they were made on, not this one.
            self._restore_record = None
            self._restore_selection = None
        self._pick = selection
        cached = self._analyses.get(selection)
        if cached is not None:
            self._render_analysis(cached)
            self._maybe_apply_restore(selection)
            return
        if self._catalog_job:
            self._pending_rematch = selection
            self._append_message(
                "The re-match for this version waits for the running operation and runs when it finishes."
            )
            return
        self._start_rematch(selection)

    def _start_rematch(self, selection: MatchSelection) -> None:
        """Run the pipeline on the user's pick; the new analysis lands through `_show_analysis`
        like any other, and the page combo stands at the pick it was run on."""
        self._pick = selection
        if self._catalog_job:
            # Another catalog job holds the worker: the last pick stands and fires when it ends.
            self._pending_rematch = selection
            return
        self._running = selection
        description = self._rematch_description(selection)
        if self._engine_job:
            # An engine operation — a rip — owns the status label and the bar: the re-match
            # reports through the message log and runs beside it.
            self._append_message(description)
        else:
            self.status_label.setText(description)
        self._catalog_job = True
        self._ensure_catalog_thread()
        self._set_busy(True)
        self.rematch_requested.emit(selection)

    def _rematch_description(self, selection: MatchSelection) -> str:
        """What the running re-match is, for the status label — or the message log when an engine
        operation owns the label."""
        if selection.thediscdb:
            return "Re-matching against the TheDiscDB pairing…"
        if selection.page_id is not None:
            if selection.disc is not None:
                return "Re-matching against film page {:d}, disc {:d}…".format(selection.page_id, selection.disc)
            return "Re-matching against film page {:d}…".format(selection.page_id)
        if selection.release is not None:
            return "Re-running the combined match, release '{:s}' preferred…".format(selection.release)
        return "Re-running the combined match…"

    def _refresh_rows_for_naming(self) -> None:
        """Put the current naming into the rows: every row's analysis pairs, the Name field of every
        row whose decision is still the proposal's, and an edited main feature re-parsed around the
        new title so the label it carries survives the rename."""
        analysis = self._analysis
        review = self._review
        if analysis is None or review is None or self._naming is None:
            return
        # Under the user's corrections, so a re-rendered row shows the classification it stands at.
        assessments = {
            assessment.scan_local_key: assessment for assessment in self._effective_assessments()
        }
        keys = {title.make_mkv_number: title.scan_local_key for title in analysis.facts.titles}
        style = self._naming.style
        work = self._effective_work()
        base = (work.title if work is not None and work.title else "") or analysis.facts.disc_label
        self._applying_analysis = True
        try:
            for index in range(self.title_tree.topLevelItemCount()):
                item = self.title_tree.topLevelItem(index)
                if item is None:
                    continue
                key = keys.get(item.data(0, Qt.ItemDataRole.UserRole))
                if key is None:
                    continue
                proposal = self._naming_by_key.get(key)
                if proposal is None:
                    continue
                item.setData(0, _ANALYSIS_ROLE, _analysis_pairs(assessments.get(key), proposal))
                # The dropdown follows the style too: toggling grouping re-renders the choices.
                item.setData(0, _MATCH_LABELS_ROLE, _candidate_labels(assessments.get(key), style))
                decision = review.decision(key)
                if decision.name_status == PROPOSED:
                    item.setText(0, proposal.display_name)
                elif base and decision.name_status == EDITED and proposal.category == MAIN_FEATURE:
                    # The main feature follows the Movie field even under an edit: the text splits
                    # at the style's separator, the title part takes the new name, the label stands.
                    _, label = split_version_label(style.tag_separator, decision.name or "")
                    renamed = (base + separate_label(style.tag_separator, label)) if label else base
                    item.setText(0, renamed)
                    if renamed == proposal.display_name:
                        review.reset_name(key)
                    else:
                        review.edit(key, renamed)
        finally:
            self._applying_analysis = False

    def _update_analysis_status(self) -> None:
        """The status line's analysis summary: what the scan matched — the page and release the
        titles stand under, so a re-match's pick shows without opening the log — and the folder."""
        if self._analysis is None:
            return
        info: List[str] = []
        match = self._analysis.match
        if match is not None:
            if match.film is not None and match.film.title:
                matched = "Matched '{:s}'".format(first_title(match.film.title))
                if match.film.year:
                    matched += " ({:d})".format(match.film.year)
                if match.release is not None:
                    matched += ", release '{:s}'".format(match.release.name)
                info.append(matched)
            elif match.precision is not None and match.precision.item.title:
                info.append("Matched TheDiscDB '{:s}'".format(match.precision.item.title))
        info.append("{:d} title(s) classified".format(self._classified_count))
        folder = self._naming.folder if self._naming is not None else ""
        if folder:
            info.append("folder '{:s}'".format(folder))
        self.status_label.setText("Analysis complete. " + "; ".join(info) + ".")

    def _details_for(self, item: QTreeWidgetItem) -> Tuple[Tuple[str, str], ...]:
        """The item's detail pairs: the live Name heads them so edits show up immediately, then the
        fields in `_PANE_FIELD_ORDER`, with the derived output filename and any filename edit kept
        current."""
        pairs = item.data(0, _DETAILS_ROLE)
        if item.data(0, Qt.ItemDataRole.UserRole + 1) is not None:
            # Track rows: the live Name leads, replacing any stashed Name fact so an edit shows up
            # immediately and only once.
            rest = tuple(
                (field, item.text(1)) if field == "Name" else (field, value)
                for field, value in pairs
                if field != "Name"
            )
            # The flags row stands even when the scan reported no flags, so its checkboxes can set
            # them: it keeps the position the engine's text held, or lands last when there was none.
            if not any(field == "MKV flags" for field, _ in rest):
                rest = (*rest, ("MKV flags", ""))
            return (("Name", item.text(1)), *rest)
        if not pairs:
            return ()
        live_output = self._derived_output_name(item)
        values = {field: value for field, value in pairs if field != "Name"}
        if live_output:
            values["Output path"] = live_output
        # The analysis stands over the scan's facts; an explicit filename edit stands over the
        # proposal's stem.
        analysis = item.data(0, _ANALYSIS_ROLE)
        if analysis:
            key = item.data(0, _REVIEW_KEY_ROLE)
            override = self._filename_overrides.get(key) if key is not None else None
            for field, value in analysis:
                values[field] = override if field == "Filename" and override else value
        # The Filename field stands at what the rip would write: an explicit edit, or the filename
        # the live Name derives — so a rename moves it, and only an edit stands over it.
        if "Filename" in values:
            try:
                wired = self._wired_destination(item)
            except ValueError:
                wired = None
            if wired is not None:
                values["Filename"] = wired[1]
        ordered = [("Name", item.text(0))]
        ordered.extend((field, values[field]) for field in _PANE_FIELD_ORDER if values.get(field))
        return tuple(ordered)

    def _wired_destination(self, item: QTreeWidgetItem) -> Optional[Tuple[str, str]]:
        """The (destination folder relative to the output folder, filename) this title rips to: the
        proposal's stem when the Name field is unedited; an edited main feature re-renders the
        style's file template around the edit, keeping the disc's year, edition, id and tags; any
        other edit derives through the engine's filename rules. None when no analysis has seen the
        title — the engine's own naming stands. Raises ValueError when an edited name cannot
        produce a filename."""
        key = item.data(0, _REVIEW_KEY_ROLE)
        if self._review is None or key is None:
            return None
        proposal = self._naming_by_key.get(key)
        if proposal is None:
            return None
        text = item.text(0)
        # An explicit filename edit stands over whatever the name would derive.
        override = self._filename_overrides.get(key)
        if override is not None:
            filename = override
        elif not text.strip() or text == proposal.display_name:
            filename = proposal.filename_stem + ".mkv"
        elif proposal.category == MAIN_FEATURE and self._analysis is not None and self._naming is not None:
            renamed = rename_proposal(
                self._analysis.facts,
                self._analysis.assessments,
                self._naming.style,
                self._effective_work(),
                proposal.scan_local_key,
                text,
            )
            filename = renamed.filename_stem + ".mkv"
        else:
            filename = filename_from_title_name(text)
        parts = [part for part in (self._library_folder(), proposal.output_subfolder) if part]
        return (os.path.join(*parts) if parts else ""), filename

    def _library_folder(self) -> str:
        """The current naming's library folder for the disc, or "" without one."""
        return self._naming.folder if self._naming is not None else ""

    def _derived_output_name(self, item: QTreeWidgetItem) -> str:
        """The output path the current title rips to, relative to the output folder, or "" when
        the name cannot produce one."""
        try:
            wired = self._wired_destination(item)
        except ValueError:
            return ""
        if wired is None:
            try:
                return filename_from_title_name(item.text(0))
            except ValueError:
                return ""
        rel, filename = wired
        return os.path.join(rel, filename) if rel else filename

    @Slot(QTreeWidgetItem, QTreeWidgetItem)
    def _update_details_panel(
        self, current: Optional[QTreeWidgetItem], _previous: Optional[QTreeWidgetItem]
    ) -> None:
        """Show the selected title's or track's facts in the Details panel: the name heads them as
        a centred line, the fields that run short stand on one line with the bold label beside the
        value, and the longer ones keep the label over its wrapped value. The classification's combo
        fits on its label's line; the filename keeps its field on a line of its own; a track's MKV
        flags row carries its Default/Forced checkboxes."""
        focused = self.focusWidget()
        pane_focus = focused is not None and self.details_view.isAncestorOf(focused)
        self._clear_details()
        if pane_focus:
            # The rebuild disposes of whatever held focus; hand focus to the tree before the
            # widgets go, or the disposal leaves it adrift on some other widget.
            self.title_tree.setFocus(Qt.FocusReason.OtherFocusReason)
        if current is None:
            return
        pairs = self._details_for(current)
        if not pairs:
            return
        key = current.data(0, _REVIEW_KEY_ROLE)
        bold = QFont()
        bold.setBold(True)
        # The one-line rows share a label column as wide as their widest label, so their values
        # line up down the pane instead of each starting beside its own label.
        metrics = QFontMetrics(bold)
        compact_width = max(
            (metrics.horizontalAdvance(field) for field, value in pairs if field in _COMPACT_FIELDS and value),
            default=0,
        )
        for field, value in pairs:
            if field == "MKV flags" and current.parent() is not None:
                # A track's flags row is the editing surface: the Default/Forced checkboxes stand
                # at the flags the row carries — the user's edits over the scan's own.
                label = QLabel(field)
                label.setFont(bold)
                label.setObjectName(_DETAIL_FIELD_OBJECT)
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(6)
                row.addWidget(label)
                current_flags = self._track_flags_for(current)
                for flag_name in _MKV_FLAG_NAMES:
                    box = QCheckBox(flag_name.capitalize())
                    box.setObjectName(_DETAIL_FLAG_OBJECT)
                    box.setChecked(flag_name in current_flags)
                    box.toggled.connect(
                        lambda checked, n=flag_name, i=current: self._mkv_flag_toggled(i, n, checked)
                    )
                    row.addWidget(box)
                row.addStretch(1)
                self._details_layout.addLayout(row)
                continue
            if not value:
                continue
            if field == "Name":
                # The name heads the pane as a centred bold line without a label of its own.
                name = self._value_label(value, _DETAIL_NAME_OBJECT)
                name.setFont(bold)
                name.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                self._details_layout.addWidget(name)
                continue
            label = QLabel(field)
            label.setFont(bold)
            label.setObjectName(_DETAIL_FIELD_OBJECT)
            if field == "Matches":
                # One label per match so each line carries its own hover tip — the source, and the
                # release a DVDCompare match came from — while the field label heads the list.
                self._details_layout.addWidget(label)
                for line, tip in self._match_entry_lines(key):
                    entry = self._value_label(line)
                    if tip:
                        entry.setToolTip(tip)
                    self._details_layout.addWidget(entry)
                continue
            editor = self._details_editor(current, key, field, value)
            if field in _COMPACT_FIELDS:
                label.setFixedWidth(compact_width)
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(6)
                row.addWidget(label)
                row.addWidget(editor if editor is not None else self._value_label(value), 1)
                self._details_layout.addLayout(row)
                continue
            self._details_layout.addWidget(label)
            self._details_layout.addWidget(editor if editor is not None else self._value_label(value))
        self._details_layout.addStretch(1)

    def _value_label(self, value: str, object_name: str = _DETAIL_VALUE_OBJECT) -> QLabel:
        """A pane value: wrapped so long text folds inside the pane, and selectable to copy."""
        widget = QLabel(value)
        widget.setObjectName(object_name)
        widget.setWordWrap(True)
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return widget

    def _clear_details(self) -> None:
        """Empty the pane's row layout, disposing of the widgets it held. A widget merely detached
        from the layout stays a child of the content widget and keeps painting over the new rows,
        so each one is hidden before its deferred delete — the widgets inside a one-line row's
        sub-layout among them. Unparenting instead would pull the rows out of the focus chain
        mid-cascade and leave focus adrift on a pane widget."""
        while self._details_layout.count():
            item = self._details_layout.takeAt(0)
            if item is None:
                break
            widget = item.widget()
            if widget is None:
                nested = item.layout()
                if nested is None:
                    continue
                for index in range(nested.count()):
                    inner_item = nested.itemAt(index)
                    if inner_item is None:
                        continue
                    inner = inner_item.widget()
                    if inner is not None:
                        inner.hide()
                        inner.deleteLater()
                continue
            widget.hide()
            widget.deleteLater()

    def _details_editor(
        self, item: QTreeWidgetItem, key: Optional[str], field: str, value: str
    ) -> Optional[QWidget]:
        """The editor a details row carries, or None for a plain value: Classification offers the
        known categories as a combo — the current value added when it stands outside them — and the
        filename a field the user can rewrite. Track rows carry no editors; their Name is
        edited in the tree."""
        if item.parent() is not None or key is None:
            return None
        if field == "Classification":
            combo = _ScrollSafeComboBox()
            combo.setObjectName(_DETAIL_EDITOR_OBJECT)
            choices = list(_CLASSIFICATION_CHOICES)
            if value not in choices:
                choices.append(value)
            combo.addItems(choices)
            combo.setCurrentText(value)
            # Connect after the current value stands: the signal must not fire for the setup.
            combo.currentTextChanged.connect(lambda text, k=key: self._classification_chosen(k, text))
            return combo
        if field == "Filename":
            edit = QLineEdit(value)
            edit.setObjectName(_DETAIL_EDITOR_OBJECT)
            edit.editingFinished.connect(lambda e=edit, k=key: self._filename_chosen(k, e))
            return edit
        return None

    def _auto_forced_tracks(self, title_number: int) -> Set[int]:
        """The track numbers the selection rules force for one title, under the settings as they
        stand: computed from the scan's tracks and the current selection, so a settings change
        moves them the way it moves the checks."""
        tracks = self._scan_tracks.get(title_number)
        if not tracks:
            return set()
        return auto_forced_tracks(
            tracks, self._settings.track_selection(),
            fallback_language=self._audio_fallbacks.get(title_number),
        )

    def _auto_default_tracks(self, title_number: int) -> Set[int]:
        """The track numbers the selection rules mark default for one title, under the settings as
        they stand: computed from the scan's tracks and the current selection, so a settings change
        moves them the way it moves the checks."""
        tracks = self._scan_tracks.get(title_number)
        if not tracks:
            return set()
        return auto_default_tracks(
            tracks, self._settings.track_selection(),
            fallback_language=self._audio_fallbacks.get(title_number),
        )

    def _track_flags_for(self, item: QTreeWidgetItem) -> Set[str]:
        """The MKV flag names a track row stands at: the user's edits when it has any, else the
        flags the scan reported plus the ones the selection rules set for it — forced, and the
        default the stand-in rules mark on the tracks they stand in — plus the forced flag the
        forced-subtitles sheet's rows resolved the track to."""
        title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
        track_number = int(item.data(0, Qt.ItemDataRole.UserRole + 1))
        key = (title_number, track_number)
        if key in self._track_flag_edits:
            return self._track_flag_edits[key]
        flags: Set[str] = set()
        for track in self._scan_tracks.get(title_number, ()):
            if track.number == track_number:
                flags = set(track.mkv_flags)
                break
        if track_number in self._auto_forced_tracks(title_number):
            flags.add("forced")
        if track_number in self._auto_default_tracks(title_number):
            flags.add("default")
        if track_number in self._sheet_flagged_tracks.get(title_number, ()):
            flags.add("forced")
        return flags

    def _mkv_flag_toggled(self, item: QTreeWidgetItem, name: str, checked: bool) -> None:
        """Record a Default/Forced checkbox toggle: the row's whole flag set stands at the edits,
        replacing the scan's flags for the rip. The pane is not rebuilt — the checkbox the user
        clicked keeps the state it shows."""
        title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
        track_number = int(item.data(0, Qt.ItemDataRole.UserRole + 1))
        flags = self._track_flags_for(item)
        if checked:
            flags.add(name)
        else:
            flags.discard(name)
        self._track_flag_edits[(title_number, track_number)] = flags

    def _classification_chosen(self, key: str, value: str) -> None:
        """The user corrected a title's classification: record it over the classifier's and re-render
        the naming under it, so the folder, suffix and prefix follow the correction. Re-selecting
        the classifier's own category drops the override."""
        assessment = self._assessment_for(key)
        if assessment is None:
            return
        if value == assessment.classification:
            self._classification_overrides.pop(key, None)
        else:
            self._classification_overrides[key] = value
        self._rerender_naming()

    def _filename_chosen(self, key: str, editor: QLineEdit) -> None:
        """Record the output filename the user rewrote: sanitized and standing over whatever the
        name derives, so the rip writes the file exactly as typed. An empty or unusable name leaves
        the previous filename standing; one equal to the proposal drops the override."""
        current = self._filename_overrides.get(key) or self._proposed_filename(key)
        text = editor.text().strip()
        if not text:
            editor.setText(current)
            return
        try:
            stem = sanitize_stem(text)
        except ValueError:
            editor.setText(current)
            return
        filename = stem + ".mkv"
        if filename == self._proposed_filename(key):
            self._filename_overrides.pop(key, None)
        else:
            self._filename_overrides[key] = filename
        self._update_details_panel(self.title_tree.currentItem(), None)

    def _assessment_for(self, key: Optional[str]) -> Optional[TitleAssessment]:
        """The classifier's own assessment for the title — the pre-correction baseline a re-pick
        compares against."""
        if self._analysis is None or key is None:
            return None
        return next((entry for entry in self._analysis.assessments if entry.scan_local_key == key), None)

    def _match_entry_lines(self, key: Optional[str]) -> List[Tuple[str, str]]:
        """The selected title's match lines with their hover tips: the line names the match and its
        runtime, the tip names the source and — for a DVDCompare match — the release it came from."""
        assessment = self._assessment_for(key) if key is not None else None
        if assessment is None:
            return []
        match = self._analysis.match if self._analysis is not None else None
        release = match.release if match is not None else None
        return _match_entries(assessment, release.name if release is not None else None)

    def _effective_assessments(self) -> Tuple[TitleAssessment, ...]:
        """The scan's assessments with the user's classification corrections applied."""
        if self._analysis is None:
            return ()
        if not self._classification_overrides:
            return self._analysis.assessments
        return tuple(
            replace(assessment, classification=self._classification_overrides[assessment.scan_local_key])
            if assessment.scan_local_key in self._classification_overrides
            else assessment
            for assessment in self._analysis.assessments
        )

    def _proposed_filename(self, key: str) -> str:
        """The filename the current naming proposes for the title, extension included."""
        proposal = self._naming_by_key.get(key)
        if proposal is None or not proposal.filename_stem:
            return ""
        return proposal.filename_stem + ".mkv"

    def _record_name_decision(self, item: QTreeWidgetItem) -> None:
        """Map what the Name field holds to a review decision: the proposal (or an empty field)
        stands for undecided, the engine's name for keeping the original, and any other text is an
        edit. Text that is one of the title's ranked candidates also resolves its match to it."""
        review = self._review
        key = item.data(0, _REVIEW_KEY_ROLE)
        if self._applying_analysis or review is None or key is None:
            return
        text = item.text(0)
        style = self._naming.style if self._naming is not None else self._settings.resolved_style()
        assessment = None
        if self._analysis is not None:
            assessment = next(
                (entry for entry in self._analysis.assessments if entry.scan_local_key == key), None
            )
        classification = assessment.classification if assessment is not None else ""
        for candidate in review.match_candidates(key):
            display = _candidate_display(candidate, style, classification)
            # The raw label, the grouped name the dropdown shows, and the grouped name with its
            # runtime all stand for the candidate — a pick saves the grouped form.
            if text in (candidate.label, _candidate_label(display), display):
                review.resolve_match(key, candidate)
                break
        proposal = self._naming_by_key.get(key)
        if proposal is None:
            return
        original = item.data(0, Qt.ItemDataRole.UserRole + 4)
        prior = review.decision(key).name_status
        if not text.strip() or text == proposal.display_name:
            review.reset_name(key)
        elif text == original:
            review.keep_original(key)
        else:
            review.edit(key, text)
        # A name decision that moves off the proposal is intent to keep: an unchecked title the
        # user renamed becomes checked. Unchecking afterwards stands — the status does not move.
        status = review.decision(key).name_status
        if status != prior and status != PROPOSED and item.checkState(0) != Qt.CheckState.Checked:
            item.setCheckState(0, Qt.CheckState.Checked)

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
    def _engine_finished(self) -> None:
        """The engine worker's operation has ended — the rip, or a scan's engine phase. A scan
        hands its titles to the catalog worker the moment they land, so the engine ending does
        not end the visible operation; the window stands down once both sides are idle."""
        self._engine_job = False
        self._operation_settled()

    @Slot()
    def _catalog_finished(self) -> None:
        """The catalog worker's job has ended. Whatever ran left no analysis to land under its
        pick if it failed, so the running tag clears either way."""
        self._catalog_job = False
        self._running = None
        pending = self._pending_rematch
        self._pending_rematch = None
        if pending is not None and not self._close_requested:
            # A pick for a version never computed yet waited for the catalog worker: it fires the
            # moment the running job ends — beside a rip still going, engine-wise. A close drops
            # it: the window is going, and the pick's analysis would land nowhere.
            self._start_rematch(pending)
        self._operation_settled()

    def _operation_settled(self) -> None:
        """One side's operation has ended: the window stands down only when both workers are idle."""
        if self._engine_job or self._catalog_job:
            return
        self._set_busy(False)
        if self.progress_bar.maximum() == 0:
            # The analysis marquee ended without an analysis landing (a failure or a cancel).
            self._reset_progress()
        if self._close_requested:
            # The window is going: shutdown closes the engine session and ends the threads.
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
        self.progress_bar.setRange(0, maximum)
        self.progress_bar.setValue(progress.current)
        self.total_bar.setRange(0, maximum)
        self.total_bar.setValue(progress.total)
        self._current_name_label.setText(progress.current_name)
        self._total_name_label.setText(progress.total_name)
        if progress.no_time:
            # The engine said this stage carries no meaningful time; the labels stay
            # cleared until the next job resets the timing, the way the stock GUI does.
            self._current_timing.disable_time()
            self._total_timing.disable_time()
            self._current_time_label.setText("")
            self._total_time_label.setText("")
        else:
            text = self._current_timing.update(progress.current, maximum)
            if text is not None:
                self._current_time_label.setText(text)
            text = self._total_timing.update(progress.total, maximum)
            if text is not None:
                self._total_time_label.setText(text)
        by_code = {code: (label, value) for code, label, value in progress.info}
        read_rate = by_code.get(PROGRESS_ROW_READ_RATE)
        self._set_info_line(self._read_rate_label, [read_rate] if read_rate else [])
        file_pairs = [by_code[c] for c in (PROGRESS_ROW_SOURCE_FILE, PROGRESS_ROW_OUTPUT_FILE) if c in by_code]
        size_pairs = [by_code[c] for c in (PROGRESS_ROW_SOURCE_SIZE, PROGRESS_ROW_OUTPUT_SIZE) if c in by_code]
        self._set_info_line(self._file_line_label, file_pairs)
        self._set_info_line(self._size_line_label, size_pairs)
        extra_pairs = [(label, value) for code, label, value in progress.info
                       if code not in _KNOWN_PROGRESS_ROW_CODES]
        self._set_info_line(self._extra_line_label, extra_pairs)
        source = by_code.get(PROGRESS_ROW_SOURCE)
        free = by_code.get(PROGRESS_ROW_FREE_SPACE)
        self._set_info_line(self._source_line_label, [source] if source else [])
        self._set_info_line(self._free_space_label, [free] if free else [])

    def _init_progress_bar(self) -> None:
        """Start idle: the bars stay in the layout at 0% with no text, so the window never looks like a
        job already finished and its size never jumps when a job starts or ends."""
        self._current_timing = ProgressTiming()
        self._total_timing = ProgressTiming()
        self._reset_progress()

    def _reset_progress(self) -> None:
        """Stop any leftover animation and clear the bars, names, times and info rows for the next job."""
        for bar in (self.progress_bar, self.total_bar):
            bar.setRange(0, 1000)
            bar.setValue(0)
            bar.setFormat("")
        self._current_name_label.setText("")
        self._current_time_label.setText("")
        self._total_name_label.setText("")
        self._total_time_label.setText("")
        for label in self._info_line_labels():
            label.setText("")
            label.setVisible(False)
        self._current_timing.reset()
        self._total_timing.reset()

    def _info_line(self) -> QLabel:
        label = QLabel("")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setVisible(False)
        return label

    def _info_line_labels(self) -> Tuple[QLabel, ...]:
        return (self._read_rate_label, self._file_line_label, self._size_line_label,
                self._extra_line_label, self._source_line_label, self._free_space_label)

    @staticmethod
    def _set_info_line(label: QLabel, pairs: List[Tuple[str, str]]) -> None:
        text = "    ".join("{}: {}".format(name, value) for name, value in pairs)
        label.setText(text)
        label.setVisible(bool(text))

    @staticmethod
    def _dedupe_grouped(output_names: Dict[int, str], title_folders: Dict[int, str]) -> Dict[int, str]:
        """Dedupe the wired filenames within each destination folder: the engine's convention,
        first title keeps the stem, later ones append their MakeMKV title number."""
        groups: Dict[str, List[Tuple[str, int]]] = {}
        for number, name in output_names.items():
            groups.setdefault(title_folders.get(number, ""), []).append((name, number))
        resolved = dict(output_names)
        for entries in groups.values():
            for (name, number), deduped in zip(entries, dedupe_output_names(entries)):
                resolved[number] = deduped
        return resolved

    def _existing_destinations(
        self, selected: List[int], output_names: Dict[int, str], title_folders: Dict[int, str], folder: Path
    ) -> List[str]:
        """The selected titles' output filenames that already exist at their destination.

        Every selected title counts, wired or not: a title without a wired name rips under the
        filename derived from its field, the engine's own guess. Case-insensitive, because
        Windows treats "Film.mkv" and "film.mkv" as the same file; one entry per distinct
        destination file, however many titles propose it.
        """
        found: List[str] = []
        seen: Set[Tuple[str, str]] = set()
        listings: Dict[str, Set[str]] = {}
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
            if title_number not in selected:
                continue
            name = output_names.get(title_number)
            if name is None:
                try:
                    name = filename_from_title_name(item.text(0))
                except ValueError:
                    continue
            rel = title_folders.get(title_number, "")
            root = str(folder / rel) if rel else str(folder)
            if root not in listings:
                try:
                    listings[root] = {entry.name.casefold() for entry in os.scandir(root)}
                except OSError:
                    listings[root] = set()
            folded = name.casefold()
            if folded in listings[root] and (root, folded) not in seen:
                seen.add((root, folded))
                found.append(name)
        return found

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
        Dict[int, str],
        Dict[Tuple[int, int], FrozenSet[str]],
    ]:
        """The rip's reviewed values: track selections, MakeMKV Name metadata, track names, output
        filenames, each title's destination folder relative to the output folder, and the MKV flag
        names the pane's checkboxes set.

        The Name metadata carries a title's text only when it differs from the engine's, as
        before. Output filenames and destinations follow `_wired_destination`: with an analysis every
        selected title carries its proposal's stem or its edit's re-rendered name under the library
        folder (and the extras subfolder); without one, only edited titles carry a name and every
        title rips flat, as it always did. The flags carry the tracks the user edited, the ones the
        selection rules force, and the ones the forced-subtitles sheet resolved to — the rest keep the
        engine's own flags.
        """
        track_selections: Dict[Tuple[int, int], bool] = {}
        title_names: Dict[int, str] = {}
        track_names: Dict[Tuple[int, int], str] = {}
        output_names: Dict[int, str] = {}
        title_folders: Dict[int, str] = {}
        track_flags: Dict[Tuple[int, int], FrozenSet[str]] = {}
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is None:
                continue
            title_number = int(item.data(0, Qt.ItemDataRole.UserRole))
            if title_number not in selected:
                continue
            if item.text(0) != item.data(0, Qt.ItemDataRole.UserRole + 4):
                title_names[title_number] = item.text(0)
            wired = self._wired_destination(item)
            if wired is not None:
                rel, filename = wired
                output_names[title_number] = filename
                title_folders[title_number] = rel
            elif item.text(0) != item.data(0, Qt.ItemDataRole.UserRole + 4):
                output_names[title_number] = filename_from_title_name(item.text(0))
            auto_forced = self._auto_forced_tracks(title_number)
            auto_default = self._auto_default_tracks(title_number)
            sheet_flagged = self._sheet_flagged_tracks.get(title_number, ())
            for child in _all_descendants(item):
                track_number = child.data(0, Qt.ItemDataRole.UserRole + 1)
                if track_number is None:
                    continue
                number = int(track_number)
                key = (title_number, number)
                track_selections[key] = child.checkState(0) == Qt.CheckState.Checked
                if child.text(1) != child.data(0, Qt.ItemDataRole.UserRole + 4):
                    track_names[key] = child.text(1)
                # An edited track carries its edits; the rules' own tracks and the sheet's carry
                # the scan's flags with theirs added, so the engine writes them; the rest keep the
                # engine's.
                if (
                    key in self._track_flag_edits
                    or number in auto_forced
                    or number in auto_default
                    or number in sheet_flagged
                ):
                    track_flags[key] = frozenset(self._track_flags_for(child))
        return track_selections, title_names, track_names, output_names, title_folders, track_flags

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 0 and item.parent() is None:
            if item.text(0) != item.data(0, Qt.ItemDataRole.UserRole + 4):
                # The Details panel recomputes the derived filename on refresh; warn here when the name
                # cannot produce one.
                try:
                    filename_from_title_name(item.text(0))
                except ValueError:
                    item.setToolTip(0, "Enter a non-empty title name to generate a filename.")
                else:
                    note = self._sheet_notes.get(int(item.data(0, Qt.ItemDataRole.UserRole)))
                    item.setToolTip(
                        0, "{} — {:s}".format(_TITLE_NAME_TOOLTIP, note) if note else _TITLE_NAME_TOOLTIP
                    )
                # A renamed title reads as identified: the dim lifts with the new name. The analysis's
                # own proposed names never lift it — only an edit outside the analysis does.
                if not self._applying_analysis and item.data(0, _UNIDENTIFIED_ROLE):
                    item.setData(0, _UNIDENTIFIED_ROLE, False)
            # The Name field is the review surface: whatever it holds is the decision.
            self._record_name_decision(item)
        # A toggle under a title moves that title's no-audio warning with the checks. The applying
        # pass refreshes it once at its end (`_render_analysis`).
        if self._audio_warning_titles and item.parent() is not None and not self._applying_analysis:
            self._refresh_audio_warnings()
        # Facts shown in the panel can change with a rename. An applying pass refreshes the pane once
        # at its end; a rebuild per write would churn its editors and pull focus off the tree.
        if item is self.title_tree.currentItem() and not self._applying_analysis:
            self._update_details_panel(item, item)
        self._update_actions()
        # A check toggle or a data write invalidates only the cell that changed, but the row background
        # spans every column: repaint the whole row so the tint stays uniform across it.
        row_rect = self.title_tree.visualItemRect(item)
        if row_rect.isValid():
            self.title_tree.viewport().update(row_rect)

    def _guard_mandatory_video(self, item: QTreeWidgetItem, column: int) -> None:
        """The mandatory video track has no checkbox; clicking where one would be must not toggle it."""
        if item.data(0, _MANDATORY_VIDEO_ROLE):
            item.setCheckState(0, Qt.CheckState.Checked)

    @Slot(QTreeWidgetItem)
    def _cascade_title_expansion(self, item: QTreeWidgetItem) -> None:
        """Expanding a title also expands the audio tracks beneath it that carry children — the
        derived streams one level deeper — so they show without a second click. Subtitle rows stay
        collapsed: their derived forced variants would clutter the tree, and a collapsed row is
        still checked and still rides the rip. Track rows expand on their own arrow alone."""
        if item.parent() is not None:
            return
        for descendant in _all_descendants(item):
            if descendant.childCount() and descendant.data(0, _TRACK_KIND_ROLE) == "Audio":
                descendant.setExpanded(True)

    def _edit_name_on_click(self, item: QTreeWidgetItem, column: int) -> None:
        # Only the Name area starts an edit: a click on the checkbox, branch arrow, or elsewhere on the
        # row must only select/toggle. The hit test uses the painted Name rect (column 0's Name on title
        # rows, the column 1-4 band on track rows) against the click position the tracker recorded.
        name_rect = self._title_delegate._name_hit_rect(item)
        if name_rect.isValid() and name_rect.contains(self._last_click_pos):
            self.title_tree.editItem(item, self._title_delegate._name_column(item))

    def _set_all_selected(self, selected: bool) -> None:
        state = Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked
        for index in range(self.title_tree.topLevelItemCount()):
            item = self.title_tree.topLevelItem(index)
            if item is not None:
                item.setCheckState(0, state)
        self._update_actions()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        # Engine-facing controls stand down while an operation runs. The review surface does not:
        # the tree, its row controls, and the version combos are local work, never engine work, so
        # browsing the scan — selecting rows, expanding them, reading the details pane, picking
        # another version — stays live through a rip, the way the stock GUI keeps its title tree
        # live during a job. A pick runs beside the rip; only another catalog job holds it.
        self.scan_button.setEnabled(not busy)
        self.source_selector.set_enabled(not busy)
        self.output_edit.setEnabled(not busy)
        self.browse_button.setEnabled(not busy)
        self.settings_button.setEnabled(not busy)
        # The selection combos only carry a choice while an analysis stands to re-match against.
        self.page_combo.setEnabled(self._analysis is not None)
        self.release_combo.setEnabled(self._analysis is not None)
        self.disc_combo.setEnabled(self._analysis is not None)
        self.select_all_button.setEnabled(self._has_scan)
        self.select_none_button.setEnabled(self._has_scan)
        self.expand_all_button.setEnabled(self._has_scan)
        self.collapse_all_button.setEnabled(self._has_scan)
        self.cancel_button.setEnabled(busy)
        self._update_actions()

    @Slot()
    def _update_actions(self, *_args: object) -> None:
        self._update_selection_count()
        # The search needs a scan to search: the field stands empty and disabled until one lands.
        self.search_button.setEnabled(self._has_scan and not self._busy)
        # The reload needs an analysis to restore onto and a logged rip to restore from: it stands
        # greyed until the log holds a record for this disc, so it never promises state that is not
        # there. A running rip does not hold it: the rip's own decisions are committed at its gate,
        # so a restore re-stands the screen — and the next rip — on an earlier one while the user
        # keeps browsing.
        self.reload_button.setEnabled(self._analysis is not None and self._rip_record is not None)
        self.rip_button.setEnabled(
            self._has_scan and not self._busy and bool(self._selected_title_numbers())
        )

    def _update_selection_count(self) -> None:
        """The action row's tally: how many of the scan's titles carry a check, beside what the rip
        would take. Empty until a scan lands."""
        if not self._has_scan:
            self.selection_label.setText("")
            return
        total = self.title_tree.topLevelItemCount()
        checked = sum(
            1
            for index in range(total)
            if (row := self.title_tree.topLevelItem(index)) is not None
            and row.checkState(0) == Qt.CheckState.Checked
        )
        self.selection_label.setText("{:d} of {:d} title(s) selected".format(checked, total))

    def _restore_window_geometry(self) -> None:
        """The window comes back the size and position the user left it; nothing saved, saved data
        that is no geometry any more, or a position landing on no screen — a monitor unplugged
        since — all fall back to the default size, centered on the primary screen."""
        saved = QByteArray.fromBase64(self._settings.window_geometry.encode("ascii", "ignore"))
        if self.restoreGeometry(saved) and self._geometry_on_a_screen():
            return
        self._place_window_at_default()

    def _geometry_on_a_screen(self) -> bool:
        """True when the window's rectangle overlaps a screen's usable area."""
        rect = self.frameGeometry()
        return any(screen.availableGeometry().intersects(rect) for screen in QGuiApplication.screens())

    def _place_window_at_default(self) -> None:
        """The default size, centered on the primary screen: where unusable geometry falls back
        to, and what the settings dialog's reset button stands the window at."""
        self.resize(*DEFAULT_WINDOW_SIZE)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.move(available.center() - QPoint(self.width() // 2, self.height() // 2))

    def _restore_splitter_state(self) -> None:
        """The tree/details split comes back the width the user left it; nothing saved, or saved
        data that is not a state, leaves the build's own split standing."""
        saved = QByteArray.fromBase64(self._settings.splitter_state.encode("ascii", "ignore"))
        if saved:
            self._tree_splitter.restoreState(saved)

    @Slot()
    def _reset_window_size(self) -> None:
        """The settings dialog's reset button: the window stands at its default size and split
        again, and the saved layout is dropped — the reset stands until the user leaves a new one."""
        self._place_window_at_default()
        self._tree_splitter.setSizes(list(DEFAULT_TREE_SPLIT))
        self._settings = replace(self._settings, window_geometry="", splitter_state="")
        try:
            save_settings(self._settings_path, self._settings)
        except OSError:
            pass

    @Slot()
    def _clear_catalog_cache(self) -> None:
        """The settings dialog's catalog-cache button: drop every cached lookup so the next scan
        re-fetches; the log carries how many entries stood."""
        removed = FileCache(default_cache_dir()).clear()
        if removed:
            self._append_message("Cleared the catalog cache: {:d} entries removed.".format(removed))
        else:
            self._append_message("The catalog cache was already empty.")

    def _save_window_layout(self) -> None:
        """Persist the window's size, position and split with the settings on the way out; a
        failed write never keeps the window from closing."""
        geometry = bytes(self.saveGeometry().toBase64().data()).decode("ascii")
        if not geometry:
            return
        splitter = bytes(self._tree_splitter.saveState().toBase64().data()).decode("ascii")
        try:
            save_settings(
                self._settings_path,
                replace(self._settings, window_geometry=geometry, splitter_state=splitter),
            )
        except OSError:
            pass

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._allow_close:
            self._save_window_layout()
            event.accept()
            return
        event.ignore()
        self._close_requested = True
        if self._engine_job:
            self._worker.request_cancel()
            self.status_label.setText("Cancelling before exit…")
        elif not self._catalog_job:
            # Nothing left to wait for; a running catalog job ends the shutdown through
            # `_operation_settled` when it finishes.
            self.shutdown_requested.emit()

    @Slot()
    def _thread_stopped(self) -> None:
        # The engine thread is down; the catalog thread's loop ends with it so the window can go.
        self._catalog_thread.quit()
        self._allow_close = True
        self.close()
