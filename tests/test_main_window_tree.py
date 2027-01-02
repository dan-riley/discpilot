import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPoint, Qt, Slot
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit

from discpilot.engine.adapter import ScannedTitle, ScannedTrack
from discpilot.analysis import DEFAULT_STYLE, DiscAnalysis
from discpilot.application.worker import RipRequest
from discpilot.classify import (
    CLUTTER,
    DELETED_SCENES,
    EXTRA,
    KEEP,
    MAIN_FEATURE,
    REVIEW,
    SKIP,
    TitleAssessment,
    classify_disc,
)
from discpilot.catalog.base import Disc, Feature, Release
from discpilot.commentary import BASIS_FEATURE_NOTE, BASIS_RELEASE_COMMENTARY, BASIS_SHAPE, CommentaryIdentification
from discpilot.discinfo import TrackFacts
from discpilot.matcher import CONF_HIGH, SOURCE_DVDIGNORE, SOURCE_THEDISCDB, DiscMatch, MatchCandidate
from discpilot.naming import propose_names
from discpilot.settings import AppSettings, save_settings
from discpilot.sheet import SheetRow
from discpilot.ui.main_window import (
    MainWindow,
    _UNIDENTIFIED_ROLE,
    _VERDICT_ROLE,
    _analysis_pairs,
    _match_entries,
    _release_audio_pairs,
    _with_release_audio,
)
from discpilot.ui.theme import verdict_tint
from builders import details_pairs, details_tooltips, flag_checks, make_disc, make_title


class _RipRequestCapture(QObject):
    def __init__(self):
        super().__init__()
        self.request = None

    @Slot(object)
    def receive(self, request):
        self.request = request


