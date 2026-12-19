"""Rip-wiring tests: the analysis's proposals reach the rip.

The proposal's stem rips under the disc's library folder — extras under their subfolder — while
the Name field stays the review surface: an edited field derives its filename through the engine's
rules and keeps its destination. Dedupe appends the MakeMKV title number within a folder, and the
rip asks once before overwriting files that already exist at a destination. Without an analysis
everything rips flat, as before.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from builders import make_disc, make_title
from discpilot.analysis import DiscAnalysis
from discpilot.classify import KEEP, MAIN_FEATURE, REVIEW, TRAILERS, TitleAssessment
from discpilot.engine.adapter import ScannedTitle
from discpilot.naming import JELLYFIN, WorkInfo, propose_names
from discpilot.ui.main_window import MainWindow, _overwrite_message

_WORK = WorkInfo(title="The Example Movie", year=1999, external_id="123", external_source="tmdb")
_FOLDER = "The Example Movie (1999) [tmdbid-123]"

_MOVIE = ScannedTitle(
    number=0,
    name="Raw movie title",
    duration="1:30:00",
    size="20 GB",
    chapters="8",
    source="00502.mpls",
    output_name="Raw movie title.mkv",
    selected=True,
    tracks=[],
    tree_info="Title 0: Raw movie title",
)
_TRAILER = ScannedTitle(
    number=1,
    name="Raw trailer title",
    duration="0:02:00",
    size="300 MB",
    chapters="2",
    source="00501.mpls",
    output_name="Raw trailer title.mkv",
    selected=True,
    tracks=[],
    tree_info="Title 1: Raw trailer title",
)


def _analysis(with_main=True):
    """A real pipeline run: a 1999 TheDiscDB-identified example film, plus a trailer extra."""
    facts = make_disc(
        [make_title(0, "Raw movie title", duration=5400), make_title(1, "Raw trailer title", duration=120)],
        label="The Example Movie",
    )
    if with_main:
        assessments = (
            TitleAssessment(scan_local_key="scan-1:0", classification=MAIN_FEATURE, selection_recommendation=KEEP),
            TitleAssessment(scan_local_key="scan-1:1", classification=TRAILERS, selection_recommendation=REVIEW),
        )
    else:
        assessments = (
            TitleAssessment(scan_local_key="scan-1:0", classification=TRAILERS, selection_recommendation=REVIEW),
            TitleAssessment(scan_local_key="scan-1:1", classification=TRAILERS, selection_recommendation=REVIEW),
        )
    naming = propose_names(facts, assessments, JELLYFIN, work=_WORK)
    return DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming)


class RipWiringTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_path = Path(self._tmp.name) / "settings.json"

    def _open(self, analysis=None, titles=None):
        window = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, window)
        window.show()
        window._show_titles(titles if titles is not None else [_MOVIE, _TRAILER])
        if analysis is not None:
            window._show_analysis(analysis)
        window.rip_requested.disconnect()
        self.rips = []
        window.rip_requested.connect(self.rips.append)
        self.app.processEvents()
        return window

    @staticmethod
    def _close(window):
        window._thread.quit()
        window._thread.wait(2000)
        window._allow_close = True
        window.close()

    # -- the plan ---------------------------------------------------------------------------------

    def test_an_untouched_field_rips_the_proposals_stem_under_the_library_folder(self):
        window = self._open(_analysis())
        _, title_names, _, output_names, title_folders = window._rip_edits([0, 1])
        # The proposal's display name is the title's Name metadata; the stem is the filename.
        # The trailer's field stands at its engine name (no named match), so it carries no
        # metadata entry — but its filename is still the wired one.
        self.assertEqual(title_names, {0: "The Example Movie"})
        self.assertEqual(output_names[0], "The Example Movie (1999).mkv")
        self.assertEqual(title_folders[0], _FOLDER)
        # The trailer lands in its category subfolder under the library folder; the folder name
        # is the classification's own string, the convention extras_folder has always used.
        self.assertEqual(output_names[1], "Raw trailer title.mkv")
        self.assertEqual(title_folders[1], os.path.join(_FOLDER, TRAILERS))

    def test_an_edited_field_derives_its_name_and_keeps_its_destination(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Cut")
        _, _, _, output_names, title_folders = window._rip_edits([0])
        self.assertEqual(output_names[0], "My Own Cut.mkv")
        self.assertEqual(title_folders[0], _FOLDER)

    def test_the_details_pane_shows_the_wired_output_path(self):
        window = self._open(_analysis())
        rows = {
            row.text(0): row.text(1)
            for row in (
                window.details_view.topLevelItem(i)
                for i in range(window.details_view.topLevelItemCount())
            )
        }
        self.assertEqual(rows["Output path"], os.path.join(_FOLDER, "The Example Movie (1999).mkv"))

    def test_without_an_analysis_everything_rips_flat(self):
        window = self._open()
        _, title_names, _, output_names, title_folders = window._rip_edits([0])
        self.assertEqual(output_names, {})
        self.assertEqual(title_folders, {})
        self.assertEqual(title_names, {})

    # -- the rip ----------------------------------------------------------------------------------

    def test_the_rip_request_carries_the_wired_names_and_destinations(self):
        window = self._open(_analysis())
        window._rip()
        self.assertEqual(len(self.rips), 1)
        request = self.rips[0]
        self.assertEqual(request.output_names[0], "The Example Movie (1999).mkv")
        self.assertEqual(request.title_folders[1], os.path.join(_FOLDER, TRAILERS))

    def test_dedupe_appends_the_title_number_within_a_folder(self):
        window = self._open(_analysis(with_main=False))
        window.title_tree.topLevelItem(0).setText(0, "Same Name")
        window.title_tree.topLevelItem(1).setText(0, "Same Name")
        window._rip()
        output_names = self.rips[0].output_names
        self.assertEqual(output_names[0], "Same Name.mkv")
        self.assertEqual(output_names[1], "Same Name_t01.mkv")

    def test_ripping_asks_before_overwriting_an_existing_file(self):
        out_dir = Path(self._tmp.name) / "output"
        landed = out_dir / _FOLDER
        landed.mkdir(parents=True)
        (landed / "The Example Movie (1999).mkv").write_text("", encoding="utf-8")
        window = self._open(_analysis())
        window.output_edit.setText(str(out_dir))
        with mock.patch("discpilot.ui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as question:
            window._rip()
        self.assertEqual(question.call_count, 1)
        self.assertIn("The Example Movie (1999).mkv", question.call_args[0][2])
        self.assertEqual(self.rips, [])


class OverwriteMessageTests(unittest.TestCase):
    def test_one_file_reads_singular(self):
        message = _overwrite_message(["The Movie.mkv"])
        self.assertIn("1 existing file will be overwritten:", message)
        self.assertIn("The Movie.mkv", message)
        self.assertNotIn("more", message)

    def test_many_files_show_five_names_and_a_count_of_the_rest(self):
        message = _overwrite_message(["{:d}.mkv".format(i) for i in range(7)])
        self.assertIn("7 existing files will be overwritten:", message)
        self.assertIn("4.mkv", message)
        self.assertNotIn("5.mkv", message)
        self.assertIn("…and 2 more", message)


if __name__ == "__main__":
    unittest.main()