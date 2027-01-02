"""The settings dialog: Metadata / Naming / Audio / Selection / Output tabs.

The dialog edits a copy of the app settings and hands the result back through `settings()`;
nothing is written until the main window accepts the dialog. The combos only offer the registered
presets, so the only value worth validating here is the output folder — the rip gate would reject
an empty one anyway, and rejecting it here keeps the mistake where the user made it.

The Naming tab carries the customization knobs on top of the selected preset and a live preview:
the library folder, the main file and an extras path, rebuilt from the current widget values through
`naming.preview()`, so the knobs show what they do without a scan.

The Audio tab carries the audio-track renaming: the toggles that gate it, the parts the derived
name is built from (codec, channels, language), the preferred language the language tag filters
against, and the codec-name mapping the engine codecs' display names come from.

The Selection tab carries the selection preferences: which cut to prefer when a disc carries
several, how a play-all playlist and its parts are selected, and the length under which a
play-all counts as short. It also carries the scan's minimum title length — the one setting
sent to MakeMKV, per session only, never written to its settings — and the review tree's
default track selection: "default" defers to MakeMKV's own selection for that kind of track,
the other choices DiscPilot makes itself, when the disc is scanned and when settings are
saved.

The knobs follow the selected preset until the user touches one: each checkbox shows the preset's
effective value and pins it when toggled. The follow-preset entries name the selected server
("Jellyfin default"), each group carries a Reset button back to the preset's values, and changing
the server style releases every pin and resets every group.
"""

from dataclasses import replace
from typing import Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from discpilot import naming
from discpilot.naming import (
    BOTH,
    FOLDERS,
    SEPARATOR_BRACES,
    SEPARATOR_BRACKETS,
    SEPARATOR_DOT,
    SEPARATOR_HYPHEN,
    STYLES,
    SUFFIX,
)
from discpilot.settings import (
    DEFAULT_OUTPUT_FOLDER,
    MIN_TITLE_LENGTH_RANGE,
    NAMING_KNOBS,
    PLAY_ALL_MINUTES_RANGE,
    AppSettings,
)

# The Extras folder combo's data for "one folder with a custom name"; the name itself lives in
# the adjacent edit and is what gets persisted.
_SINGLE_FOLDER = "__single__"
_DEFAULT_EXTRAS_FOLDER = "Extras"

# The preferred-language combo's shortcuts; the combo is editable, so any language the engine
# reports can be typed in, and the typed text is what gets persisted.
_COMMON_LANGUAGES = (
    "English",
    "Spanish",
    "French",
    "German",
    "Italian",
    "Portuguese",
    "Russian",
    "Chinese",
    "Japanese",
    "Korean",
)

# The attribute checkboxes, in display order: the settings field and the label it carries.
_KNOB_LABELS = (
    ("year_in_folder", "Year in the folder name"),
    ("year_in_file", "Year in the file name"),
    ("edition_in_file", "Edition in the file name"),
    ("include_id", "External id tag"),
    ("include_resolution", "Resolution tag (2160p)"),
    ("include_audio", "Audio tag (codec)"),
)