class MainWindowTreeTests(unittest.TestCase):
    def test_keyboard_navigation_single_click_edit_and_collapsed_titles(self):
        app = QApplication.instance() or QApplication([])
        # auto_scan_drives=False keeps the test from spawning a real engine process.
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=3,
                        name="First title",
                        duration="1:00",
                        size="1 GB",
                        chapters="4",
                        source="00003.mpls",
                        output_name="first.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 3: First title",
                    ),
                    ScannedTitle(
                        number=4,
                        name="Second title",
                        duration="0:45",
                        size="800 MB",
                        chapters="2",
                        source="00004.mpls",
                        output_name="second.mkv",
                        selected=True,
                        tracks=[
                            ScannedTrack(
                                number=0,
                                kind="Video",
                                name="Main movie",
                                selected=True,
                                tree_info="Video: HEVC 1080p",
                                label="HEVC English",
                                type="Video",
                                stream_flags=0,
                                details=(("Type", "Video"),),
                            ),
                            ScannedTrack(
                                number=1,
                                kind="Audio",
                                name="English",
                                selected=True,
                                tree_info="Audio: English, DTS-HD MA 5.1",
                                label="DTS-HD MA English",
                                type="Audio",
                                stream_flags=1024,
                                details=(
                                    ("Type", "Audio"),
                                    ("Name", "English"),
                                    ("Codec", "DTS-HD MA"),
                                    ("Channels", "6"),
                                ),
                            ),
                            ScannedTrack(
                                number=2,
                                kind="Audio",
                                name="DTS core",
                                selected=True,
                                tree_info="DTS DTS core English",
                                label="DTS English",
                                type="Audio (Core audio)",
                                stream_flags=2304,
                                parent=1,
                                details=(
                                    ("Type", "Audio"),
                                    ("Flags", "Core audio"),
                                ),
                            ),
                        ],
                        tree_info="Title 4: Second title",
                    ),
                ]
            )
            app.processEvents()

            first = window.title_tree.topLevelItem(0)
            second = window.title_tree.topLevelItem(1)
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertFalse(first.isExpanded())
            self.assertFalse(second.isExpanded())

            # Column 0 is the primary text column: the title Name for title
            # rows, the composed label (with the kind icon) for track rows.
            # The main video track has no checkbox and stays checked (always
            # in the rip); its row is flagged mandatory so the delegate paints
            # it without an indicator.
            video_row = second.child(0)
            self.assertEqual(video_row.text(0), "HEVC English")
            self.assertEqual(video_row.text(1), "Main movie")
            self.assertTrue(video_row.data(0, Qt.ItemDataRole.UserRole + 3))
            self.assertFalse(
                bool(video_row.flags() & Qt.ItemFlag.ItemIsUserCheckable)
            )
            self.assertEqual(video_row.checkState(0), Qt.CheckState.Checked)
            self.assertIsNotNone(video_row.icon(0))
            # No item-level foreground: a gray foreground made Qt's style
            # paint the row as disabled and blank its text; the delegate
            # paints every row's text itself in a fixed color.
            self.assertEqual(video_row.foreground(0).style(), Qt.BrushStyle.NoBrush)
            # Title rows fill the chapters/duration/size columns; column 1
            # carries the source instead of a redundant composed description.
            self.assertEqual(second.text(0), "Second title")
            self.assertEqual(second.text(1), "00004.mpls")
            self.assertEqual(second.text(2), "2")
            self.assertEqual(second.text(3), "0:45")
            self.assertEqual(second.text(4), "800 MB")
            track_row = second.child(1)
            self.assertEqual(track_row.text(0), "DTS-HD MA English")
            self.assertEqual(track_row.text(1), "English")
            self.assertTrue(
                bool(track_row.flags() & Qt.ItemFlag.ItemIsUserCheckable)
            )
            # Track Names stay editable, in column 1 (column 0 is the label).
            self.assertTrue(
                bool(track_row.flags() & Qt.ItemFlag.ItemIsEditable)
            )
            core = track_row.child(0)
            self.assertEqual(core.text(0), "DTS English")
            self.assertEqual(core.text(1), "DTS core")
            # Titles start collapsed (one row per title, like the stock
            # GUI); expanding a title reveals its tracks. Nested tracks
            # (the DTS core) start collapsed too — the user expands them
            # to see the nesting.
            self.assertFalse(second.isExpanded())
            self.assertFalse(track_row.isExpanded())
            second.setExpanded(True)
            track_row.setExpanded(True)
            app.processEvents()
            self.assertTrue(window.title_tree.visualItemRect(core).isValid())
            # The tree is shown here (not just created) so the view lays
            # the rows out and click hit-testing has real geometry.
            window.show()
            app.processEvents()

            # Spanned rows paint flat (QTreeView drops the branch
            # indentation), so the delegate applies the depth indent
            # itself: the nested core's row sits one indentation step
            # right of its parent track's painted content.
            core_indent = window._title_delegate._name_cell_rect(core).left()
            track_indent = window._title_delegate._name_cell_rect(track_row).left()
            self.assertGreaterEqual(core_indent, track_indent)
            # The track Name paints from column 1's left edge, in line
            # with the title rows' column-1 texts. Spanned rows collapse
            # their own column geometry, so the reference is the header's
            # column-1 section position.
            name_hit = window._title_delegate._name_hit_rect(track_row)
            col1_left = window.title_tree.header().sectionPosition(1)
            self.assertGreaterEqual(name_hit.left(), col1_left)
            self.assertLess(name_hit.left(), col1_left + 40)

            # The details panel mirrors the stock GUI's info pane: it shows
            # the selected row's facts as field/value pairs. Checked after the
            # navigation assertions below, since setCurrentItem changes the
            # tree's current item.

            # Single click opens the Name editor on track rows too (the
            # spanned row reports column 0; the editor edits the Name),
            # but only when the click lands on the Name text: a click on
            # the checkbox or elsewhere on the row must not start an edit.
            row_rect = window.title_tree.visualItemRect(track_row)
            name_hit = window._title_delegate._name_hit_rect(track_row)
            QTest.mouseClick(
                window.title_tree.viewport(),
                Qt.MouseButton.LeftButton,
                pos=name_hit.center(),
            )
            app.processEvents()
            track_editor = app.focusWidget()
            self.assertIsInstance(track_editor, QLineEdit)
            self.assertEqual(track_editor.text(), "English")
            track_editor.setText("Renamed audio")
            QTest.keyClick(track_editor, Qt.Key.Key_Return)
            app.processEvents()
            self.assertEqual(track_row.text(1), "Renamed audio")
            self.assertEqual(track_row.text(0), "DTS-HD MA English")
            # A click outside the Name area only selects the row.
            QTest.mouseClick(
                window.title_tree.viewport(),
                Qt.MouseButton.LeftButton,
                pos=QPoint(row_rect.left() + 8, row_rect.center().y()),
            )
            app.processEvents()
            self.assertNotIsInstance(app.focusWidget(), QLineEdit)
            self.assertIs(window.title_tree.currentItem(), track_row)

            window.title_tree.setCurrentItem(first)
            QTest.keyClick(window.title_tree, Qt.Key.Key_Down)
            self.assertIs(window.title_tree.currentItem(), second)
            rect = window.title_tree.visualRect(window.title_tree.indexFromItem(second, 0))
            QTest.mouseClick(
                window.title_tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center()
            )
            app.processEvents()
            editor = app.focusWidget()
            self.assertIsInstance(editor, QLineEdit)
            editor.selectAll()
            QTest.keyClicks(editor, "Edited title")
            QTest.keyClick(editor, Qt.Key.Key_Return)
            app.processEvents()

            # The main video track (track 0) has no checkbox and is always in
            # the rip; unchecking the DTS-HD audio track and renaming the
            # nested audio track's Name (column 1) are the edits.
            second.child(1).setCheckState(0, Qt.CheckState.Unchecked)
            second.child(1).child(0).setText(1, "DTS core renamed")
            self.assertEqual(
                window._rip_edits([3, 4]),
                (
                    {(4, 0): True, (4, 1): False, (4, 2): True},
                    {4: "Edited title"},
                    {(4, 1): "Renamed audio", (4, 2): "DTS core renamed"},
                    {4: "Edited title.mkv"},
                    {},
                    {},
                ),
            )
            def panel_pairs():
                return details_pairs(window)

            # The panel follows the current item and leads with the live
            # Name, so a rename shows up immediately, along with the
            # derived output filename.
            self.assertEqual(
                panel_pairs(),
                [
                    ("Name", "Edited title"),
                    ("Duration", "0:45"),
                    ("Size", "800 MB"),
                    ("Chapters", "2"),
                    ("Source", "00004.mpls"),
                    ("Output path", "Edited title.mkv"),
                ],
            )
            window.title_tree.setCurrentItem(track_row)
            app.processEvents()
            self.assertEqual(
                panel_pairs(),
                [("Name", "Renamed audio"), ("Type", "Audio"), ("Codec", "DTS-HD MA"), ("Channels", "6")],
            )
            window.title_tree.setCurrentItem(core)
            app.processEvents()
            self.assertEqual(
                panel_pairs(),
                [("Name", "DTS core renamed"), ("Type", "Audio"), ("Flags", "Core audio")],
            )
            window.title_tree.setCurrentItem(None)
            app.processEvents()
            self.assertEqual(panel_pairs(), [])

            window.rip_requested.disconnect(window._worker.rip)
            capture = _RipRequestCapture()
            window.rip_requested.connect(
                capture.receive, Qt.ConnectionType.DirectConnection
            )
            output_folder = tempfile.gettempdir()
            window.output_edit.setText(output_folder)
            window._rip()
            self.assertEqual(
                capture.request,
                RipRequest(
                    title_numbers=[3, 4],
                    output_folder=output_folder,
                    track_selections={(4, 0): True, (4, 1): False, (4, 2): True},
                    title_names={4: "Edited title"},
                    track_names={(4, 1): "Renamed audio", (4, 2): "DTS core renamed"},
                    output_names={4: "Edited title.mkv"},
                    title_folders={},
                ),
            )

            # Expansion is never remembered: every scan (opening a new
            # file/ISO/drive or rescanning) starts with everything
            # collapsed, even if the user had branches open before.
            second.setExpanded(True)
            app.processEvents()
            window._show_titles(
                [
                    ScannedTitle(
                        number=4,
                        name="Second title",
                        duration="0:45",
                        size="800 MB",
                        chapters="2",
                        source="00004.mpls",
                        output_name="second.mkv",
                        selected=True,
                        tracks=[
                            ScannedTrack(
                                number=0,
                                kind="Video",
                                name="Main movie",
                                selected=True,
                                tree_info="Video: HEVC 1080p",
                                label="HEVC English",
                                type="Video",
                                stream_flags=0,
                                details=(("Type", "Video"),),
                            ),
                        ],
                        tree_info="Title 4: Second title",
                    ),
                ]
            )
            app.processEvents()
            rescanned = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(rescanned)
            self.assertFalse(rescanned.isExpanded())
            rescanned.setExpanded(True)
            app.processEvents()
            window._show_titles(
                [
                    ScannedTitle(
                        number=4,
                        name="Second title",
                        duration="0:45",
                        size="800 MB",
                        chapters="2",
                        source="00004.mpls",
                        output_name="second.mkv",
                        selected=True,
                        tracks=[
                            ScannedTrack(
                                number=0,
                                kind="Video",
                                name="Main movie",
                                selected=True,
                                tree_info="Video: HEVC 1080p",
                                label="HEVC English",
                                type="Video",
                                stream_flags=0,
                                details=(("Type", "Video"),),
                            ),
                        ],
                        tree_info="Title 4: Second title",
                    ),
                ]
            )
            app.processEvents()
            rescanned = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(rescanned)
            self.assertFalse(rescanned.isExpanded())
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


    def test_the_track_seed_ignores_the_engine_and_follows_the_settings(self):
        # DiscPilot is the source of truth for the track seed: the engine's own selection plays
        # no part, and the settings' language choices decide what lands checked.
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            save_settings(settings_path, AppSettings(preferred_language="English",
                                                     audio_language="preferred"))
            window = MainWindow(auto_scan_drives=False, settings_path=settings_path)
            try:
                window._show_titles(
                    [
                        ScannedTitle(
                            number=0,
                            name="Fake movie",
                            duration="1:30:00",
                            size="20 GB",
                            chapters="8",
                            source="00502.mpls",
                            output_name="fake_movie.mkv",
                            selected=True,
                            tracks=[
                                ScannedTrack(
                                    number=0, kind="Video", name="Main movie", selected=False,
                                    tree_info="Video: AVC 1080p", label="AVC English", type="Video",
                                    stream_flags=0, details=(("Type", "Video"),),
                                ),
                                ScannedTrack(
                                    number=1, kind="Audio", name="English", selected=False,
                                    tree_info="Audio: English, DD 5.1", label="DD English",
                                    type="Audio", stream_flags=1024, language="English",
                                    details=(("Type", "Audio"),),
                                ),
                                ScannedTrack(
                                    number=2, kind="Audio", name="German", selected=True,
                                    tree_info="Audio: German, DD 5.1", label="DD German",
                                    type="Audio", stream_flags=1024, language="German",
                                    details=(("Type", "Audio"),),
                                ),
                            ],
                            tree_info="Title 0: Fake movie",
                        ),
                    ]
                )
                app.processEvents()
                title_item = window.title_tree.topLevelItem(0)
                self.assertIsNotNone(title_item)
                # The engine left the English track unselected and the German one selected; the
                # settings' preferred-language choice decides instead.
                self.assertEqual(title_item.child(1).checkState(0), Qt.CheckState.Checked)
                self.assertEqual(title_item.child(2).checkState(0), Qt.CheckState.Unchecked)
            finally:
                window._thread.quit()
                self.assertTrue(window._thread.wait(2000))
                window._allow_close = True
                window.close()

    def test_saving_settings_reseeds_the_checks_leaving_hand_toggled_rows_alone(self):
        # The Selection tab's choices re-apply when the settings are saved: a row the user
        # toggled by hand stands as they left it; every other row takes the new seed — including
        # a switch back to MakeMKV's own selection.
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            save_settings(settings_path, AppSettings())
            window = MainWindow(auto_scan_drives=False, settings_path=settings_path)
            try:
                window._show_titles(
                    [
                        ScannedTitle(
                            number=0,
                            name="Fake movie",
                            duration="1:30:00",
                            size="20 GB",
                            chapters="8",
                            source="00502.mpls",
                            output_name="fake_movie.mkv",
                            selected=True,
                            tracks=[
                                ScannedTrack(
                                    number=0, kind="Video", name="Main movie", selected=False,
                                    tree_info="Video: AVC 1080p", label="AVC English", type="Video",
                                    stream_flags=0, details=(("Type", "Video"),),
                                ),
                                ScannedTrack(
                                    number=1, kind="Audio", name="English", selected=False,
                                    tree_info="Audio: English, DD 5.1", label="DD English",
                                    type="Audio", stream_flags=0, language="English",
                                    details=(("Type", "Audio"),),
                                ),
                                ScannedTrack(
                                    number=2, kind="Audio", name="German", selected=True,
                                    tree_info="Audio: German, DD 5.1", label="DD German",
                                    type="Audio", stream_flags=0, language="German",
                                    details=(("Type", "Audio"),),
                                ),
                            ],
                            tree_info="Title 0: Fake movie",
                        ),
                    ]
                )
                app.processEvents()
                title_item = window.title_tree.topLevelItem(0)
                self.assertIsNotNone(title_item)
                # The default settings defer to MakeMKV: the engine-selected German track is in,
                # the unselected English one is out.
                self.assertEqual(title_item.child(1).checkState(0), Qt.CheckState.Unchecked)
                self.assertEqual(title_item.child(2).checkState(0), Qt.CheckState.Checked)
                # The user unchecks the German row by hand.
                title_item.child(2).setCheckState(0, Qt.CheckState.Unchecked)
                # Saving settings that take every language re-seeds the untouched English row in;
                # the hand-toggled German row stands.
                window._apply_settings(AppSettings(audio_language="all"))
                self.assertEqual(title_item.child(1).checkState(0), Qt.CheckState.Checked)
                self.assertEqual(title_item.child(2).checkState(0), Qt.CheckState.Unchecked)
                # Switching back to MakeMKV's default works on save too: the English row — untouched
                # since the last re-seed — follows the engine's selection again, and the German row
                # still stands at the user's uncheck.
                window._apply_settings(AppSettings())
                self.assertEqual(title_item.child(1).checkState(0), Qt.CheckState.Unchecked)
                self.assertEqual(title_item.child(2).checkState(0), Qt.CheckState.Unchecked)
            finally:
                window._thread.quit()
                self.assertTrue(window._thread.wait(2000))
                window._allow_close = True
                window.close()

    def test_selection_count_tally_follows_the_title_checks(self):
        # The action row's tally counts the checked titles as the checks move: what the rip would take.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window._show_titles(
                [
                    ScannedTitle(
                        number=3,
                        name="First title",
                        duration="1:00",
                        size="1 GB",
                        chapters="4",
                        source="00003.mpls",
                        output_name="first.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 3: First title",
                    ),
                    ScannedTitle(
                        number=4,
                        name="Second title",
                        duration="0:45",
                        size="800 MB",
                        chapters="2",
                        source="00004.mpls",
                        output_name="second.mkv",
                        selected=False,
                        tracks=[],
                        tree_info="Title 4: Second title",
                    ),
                ]
            )
            self.assertEqual(window.selection_label.text(), "1 of 2 title(s) selected")
            window._set_all_selected(False)
            self.assertEqual(window.selection_label.text(), "0 of 2 title(s) selected")
            window.title_tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
            self.assertEqual(window.selection_label.text(), "1 of 2 title(s) selected")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_details_panel_shows_segments_and_comment_above_output_filename(self):
        # The segment map (what an aggregating title is composed of) and the disc's own
        # comment show in the details pane just above the output filename; a title with
        # neither shows no rows for them.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=1,
                        name="Fake special",
                        duration="0:30",
                        size="120 MB",
                        chapters="1",
                        source="00501.mpls",
                        output_name="Fake special.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 1: Fake special",
                        segment_map="12,13,14",
                        comment="SF_07_FakeSpecial",
                    ),
                    ScannedTitle(
                        number=2,
                        name="Fake movie",
                        duration="1:30:00",
                        size="20 GB",
                        chapters="8",
                        source="00502.mpls",
                        output_name="Fake movie.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 2: Fake movie",
                    ),
                ]
            )
            app.processEvents()

            def panel_pairs():
                return details_pairs(window)

            # _show_titles selects the first title; the live Name leads the panel.
            self.assertEqual(
                panel_pairs(),
                [
                    ("Name", "Fake special"),
                    ("Duration", "0:30"),
                    ("Size", "120 MB"),
                    ("Chapters", "1"),
                    ("Source", "00501.mpls"),
                    ("Segments", "12, 13, 14"),
                    ("Comment", "SF_07_FakeSpecial"),
                    ("Output path", "Fake special.mkv"),
                ],
            )
            window.title_tree.setCurrentItem(window.title_tree.topLevelItem(1))
            app.processEvents()
            fields = [field for field, _ in panel_pairs()]
            self.assertNotIn("Comment", fields)
            self.assertNotIn("Segments", fields)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


    def test_details_panel_shows_the_analysis_under_the_scan_facts(self):
        # The pipeline's verdict on a title appears in the existing details pane — what it was classified as,
        # what DiscPilot recommends, and the name it proposes — below the scan's own facts,
        # and changing nothing about the row itself.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake movie",
                        duration="1:30:00",
                        size="20 GB",
                        chapters="8",
                        source="00502.mpls",
                        output_name="Fake movie.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 0: Fake movie",
                    ),
                    ScannedTitle(
                        number=1,
                        name="Fake special",
                        duration="0:00:30",
                        size="120 MB",
                        chapters="1",
                        source="00501.mpls",
                        output_name="Fake special.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 1: Fake special",
                    ),
                ]
            )
            window._show_analysis(_analysis_for())
            app.processEvents()

            def panel_pairs():
                return details_pairs(window)

            pairs = panel_pairs()
            fields = [field for field, _ in pairs]
            # The analysis follows the scan's facts: the name becomes the proposal and the check
            # state follows the recommendation. The verdict leads the names the rip will carry.
            self.assertLess(fields.index("Classification"), fields.index("Output path"))
            self.assertEqual(dict(pairs)["Classification"], "main feature")
            self.assertEqual(dict(pairs)["Recommendation"], "keep")
            self.assertNotIn("Proposed name", fields)
            self.assertEqual(dict(pairs)["Filename"], "Fake movie.mkv")
            first = window.title_tree.topLevelItem(0)
            self.assertEqual(first.text(0), "Fake movie")
            self.assertEqual(first.checkState(0), Qt.CheckState.Checked)

            # A title the pipeline says to skip still shows its name, loses confidence it did not
            # earn, and gets unchecked.
            window.title_tree.setCurrentItem(window.title_tree.topLevelItem(1))
            app.processEvents()
            short = dict(panel_pairs())
            self.assertEqual(short["Classification"], "clutter")
            self.assertEqual(short["Recommendation"], "skip")
            self.assertNotIn("Confidence", short)
            self.assertEqual(window.title_tree.topLevelItem(1).checkState(0), Qt.CheckState.Unchecked)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_each_match_line_tips_its_source_and_release_in_the_pane(self):
        # The match lines stand bare in the pane — name and runtime — and each carries its own
        # hover tip: the source, and the release a DVDCompare match came from.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake movie",
                        duration="1:30:00",
                        size="20 GB",
                        chapters="8",
                        source="00502.mpls",
                        output_name="Fake movie.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 0: Fake movie",
                    ),
                ]
            )
            credits = MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits", runtime_seconds=240)
            analysis = _analysis_for()
            assessment = replace(
                analysis.assessments[0], match_candidates=(credits,), selected_match=credits
            )
            analysis = replace(
                analysis,
                assessments=(assessment, *analysis.assessments[1:]),
                match=DiscMatch(
                    query="Fake movie",
                    candidates=(),
                    film=None,
                    release=Release(name="Blu-ray ALL America - Fake movie (2001)"),
                    disc=None,
                    title_matches=(),
                    confidence=CONF_HIGH,
                    evidence=(),
                ),
            )
            window._show_analysis(analysis)
            app.processEvents()

            self.assertEqual(
                [pair for pair in details_pairs(window) if pair[0] == "Matches"],
                [("Matches", "• Credits, 4:00")],
            )
            self.assertEqual(
                details_tooltips(window),
                [("• Credits, 4:00", "dvdcompare — Blu-ray ALL America - Fake movie (2001)")],
            )
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_pane_shows_the_release_commentary_under_the_match(self):
        # The release's standalone commentary entries ride the main feature's row — a commentary is
        # an audio track of that title, not a disc title of its own — while a feature's own
        # commentary note rides the title it was stripped from. The Soundtrack(s) section stays
        # model data for the deconfliction and never prints.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake movie",
                        duration="1:30:00",
                        size="20 GB",
                        chapters="8",
                        source="00502.mpls",
                        output_name="Fake movie.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 0: Fake movie",
                    ),
                    ScannedTitle(
                        number=1,
                        name="Fake scenes",
                        duration="0:23:00",
                        size="1 GB",
                        chapters="10",
                        source="00501.mpls",
                        output_name="Fake scenes.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 1: Fake scenes",
                    ),
                ]
            )
            facts = make_disc(
                [
                    make_title(0, "Fake movie", duration=5400),
                    make_title(1, "Fake scenes", duration=1380),
                ]
            )
            assessments = (
                TitleAssessment(
                    scan_local_key="scan-1:0",
                    classification=MAIN_FEATURE,
                    selection_recommendation=KEEP,
                    selected_match=MatchCandidate(source=SOURCE_DVDIGNORE, label="Fake movie"),
                ),
                TitleAssessment(
                    scan_local_key="scan-1:1",
                    classification=DELETED_SCENES,
                    selection_recommendation=KEEP,
                    selected_match=MatchCandidate(source=SOURCE_DVDIGNORE, label="Alternate Scenes"),
                    commentary="Commentary by Casey Mercer",
                ),
            )
            analysis = DiscAnalysis(
                facts=facts,
                match=DiscMatch(
                    query="Fake movie",
                    candidates=(),
                    film=None,
                    release=Release(
                        name="Blu-ray ALL America - Fake Studios",
                        commentaries=(Feature(title="Commentary by director Casey Mercer"),),
                        sections=(("Soundtrack(s)", "English DTS-HD Master Audio 5.1\nGerman Dolby Digital 5.1"),),
                    ),
                    disc=None,
                    title_matches=(),
                    confidence=CONF_HIGH,
                    evidence=(),
                ),
                assessments=assessments,
                naming=propose_names(facts, assessments, DEFAULT_STYLE),
            )
            window._show_analysis(analysis)
            app.processEvents()

            window.title_tree.setCurrentItem(window.title_tree.topLevelItem(0))
            app.processEvents()
            main = dict(details_pairs(window))
            self.assertEqual(main["Commentary"], "Commentary by director Casey Mercer")
            self.assertNotIn("Soundtracks", main)

            window.title_tree.setCurrentItem(window.title_tree.topLevelItem(1))
            app.processEvents()
            extra = dict(details_pairs(window))
            self.assertEqual(extra["Commentary"], "Commentary by Casey Mercer")
            self.assertNotIn("Soundtracks", extra)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


    def test_the_pane_keeps_the_commentary_text_while_the_track_carries_the_label(self):
        # The identified commentary track carries the catalog's label as its Name in the tree; the
        # pane keeps the release's entry text without the track number. The main feature takes no
        # indicator and no selection defaults — its tracks stand under DiscPilot's defaults.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake movie",
                        duration="1:30:00",
                        size="20 GB",
                        chapters="8",
                        source="00502.mpls",
                        output_name="Fake movie.mkv",
                        selected=True,
                        tracks=[
                            ScannedTrack(
                                number=0, kind="Video", name="Main movie", selected=True,
                                tree_info="Video: AVC 1080p", label="AVC English", type="Video",
                                stream_flags=0, details=(("Type", "Video"),),
                            ),
                            ScannedTrack(
                                number=1, kind="Audio", name="English", selected=True,
                                tree_info="Audio: English, DTS-HD MA 5.1", label="DTS-HD MA English",
                                type="Audio", stream_flags=1024, details=(("Type", "Audio"),),
                            ),
                            ScannedTrack(
                                number=2, kind="Audio", name="English", selected=True,
                                tree_info="Audio: English, DD 5.1", label="DD English",
                                type="Audio", stream_flags=1024, details=(("Type", "Audio"),),
                            ),
                            ScannedTrack(
                                number=3, kind="Audio", name="German", selected=True,
                                tree_info="Audio: German, DD 5.1", label="DD German",
                                type="Audio", stream_flags=1024, details=(("Type", "Audio"),),
                            ),
                            ScannedTrack(
                                number=4, kind="Audio", name="Stereo", selected=True,
                                tree_info="Audio: English, DD 2.0", label="DD English",
                                type="Audio", stream_flags=1024, details=(("Type", "Audio"),),
                            ),
                        ],
                        tree_info="Title 0: Fake movie",
                    ),
                ]
            )
            facts = make_disc([make_title(0, "Fake movie", duration=5400)])
            assessments = (
                TitleAssessment(
                    scan_local_key="scan-1:0",
                    classification=MAIN_FEATURE,
                    selection_recommendation=KEEP,
                    selected_match=MatchCandidate(source=SOURCE_DVDIGNORE, label="Fake movie"),
                    commentary_tracks=(
                        CommentaryIdentification(
                            track_number=4,
                            label="Commentary by director Casey Mercer",
                            basis=BASIS_RELEASE_COMMENTARY,
                        ),
                    ),
                ),
            )
            analysis = DiscAnalysis(
                facts=facts,
                match=DiscMatch(
                    query="Fake movie",
                    candidates=(),
                    film=None,
                    release=Release(
                        name="Blu-ray ALL America - Fake Studios",
                        commentaries=(Feature(title="Commentary by director Casey Mercer"),),
                    ),
                    disc=None,
                    title_matches=(),
                    confidence=CONF_HIGH,
                    evidence=(),
                ),
                assessments=assessments,
                naming=propose_names(facts, assessments, DEFAULT_STYLE),
            )
            window._show_analysis(analysis)
            app.processEvents()
            window.title_tree.setCurrentItem(window.title_tree.topLevelItem(0))
            app.processEvents()
            self.assertEqual(dict(details_pairs(window))["Commentary"], "Commentary by director Casey Mercer")
            title_item = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(title_item)
            self.assertTrue(title_item.icon(0).isNull())
            track_item = title_item.child(4)
            self.assertIsNotNone(track_item)
            self.assertEqual(track_item.text(1), "Commentary by director Casey Mercer")
            # The engine's name stays the comparison baseline and the tooltip, and the track keeps
            # its check: a feature takes no selection defaults.
            self.assertEqual(track_item.data(0, Qt.ItemDataRole.UserRole + 4), "Stereo")
            self.assertEqual(track_item.toolTip(1), "Stereo")
            self.assertEqual(track_item.checkState(0), Qt.CheckState.Checked)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def _audio_row(self, number, name="Stereo"):
        return ScannedTrack(
            number=number, kind="Audio", name=name, selected=True,
            tree_info="Audio: English, DD 2.0", label="DD English",
            type="Audio", stream_flags=1024, details=(("Type", "Audio"),),
        )

    def _video_row(self):
        return ScannedTrack(
            number=0, kind="Video", name="Main movie", selected=True,
            tree_info="Video: AVC 1080p", label="AVC English", type="Video",
            stream_flags=0, details=(("Type", "Video"),),
        )

    def _english_track(self, number):
        return TrackFacts(
            number=number, kind="Audio", name="Stereo", language="English", codec="DD",
            channels=2, channel_layout="stereo",
        )

    def _subtitle_row(self, number, name="English"):
        return ScannedTrack(
            number=number, kind="Subtitles", name=name, selected=True,
            tree_info="Subtitles: English", label="PGS English",
            type="Subtitles", stream_flags=1024, details=(("Type", "Subtitles"),),
        )

    def _english_subtitle(self, number):
        return TrackFacts(number=number, kind="Subtitles", name="English", language="English", codec="PGS")

    def test_an_indicated_extra_puts_the_label_on_the_identified_track(self):
        # An extra carrying two English audio tracks arrives with the indicator, and the identified
        # commentary track carries the catalog's label as its Name. Both tracks stay checked: the
        # first plus the identified commentary is what the rip keeps.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake scenes",
                        duration="0:03:00",
                        size="200 MB",
                        chapters="2",
                        source="00712.mpls",
                        output_name="fake_scenes.mkv",
                        selected=True,
                        tracks=[self._video_row(), self._audio_row(1), self._audio_row(2)],
                        tree_info="Title 0: Fake scenes",
                    ),
                ]
            )
            facts = make_disc(
                [make_title(0, "Fake scenes", duration=180, audio_tracks=(self._english_track(1), self._english_track(2)))]
            )
            assessments = (
                TitleAssessment(
                    scan_local_key="scan-1:0",
                    classification=EXTRA,
                    selection_recommendation=KEEP,
                    commentary="Commentary by Casey Mercer",
                    commentary_tracks=(
                        CommentaryIdentification(2, "Commentary by Casey Mercer", BASIS_FEATURE_NOTE),
                    ),
                ),
            )
            analysis = DiscAnalysis(
                facts=facts,
                match=None,
                assessments=assessments,
                naming=propose_names(facts, assessments, DEFAULT_STYLE),
            )
            window._show_analysis(analysis)
            app.processEvents()
            title_item = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(title_item)
            self.assertFalse(title_item.icon(0).isNull())
            self.assertIn("2 English audio tracks", title_item.toolTip(0))
            first, second = title_item.child(1), title_item.child(2)
            self.assertEqual(first.text(1), "DD Stereo")
            self.assertEqual(second.text(1), "Commentary by Casey Mercer")
            self.assertEqual(first.checkState(0), Qt.CheckState.Checked)
            self.assertEqual(second.checkState(0), Qt.CheckState.Checked)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_an_indicated_extra_keeps_only_its_first_track_when_nothing_is_identified(self):
        # The duplicate case the indicator exists for: a stack of identical English tracks with no
        # commentary identified keeps the first alone, the rest standing unchecked.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake scenes",
                        duration="0:03:00",
                        size="200 MB",
                        chapters="2",
                        source="00712.mpls",
                        output_name="fake_scenes.mkv",
                        selected=True,
                        tracks=[self._video_row(), self._audio_row(1), self._audio_row(2), self._audio_row(3)],
                        tree_info="Title 0: Fake scenes",
                    ),
                ]
            )
            facts = make_disc(
                [
                    make_title(
                        0,
                        "Fake scenes",
                        duration=180,
                        audio_tracks=(self._english_track(1), self._english_track(2), self._english_track(3)),
                    )
                ]
            )
            assessments = (
                TitleAssessment(
                    scan_local_key="scan-1:0",
                    classification=EXTRA,
                    selection_recommendation=REVIEW,
                ),
            )
            analysis = DiscAnalysis(
                facts=facts,
                match=None,
                assessments=assessments,
                naming=propose_names(facts, assessments, DEFAULT_STYLE),
            )
            window._show_analysis(analysis)
            app.processEvents()
            title_item = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(title_item)
            self.assertFalse(title_item.icon(0).isNull())
            rows = [title_item.child(index) for index in (1, 2, 3)]
            self.assertTrue(all(row is not None for row in rows))
            self.assertEqual(rows[0].checkState(0), Qt.CheckState.Checked)
            self.assertEqual(rows[1].checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(rows[2].checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual([row.text(1) for row in rows], ["DD Stereo", "DD Stereo", "DD Stereo"])
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_derived_core_does_not_earn_the_indicator(self):
        # An extra carrying DTS-HD MA and its derived core is one real English track: no indicator,
        # and the rows stand at their built selection.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake scenes",
                        duration="0:03:00",
                        size="200 MB",
                        chapters="2",
                        source="00712.mpls",
                        output_name="fake_scenes.mkv",
                        selected=True,
                        tracks=[self._video_row(), self._audio_row(1), self._audio_row(2)],
                        tree_info="Title 0: Fake scenes",
                    ),
                ]
            )
            facts = make_disc(
                [
                    make_title(
                        0,
                        "Fake scenes",
                        duration=180,
                        audio_tracks=(
                            TrackFacts(
                                number=1, kind="Audio", name="Surround 5.1", language="English",
                                codec="DTS-HD MA", channels=6,
                            ),
                            TrackFacts(
                                number=2, kind="Audio", name="Surround 5.1", language="English",
                                codec="DTS", channels=6, derived=True,
                            ),
                        ),
                    )
                ]
            )
            assessments = (
                TitleAssessment(
                    scan_local_key="scan-1:0",
                    classification=EXTRA,
                    selection_recommendation=KEEP,
                ),
            )
            analysis = DiscAnalysis(
                facts=facts,
                match=None,
                assessments=assessments,
                naming=propose_names(facts, assessments, DEFAULT_STYLE),
            )
            window._show_analysis(analysis)
            app.processEvents()
            title_item = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(title_item)
            self.assertTrue(title_item.icon(0).isNull())
            self.assertNotIn("English audio tracks", title_item.toolTip(0))
            rows = [title_item.child(index) for index in (1, 2)]
            self.assertTrue(all(row is not None for row in rows))
            self.assertEqual(rows[0].checkState(0), Qt.CheckState.Checked)
            self.assertEqual(rows[1].checkState(0), Qt.CheckState.Checked)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def _codec_audio_row(self, number, name, parent=None):
        return ScannedTrack(
            number=number, kind="Audio", name=name, selected=True,
            tree_info="Audio: {}".format(name), label=name, type="Audio",
            stream_flags=0, parent=parent, details=(("Type", "Audio"),),
        )

    def _render_one_title(self, window, app, rows, audio_facts, sections=None):
        """Open the window on one main-feature title carrying the given rows and audio facts,
        matched to a release whose Soundtrack(s) section carries `sections` when given."""
        window._show_titles(
            [
                ScannedTitle(
                    number=0,
                    name="Fake movie",
                    duration="1:30:00",
                    size="20 GB",
                    chapters="8",
                    source="00502.mpls",
                    output_name="Fake movie.mkv",
                    selected=True,
                    tracks=rows,
                    tree_info="Title 0: Fake movie",
                ),
            ]
        )
        facts = make_disc([make_title(0, "Fake movie", duration=5400, audio_tracks=audio_facts)])
        assessments = (
            TitleAssessment(scan_local_key="scan-1:0", classification=MAIN_FEATURE, selection_recommendation=KEEP),
        )
        match = None
        if sections is not None:
            match = DiscMatch(
                query="Fake movie",
                candidates=(),
                film=None,
                release=Release(name="Blu-ray ALL America - Fake Studios", sections=sections),
                disc=None,
                title_matches=(),
                confidence=CONF_HIGH,
                evidence=(),
            )
        analysis = DiscAnalysis(
            facts=facts,
            match=match,
            assessments=assessments,
            naming=propose_names(facts, assessments, DEFAULT_STYLE),
        )
        window._show_analysis(analysis)
        app.processEvents()
        item = window.title_tree.topLevelItem(0)
        self.assertIsNotNone(item)
        return item

    def test_the_derived_name_overwrites_what_the_engine_labeled(self):
        # The engine labels every track with a bare layout word — "Stereo", "Surround 5.1" — that
        # says nothing about the codec, so the derived name stands over whatever the row carries,
        # an authored name included.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [
                    self._video_row(),
                    self._codec_audio_row(1, "Surround 5.1"),
                    self._codec_audio_row(2, "English DD Surround"),
                ],
                (
                    TrackFacts(number=1, kind="Audio", language="English", codec="DTS-HD MA", channels=6,
                               channel_layout="5.1(side)"),
                    TrackFacts(number=2, kind="Audio", language="English", codec="DD", channels=2,
                               channel_layout="stereo"),
                ),
            )
            self.assertEqual(item.child(1).text(1), "DTS-HD MA 5.1")
            self.assertEqual(item.child(2).text(1), "DD Stereo")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_settings_mapping_renames_the_codec_in_the_derived_name(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._settings = replace(window._settings, track_codec_names={"DD": "Dolby Digital"})
            item = self._render_one_title(
                window,
                app,
                [self._video_row(), self._codec_audio_row(1, "Stereo")],
                (TrackFacts(number=1, kind="Audio", language="English", codec="DD", channels=2,
                            channel_layout="stereo"),),
            )
            self.assertEqual(item.child(1).text(1), "Dolby Digital Stereo")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_pages_atmos_line_upgrades_the_name(self):
        # The engine reports the base codec; the page's Soundtrack(s) line names the format, so
        # the derived name reads "TRUEHD Atmos" — Atmos implies the layout, no suffix.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [self._video_row(), self._codec_audio_row(1, "TRUEHD")],
                (TrackFacts(number=1, kind="Audio", language="English", codec="TRUEHD", channels=8,
                            channel_layout="7.1"),),
                sections=(("Soundtrack(s)", "English TrueHD Atmos 7.1"),),
            )
            self.assertEqual(item.child(1).text(1), "TRUEHD Atmos")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_dts_x_line_names_the_track_dts_x(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [self._video_row(), self._codec_audio_row(1, "DTS-HD MA 7.1")],
                (TrackFacts(number=1, kind="Audio", language="English", codec="DTS-HD MA", channels=8,
                            channel_layout="7.1"),),
                sections=(("Soundtrack(s)", "English DTS-HD Master Audio 7.1 DTS:X"),),
            )
            self.assertEqual(item.child(1).text(1), "DTS:X")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_derived_core_takes_its_own_derived_name(self):
        # The core reads as a track of its own beside the parent: "DTS 5.1" next to "DTS-HD MA 5.1".
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [self._video_row(), self._codec_audio_row(1, "DTS-HD MA"), self._codec_audio_row(2, "DTS")],
                (
                    TrackFacts(number=1, kind="Audio", language="English", codec="DTS-HD MA", channels=6,
                               channel_layout="5.1(side)"),
                    TrackFacts(number=2, kind="Audio", language="English", codec="DTS", channels=6,
                               channel_layout="5.1(side)", derived=True),
                ),
            )
            self.assertEqual(item.child(1).text(1), "DTS-HD MA 5.1")
            self.assertEqual(item.child(2).text(1), "DTS 5.1")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_core_nested_under_its_parent_is_renamed_too(self):
        # The tree nests the core under its parent track; the naming pass walks every descendant,
        # so the nested row takes its derived name like a flat sibling would.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [
                    self._video_row(),
                    self._codec_audio_row(1, "DTS-HD MA"),
                    self._codec_audio_row(2, "DTS", parent=1),
                ],
                (
                    TrackFacts(number=1, kind="Audio", language="English", codec="DTS-HD MA", channels=6,
                               channel_layout="5.1(side)"),
                    TrackFacts(number=2, kind="Audio", language="English", codec="DTS", channels=6,
                               channel_layout="5.1(side)", derived=True),
                ),
            )
            parent_row = item.child(1)
            core_row = parent_row.child(0)
            self.assertEqual(parent_row.text(1), "DTS-HD MA 5.1")
            self.assertEqual(core_row.text(1), "DTS 5.1")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_an_atmos_line_upgrades_the_truehd_track_and_leaves_the_dolby_ones(self):
        # "Dolby Atmos" names the format's maker, not a codec: the line stands for the disc's
        # TrueHD track and the Dolby Digital tracks keep their own names.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [
                    self._video_row(),
                    self._codec_audio_row(1, "TRUEHD"),
                    self._codec_audio_row(2, "Surround 5.1"),
                ],
                (
                    TrackFacts(number=1, kind="Audio", language="English", codec="TRUEHD", channels=8,
                               channel_layout="7.1"),
                    TrackFacts(number=2, kind="Audio", language="English", codec="DD", channels=6,
                               channel_layout="5.1(side)"),
                ),
                sections=(("Soundtrack(s)", "English Dolby Atmos\nEnglish Dolby Digital 5.1"),),
            )
            self.assertEqual(item.child(1).text(1), "TRUEHD Atmos")
            self.assertEqual(item.child(2).text(1), "DD 5.1")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_pages_description_line_names_the_track_it_pairs_with(self):
        # Two same-shaped English 5.1 tracks: the page's order tells them apart — the first line
        # lands on the first track, the description line on the last, and that track takes its
        # descriptive label.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [
                    self._video_row(),
                    self._codec_audio_row(1, "Surround 5.1"),
                    self._codec_audio_row(2, "Surround 5.1"),
                ],
                (
                    TrackFacts(number=1, kind="Audio", language="English", codec="DD", channels=6,
                               channel_layout="5.1(side)"),
                    TrackFacts(number=2, kind="Audio", language="English", codec="DD", channels=6,
                               channel_layout="5.1(side)"),
                ),
                sections=(
                    ("Soundtrack(s)", "English Dolby Digital 5.1\nEnglish Audio Descriptive Dolby Digital 5.1"),
                ),
            )
            self.assertEqual(item.child(1).text(1), "DD 5.1")
            self.assertEqual(item.child(2).text(1), "Descriptive Audio")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_rename_off_leaves_the_engine_names_standing(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._settings = replace(window._settings, rename_audio_tracks=False)
            item = self._render_one_title(
                window,
                app,
                [self._video_row(), self._codec_audio_row(1, "Surround 5.1")],
                (TrackFacts(number=1, kind="Audio", language="English", codec="DD", channels=2),),
            )
            self.assertEqual(item.child(1).text(1), "Surround 5.1")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_language_tag_rides_only_against_the_preferred_language(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._settings = replace(
                window._settings, audio_name_language=True, preferred_language="English"
            )
            item = self._render_one_title(
                window,
                app,
                [
                    self._video_row(),
                    self._codec_audio_row(1, "Stereo"),
                    self._codec_audio_row(2, "Japanese DD Stereo"),
                ],
                (
                    TrackFacts(number=1, kind="Audio", language="English", codec="DD", channels=2,
                               channel_layout="stereo"),
                    TrackFacts(number=2, kind="Audio", language="Japanese", codec="DD", channels=2,
                               channel_layout="stereo"),
                ),
            )
            self.assertEqual(item.child(1).text(1), "DD Stereo")
            self.assertEqual(item.child(2).text(1), "DD Stereo (Japanese)")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_settings_change_reseeds_the_names_and_spares_hand_edits(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            item = self._render_one_title(
                window,
                app,
                [self._video_row(), self._codec_audio_row(1, "Stereo")],
                (TrackFacts(number=1, kind="Audio", language="English", codec="DD", channels=2,
                            channel_layout="stereo"),),
            )
            self.assertEqual(item.child(1).text(1), "DD Stereo")
            item.child(1).setText(1, "My own name")
            window._settings = replace(window._settings, audio_name_channels=False)
            window._reapply_track_names()
            app.processEvents()
            # The hand edit stands; the row's seeded name is what a re-apply would have written.
            self.assertEqual(item.child(1).text(1), "My own name")
            item.child(1).setText(1, "DD Stereo")
            window._reapply_track_names()
            app.processEvents()
            self.assertEqual(item.child(1).text(1), "DD")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_text_commentary_labels_its_subtitle_row(self):
        # A text commentary identified on the main feature's last English subtitle lands the
        # catalog's label on that subtitle row's Name; the audio rows and every check state stand.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake movie",
                        duration="1:30:00",
                        size="20 GB",
                        chapters="10",
                        source="00800.mpls",
                        output_name="fake_movie.mkv",
                        selected=True,
                        tracks=[
                            self._video_row(),
                            self._audio_row(1),
                            self._audio_row(2),
                            self._subtitle_row(3),
                            self._subtitle_row(4),
                        ],
                        tree_info="Title 0: Fake movie",
                    ),
                ]
            )
            facts = make_disc(
                [
                    make_title(
                        0,
                        "Fake movie",
                        duration=5400,
                        audio_tracks=(self._english_track(1), self._english_track(2)),
                        subtitle_tracks=(self._english_subtitle(3), self._english_subtitle(4)),
                    )
                ]
            )
            assessments = (
                TitleAssessment(
                    scan_local_key="scan-1:0",
                    classification=MAIN_FEATURE,
                    selection_recommendation=KEEP,
                    commentary_tracks=(
                        CommentaryIdentification(
                            4, "Text Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY, text=True
                        ),
                    ),
                ),
            )
            analysis = DiscAnalysis(
                facts=facts,
                match=DiscMatch(
                    query="Fake movie",
                    candidates=(),
                    film=None,
                    release=Release(
                        name="Blu-ray ALL America - Fake Studios",
                        commentaries=(Feature(title="Text Commentary by Casey Mercer"),),
                    ),
                    disc=None,
                    title_matches=(),
                    confidence=CONF_HIGH,
                    evidence=(),
                ),
                assessments=assessments,
                naming=propose_names(facts, assessments, DEFAULT_STYLE),
            )
            window._show_analysis(analysis)
            app.processEvents()
            window.title_tree.setCurrentItem(window.title_tree.topLevelItem(0))
            app.processEvents()
            self.assertEqual(dict(details_pairs(window))["Commentary"], "Text Commentary by Casey Mercer")
            title_item = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(title_item)
            first_subtitle, last_subtitle = title_item.child(3), title_item.child(4)
            self.assertIsNotNone(first_subtitle)
            self.assertIsNotNone(last_subtitle)
            self.assertEqual(first_subtitle.text(1), "English")
            self.assertEqual(last_subtitle.text(1), "Text Commentary by Casey Mercer")
            # The engine's name stays the baseline and the tooltip, and the check stands: the
            # other subtitles are real subtitles and the rip keeps them as the seed left them.
            self.assertEqual(last_subtitle.data(0, Qt.ItemDataRole.UserRole + 4), "English")
            self.assertEqual(last_subtitle.toolTip(1), "English")
            self.assertEqual(last_subtitle.checkState(0), Qt.CheckState.Checked)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


