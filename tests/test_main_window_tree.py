import os
import tempfile
import unittest
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPoint, Qt, Slot
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from discpilot.engine.adapter import ScannedTitle, ScannedTrack
from discpilot.analysis import DEFAULT_STYLE, DiscAnalysis
from discpilot.application.worker import RipRequest
from discpilot.classify import DELETED_SCENES, EXTRA, REVIEW, TitleAssessment, classify_disc
from discpilot.matcher import SOURCE_DVDIGNORE, SOURCE_THEDISCDB, MatchCandidate
from discpilot.naming import propose_names
from discpilot.ui.main_window import MainWindow, _analysis_pairs
from builders import make_disc, make_title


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
                ),
            )
            def panel_pairs():
                return [
                    (row.text(0), row.text(1))
                    for row in (
                        window.details_view.topLevelItem(i)
                        for i in range(window.details_view.topLevelItemCount())
                    )
                ]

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
                return [
                    (row.text(0), row.text(1))
                    for row in (
                        window.details_view.topLevelItem(i)
                        for i in range(window.details_view.topLevelItemCount())
                    )
                ]

            # _show_titles selects the first title; the live Name leads the panel.
            self.assertEqual(
                panel_pairs(),
                [
                    ("Name", "Fake special"),
                    ("Duration", "0:30"),
                    ("Size", "120 MB"),
                    ("Chapters", "1"),
                    ("Source", "00501.mpls"),
                    ("Segments", "12,13,14"),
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
                return [
                    (row.text(0), row.text(1))
                    for row in (
                        window.details_view.topLevelItem(i)
                        for i in range(window.details_view.topLevelItemCount())
                    )
                ]

            pairs = panel_pairs()
            fields = [field for field, _ in pairs]
            # The analysis follows the scan's facts: the name becomes the proposal and the check
            # state follows the recommendation.
            self.assertLess(fields.index("Output path"), fields.index("Classification"))
            self.assertEqual(dict(pairs)["Classification"], "main feature")
            self.assertEqual(dict(pairs)["Recommendation"], "keep")
            self.assertEqual(dict(pairs)["Proposed name"], "Fake movie")
            self.assertEqual(dict(pairs)["Proposed filename"], "Fake movie.mkv")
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


class AnalysisRowTests(unittest.TestCase):
    def test_a_match_that_names_no_title_is_not_shown_as_a_name(self):
        # TheDiscDB pairs rows that carry no description; their placeholder identifies a row, not
        # content, so it must not read as the title's name.
        unnamed = TitleAssessment(
            scan_local_key="scan-1:1",
            classification=EXTRA,
            selection_recommendation=REVIEW,
            selected_match=MatchCandidate(source=SOURCE_THEDISCDB, label="TheDiscDB title 16", named=False),
        )
        named = replace(
            unnamed,
            classification=DELETED_SCENES,
            selected_match=MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits"),
        )

        self.assertEqual(dict(_analysis_pairs(unnamed, None))["Match"], "unnamed (thediscdb)")
        self.assertEqual(dict(_analysis_pairs(named, None))["Match"], "Credits (dvdcompare)")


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


if __name__ == "__main__":
    unittest.main()