class SettingsDialog(QDialog):
    """One settings edit session: `settings()` returns the values the widgets now hold."""

    # The window's own escape hatch beside the dialog's buttons: the main window stands the window
    # at its default size again and drops the saved geometry. Not a settings value — no OK needed.
    window_reset_requested = Signal()

    # The Metadata tab's catalog-cache button carries the same shape: the main window drops the
    # cached catalog lookups on the spot. Not a settings value — no OK needed.
    cache_clear_requested = Signal()

    # The Selection tab's track-selection toggles, assigned in _selection_tab from its toggles table.
    prefer_multichannel_check: QCheckBox
    prefer_lossless_check: QCheckBox
    forced_subtitles_check: QCheckBox
    secondary_video_check: QCheckBox

    def __init__(self, settings: AppSettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(460)
        self._settings = settings

        self._tabs = QTabWidget(self)
        self._rebuild_tabs()
        # After every tab exists: seeding and the preview read the dialog's widgets through settings().
        self._seed_knob_checks()
        self._on_naming_change()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Reset,
            parent=self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        # PySide6 has no resetRequested on the button box; the button's own click carries it.
        reset_button = buttons.button(QDialogButtonBox.StandardButton.Reset)
        if reset_button is not None:
            reset_button.clicked.connect(self._reset_to_defaults)
        reset_window_button = QPushButton("Reset window size")
        buttons.addButton(reset_window_button, QDialogButtonBox.ButtonRole.ResetRole)
        reset_window_button.clicked.connect(self.window_reset_requested.emit)

        layout = QVBoxLayout(self)
        layout.addWidget(self._tabs)
        layout.addWidget(buttons)

    def _rebuild_tabs(self) -> None:
        """(Re)build every tab page from its builder under the current settings."""
        while self._tabs.count():
            page = self._tabs.widget(0)
            self._tabs.removeTab(0)
            if page is not None:
                page.deleteLater()
        for name, builder in (
            ("Metadata", self._metadata_tab),
            ("Naming", self._naming_tab),
            ("Audio", self._audio_tab),
            ("Selection", self._selection_tab),
            ("Output", self._output_tab),
        ):
            self._tabs.addTab(builder(), name)

    def _reset_to_defaults(self) -> None:
        """Return every tab to a freshly built page standing at the app defaults. The dialog
        stays open: the values are the user's to review before OK, and Cancel still backs out."""
        self._settings = AppSettings()
        self._rebuild_tabs()
        self._seed_knob_checks()
        self._on_naming_change()

    def settings(self) -> AppSettings:
        """The edited settings: the opening values with each widget's current state applied.

        The knob values are the pins, not the checkbox states: an untouched checkbox hands back
        None (follow the preset), a toggled one its bool.
        """
        extras_folder = self.extras_folder_combo.currentData()
        if extras_folder == _SINGLE_FOLDER:
            extras_folder = self.extras_folder_edit.text().strip() or _DEFAULT_EXTRAS_FOLDER
        return replace(
            self._settings,
            tmdb_api_key=self.tmdb_key_edit.text().strip(),
            naming_style=self.style_combo.currentData(),
            extras_style=self.extras_combo.currentData(),
            extras_folder=extras_folder,
            tag_separator=self._separator_pin,
            group_features=self.group_features_check.isChecked(),
            group_trailers=self.group_trailers_check.isChecked(),
            cut_preference=self.cut_preference_combo.currentData(),
            play_all_mode=self.play_all_mode_combo.currentData(),
            play_all_minutes=self.play_all_spin.value(),
            seed_selection=self.seed_selection_combo.currentData(),
            track_codec_names=self._codec_name_pairs(),
            rename_audio_tracks=self.rename_audio_check.isChecked(),
            rename_commentary=self.rename_commentary_check.isChecked(),
            use_forced_subs_sheet=self.forced_subs_sheet_check.isChecked(),
            audio_name_codec=self.audio_codec_check.isChecked(),
            audio_name_channels=self.audio_channels_check.isChecked(),
            audio_name_language=self.audio_language_check.isChecked(),
            language_only_for_non_preferred=self.language_for_others_check.isChecked(),
            preferred_language=self.preferred_language_combo.currentText().strip(),
            descriptive_audio_name=self.descriptive_name_edit.text().strip(),
            min_title_length=self.min_title_spin.value(),
            audio_language=self.audio_language_combo.currentData(),
            subtitle_selection=self.subtitle_selection_combo.currentData(),
            core_audio=self.core_audio_combo.currentData(),
            prefer_multichannel=self.prefer_multichannel_check.isChecked(),
            prefer_lossless=self.prefer_lossless_check.isChecked(),
            select_forced_subtitles=self.forced_subtitles_check.isChecked(),
            select_secondary_video=self.secondary_video_check.isChecked(),
            output_folder=self.output_edit.text().strip(),
            **self._knob_pins,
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
        self.forced_subs_sheet_check = QCheckBox("Look discs up on the forced-subtitles sheet")
        self.forced_subs_sheet_check.setToolTip(
            "After a scan, check the disc's titles against a community-maintained sheet that tracks "
            "which releases carry forced subtitles and which need the forced flag on. A title on the "
            "sheet displays a subtitles icon, and the sheet's note on it joins the row's "
            "tooltip. A row that names one of the disc's tracks gets that track selected and "
            "includes the forced flag; a row that matches no track says to review the subtitle "
            "tracks by hand. The sheet is fetched on first use and kept for a week before being refreshed."
        )
        self.forced_subs_sheet_check.setChecked(self._settings.use_forced_subs_sheet)
        form.addRow(self.forced_subs_sheet_check)
        cache_note = QLabel(
            "Catalog data (TheDiscDB, DVDCompare, etc) are cached for re-scans, but purged periodically. "
            "Manual clearing deletes all cached entries; the next scan fetches what it needs again."
        )
        cache_note.setWordWrap(True)
        form.addRow(cache_note)
        self.clear_cache_button = QPushButton("Clear catalog cache")
        self.clear_cache_button.setToolTip(
            "Delete the cached DVDCompare, TheDiscDB and forced-subtitles sheet entries. "
            "Takes effect at once; the settings above are untouched."
        )
        self.clear_cache_button.clicked.connect(self.cache_clear_requested.emit)
        form.addRow(self.clear_cache_button)
        return page

    def _naming_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.style_combo = QComboBox()
        for style in STYLES.values():
            self.style_combo.addItem(style.server, style.key)
        self.style_combo.setCurrentIndex(max(0, self.style_combo.findData(self._settings.naming_style)))
        form.addRow("Server style", self.style_combo)
        layout.addLayout(form)

        # The follow-preset entries name the selected server ("Jellyfin default"); their text is
        # refreshed on build and whenever the server style changes.
        extras = QGroupBox("Extras")
        extras_form = QFormLayout(extras)
        self.extras_combo = QComboBox()
        self.extras_combo.addItem("default", None)
        self.extras_combo.addItem("Category folders", FOLDERS)
        self.extras_combo.addItem("Inline suffix", SUFFIX)
        self.extras_combo.addItem("Folder and suffix", BOTH)
        self.extras_combo.setCurrentIndex(max(0, self.extras_combo.findData(self._settings.extras_style)))
        extras_form.addRow("Style", self.extras_combo)
        self.extras_folder_combo = QComboBox()
        self.extras_folder_combo.addItem("default", None)
        self.extras_folder_combo.addItem("Category folders", "")
        self.extras_folder_combo.addItem("One folder", _SINGLE_FOLDER)
        self.extras_folder_combo.setCurrentIndex(self._extras_folder_index())
        extras_form.addRow("Folder", self.extras_folder_combo)
        self.extras_folder_edit = QLineEdit(self._settings.extras_folder or "")
        self.extras_folder_edit.setPlaceholderText(_DEFAULT_EXTRAS_FOLDER)
        extras_form.addRow("Folder name", self.extras_folder_edit)
        self.extras_reset_button = QPushButton("Reset")
        self.extras_reset_button.setToolTip("Back to the server's extras defaults")
        self.extras_reset_button.clicked.connect(self._reset_extras)
        extras_form.addRow(self.extras_reset_button)
        layout.addWidget(extras)

        # Grouping names grouped features after the heading the page lists them under, and the
        # trailers toggle beneath it prefixes every trailer instead. App behaviour, not a preset
        # value, so there is nothing to follow and no reset.
        grouping = QGroupBox("Grouping")
        grouping_form = QFormLayout(grouping)
        self.group_features_check = QCheckBox("Group features under their parent heading")
        self.group_features_check.setToolTip("A feature listed under a heading is named \"Heading - feature\"")
        self.group_trailers_check = QCheckBox("Prefix trailers with \"Trailers - \"")
        self.group_features_check.setChecked(self._settings.group_features)
        self.group_trailers_check.setChecked(self._settings.group_trailers)
        self.group_features_check.toggled.connect(self._on_grouping_change)
        grouping_form.addRow(self.group_features_check)
        grouping_form.addRow(self.group_trailers_check)
        self._on_grouping_change()
        layout.addWidget(grouping)

        attributes = QGroupBox("Attributes in names")
        box = QVBoxLayout(attributes)
        grid = QGridLayout()
        self._knob_checks = {}
        self._knob_pins = {field: getattr(self._settings, field) for field in NAMING_KNOBS}
        self._separator_pin = self._settings.tag_separator
        self._seeding = False
        for column, (field, label) in enumerate(_KNOB_LABELS):
            check = QCheckBox(label)
            check.toggled.connect(lambda checked, name=field: self._on_knob_toggled(name, checked))
            self._knob_checks[field] = check
            grid.addWidget(check, column // 2, column % 2)
        box.addLayout(grid)
        self.knobs_reset_button = QPushButton("Reset")
        self.knobs_reset_button.setToolTip("Back to the server's attribute defaults")
        self.knobs_reset_button.clicked.connect(self._reset_attribute_knobs)
        box.addWidget(self.knobs_reset_button, alignment=Qt.AlignmentFlag.AlignLeft)
        # The separator shapes every file-name label; the servers' docs accept hyphen, dot and
        # square brackets as version-label separators, braces being Plex's tag shape.
        separator_row = QHBoxLayout()
        separator_row.addWidget(QLabel("Label separator"))
        self.separator_combo = QComboBox()
        self.separator_combo.addItem("default", None)
        self.separator_combo.addItem("Hyphen  ( - 2160p)", SEPARATOR_HYPHEN)
        self.separator_combo.addItem("Dot  (.2160p)", SEPARATOR_DOT)
        self.separator_combo.addItem("Square brackets  ( [2160p])", SEPARATOR_BRACKETS)
        self.separator_combo.addItem("Curly braces  ( {2160p})", SEPARATOR_BRACES)
        self.separator_combo.setCurrentIndex(self._separator_index())
        separator_row.addWidget(self.separator_combo, 1)
        self.separator_reset_button = QPushButton("Reset")
        self.separator_reset_button.setToolTip("Back to the server's separator default")
        self.separator_reset_button.clicked.connect(self._reset_separator)
        separator_row.addWidget(self.separator_reset_button)
        box.addLayout(separator_row)
        layout.addWidget(attributes)
        self._refresh_default_labels()

        # One caption/value row per line: the captions share a column, so every previewed name
        # starts at the same x however wide the captions are.
        preview = QGroupBox("Preview")
        grid = QGridLayout(preview)
        # Without stretch factors the grid shares the width equally; the captions want only
        # their own width and the values everything else.
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)
        self.preview_labels = {}
        for row, caption in enumerate(("Folder:", "Movie:", "Extras:")):
            caption_label = QLabel(caption)
            caption_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            value = QLabel()
            value.setWordWrap(True)
            grid.addWidget(caption_label, row, 0)
            grid.addWidget(value, row, 1)
            self.preview_labels[caption.rstrip(":")] = value
        layout.addWidget(preview)
        layout.addStretch(1)

        # Choosing another server follows that preset: every pin releases and every group
        # resets to the new preset's effective values.
        self.style_combo.currentIndexChanged.connect(self._reset_knobs_to_preset)
        self.extras_combo.currentIndexChanged.connect(self._on_naming_change)
        self.extras_folder_combo.currentIndexChanged.connect(self._on_naming_change)
        self.extras_folder_edit.textChanged.connect(self._on_naming_change)
        self.separator_combo.currentIndexChanged.connect(self._on_separator_changed)
        return page

    def _separator_index(self) -> int:
        """The combo's index for the persisted separator: None follows the preset's default."""
        value = self._settings.tag_separator
        return 0 if value is None else max(0, self.separator_combo.findData(value))

    def _on_grouping_change(self) -> None:
        # The trailers prefix sits beneath the grouping toggle: flattening turns both off.
        self.group_trailers_check.setEnabled(self.group_features_check.isChecked())

    def _on_separator_changed(self) -> None:
        self._separator_pin = self.separator_combo.currentData()
        self._on_naming_change()

    def _extras_folder_index(self) -> int:
        """The Extras folder combo's index for the persisted value: None follows, "" categorizes."""
        value = self._settings.extras_folder
        if value is None:
            return 0
        if value == "":
            return 1
        return 2

    def _effective_knobs(self) -> Dict[str, bool]:
        """What each knob resolves to right now: the pin when set, the selected preset's value otherwise."""
        resolved = self.settings().resolved_style()
        return {field: bool(getattr(resolved, field)) for field in NAMING_KNOBS}

    def _seed_knob_checks(self) -> None:
        """Show the effective knob values in the checkboxes without pinning anything."""
        effective = self._effective_knobs()
        self._seeding = True
        try:
            for field, check in self._knob_checks.items():
                check.setChecked(effective[field])
        finally:
            self._seeding = False

    def _on_knob_toggled(self, field: str, checked: bool) -> None:
        if self._seeding:
            return
        self._knob_pins[field] = checked
        self._on_naming_change()

    def _reset_knobs_to_preset(self) -> None:
        """Follow the newly selected server preset: every pin releases and every group resets."""
        self._refresh_default_labels()
        self._reset_attribute_knobs()
        self._reset_separator()
        self._reset_extras()

    def _refresh_default_labels(self) -> None:
        """Name the follow-preset entries after the selected server ("Jellyfin default")."""
        server = STYLES[self.style_combo.currentData()].server
        for combo in (self.extras_combo, self.extras_folder_combo, self.separator_combo):
            combo.setItemText(0, "{} default".format(server))

    def _reset_attribute_knobs(self) -> None:
        """Release every attribute pin: the checkboxes snap back to the preset's values."""
        self._knob_pins = {field: None for field in NAMING_KNOBS}
        self._seed_knob_checks()
        self._on_naming_change()

    def _reset_separator(self) -> None:
        """Release the separator pin: follow the preset's default."""
        self._separator_pin = None
        self.separator_combo.setCurrentIndex(0)
        self._on_naming_change()

    def _reset_extras(self) -> None:
        """Follow the preset's extras rules: style and folder back to following, name cleared."""
        self.extras_combo.setCurrentIndex(0)
        self.extras_folder_combo.setCurrentIndex(0)
        self.extras_folder_edit.setText("")
        self._on_naming_change()

    def _on_naming_change(self) -> None:
        """Keep the extras-folder controls coherent and rebuild the preview."""
        single = self.extras_folder_combo.currentData() == _SINGLE_FOLDER
        suffix = self.extras_combo.currentData() == SUFFIX
        # The inline suffix style files extras next to the film, so no folder choice applies.
        self.extras_folder_combo.setEnabled(not suffix)
        self.extras_folder_edit.setEnabled(single and not suffix)
        folder, movie, extras = naming.preview(self.settings().resolved_style())
        self.preview_labels["Folder"].setText(folder)
        self.preview_labels["Movie"].setText(movie)
        self.preview_labels["Extras"].setText(extras)

    def _audio_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.rename_audio_check = QCheckBox("Rename audio tracks")
        self.rename_audio_check.setToolTip(
            "Give each audio track a name derived from its codec, channels and language. "
            "Off retains the default name."
        )
        self.rename_audio_check.setChecked(self._settings.rename_audio_tracks)
        self.rename_commentary_check = QCheckBox("Rename commentary tracks")
        self.rename_commentary_check.setToolTip(
            "Identify commentary tracks and name them from the catalog. Commentary also rides into "
            "the review tree's pre-checked selection, whatever the Selection tab's choices."
        )
        self.rename_commentary_check.setChecked(self._settings.rename_commentary)
        layout.addWidget(self.rename_audio_check)
        layout.addWidget(self.rename_commentary_check)

        # The name's parts, in display order: what the derived name is built from.
        parts = QGroupBox("Name parts")
        parts_row = QHBoxLayout(parts)
        self.audio_codec_check = QCheckBox("Codec")
        self.audio_codec_check.setToolTip('"DD 5.1" — the codec (renamed by the mapping below)')
        self.audio_channels_check = QCheckBox("Channels")
        self.audio_channels_check.setToolTip('"5.1" — the channel layout the engine reports, '
                                             'parenthetical modifiers stripped')
        self.audio_language_check = QCheckBox("Language")
        self.audio_language_check.setToolTip('"(English)" — a trailing language tag')
        self.audio_codec_check.setChecked(self._settings.audio_name_codec)
        self.audio_channels_check.setChecked(self._settings.audio_name_channels)
        self.audio_language_check.setChecked(self._settings.audio_name_language)
        for check in (self.audio_codec_check, self.audio_channels_check, self.audio_language_check):
            parts_row.addWidget(check)
        parts_row.addStretch(1)
        layout.addWidget(parts)

        # The language tag's filter: the preferred language the tag is only added against.
        self.language_for_others_check = QCheckBox("Language only on tracks that aren't the preferred language")
        self.language_for_others_check.setChecked(self._settings.language_only_for_non_preferred)
        layout.addWidget(self.language_for_others_check)

        # The preferred language is its own setting, not one of the renaming's parts: language
        # preferences reach past naming — audio and subtitles alike — and it stays enabled
        # throughout.
        language_row = QHBoxLayout()
        language_row.addWidget(QLabel("Preferred language"))
        self.preferred_language_combo = QComboBox()
        self.preferred_language_combo.setEditable(True)
        self.preferred_language_combo.setToolTip(
            "The language you want the disc's audio and subtitles in; a track already in it "
            "doesn't take the name's language tag"
        )
        for language in _COMMON_LANGUAGES:
            self.preferred_language_combo.addItem(language)
        # An editable combo stands at its first item when populated; an empty persisted language
        # wants the line edit empty, not "English".
        self.preferred_language_combo.setCurrentText(self._settings.preferred_language)
        language_row.addWidget(self.preferred_language_combo, 1)
        layout.addLayout(language_row)

        # The label the disc's audio-description track takes; emptying the field falls back to the
        # default on load.
        descriptive_row = QHBoxLayout()
        descriptive_row.addWidget(QLabel("Descriptive audio name"))
        self.descriptive_name_edit = QLineEdit(self._settings.descriptive_audio_name)
        self.descriptive_name_edit.setToolTip(
            "The name the disc's audio-description track takes; empty means the default "
            "(Descriptive Audio)"
        )
        descriptive_row.addWidget(self.descriptive_name_edit, 1)
        layout.addLayout(descriptive_row)

        note = QLabel(
            "The display name each engine codec takes in audio track names. Lookups are "
            "case-insensitive; a codec without a row keeps its engine text."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.codec_table = QTableWidget(0, 2)
        self.codec_table.setHorizontalHeaderLabels(("Engine codec", "Track name"))
        self.codec_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for codec, name in self._settings.track_codec_names.items():
            self._add_codec_row(codec, name)
        row_buttons = QHBoxLayout()
        add_button = QPushButton("Add")
        add_button.clicked.connect(lambda: self._add_codec_row("", ""))
        row_buttons.addWidget(add_button)
        remove_button = QPushButton("Remove")
        remove_button.setToolTip("Remove the selected rows")
        remove_button.clicked.connect(self._remove_codec_rows)
        row_buttons.addWidget(remove_button)
        row_buttons.addStretch(1)
        layout.addWidget(self.codec_table, 1)
        layout.addLayout(row_buttons)

        # The parts, the mapping, the descriptive label and the language tag's filter shape the
        # derived name, so they stand only while renaming is on; the filter only while the language
        # part itself is on. The preferred language stands on its own — its own setting, not one
        # of the parts.
        self.rename_audio_check.toggled.connect(self._refresh_audio_controls)
        self.audio_language_check.toggled.connect(self._refresh_audio_controls)
        self._refresh_audio_controls()
        return page

    def _refresh_audio_controls(self) -> None:
        renaming = self.rename_audio_check.isChecked()
        for widget in (self.audio_codec_check, self.audio_channels_check, self.audio_language_check,
                       self.descriptive_name_edit, self.codec_table):
            widget.setEnabled(renaming)
        self.language_for_others_check.setEnabled(renaming and self.audio_language_check.isChecked())

    def _add_codec_row(self, codec: str, name: str) -> None:
        row = self.codec_table.rowCount()
        self.codec_table.insertRow(row)
        for column, value in enumerate((codec, name)):
            self.codec_table.setItem(row, column, QTableWidgetItem(value))

    def _remove_codec_rows(self) -> None:
        for row in sorted({index.row() for index in self.codec_table.selectedIndexes()}, reverse=True):
            self.codec_table.removeRow(row)

    def _codec_name_pairs(self) -> Dict[str, str]:
        """The mapping the table holds: its non-empty pairs, keyed by engine codec."""
        pairs: Dict[str, str] = {}
        for row in range(self.codec_table.rowCount()):
            codec_item, name_item = self.codec_table.item(row, 0), self.codec_table.item(row, 1)
            if codec_item is None or name_item is None:
                continue
            codec, name = codec_item.text().strip(), name_item.text().strip()
            if codec and name:
                pairs[codec] = name
        return pairs

    def _selection_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.cut_preference_combo = QComboBox()
        self.cut_preference_combo.addItem("All cuts", "all")
        self.cut_preference_combo.addItem("Theatrical", "theatrical")
        self.cut_preference_combo.addItem("Extended", "extended")
        self.cut_preference_combo.addItem("Director's", "directors")
        self.cut_preference_combo.setCurrentIndex(
            max(0, self.cut_preference_combo.findData(self._settings.cut_preference))
        )
        self.cut_preference_combo.setToolTip(
            "Choose the cut you prefer when a disc has more than one. Cuts that don't match your "
            "preference won't be selected for you, but you can still select them yourself."
        )
        form.addRow("Preferred cut", self.cut_preference_combo)
        self.play_all_mode_combo = QComboBox()
        self.play_all_mode_combo.addItem("Automatic (by length)", "auto")
        self.play_all_mode_combo.addItem("Play-all and parts", "both")
        self.play_all_mode_combo.addItem("Play-all only", "play_all")
        self.play_all_mode_combo.addItem("Parts only", "parts")
        self.play_all_mode_combo.setCurrentIndex(
            max(0, self.play_all_mode_combo.findData(self._settings.play_all_mode))
        )
        self.play_all_mode_combo.setToolTip(
            "How a play-all playlist (one that contains multiple segments) is selected together with "
            "its parts. Automatic decides by length: a short play-all is selected and a long one is "
            "left for you to decide. The other choices ignore the length and always select both, only "
            "the playlist, or only the parts."
        )
        form.addRow("Play-all", self.play_all_mode_combo)
        low, high = PLAY_ALL_MINUTES_RANGE
        self.play_all_spin = QSpinBox()
        self.play_all_spin.setRange(low, high)
        self.play_all_spin.setValue(self._settings.play_all_minutes)
        self.play_all_spin.setSuffix(" min")
        self.play_all_spin.setToolTip(
            "Only used by Automatic: a play-all at or below this length is selected "
            "instead of its parts."
        )
        form.addRow("Short play-all up to", self.play_all_spin)
        # The length only applies when the mode is Automatic.
        self.play_all_mode_combo.currentIndexChanged.connect(self._on_play_all_mode_changed)
        self._on_play_all_mode_changed()
        self.seed_selection_combo = QComboBox()
        self.seed_selection_combo.addItem("Keeps only", "keeps")
        self.seed_selection_combo.addItem("Keeps and named matches", "named")
        self.seed_selection_combo.addItem("All titles", "all")
        self.seed_selection_combo.addItem("Nothing", "none")
        self.seed_selection_combo.setCurrentIndex(
            max(0, self.seed_selection_combo.findData(self._settings.seed_selection))
        )
        self.seed_selection_combo.setToolTip(
            "Which titles are checked after initial scan: titles classified as 'keep'; "
            "'keep' plus named matches classified as 'review', every title, or none."
        )
        form.addRow("Default selection", self.seed_selection_combo)
        layout.addLayout(form)

        scan = QGroupBox("Scan")
        scan_form = QFormLayout(scan)
        low, high = MIN_TITLE_LENGTH_RANGE
        self.min_title_spin = QSpinBox()
        self.min_title_spin.setRange(low, high)
        self.min_title_spin.setValue(self._settings.min_title_length)
        self.min_title_spin.setSuffix(" sec")
        self.min_title_spin.setToolTip(
            "Overrides MakeMKV's minimum title length setting. Determines the number of "
            "titles found when a disc is scanned. A title shorter than this length is ignored."
        )
        scan_form.addRow("Minimum title length", self.min_title_spin)
        layout.addWidget(scan)

        selection = QGroupBox("Default track selection")
        selection_layout = QVBoxLayout(selection)
        selection_note = QLabel(
            "Parameters for audio and subtitle track selection. Default uses MakeMKV's "
            "setting, while the other choices use additional DiscPilot settings below."
        )
        selection_note.setWordWrap(True)
        selection_layout.addWidget(selection_note)

        selection_form = QFormLayout()
        self.audio_language_combo = QComboBox()
        self.audio_language_combo.addItem("Default", "default")
        self.audio_language_combo.addItem("Preferred language", "preferred")
        self.audio_language_combo.addItem("All languages", "all")
        self.audio_language_combo.setCurrentIndex(
            max(0, self.audio_language_combo.findData(self._settings.audio_language))
        )
        self.audio_language_combo.setToolTip(
            "Which audio tracks the review tree pre-checks: MakeMKV's selection (Default), "
            "the preferred language from the Audio tab, or every language. With no preferred "
            "language set, the language choices match every track. A title whose audio is all "
            "in one language the preferred one is not selects that language anyway."
        )
        selection_form.addRow("Audio", self.audio_language_combo)

        self.subtitle_selection_combo = QComboBox()
        self.subtitle_selection_combo.addItem("Default", "default")
        self.subtitle_selection_combo.addItem("Preferred language", "preferred")
        self.subtitle_selection_combo.addItem("All languages", "all")
        self.subtitle_selection_combo.addItem("None", "none")
        self.subtitle_selection_combo.setCurrentIndex(
            max(0, self.subtitle_selection_combo.findData(self._settings.subtitle_selection))
        )
        self.subtitle_selection_combo.setToolTip(
            "Which subtitle tracks the review tree pre-checks: MakeMKV's selection (Default), "
            "the preferred language from the Audio tab, every language, or none. Forced subtitles "
            "are determined by the toggle below."
        )
        selection_form.addRow("Subtitles", self.subtitle_selection_combo)

        self.core_audio_combo = QComboBox()
        self.core_audio_combo.addItem("All core tracks", "all")
        self.core_audio_combo.addItem("Required only", "required")
        self.core_audio_combo.addItem("None", "none")
        self.core_audio_combo.setCurrentIndex(
            max(0, self.core_audio_combo.findData(self._settings.core_audio))
        )
        self.core_audio_combo.setToolTip(
            "Which core audio tracks to pre-check: all of them, none, or 'required only', ie "
            "the ones a player needs as a fallback — the DD core under a TrueHD track, "
            "for example. A DTS core under DTS-HD is never required: players decode it directly."
        )
        selection_form.addRow("Core audio", self.core_audio_combo)
        selection_layout.addLayout(selection_form)

        # The toggles in display order: the widget attribute, the settings field, the label and
        # what the choice does.
        toggles = (
            ("prefer_multichannel_check", "prefer_multichannel", "Prefer multichannel audio",
             "Leave mono and stereo tracks unselected when the same language has a multichannel "
             "track. With Prefer lossless also on, lossless decides first: only lossless tracks "
             "are kept."),
            ("prefer_lossless_check", "prefer_lossless", "Prefer lossless audio",
             "Leave lossy tracks unselected when the same language has a lossless track. With "
             "Prefer multichannel also on, this decides first: only lossless tracks are kept."),
            ("forced_subtitles_check", "select_forced_subtitles", "Select forced subtitles",
             "Also pre-check subtitle tracks marked as forced, inside the language choice above: "
             "the preferred language's forced tracks, or every language's under All languages."),
            ("secondary_video_check", "select_secondary_video", "Select secondary video tracks",
             "Also pre-check video tracks beyond the main one — the 3D multi-view (MVC) track on "
             "3D discs, for example."),
        )
        for attribute, field, label, tooltip in toggles:
            check = QCheckBox(label)
            check.setToolTip(tooltip)
            check.setChecked(getattr(self._settings, field))
            setattr(self, attribute, check)
            selection_layout.addWidget(check)
        layout.addWidget(selection)
        layout.addStretch(1)
        return page

    def _on_play_all_mode_changed(self) -> None:
        self.play_all_spin.setEnabled(self.play_all_mode_combo.currentData() == "auto")

    def _output_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        folder_row = QHBoxLayout()
        # The same default the main window's output row shows, so opening the dialog and pressing
        # OK with untouched naming knobs cannot trip the output-folder validation.
        self.output_edit = QLineEdit(self._settings.output_folder or DEFAULT_OUTPUT_FOLDER)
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