class CheckStateColorTests(unittest.TestCase):
    """The keep/review color coding and the unmatched dimming: what the rows carry after the
    analysis and what the delegate paints from it."""

    def _analysis_for_colors(self):
        """One title per verdict the tree must tell apart: a named keep, a named review arrival
        (a competing cut), a review with no match at all, a skip, and a review whose pairing
        names no title."""
        facts = make_disc(
            [
                make_title(0, "Fake movie", duration=5400),
                make_title(1, "Fake extended cut", duration=5300),
                make_title(2, "Fake extra", duration=300),
                make_title(3, "Fake junk", duration=30),
                make_title(4, "Fake pairing", duration=300),
            ]
        )
        assessments = (
            TitleAssessment(
                scan_local_key="scan-1:0",
                classification=MAIN_FEATURE,
                selection_recommendation=KEEP,
                selected_match=MatchCandidate(source=SOURCE_DVDIGNORE, label="Fake movie"),
            ),
            TitleAssessment(
                scan_local_key="scan-1:1",
                classification=MAIN_FEATURE,
                selection_recommendation=REVIEW,
                selected_match=MatchCandidate(source=SOURCE_DVDIGNORE, label="Fake movie Extended"),
            ),
            TitleAssessment(
                scan_local_key="scan-1:2",
                classification=EXTRA,
                selection_recommendation=REVIEW,
            ),
            TitleAssessment(
                scan_local_key="scan-1:3",
                classification=CLUTTER,
                selection_recommendation=SKIP,
            ),
            TitleAssessment(
                scan_local_key="scan-1:4",
                classification=EXTRA,
                selection_recommendation=REVIEW,
                selected_match=MatchCandidate(source=SOURCE_THEDISCDB, label="TheDiscDB title 5", named=False),
            ),
        )
        naming = propose_names(facts, assessments, DEFAULT_STYLE)
        return DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming)

    def _show_five_titles(self, window):
        names = ["Fake movie", "Fake extended cut", "Fake extra", "Fake junk", "Fake pairing"]
        tracks = [
            ScannedTrack(
                number=0,
                kind="Video",
                name="Main movie",
                selected=True,
                tree_info="Video: HEVC 1080p",
                label="HEVC English",
                type="Video",
                stream_flags=0,
                details=(("Type", "Video"),),
            )
        ]
        window._show_titles(
            [
                ScannedTitle(
                    number=number,
                    name=name,
                    duration="0:45",
                    size="800 MB",
                    chapters="2",
                    source="0000{:d}.mpls".format(number),
                    output_name=name + ".mkv",
                    selected=True,
                    tracks=tracks if number == 0 else [],
                    tree_info="Title {:d}: {:s}".format(number, name),
                )
                for number, name in enumerate(names)
            ]
        )

    def test_the_verdict_tints_the_row_and_an_unidentified_title_dims_it(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            self._show_five_titles(window)
            window._show_analysis(self._analysis_for_colors())
            app.processEvents()

            rows = [window.title_tree.topLevelItem(i) for i in range(5)]
            self.assertEqual(len(rows), 5)
            keep, review, unmatched_review, skip, unnamed_pairing = rows
            delegate = window._title_delegate
            # Only the classifier's keep arrives checked: the named review arrival waits unchecked
            # too, its row tint carrying the verdict until the user decides.
            self.assertEqual(keep.checkState(0), Qt.CheckState.Checked)
            self.assertEqual(review.checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(unmatched_review.checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(skip.checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(unnamed_pairing.checkState(0), Qt.CheckState.Unchecked)
            # The verdict and the identification status ride on the rows for the delegate to paint from.
            self.assertEqual(keep.data(0, _VERDICT_ROLE), KEEP)
            self.assertEqual(review.data(0, _VERDICT_ROLE), REVIEW)
            self.assertFalse(bool(keep.data(0, _UNIDENTIFIED_ROLE)))
            self.assertFalse(bool(review.data(0, _UNIDENTIFIED_ROLE)))
            self.assertTrue(bool(unmatched_review.data(0, _UNIDENTIFIED_ROLE)))
            self.assertTrue(bool(skip.data(0, _UNIDENTIFIED_ROLE)))
            # A pairing that names no title counts as unidentified, like no match at all.
            self.assertTrue(bool(unnamed_pairing.data(0, _UNIDENTIFIED_ROLE)))
            # The verdict accent rides on the row whatever its check state: keep green, review amber.
            self.assertEqual(delegate._verdict_accent(keep), delegate._semantic.keep)
            self.assertEqual(delegate._verdict_accent(review), delegate._semantic.review)
            self.assertIsNone(delegate._verdict_accent(skip))
            # Track rows never carry the verdict — it is the title's.
            self.assertIsNone(delegate._verdict_accent(keep.child(0)))
            # The checked box paints its accent; an unchecked row paints none even when it carries
            # a verdict. The user's own check of a review title paints the review accent.
            self.assertEqual(delegate._checkbox_accent(keep), delegate._semantic.keep)
            self.assertIsNone(delegate._checkbox_accent(review))
            review.setCheckState(0, Qt.CheckState.Checked)
            self.assertEqual(delegate._checkbox_accent(review), delegate._semantic.review)
            review.setCheckState(0, Qt.CheckState.Unchecked)
            skip.setCheckState(0, Qt.CheckState.Checked)
            self.assertIsNone(delegate._checkbox_accent(skip))
            skip.setCheckState(0, Qt.CheckState.Unchecked)
            # Selections aside — the scan selected the first title — so the wash assertions read
            # the unselected backgrounds.
            window.title_tree.clearSelection()
            # The row background carries the verdict: the checked keep row tints green, the
            # unchecked review row a lighter amber — both on the base, title rows taking no stripe.
            self.assertEqual(
                delegate._row_ink(keep)[0], verdict_tint(delegate._rows.base, delegate._semantic.keep, True)
            )
            self.assertEqual(
                delegate._row_ink(review)[0],
                verdict_tint(delegate._rows.base, delegate._semantic.review, False),
            )
            # Dropping a keep's check leaves a lighter green behind — still identified as a keep.
            keep.setCheckState(0, Qt.CheckState.Unchecked)
            self.assertEqual(
                delegate._row_ink(keep)[0], verdict_tint(delegate._rows.base, delegate._semantic.keep, False)
            )
            keep.setCheckState(0, Qt.CheckState.Checked)
            # Title rows take no stripe: the skip row, at a display position the old parity would
            # have striped, paints the plain base.
            self.assertEqual(delegate._row_ink(skip)[0], delegate._rows.base)
            # setCurrentItem selects the whole row, as a click does; a cell-level select would not
            # answer isRowSelected for a top-level row.
            def select_only(item):
                window.title_tree.selectionModel().clearSelection()
                window.title_tree.setCurrentItem(item, 0)
                app.processEvents()

            # Selection overrides the tint: a selected verdict row paints the highlight, not the wash.
            select_only(keep)
            self.assertEqual(delegate._row_ink(keep)[0], delegate._rows.selected)
            self.assertEqual(delegate._row_ink(keep)[1], delegate._rows.selected_text)
            # The row text: an identified title paints at full strength — named or not, checked or
            # not — while a title the catalog named nothing paints dimmed.
            select_only(keep)
            self.assertEqual(delegate._row_ink(review)[1], delegate._rows.text)
            select_only(review)
            self.assertEqual(delegate._row_ink(unnamed_pairing)[1], delegate._semantic.dim_text)
            self.assertEqual(delegate._row_ink(skip)[1], delegate._semantic.dim_text)
            # A selected row keeps the highlight's text color whether identified or not.
            select_only(unnamed_pairing)
            self.assertEqual(delegate._row_ink(unnamed_pairing)[1], delegate._rows.selected_text)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_hand_typed_name_lifts_the_dim(self):
        # A title the catalog named nothing stays dimmed until the user gives it a name of their own;
        # the analysis's own proposed names never lift it.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            self._show_five_titles(window)
            window._show_analysis(self._analysis_for_colors())
            app.processEvents()
            unmatched_review = window.title_tree.topLevelItem(2)
            pairing = window.title_tree.topLevelItem(4)
            delegate = window._title_delegate
            window.title_tree.clearSelection()
            self.assertTrue(bool(unmatched_review.data(0, _UNIDENTIFIED_ROLE)))
            self.assertEqual(delegate._row_ink(unmatched_review)[1], delegate._semantic.dim_text)
            # The user's edit — the text write itemChanged carries — identifies the title.
            unmatched_review.setText(0, "Hand named")
            app.processEvents()
            self.assertFalse(bool(unmatched_review.data(0, _UNIDENTIFIED_ROLE)))
            self.assertEqual(delegate._row_ink(unmatched_review)[1], delegate._rows.text)
            pairing.setText(0, "Hand paired")
            self.assertFalse(bool(pairing.data(0, _UNIDENTIFIED_ROLE)))
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_seed_setting_shapes_what_arrives_checked(self):
        # The seed selection setting decides what arrives checked when the analysis lands: keeps
        # only (the default) waits on the review rows, named adds the review title the catalog
        # named, all checks every row, none leaves them all to the user.
        app = QApplication.instance() or QApplication([])
        cases = (
            ("keeps", (True, False, False, False, False)),
            ("named", (True, True, False, False, False)),
            ("all", (True, True, True, True, True)),
            ("none", (False, False, False, False, False)),
        )
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            for seed, expected in cases:
                save_settings(settings_path, AppSettings(seed_selection=seed))
                window = MainWindow(auto_scan_drives=False, settings_path=settings_path)
                try:
                    window.show()
                    self._show_five_titles(window)
                    window._show_analysis(self._analysis_for_colors())
                    app.processEvents()
                    states = tuple(
                        window.title_tree.topLevelItem(i).checkState(0) == Qt.CheckState.Checked
                        for i in range(5)
                    )
                    self.assertEqual(states, expected, seed)
                finally:
                    window._thread.quit()
                    self.assertTrue(window._thread.wait(2000))
                    window._allow_close = True
                    window.close()

    def test_expanding_a_title_expands_the_audio_tracks_and_leaves_subtitles_alone(self):
        # Expanding a title also opens the second level for audio: a track carrying a derived stream
        # (a DTS core under its DTS-HD track) shows without a second click on the track. Subtitle
        # rows stay collapsed — their derived forced variants would clutter the tree — but the child
        # is still there and still checked, so a collapsed row rides the rip.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=1,
                        name="Second title",
                        duration="0:45",
                        size="800 MB",
                        chapters="2",
                        source="00004.mpls",
                        output_name="second.mkv",
                        selected=True,
                        tracks=[
                            ScannedTrack(
                                number=0,
                                kind="Video",
                                name="Main movie",
                                selected=True,
                                tree_info="Video: HEVC 1080p",
                                label="HEVC English",
                                type="Video",
                                stream_flags=0,
                                details=(("Type", "Video"),),
                            ),
                            ScannedTrack(
                                number=1,
                                kind="Audio",
                                name="English",
                                selected=True,
                                tree_info="Audio: English, DTS-HD MA 5.1",
                                label="DTS-HD MA English",
                                type="Audio",
                                stream_flags=1024,
                                details=(("Type", "Audio"),),
                            ),
                            ScannedTrack(
                                number=2,
                                kind="Audio",
                                name="DTS core",
                                selected=True,
                                tree_info="DTS DTS core English",
                                label="DTS English",
                                type="Audio (Core audio)",
                                stream_flags=2304,
                                parent=1,
                                details=(("Type", "Audio"),),
                            ),
                            ScannedTrack(
                                number=3,
                                kind="Subtitles",
                                name="English",
                                selected=True,
                                tree_info="Subtitles: English PGS",
                                label="PGS English",
                                type="Subtitles",
                                stream_flags=0,
                                details=(("Type", "Subtitles"),),
                            ),
                            ScannedTrack(
                                number=4,
                                kind="Subtitles",
                                name="English",
                                selected=True,
                                tree_info="Subtitles: English PGS forced",
                                label="PGS English",
                                type="Subtitles (Forced)",
                                stream_flags=6144,
                                parent=3,
                                details=(("Type", "Subtitles"), ("Flags", "Forced")),
                            ),
                        ],
                        tree_info="Title 1: Second title",
                    )
                ]
            )
            app.processEvents()
            title = window.title_tree.topLevelItem(0)
            self.assertIsNotNone(title)
            dts_track = title.child(1)
            core = dts_track.child(0)
            # The DTS core nests under the audio row, so the subtitle is the third direct child.
            subtitle = title.child(2)
            forced = subtitle.child(0)
            self.assertFalse(title.isExpanded())
            self.assertFalse(dts_track.isExpanded())
            title.setExpanded(True)
            app.processEvents()
            # The title's expand carried the audio track with it, and the core shows without a click.
            self.assertTrue(dts_track.isExpanded())
            self.assertTrue(window.title_tree.visualItemRect(core).isValid())
            # The subtitle row stayed collapsed: the forced variant is hidden and its row does not
            # expand on its own, yet the child exists and stays checked.
            self.assertFalse(subtitle.isExpanded())
            self.assertFalse(window.title_tree.visualItemRect(forced).isValid())
            self.assertEqual(forced.checkState(0), Qt.CheckState.Checked)
            # Collapsing the title hides the second level again; re-expanding brings it back.
            title.setExpanded(False)
            app.processEvents()
            self.assertFalse(window.title_tree.visualItemRect(core).isValid())
            title.setExpanded(True)
            app.processEvents()
            self.assertTrue(window.title_tree.visualItemRect(core).isValid())
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


class NameEditorSelectionTests(unittest.TestCase):
    """The Name field's click behavior, settled: the whole value stands selected, so a keystroke
    replaces it — on the plain editor and on the candidate dropdown's field alike."""

    def test_a_click_on_the_track_name_selects_the_whole_value(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=1,
                        name="Second title",
                        duration="0:45",
                        size="800 MB",
                        chapters="2",
                        source="00004.mpls",
                        output_name="second.mkv",
                        selected=True,
                        tracks=[
                            ScannedTrack(
                                number=0,
                                kind="Video",
                                name="Main movie",
                                selected=True,
                                tree_info="Video: HEVC 1080p",
                                label="HEVC English",
                                type="Video",
                                stream_flags=0,
                                details=(("Type", "Video"),),
                            ),
                            ScannedTrack(
                                number=1,
                                kind="Audio",
                                name="English",
                                selected=True,
                                tree_info="Audio: English",
                                label="DTS-HD MA English",
                                type="Audio",
                                stream_flags=1024,
                                details=(("Type", "Audio"),),
                            ),
                        ],
                        tree_info="Title 1: Second title",
                    )
                ]
            )
            app.processEvents()
            title = window.title_tree.topLevelItem(0)
            title.setExpanded(True)
            app.processEvents()
            track_row = title.child(1)
            name_hit = window._title_delegate._name_hit_rect(track_row)
            QTest.mouseClick(
                window.title_tree.viewport(), Qt.MouseButton.LeftButton, pos=name_hit.center()
            )
            app.processEvents()
            editor = app.focusWidget()
            self.assertIsInstance(editor, QLineEdit)
            self.assertEqual(editor.text(), "English")
            # The whole value stands selected: the first keystroke replaces it rather than appending.
            self.assertEqual(editor.selectedText(), "English")
            QTest.keyClicks(editor, "Surround")
            app.processEvents()
            self.assertEqual(editor.text(), "Surround")
            QTest.keyClick(editor, Qt.Key.Key_Return)
            app.processEvents()
            self.assertEqual(track_row.text(1), "Surround")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_candidate_dropdown_field_selects_too(self):
        facts = make_disc([make_title(0, "Fake movie", duration=5400)])
        assessment = TitleAssessment(
            scan_local_key="scan-1:0",
            classification=MAIN_FEATURE,
            selection_recommendation=REVIEW,
            match_candidates=(
                MatchCandidate(source=SOURCE_DVDIGNORE, label="Fake movie", runtime_seconds=5400),
                MatchCandidate(source=SOURCE_DVDIGNORE, label="Fake movie", runtime_seconds=5300),
            ),
        )
        naming = propose_names(facts, (assessment,), DEFAULT_STYLE)
        analysis = DiscAnalysis(facts=facts, match=None, assessments=(assessment,), naming=naming)
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Fake movie",
                        duration="1:30:00",
                        size="20 GB",
                        chapters="8",
                        source="00502.mpls",
                        output_name="Fake movie.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 0: Fake movie",
                    )
                ]
            )
            window._show_analysis(analysis)
            app.processEvents()
            row = window.title_tree.topLevelItem(0)
            rect = window.title_tree.visualRect(window.title_tree.indexFromItem(row, 0))
            QTest.mouseClick(
                window.title_tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center()
            )
            app.processEvents()
            editor = app.focusWidget()
            self.assertIsInstance(editor, QComboBox)
            field = editor.lineEdit()
            # The field's whole value stands selected, as on the plain Name editor.
            self.assertTrue(field.text())
            self.assertEqual(field.selectedText(), field.text())
            QTest.keyClicks(field, "Edited")
            app.processEvents()
            self.assertEqual(field.text(), "Edited")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


