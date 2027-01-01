"""Rip-wiring tests: the analysis's proposals reach the rip.

The proposal's stem rips under the disc's library folder — extras under their subfolder, unnamed
extras under the work's title, following a Movie-field rename — while the Name field stays the
review surface: an edited main feature re-renders the style's file template around the edit (year
and id intact) and re-parses around a renamed movie so its typed label stands; any other edit
derives through the engine's rules. Both keep their destination. Dedupe appends the MakeMKV title
number within a folder, and the rip asks once before overwriting files that already exist at a
destination. Without an analysis everything rips flat, as before. While an operation runs, only
the engine-facing controls stand down — the tree, its row controls, the details pane and the
version combos stay live through the job: a pick for a version the app has computed applies at
once as a read, and one never computed yet runs beside the rip on the catalog worker; only
another catalog job holds a pick.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from builders import details_pairs, make_disc, make_title
from discpilot.analysis import DiscAnalysis
from discpilot.classify import KEEP, MAIN_FEATURE, REVIEW, TRAILERS, TitleAssessment
from discpilot.engine.adapter import ScannedTitle
from discpilot.matcher import MatchSelection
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
    return DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming, work=_WORK)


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
        _, title_names, _, output_names, title_folders, _ = window._rip_edits([0, 1])
        # The proposal's display name is the title's Name metadata; the stem is the filename. The
        # unnamed trailer keeps the name the disc authored for it, prefixed as a trailer, so it
        # carries a metadata entry too.
        self.assertEqual(title_names, {0: "The Example Movie", 1: "Trailers - Raw trailer title"})
        self.assertEqual(output_names[0], "The Example Movie (1999) [tmdbid-123].mkv")
        self.assertEqual(title_folders[0], _FOLDER)
        # The trailer lands in its category subfolder under the library folder; the folder name
        # is the classification's own string, the convention extras_folder has always used.
        self.assertEqual(output_names[1], "Trailers - Raw trailer title.mkv")
        self.assertEqual(title_folders[1], os.path.join(_FOLDER, TRAILERS))

    def test_an_edited_main_feature_re_renders_the_template_and_keeps_its_destination(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Cut")
        _, _, _, output_names, title_folders, _ = window._rip_edits([0])
        # The edit refines the title: the style's year and id tags survive around it.
        self.assertEqual(output_names[0], "My Own Cut (1999) [tmdbid-123].mkv")
        self.assertEqual(title_folders[0], _FOLDER)

    def test_a_typed_label_keeps_the_file_beginning_with_the_folder_name(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "The Example Movie - Theatrical Cut")
        _, _, _, output_names, title_folders, _ = window._rip_edits([0])
        # The year and id land right after the title, the label after them — Jellyfin's
        # multiple-versions rule wants the file to begin with the folder's name.
        self.assertEqual(output_names[0], "The Example Movie (1999) [tmdbid-123] - Theatrical Cut.mkv")
        self.assertTrue(output_names[0].startswith(title_folders[0]))

    def test_an_edited_extra_keeps_its_text_as_the_whole_name(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(1).setText(0, "My Trailer Cut")
        _, _, _, output_names, title_folders, _ = window._rip_edits([1])
        self.assertEqual(output_names[1], "My Trailer Cut.mkv")
        self.assertEqual(title_folders[1], os.path.join(_FOLDER, TRAILERS))

    # -- the movie field ---------------------------------------------------------------------------------

    def test_the_movie_field_seeds_the_detected_title(self):
        window = self._open(_analysis())
        self.assertTrue(window.movie_edit.isEnabled())
        self.assertEqual(window.movie_edit.text(), "The Example Movie")

    def test_editing_the_movie_name_re_renders_the_folder_and_the_defaults(self):
        window = self._open(_analysis())
        window.movie_edit.setText("A Better Movie")
        window._movie_name_edited()
        # The folder and the untouched main feature follow the new title; the unnamed trailer keeps
        # the name the disc authored for it, so the rename does not carry through to it.
        self.assertEqual(window._library_folder(), "A Better Movie (1999) [tmdbid-123]")
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "A Better Movie")
        self.assertEqual(window.title_tree.topLevelItem(1).text(0), "Trailers - Raw trailer title")
        _, _, _, output_names, title_folders, _ = window._rip_edits([0, 1])
        self.assertEqual(output_names[0], "A Better Movie (1999) [tmdbid-123].mkv")
        self.assertEqual(output_names[1], "Trailers - Raw trailer title.mkv")
        self.assertEqual(title_folders[0], "A Better Movie (1999) [tmdbid-123]")
        self.assertEqual(title_folders[1], os.path.join("A Better Movie (1999) [tmdbid-123]", TRAILERS))

    def test_an_edited_main_feature_takes_the_new_movie_name(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Cut")
        window.movie_edit.setText("A Better Movie")
        window._movie_name_edited()
        # The edit carries no label, so its whole text was the title part: the movie name replaces it.
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "A Better Movie")
        _, _, _, output_names, title_folders, _ = window._rip_edits([0])
        # The row stands at its proposal again, ripping under the renamed folder.
        self.assertEqual(output_names[0], "A Better Movie (1999) [tmdbid-123].mkv")
        self.assertEqual(title_folders[0], "A Better Movie (1999) [tmdbid-123]")

    def test_an_edited_main_feature_keeps_its_label_under_a_renamed_movie(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "The Example Movie - Theatrical Cut")
        window.movie_edit.setText("A Better Movie")
        window._movie_name_edited()
        # The edit re-parses: the title part takes the new movie name, the typed label stands.
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "A Better Movie - Theatrical Cut")
        _, _, _, output_names, title_folders, _ = window._rip_edits([0])
        self.assertEqual(output_names[0], "A Better Movie (1999) [tmdbid-123] - Theatrical Cut.mkv")
        self.assertEqual(title_folders[0], "A Better Movie (1999) [tmdbid-123]")

    def test_an_empty_movie_field_falls_back_to_the_detected_title(self):
        window = self._open(_analysis())
        window.movie_edit.setText("A Better Movie")
        window._movie_name_edited()
        window.movie_edit.setText("")
        window._movie_name_edited()
        self.assertEqual(window._library_folder(), _FOLDER)
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "The Example Movie")

    def test_the_movie_field_stands_down_without_an_analysis(self):
        window = self._open()
        self.assertFalse(window.movie_edit.isEnabled())
        self.assertEqual(window.movie_edit.text(), "")

    def test_an_unnamed_extra_follows_the_movie_name(self):
        # An unnamed extra stands under the work's title — the same name the main feature gets
        # initially — so the Movie field's rename carries through to it.
        facts = make_disc(
            [make_title(0, "Raw movie title", duration=5400), make_title(1, "", duration=120)],
            label="The Example Movie",
        )
        assessments = (
            TitleAssessment(scan_local_key="scan-1:0", classification=MAIN_FEATURE, selection_recommendation=KEEP),
            TitleAssessment(scan_local_key="scan-1:1", classification=TRAILERS, selection_recommendation=REVIEW),
        )
        naming = propose_names(facts, assessments, JELLYFIN, work=_WORK)
        analysis = DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming, work=_WORK)
        window = self._open(analysis)
        # A title with no name of its own stands under the work's title from the first scan,
        # prefixed as a trailer.
        self.assertEqual(window.title_tree.topLevelItem(1).text(0), "Trailers - The Example Movie")
        window.movie_edit.setText("A Better Movie")
        window._movie_name_edited()
        self.assertEqual(window.title_tree.topLevelItem(1).text(0), "Trailers - A Better Movie")
        _, _, _, output_names, title_folders, _ = window._rip_edits([1])
        self.assertEqual(output_names[1], "Trailers - A Better Movie.mkv")
        self.assertEqual(title_folders[1], os.path.join("A Better Movie (1999) [tmdbid-123]", TRAILERS))

    def test_the_details_pane_shows_the_wired_output_path(self):
        window = self._open(_analysis())
        rows = dict(details_pairs(window))
        self.assertEqual(rows["Output path"], os.path.join(_FOLDER, "The Example Movie (1999) [tmdbid-123].mkv"))

    def test_without_an_analysis_everything_rips_flat(self):
        window = self._open()
        _, title_names, _, output_names, title_folders, _ = window._rip_edits([0])
        self.assertEqual(output_names, {})
        self.assertEqual(title_folders, {})
        self.assertEqual(title_names, {})

    # -- the rip ----------------------------------------------------------------------------------

    def test_the_rip_request_carries_the_wired_names_and_destinations(self):
        window = self._open(_analysis())
        # The unnamed trailer arrives unchecked (review stands behind nothing); the rip takes what
        # the user checked.
        window.title_tree.topLevelItem(1).setCheckState(0, Qt.CheckState.Checked)
        window._rip()
        self.assertEqual(len(self.rips), 1)
        request = self.rips[0]
        self.assertEqual(request.output_names[0], "The Example Movie (1999) [tmdbid-123].mkv")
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
        (landed / "The Example Movie (1999) [tmdbid-123].mkv").write_text("", encoding="utf-8")
        window = self._open(_analysis())
        window.output_edit.setText(str(out_dir))
        with mock.patch("discpilot.ui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as question:
            window._rip()
        self.assertEqual(question.call_count, 1)
        self.assertIn("The Example Movie (1999) [tmdbid-123].mkv", question.call_args[0][2])
        self.assertEqual(self.rips, [])


class BusyBrowsingTests(unittest.TestCase):
    """While an engine operation runs, only the engine-facing controls stand down: the review
    surface — the title tree, its row controls, the details pane, and the version combos — stays
    live, so the user can browse the scan through a rip and pick another version: one the app has
    computed applies at once as a read, and one never computed yet runs beside the rip on the
    catalog worker. The stock GUI keeps its title tree live during a job the same way."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_path = Path(self._tmp.name) / "settings.json"

    def _open(self, analysis=None):
        window = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, window)
        window.show()
        window._show_titles([_MOVIE, _TRAILER])
        if analysis is not None:
            window._show_analysis(analysis)
        window.rip_requested.disconnect()
        window.rematch_requested.disconnect()
        self.rips = []
        self.rematches = []
        window.rip_requested.connect(self.rips.append)
        window.rematch_requested.connect(self.rematches.append)
        self.app.processEvents()
        return window

    @staticmethod
    def _close(window):
        window._thread.quit()
        window._thread.wait(2000)
        # A pick may have started the catalog thread; its loop ends with the engine's.
        window._catalog_thread.quit()
        window._catalog_thread.wait(2000)
        window._allow_close = True
        window.close()

    def test_the_tree_stays_browsable_while_an_operation_runs(self):
        window = self._open(_analysis())
        window._set_busy(True)
        self.assertTrue(window.title_tree.isEnabled())
        window.title_tree.setCurrentItem(window.title_tree.topLevelItem(1))
        self.app.processEvents()
        # The details pane follows the selection: the trailer's name heads the pane.
        names = [value for field, value in details_pairs(window) if field == "Name"]
        self.assertEqual(names, ["Trailers - Raw trailer title"])

    def test_the_row_controls_stay_live_while_an_operation_runs(self):
        window = self._open(_analysis())
        window._set_busy(True)
        self.assertTrue(window.expand_all_button.isEnabled())
        self.assertTrue(window.collapse_all_button.isEnabled())
        self.assertTrue(window.select_all_button.isEnabled())
        self.assertTrue(window.select_none_button.isEnabled())
        self.assertTrue(window.cancel_button.isEnabled())

    def test_the_version_combos_stay_live_while_an_operation_runs(self):
        window = self._open(_analysis())
        window._set_busy(True)
        # An analysis stands to re-match against, so the combos carry their choices through the
        # operation: picking another version is review work, never engine work.
        self.assertTrue(window.page_combo.isEnabled())
        self.assertTrue(window.release_combo.isEnabled())

    def test_the_engine_facing_controls_stand_down_while_an_operation_runs(self):
        window = self._open(_analysis())
        window._set_busy(True)
        self.assertFalse(window.scan_button.isEnabled())
        self.assertFalse(window.source_selector.source_edit.isEnabled())
        self.assertFalse(window.output_edit.isEnabled())
        self.assertFalse(window.browse_button.isEnabled())
        self.assertFalse(window.settings_button.isEnabled())
        self.assertFalse(window.search_button.isEnabled())
        self.assertFalse(window.rip_button.isEnabled())

    def test_a_pick_during_a_rip_runs_without_waiting(self):
        window = self._open(_analysis())
        window._engine_job = True
        window._set_busy(True)
        window._start_rematch(MatchSelection(page_id=8))
        # The catalog worker runs beside the engine: the pick goes out at once, and the message
        # log carries the status the label would have shown.
        self.assertEqual(self.rematches, [MatchSelection(page_id=8)])
        self.assertTrue(window._catalog_job)
        self.assertIn("Re-matching against film page 8", window.log_view.toPlainText())
        self.assertIsNone(window._pending_rematch)

    def test_the_window_stays_busy_until_both_workers_are_idle(self):
        window = self._open(_analysis())
        window._engine_job = True
        window._set_busy(True)
        window._start_rematch(MatchSelection(page_id=8))
        self.assertTrue(window._catalog_job)
        # The rip ends while the re-match still runs: the controls stay stood down.
        window._engine_finished()
        self.assertTrue(window._busy)
        self.assertFalse(window.scan_button.isEnabled())
        # The re-match ends: the window stands down.
        window._catalog_finished()
        self.assertFalse(window._busy)
        self.assertTrue(window.scan_button.isEnabled())

    def test_a_memoized_version_applies_at_once_during_an_operation(self):
        first = _analysis()
        window = self._open(first)
        # A second computed version memoizes the way the worker's precompute leaves it.
        second = _analysis()
        window._pick = MatchSelection(page_id=8)
        window._running = MatchSelection(page_id=8)
        window._show_analysis(second)
        # The rip runs busy, and switching to the version the scan opened on is a read of the
        # memo: it lands at once — no worker round trip, nothing queued.
        window._engine_job = True
        window._set_busy(True)
        window._select_version(MatchSelection())
        self.assertIs(window._analysis, first)
        self.assertEqual(self.rematches, [])
        self.assertIsNone(window._pending_rematch)

    def test_the_last_pick_while_a_catalog_job_runs_stands(self):
        window = self._open(_analysis())
        window._catalog_job = True
        window._set_busy(True)
        window._start_rematch(MatchSelection(page_id=8))
        window._start_rematch(MatchSelection(thediscdb=True))
        # Another catalog job holds the worker: the picks wait, the last one standing.
        self.assertEqual(self.rematches, [])
        window._catalog_finished()
        self.assertEqual(self.rematches, [MatchSelection(thediscdb=True)])

    def test_a_close_drops_a_pick_made_during_a_catalog_job(self):
        window = self._open(_analysis())
        window._catalog_job = True
        window._set_busy(True)
        window._start_rematch(MatchSelection(page_id=8))
        window._close_requested = True
        window._catalog_finished()
        # The window is going: the queued re-match would land nowhere.
        self.assertEqual(self.rematches, [])
        self.assertIsNone(window._pending_rematch)

    def test_everything_returns_when_the_operation_ends(self):
        window = self._open(_analysis())
        window._set_busy(True)
        window._set_busy(False)
        self.assertTrue(window.title_tree.isEnabled())
        self.assertTrue(window.scan_button.isEnabled())
        # A selection stands, so the commit action returns with it.
        self.assertTrue(window.rip_button.isEnabled())
        self.assertFalse(window.cancel_button.isEnabled())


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