class AnalysisRowTests(unittest.TestCase):
    def test_a_match_that_names_no_title_is_not_listed_as_a_match(self):
        # TheDiscDB pairs rows that carry no description; their placeholder identifies a row, not
        # content, so the pane lists them no more than the Name dropdown does.
        unnamed = MatchCandidate(source=SOURCE_THEDISCDB, label="TheDiscDB title 16", named=False)
        assessment = TitleAssessment(
            scan_local_key="scan-1:1",
            classification=EXTRA,
            selection_recommendation=REVIEW,
            match_candidates=(unnamed,),
            selected_match=unnamed,
        )
        named = replace(
            assessment,
            classification=DELETED_SCENES,
            match_candidates=(MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits"),),
            selected_match=MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits"),
        )

        self.assertNotIn("Matches", dict(_analysis_pairs(assessment, None)))
        self.assertEqual(dict(_analysis_pairs(named, None))["Matches"], "• Credits")

    def test_the_match_hover_tip_names_the_source_and_the_release(self):
        # The line carries the match and its runtime alone; the source stands in the hover tip, and
        # a DVDCompare match's tip carries the release the match came from on top of it.
        credits = MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits", runtime_seconds=240)
        discdb = MatchCandidate(source=SOURCE_THEDISCDB, label="TheDiscDB title 3")
        assessment = TitleAssessment(
            scan_local_key="scan-1:1",
            classification=DELETED_SCENES,
            selection_recommendation=REVIEW,
            match_candidates=(credits, discdb),
            selected_match=credits,
        )
        self.assertEqual(
            _match_entries(assessment, "Blu-ray ALL America - Fake movie (2001)"),
            [
                ("• Credits, 4:00", "dvdcompare — Blu-ray ALL America - Fake movie (2001)"),
                ("• TheDiscDB title 3", "thediscdb"),
            ],
        )

    def test_every_named_match_is_listed_together(self):
        # The pane lists every named match the pipeline considered — the options at once — with
        # the catalog's runtime telling same-source candidates apart. The pick carries no marker of
        # its own: the dropdown is where the pick stands.
        selected = MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits", runtime_seconds=240)
        other = MatchCandidate(source=SOURCE_DVDIGNORE, label="Interviews", runtime_seconds=300)
        unnamed = MatchCandidate(source=SOURCE_THEDISCDB, label="TheDiscDB title 3", named=False)
        assessment = TitleAssessment(
            scan_local_key="scan-1:1",
            classification=DELETED_SCENES,
            selection_recommendation=REVIEW,
            match_candidates=(selected, unnamed, other),
            selected_match=selected,
        )
        self.assertEqual(
            dict(_analysis_pairs(assessment, None))["Matches"],
            "• Credits, 4:00\n• Interviews, 5:00",
        )

    def test_the_pane_carries_a_feature_note_as_its_own_field(self):
        assessment = TitleAssessment(
            scan_local_key="scan-1:1",
            classification=DELETED_SCENES,
            selection_recommendation=KEEP,
            commentary="Commentary by Casey Mercer",
        )
        self.assertEqual(dict(_analysis_pairs(assessment, None))["Commentary"], "Commentary by Casey Mercer")

    def test_release_audio_pairs_carry_the_commentaries_only(self):
        # The commentary entries ride the main feature's row; the sections — soundtrack listing
        # included — stay model data for the deconfliction and never print.
        match = DiscMatch(
            query="Fake movie",
            candidates=(),
            film=None,
            release=Release(
                name="Blu-ray ALL America - Fake Studios",
                commentaries=(Feature(title="Commentary by Casey Mercer"), Feature(title="")),
                sections=(("Subtitles", "English"), ("Soundtrack(s)", "English DTS-HD 5.1\nGerman DD 5.1")),
            ),
            disc=None,
            title_matches=(),
            confidence=CONF_HIGH,
            evidence=(),
        )
        main = make_title(0, "Fake movie", duration=5400)
        self.assertEqual(_release_audio_pairs(match, main), (("Commentary", "Commentary by Casey Mercer"),))
        self.assertEqual(_release_audio_pairs(None, main), ())

    def test_release_audio_pairs_scope_to_the_matched_disc(self):
        # The row carries the section's entries beside the ripped disc's own, never a sibling
        # disc's: which disc states which is the page's own attribution.
        matched = Disc(
            number=2, format="Blu-ray", is_film=True,
            commentaries=(Feature(title="Commentary by the cast"),),
        )
        sibling = Disc(
            number=1, format="Blu-ray 4K", is_film=True,
            commentaries=(Feature(title="Commentary by Casey Mercer"),),
        )
        match = DiscMatch(
            query="Fake movie",
            candidates=(),
            film=None,
            release=Release(
                name="Blu-ray ALL America - Fake Studios",
                discs=(sibling, matched),
                commentaries=(Feature(title="Commentary by director Ash Lindqvist"),),
            ),
            disc=matched,
            title_matches=(),
            confidence=CONF_HIGH,
            evidence=(),
        )
        main = make_title(0, "Fake movie", duration=5400)
        self.assertEqual(
            _release_audio_pairs(match, main),
            (("Commentary", "Commentary by director Ash Lindqvist; Commentary by the cast"),),
        )

    def test_release_audio_pairs_scope_to_the_entries_own_title(self):
        # A timed entry states the runtime of the title it rides: an extra's entry never rides the
        # main feature's row as one of the film's commentaries.
        match = DiscMatch(
            query="Fake movie",
            candidates=(),
            film=None,
            release=Release(
                name="Blu-ray ALL America - Fake Studios",
                commentaries=(
                    Feature(title="Commentary by Casey Mercer"),
                    Feature(title="Opening", runtime_seconds=194),
                ),
                sections=(),
            ),
            disc=None,
            title_matches=(),
            confidence=CONF_HIGH,
            evidence=(),
        )
        main = make_title(0, "Fake movie", duration=5400)
        self.assertEqual(_release_audio_pairs(match, main), (("Commentary", "Commentary by Casey Mercer"),))

    def test_release_audio_joins_a_field_the_title_also_carries(self):
        joined = _with_release_audio(
            (("Matches", "• Scenes"), ("Commentary", "Commentary by Casey Mercer")),
            (("Commentary", "Commentary by the cast"),),
        )
        self.assertEqual(
            joined,
            (
                ("Matches", "• Scenes"),
                ("Commentary", "Commentary by Casey Mercer; Commentary by the cast"),
            ),
        )
        appended = _with_release_audio((("Matches", "• Scenes"),), (("Commentary", "Commentary by the cast"),))
        self.assertEqual(appended, (("Matches", "• Scenes"), ("Commentary", "Commentary by the cast")))


def _analysis_for():
    """A DiscAnalysis for the two fake titles above, run through the real classifier and namer."""
    facts = make_disc(
        [
            make_title(0, "Fake movie", duration=5400),
            make_title(1, "Fake special", duration=30),
        ]
    )
    assessments = classify_disc(facts, None)
    naming = propose_names(facts, assessments, DEFAULT_STYLE)
    return DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming)


class TrackFlagPaneTests(unittest.TestCase):
    """The pane's MKV flags row: Default/Forced checkboxes over the selected track's flags, the
    edits they record riding the rip request, and a fresh scan dropping them."""

    def _track(self, number, kind, mkv_flags=()):
        return ScannedTrack(
            number=number, kind=kind, name="Name", selected=True,
            tree_info="{}: Name".format(kind), label=kind, type=kind,
            stream_flags=0, mkv_flags=frozenset(mkv_flags),
            details=(("Type", kind),),
        )

    def _show(self, window, app):
        window._show_titles(
            [
                ScannedTitle(
                    number=0,
                    name="Fake movie",
                    duration="1:30:00",
                    size="20 GB",
                    chapters="8",
                    source="00502.mpls",
                    output_name="fake_movie.mkv",
                    selected=True,
                    tracks=[
                        self._track(0, "Video"),
                        self._track(1, "Audio", ("default",)),
                        self._track(2, "Subtitles"),
                    ],
                    tree_info="Title 0: Fake movie",
                ),
            ]
        )
        app.processEvents()
        title = window.title_tree.topLevelItem(0)
        self.assertIsNotNone(title)
        return title

    def _boxes(self, window):
        return [(box.text(), box.isChecked()) for box in flag_checks(window)]

    def test_the_pane_offers_the_boxes_over_the_scans_flags(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            title = self._show(window, app)
            # A title row carries no flags row.
            window.title_tree.setCurrentItem(title)
            app.processEvents()
            self.assertEqual(self._boxes(window), [])
            # The audio track stands at the scan's own flags: Default checked, Forced not.
            window.title_tree.setCurrentItem(title.child(1))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", False)])
            # A track the scan reported no flags for still offers the row, both boxes unchecked.
            window.title_tree.setCurrentItem(title.child(2))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", False), ("Forced", False)])
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_toggled_box_records_the_edit_and_the_rip_carries_it(self):
        # Checking Forced on a track the scan flagged default stands the pair at both names: the
        # edit starts from the scan's flags and the rip writes the result.
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            title = self._show(window, app)
            window.title_tree.setCurrentItem(title.child(1))
            app.processEvents()
            flag_checks(window)[1].setChecked(True)
            app.processEvents()
            selections, title_names, track_names, output_names, folders, flags = window._rip_edits([0])
            # Only the edited track enters the map; the rest keep the engine's flags.
            self.assertEqual(flags, {(0, 1): frozenset({"default", "forced"})})
            # The pane stands at the edit when the row is selected again.
            window.title_tree.setCurrentItem(title)
            window.title_tree.setCurrentItem(title.child(1))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", True)])
            # The rip request carries the same map.
            window.rip_requested.disconnect(window._worker.rip)
            capture = _RipRequestCapture()
            window.rip_requested.connect(capture.receive, Qt.ConnectionType.DirectConnection)
            window.output_edit.setText(tempfile.gettempdir())
            window._rip()
            self.assertEqual(capture.request.title_numbers, [0])
            self.assertEqual(capture.request.track_flags, {(0, 1): frozenset({"default", "forced"})})
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_unchecking_a_scanned_flag_clears_it_in_the_rip(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            title = self._show(window, app)
            window.title_tree.setCurrentItem(title.child(1))
            app.processEvents()
            flag_checks(window)[0].setChecked(False)
            app.processEvents()
            _, _, _, _, _, flags = window._rip_edits([0])
            # The empty set is an edit of its own: the rip clears the scan's flag.
            self.assertEqual(flags, {(0, 1): frozenset()})
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_fresh_scan_drops_the_flag_edits(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            title = self._show(window, app)
            window.title_tree.setCurrentItem(title.child(1))
            app.processEvents()
            flag_checks(window)[1].setChecked(True)
            app.processEvents()
            self.assertEqual(window._track_flag_edits, {(0, 1): {"default", "forced"}})
            # A rescan rebuilds the rows; the boxes stand at the scan's flags again.
            self._show(window, app)
            window.title_tree.setCurrentItem(window.title_tree.topLevelItem(0).child(1))
            app.processEvents()
            self.assertEqual(window._track_flag_edits, {})
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", False)])
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


class AutoForcedFlagTests(unittest.TestCase):
    """The lone-language rule's MKV flags in the pane and the rip: a lone-foreign title's stand-in
    audio and preferred-language main subtitles stand default, the main subtitles stand forced too,
    without any edit; an edit overrides it, and a settings change moves it."""

    def _track(self, number, kind, language="", mkv_flags=(), stream_flags=0, parent=None):
        return ScannedTrack(
            number=number, kind=kind, name="Name", selected=True,
            tree_info="{}: Name".format(kind), label=kind, type=kind,
            stream_flags=stream_flags, language=language, parent=parent,
            mkv_flags=frozenset(mkv_flags), details=(("Type", kind),),
        )

    def _show(self, window, app, sub_mkv_flags=()):
        # A lone-foreign title: Japanese audio, an English main subtitle, and the embedded
        # forced variant nested under it.
        window._show_titles(
            [
                ScannedTitle(
                    number=0,
                    name="Fake movie",
                    duration="1:30:00",
                    size="20 GB",
                    chapters="8",
                    source="00502.mpls",
                    output_name="fake_movie.mkv",
                    selected=True,
                    tracks=[
                        self._track(0, "Video"),
                        self._track(1, "Audio", language="Japanese"),
                        self._track(2, "Subtitles", language="English", mkv_flags=sub_mkv_flags),
                        self._track(3, "Subtitles", language="English",
                                    stream_flags=2048 | 4096, parent=2),
                    ],
                    tree_info="Title 0: Fake movie",
                ),
            ]
        )
        app.processEvents()
        title = window.title_tree.topLevelItem(0)
        self.assertIsNotNone(title)
        return title

    def _window(self):
        window = MainWindow(auto_scan_drives=False)
        window._settings = replace(
            window._settings, audio_language="preferred", subtitle_selection="preferred",
            preferred_language="English",
        )
        return window

    def _boxes(self, window):
        return [(box.text(), box.isChecked()) for box in flag_checks(window)]

    def test_the_pane_shows_the_flags_the_rule_sets(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app)
            # The English main stands Default and Forced over the lone Japanese audio; the audio
            # row stands Default — the rule's stand-in — and the embedded variant (usually empty,
            # never flagged) stands as the scan made it.
            window.title_tree.setCurrentItem(title.child(2))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", True)])
            window.title_tree.setCurrentItem(title.child(1))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", False)])
            window.title_tree.setCurrentItem(title.child(2).child(0))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", False), ("Forced", False)])
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_rip_carries_the_rule_flags_without_an_edit(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            self._show(window, app)
            _, _, _, _, _, flags = window._rip_edits([0])
            # The rule's tracks ride without an edit; the rest keep the engine's flags.
            self.assertEqual(
                flags,
                {(0, 1): frozenset({"default"}), (0, 2): frozenset({"default", "forced"})},
            )
            # The rip request carries the same map.
            window.rip_requested.disconnect(window._worker.rip)
            capture = _RipRequestCapture()
            window.rip_requested.connect(capture.receive, Qt.ConnectionType.DirectConnection)
            window.output_edit.setText(tempfile.gettempdir())
            window._rip()
            self.assertEqual(
                capture.request.track_flags,
                {(0, 1): frozenset({"default"}), (0, 2): frozenset({"default", "forced"})},
            )
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_the_scans_flags_ride_with_the_forced_one(self):
        # The flag map replaces the whole set: the main subtitle the engine already flagged default
        # carries both names in the rip, the stand-in audio rides the rule's default, and the pane
        # stands at both.
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app, sub_mkv_flags=("default",))
            window.title_tree.setCurrentItem(title.child(2))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", True)])
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(
                flags,
                {(0, 1): frozenset({"default"}), (0, 2): frozenset({"default", "forced"})},
            )
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_an_edit_stands_over_the_forced_flag(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app)
            window.title_tree.setCurrentItem(title.child(2))
            app.processEvents()
            # The rule stands Default and Forced; unchecking Forced drops the rule's forced flag,
            # the edit standing at the rule's default while the stand-in audio rides default too.
            flag_checks(window)[1].setChecked(False)
            app.processEvents()
            self.assertEqual(window._track_flag_edits, {(0, 2): {"default"}})
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(
                flags,
                {(0, 1): frozenset({"default"}), (0, 2): frozenset({"default"})},
            )
            # Unchecking Default too empties the edit: it replaced the whole set, the audio still
            # riding the rule's default.
            flag_checks(window)[0].setChecked(False)
            app.processEvents()
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(
                flags,
                {(0, 1): frozenset({"default"}), (0, 2): frozenset()},
            )
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_a_settings_change_moves_the_forced_flag(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app)
            window.title_tree.setCurrentItem(title.child(2))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", True)])
            # The rule stops firing under "all" audio: the pane's boxes drop at once, without a
            # reselection — no check moved, so no itemChanged fires.
            window._settings = replace(window._settings, audio_language="all")
            window._reapply_track_selection()
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", False), ("Forced", False)])
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(flags, {})
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


class AudioFallbackTests(unittest.TestCase):
    """The page-ordered audio fallback in the tree: a disc carrying no preferred-language audio
    seeds the page's first listed language the disc carries, the title row warns when nothing
    stands in, an indicated extra keeps its analysis defaults, and the fallback's forced flag
    rides the pane and the rip."""

    def _track(self, number, kind, language="", stream_flags=0, parent=None):
        return ScannedTrack(
            number=number, kind=kind, name="Name", selected=True,
            tree_info="{}: Name".format(kind), label=kind, type=kind,
            stream_flags=stream_flags, language=language, parent=parent,
            details=(("Type", kind),),
        )

    def _audio_facts(self, number, name, duration, languages, subtitles=("English",)):
        """Facts for one title: the given audio languages in scan order, then the subtitles."""
        audio = tuple(
            TrackFacts(number=i + 1, kind="Audio", name="Stereo", language=lang, codec="DD",
                       channels=6)
            for i, lang in enumerate(languages)
        )
        subs = tuple(
            TrackFacts(number=len(languages) + 1 + i, kind="Subtitles", language=lang)
            for i, lang in enumerate(subtitles)
        )
        return make_title(number, name, duration=duration, audio_tracks=audio, subtitle_tracks=subs)

    def _analysis(self, soundtrack, extra=None):
        """The Iwo Jima shape: a main feature carrying Russian, Ukrainian and Japanese — no
        English — against a page whose Soundtrack(s) section leads with Japanese. `extra` gives
        the second title's audio languages."""
        titles = [self._audio_facts(0, "Fake movie", 5400, ("Russian", "Ukrainian", "Japanese"))]
        if extra is not None:
            titles.append(self._audio_facts(1, "Fake special", 3000, extra))
        facts = make_disc(titles)
        assessments = classify_disc(facts, None)
        naming = propose_names(facts, assessments, DEFAULT_STYLE)
        release = Release(
            name="Blu-ray ALL America - Fake movie",
            discs=(),
            commentaries=(),
            sections=(("Soundtrack(s)", soundtrack),),
        )
        return DiscAnalysis(
            facts=facts,
            match=DiscMatch(
                query="Fake movie", candidates=(), film=None, release=release, disc=None,
                title_matches=(), confidence=CONF_HIGH, evidence=(),
            ),
            assessments=assessments,
            naming=naming,
        )

    def _show(self, window, app, with_extra=False):
        titles = [
            ScannedTitle(
                number=0,
                name="Fake movie",
                duration="1:30:00",
                size="20 GB",
                chapters="8",
                source="00502.mpls",
                output_name="fake_movie.mkv",
                selected=True,
                tracks=[
                    self._track(0, "Video"),
                    self._track(1, "Audio", language="Russian"),
                    self._track(2, "Audio", language="Ukrainian"),
                    self._track(3, "Audio", language="Japanese"),
                    self._track(4, "Subtitles", language="English"),
                ],
                tree_info="Title 0: Fake movie",
            ),
        ]
        if with_extra:
            titles.append(
                ScannedTitle(
                    number=1,
                    name="Fake special",
                    duration="0:50:00",
                    size="8 GB",
                    chapters="6",
                    source="00501.mpls",
                    output_name="fake_special.mkv",
                    selected=True,
                    tracks=[
                        self._track(0, "Video"),
                        self._track(1, "Audio", language="English"),
                        self._track(2, "Audio", language="English"),
                        self._track(3, "Audio", language="Japanese"),
                        self._track(4, "Subtitles", language="English"),
                    ],
                    tree_info="Title 1: Fake special",
                )
            )
        window._show_titles(titles)
        app.processEvents()
        return window.title_tree

    def _window(self):
        window = MainWindow(auto_scan_drives=False)
        window._settings = replace(
            window._settings, audio_language="preferred", subtitle_selection="preferred",
            preferred_language="English",
        )
        return window

    def _boxes(self, window):
        return [(box.text(), box.isChecked()) for box in flag_checks(window)]

    def _close(self, window):
        window._thread.quit()
        self.assertTrue(window._thread.wait(2000))
        window._allow_close = True
        window.close()

    def test_the_analysis_seeds_the_fallback_languages_audio(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app).topLevelItem(0)
            window._show_analysis(self._analysis(
                "Japanese Dolby Digital 5.1\nRussian Dolby Digital 5.1\nUkrainian Dolby Digital 2.0"))
            app.processEvents()
            # Japanese — the page's first listed language the disc carries — stands in for the
            # absent English, whatever the disc's own order (Japanese last) says.
            self.assertEqual(title.child(3).checkState(0), Qt.CheckState.Checked)
            self.assertEqual(title.child(1).checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(title.child(2).checkState(0), Qt.CheckState.Unchecked)
            # The preferred subtitles ride along, and audio stands selected: no warning.
            self.assertEqual(title.child(4).checkState(0), Qt.CheckState.Checked)
            self.assertEqual(window._audio_fallbacks, {0: "japanese"})
            self.assertEqual(window._audio_warning_titles, set())
        finally:
            self._close(window)

    def test_the_fallback_flags_the_audio_and_subtitles_in_the_pane_and_the_rip(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app).topLevelItem(0)
            window._show_analysis(self._analysis("Japanese Dolby Digital 5.1"))
            app.processEvents()
            # The Japanese audio row stands Default; the English main stands Default and Forced
            # over the fallback's audio.
            window.title_tree.setCurrentItem(title.child(3))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", False)])
            window.title_tree.setCurrentItem(title.child(4))
            app.processEvents()
            self.assertEqual(self._boxes(window), [("Default", True), ("Forced", True)])
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(
                flags,
                {(0, 3): frozenset({"default"}), (0, 4): frozenset({"default", "forced"})},
            )
            # The rip request carries the same map.
            window.rip_requested.disconnect(window._worker.rip)
            capture = _RipRequestCapture()
            window.rip_requested.connect(capture.receive, Qt.ConnectionType.DirectConnection)
            window.output_edit.setText(tempfile.gettempdir())
            window._rip()
            self.assertEqual(
                capture.request.track_flags,
                {(0, 3): frozenset({"default"}), (0, 4): frozenset({"default", "forced"})},
            )
        finally:
            self._close(window)

    def test_the_row_warns_when_no_language_stands_in_and_a_toggle_lifts_it(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app).topLevelItem(0)
            # The page lists only French — a language the disc does not carry — so nothing stands
            # in for the absent English and the title row says so.
            window._show_analysis(self._analysis("French Dolby Digital 5.1"))
            app.processEvents()
            self.assertEqual(window._audio_fallbacks, {})
            self.assertEqual(window._audio_warning_titles, {0})
            self.assertIn("No audio is selected", title.toolTip(0))
            # Checking an audio row by hand lifts the warning.
            title.child(1).setCheckState(0, Qt.CheckState.Checked)
            app.processEvents()
            self.assertEqual(window._audio_warning_titles, set())
            self.assertNotIn("No audio", title.toolTip(0))
            self.assertTrue(title.icon(0).isNull())
        finally:
            self._close(window)

    def test_rows_the_user_moved_stand(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app).topLevelItem(0)
            # The user checks the Russian audio row by hand before the analysis lands.
            title.child(1).setCheckState(0, Qt.CheckState.Checked)
            window._show_analysis(self._analysis("Japanese Dolby Digital 5.1"))
            app.processEvents()
            # The fallback checks Japanese additively; the user's Russian check stands.
            self.assertEqual(title.child(1).checkState(0), Qt.CheckState.Checked)
            self.assertEqual(title.child(3).checkState(0), Qt.CheckState.Checked)
        finally:
            self._close(window)

    def test_an_indicated_extra_keeps_its_analysis_defaults(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            tree = self._show(window, app, with_extra=True)
            extra = tree.topLevelItem(1)
            window._show_analysis(self._analysis(
                "Japanese Dolby Digital 5.1", extra=("English", "English", "Japanese")))
            app.processEvents()
            # The main feature takes the fallback; the extra — two English audio tracks, its audio
            # defaults the analysis already set — keeps them: no Japanese sneaks in.
            self.assertEqual(tree.topLevelItem(0).child(3).checkState(0), Qt.CheckState.Checked)
            self.assertEqual(extra.child(1).checkState(0), Qt.CheckState.Checked)
            self.assertEqual(extra.child(2).checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(extra.child(3).checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(window._audio_fallbacks, {0: "japanese"})
        finally:
            self._close(window)


class SheetHintTests(unittest.TestCase):
    """The forced-subtitles sheet's note on the title row: what the row wears when the
    analysis carries sheet rows, what stands over it, and what a lift restores."""

    def _track(self, number, kind, language=""):
        return ScannedTrack(
            number=number, kind=kind, name="Name", selected=True,
            tree_info="{}: Name".format(kind), label=kind, type=kind,
            stream_flags=0, language=language,
            details=(("Type", kind),),
        )

    def _window(self):
        window = MainWindow(auto_scan_drives=False)
        window._settings = replace(
            window._settings, audio_language="preferred", subtitle_selection="preferred",
            preferred_language="English",
        )
        return window

    def _close(self, window):
        window._thread.quit()
        self.assertTrue(window._thread.wait(2000))
        window._allow_close = True
        window.close()

    def _show(self, window, app, audio_languages=("English",), subtitle_languages=("English",)):
        tracks = [self._track(0, "Video")]
        tracks.extend(
            self._track(index + 1, "Audio", language=lang) for index, lang in enumerate(audio_languages)
        )
        tracks.extend(
            self._track(len(audio_languages) + 1 + index, "Subtitles", language=lang)
            for index, lang in enumerate(subtitle_languages)
        )
        window._show_titles(
            [
                ScannedTitle(
                    number=0,
                    name="Fake movie",
                    duration="1:30:00",
                    size="20 GB",
                    chapters="8",
                    source="00502.mpls",
                    output_name="fake_movie.mkv",
                    selected=True,
                    tracks=tracks,
                    tree_info="Title 0: Fake movie",
                ),
            ]
        )
        app.processEvents()
        return window.title_tree

    def _analysis(self, soundtrack, audio_languages=("English",), subtitle_languages=("English",)):
        audio = tuple(
            TrackFacts(number=index + 1, kind="Audio", name="Stereo", language=lang, codec="DD", channels=6)
            for index, lang in enumerate(audio_languages)
        )
        subs = tuple(
            TrackFacts(number=len(audio_languages) + 1 + index, kind="Subtitles", language=lang)
            for index, lang in enumerate(subtitle_languages)
        )
        facts = make_disc(
            [make_title(0, "Fake movie", duration=5400, audio_tracks=audio, subtitle_tracks=subs)]
        )
        assessments = classify_disc(facts, None)
        naming = propose_names(facts, assessments, DEFAULT_STYLE)
        release = Release(
            name="Blu-ray ALL America - Fake movie",
            discs=(),
            commentaries=(),
            sections=(("Soundtrack(s)", soundtrack),),
        )
        return DiscAnalysis(
            facts=facts,
            match=DiscMatch(
                query="Fake movie", candidates=(), film=None, release=release, disc=None,
                title_matches=(), confidence=CONF_HIGH, evidence=(),
            ),
            assessments=assessments,
            naming=naming,
        )

    def _with_sheet_row(self, analysis, track="2", description="1st English track has forced subs"):
        row = SheetRow(
            disc_type="Movie", region="US", title="Fake movie (2001)", year=2001, timestamp="",
            description=description, classification="Forced",
            track=track, playlist="", imdb="",
        )
        assessments = tuple(
            replace(a, sheet_rows=(row,)) if a.classification == MAIN_FEATURE else a
            for a in analysis.assessments
        )
        return replace(analysis, assessments=assessments)

    def test_the_sheet_note_decorates_the_title_row(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app).topLevelItem(0)
            window._show_analysis(self._with_sheet_row(self._analysis("English Dolby Digital 5.1")))
            app.processEvents()
            self.assertIn("Forced subtitles noted", title.toolTip(0))
            self.assertIn("1st English track has forced subs", title.toolTip(0))
            self.assertFalse(title.icon(0).isNull())
        finally:
            self._close(window)

    def test_the_audio_warning_stands_over_the_note_and_its_lift_restores_it(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            # Two foreign languages, not one: a lone non-preferred language is selected anyway,
            # and the warning stands only while nothing is checked.
            title = self._show(window, app, audio_languages=("Russian", "Ukrainian")).topLevelItem(0)
            # The page lists only French — a language the disc does not carry — so nothing stands
            # in for the absent English and the warning owns the row over the sheet note.
            window._show_analysis(
                self._with_sheet_row(self._analysis("French Dolby Digital 5.1", ("Russian", "Ukrainian")))
            )
            app.processEvents()
            self.assertEqual(window._audio_warning_titles, {0})
            self.assertIn("No audio is selected", title.toolTip(0))
            # Checking an audio row by hand lifts the warning; the sheet note comes back.
            title.child(1).setCheckState(0, Qt.CheckState.Checked)
            app.processEvents()
            self.assertEqual(window._audio_warning_titles, set())
            self.assertIn("Forced subtitles noted", title.toolTip(0))
            self.assertFalse(title.icon(0).isNull())
        finally:
            self._close(window)

    def test_a_title_the_sheet_does_not_carry_stands_plain(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app).topLevelItem(0)
            window._show_analysis(self._analysis("English Dolby Digital 5.1"))
            app.processEvents()
            self.assertEqual(window._sheet_notes, {})
            self.assertTrue(title.icon(0).isNull())
        finally:
            self._close(window)

    def test_a_resolved_row_checks_and_flags_its_track(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            # Spanish is not the preferred language, so the scan leaves the subtitle unchecked.
            title = self._show(window, app, subtitle_languages=("Spanish",)).topLevelItem(0)
            analysis = self._analysis("English Dolby Digital 5.1", subtitle_languages=("Spanish",))
            # Track 3 is the subtitle row: the sheet's number lands on it and the row rides the rip.
            window._show_analysis(self._with_sheet_row(analysis, track="3"))
            app.processEvents()
            subtitle = title.child(2)
            self.assertEqual(subtitle.checkState(0), Qt.CheckState.Checked)
            self.assertEqual(window._sheet_flagged_tracks, {0: {2}})
            self.assertIn("selected and flagged track 3", title.toolTip(0))
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(flags, {(0, 2): frozenset({"forced"})})
            # The pane's Forced box stands at the flag the sheet put on the row.
            window.title_tree.setCurrentItem(subtitle)
            app.processEvents()
            self.assertEqual(
                [(box.text(), box.isChecked()) for box in flag_checks(window)],
                [("Default", False), ("Forced", True)],
            )
        finally:
            self._close(window)

    def test_an_unresolved_row_keeps_the_review_alert(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app, subtitle_languages=("Spanish",)).topLevelItem(0)
            analysis = self._analysis("English Dolby Digital 5.1", subtitle_languages=("Spanish",))
            # Track 2 is the audio track: the row names no subtitle this disc carries, so nothing
            # is touched and the note asks for the user's own review.
            window._show_analysis(self._with_sheet_row(analysis, track="2"))
            app.processEvents()
            self.assertEqual(title.child(2).checkState(0), Qt.CheckState.Unchecked)
            self.assertEqual(window._sheet_flagged_tracks, {0: set()})
            self.assertIn("no row matched a track", title.toolTip(0))
            self.assertIn("review the subtitle tracks manually", title.toolTip(0))
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(flags, {})
        finally:
            self._close(window)

    def test_a_partial_match_names_what_was_done_and_what_stands(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app, subtitle_languages=("Spanish",)).topLevelItem(0)
            analysis = self._analysis("English Dolby Digital 5.1", subtitle_languages=("Spanish",))
            rows = (
                SheetRow(
                    disc_type="Movie", region="US", title="Fake movie (2001)", year=2001, timestamp="",
                    description="forced subs", classification="Forced", track="3", playlist="", imdb="",
                ),
                SheetRow(
                    disc_type="Movie", region="US", title="Fake movie (2001)", year=2001, timestamp="",
                    description="unclear", classification="Separate", track="?", playlist="", imdb="",
                ),
            )
            assessments = tuple(
                replace(a, sheet_rows=rows) if a.classification == MAIN_FEATURE else a
                for a in analysis.assessments
            )
            window._show_analysis(replace(analysis, assessments=assessments))
            app.processEvents()
            note = title.toolTip(0)
            self.assertIn("selected and flagged track 3", note)
            self.assertIn("could not match 1 of 2 rows", note)
            self.assertIn("review the subtitle tracks manually", note)
        finally:
            self._close(window)

    def test_a_hand_uncheck_stands_over_the_sheets_check(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app, subtitle_languages=("Spanish",)).topLevelItem(0)
            analysis = self._analysis("English Dolby Digital 5.1", subtitle_languages=("Spanish",))
            shown = self._with_sheet_row(analysis, track="3")
            window._show_analysis(shown)
            app.processEvents()
            subtitle = title.child(2)
            self.assertEqual(subtitle.checkState(0), Qt.CheckState.Checked)
            subtitle.setCheckState(0, Qt.CheckState.Unchecked)
            app.processEvents()
            # A re-render does not re-check the row the hand moved off.
            window._show_analysis(shown)
            app.processEvents()
            self.assertEqual(subtitle.checkState(0), Qt.CheckState.Unchecked)
            selections, _, _, _, _, _ = window._rip_edits([0])
            self.assertFalse(selections[(0, 2)])
        finally:
            self._close(window)

    def test_a_settings_change_keeps_the_sheets_check(self):
        app = QApplication.instance() or QApplication([])
        window = self._window()
        try:
            window.show()
            title = self._show(window, app, subtitle_languages=("Spanish",)).topLevelItem(0)
            analysis = self._analysis("English Dolby Digital 5.1", subtitle_languages=("Spanish",))
            window._show_analysis(self._with_sheet_row(analysis, track="3"))
            app.processEvents()
            window._settings = replace(window._settings, audio_language="all")
            window._reapply_track_selection()
            app.processEvents()
            self.assertEqual(title.child(2).checkState(0), Qt.CheckState.Checked)
            _, _, _, _, _, flags = window._rip_edits([0])
            self.assertEqual(flags, {(0, 2): frozenset({"forced"})})
        finally:
            self._close(window)


if __name__ == "__main__":
    unittest.main()
