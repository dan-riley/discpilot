"""Settings wiring tests: the main window loads the settings at startup, persists
changes, keeps the worker's naming style, selection preferences and minimum title length
current, and re-renders the scan on screen under a naming change without waiting for
a rescan.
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
from discpilot.catalog.cache import FileCache
from discpilot.classify import KEEP, MAIN_FEATURE, REVIEW, TRAILERS, TitleAssessment
from discpilot.engine.adapter import ScannedTitle
from discpilot.naming import JELLYFIN, WorkInfo, propose_names
from discpilot.settings import (
    DEFAULT_OUTPUT_FOLDER,
    AppSettings,
    load_settings,
    save_settings,
)
from discpilot.ui.main_window import DEFAULT_WINDOW_SIZE, MainWindow
from discpilot.ui.settings_dialog import SettingsDialog

_MOVIE = ScannedTitle(
    number=0,
    name="The Movie",
    duration="1:30:00",
    size="20 GB",
    chapters="8",
    source="00502.mpls",
    output_name="The Movie.mkv",
    selected=True,
    tracks=[],
    tree_info="Title 0: The Movie",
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

_WORK = WorkInfo(title="The Example Movie", year=1999, external_id="123", external_source="tmdb")


def _analysis():
    """A Jellyfin analysis of a 1999 TheDiscDB-identified example film with a trailer extra."""
    facts = make_disc(
        [make_title(0, "Raw movie title", duration=5400), make_title(1, "Raw trailer title", duration=120)],
        label="The Example Movie",
    )
    assessments = (
        TitleAssessment(scan_local_key="scan-1:0", classification=MAIN_FEATURE, selection_recommendation=KEEP),
        TitleAssessment(scan_local_key="scan-1:1", classification=TRAILERS, selection_recommendation=REVIEW),
    )
    naming = propose_names(facts, assessments, JELLYFIN, work=_WORK)
    return DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming, work=_WORK)


class SettingsWiringTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_path = Path(self._tmp.name) / "settings.json"

    def _open(self, settings=None):
        if settings is not None:
            save_settings(self.settings_path, settings)
        window = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, window)
        window.show()
        return window

    @staticmethod
    def _close(window):
        window._thread.quit()
        window._thread.wait(2000)
        window._allow_close = True
        window.close()

    # -- startup ---------------------------------------------------------------------------------

    def test_the_output_folder_starts_from_the_settings_file(self):
        window = self._open(AppSettings(output_folder="/movies"))
        self.assertEqual(window.output_edit.text(), "/movies")

    def test_the_output_folder_field_normalizes_a_stale_settings_value(self):
        stale = os.path.join("/movies", "", "trailers") + os.sep
        window = self._open(AppSettings(output_folder=stale))
        self.assertEqual(window.output_edit.text(), os.path.join("/movies", "trailers"))

    def test_without_a_settings_file_the_output_folder_starts_at_the_default(self):
        window = self._open()
        self.assertEqual(window.output_edit.text(), DEFAULT_OUTPUT_FOLDER)

    def test_the_engine_worker_starts_with_the_minimum_title_length(self):
        window = self._open(AppSettings(min_title_length=30))
        self.assertEqual(window._worker.min_title_length, 30)

    def test_the_catalog_worker_starts_with_the_forced_subs_sheet_setting(self):
        window = self._open(AppSettings(use_forced_subs_sheet=True))
        self.assertTrue(window._catalog_worker.use_forced_subs_sheet)

    # -- window geometry ----------------------------------------------------------------------------

    def test_without_saved_geometry_the_window_starts_at_its_default_size(self):
        window = self._open(AppSettings())
        self.assertEqual((window.width(), window.height()), DEFAULT_WINDOW_SIZE)

    def test_geometry_that_is_not_a_geometry_falls_back_to_the_default_size(self):
        window = self._open(AppSettings(window_geometry="not a geometry"))
        self.assertEqual((window.width(), window.height()), DEFAULT_WINDOW_SIZE)

    def test_the_window_comes_back_at_the_size_it_was_left_at(self):
        window = self._open(AppSettings())
        window.resize(700, 500)
        # The size the window actually stands at, whatever the content's minimums clamped it to.
        left_at = (window.width(), window.height())
        self.assertNotEqual(left_at, DEFAULT_WINDOW_SIZE)
        # Closing saved the geometry with the settings; the next session stands under it.
        self._close(window)
        reopened = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, reopened)
        reopened.show()
        self.assertEqual((reopened.width(), reopened.height()), left_at)

    def test_closing_saves_the_layout_without_disturbing_other_settings(self):
        window = self._open(AppSettings(output_folder="/movies"))
        window.resize(640, 480)
        self._close(window)
        saved = load_settings(self.settings_path)
        self.assertEqual(saved.output_folder, "/movies")
        self.assertTrue(saved.window_geometry)
        self.assertTrue(saved.splitter_state)

    def test_geometry_on_no_screen_falls_back_to_the_default_size(self):
        # A real geometry from a resized window; on the offscreen platform every window lands on
        # the one screen, so the screen check stands in for the unplugged-monitor case.
        source = self._open(AppSettings())
        source.resize(700, 500)
        blob = bytes(source.saveGeometry().toBase64().data()).decode("ascii")
        self._close(source)
        with mock.patch.object(MainWindow, "_geometry_on_a_screen", return_value=False):
            window = self._open(AppSettings(window_geometry=blob))
        self.assertEqual((window.width(), window.height()), DEFAULT_WINDOW_SIZE)

    def test_geometry_outside_every_screen_is_not_on_a_screen(self):
        window = self._open(AppSettings())
        window.setGeometry(100000, 100000, 400, 300)
        self.assertFalse(window._geometry_on_a_screen())
        window.setGeometry(20, 20, 400, 300)
        self.assertTrue(window._geometry_on_a_screen())

    def test_the_fallback_leaves_the_window_on_a_screen(self):
        window = self._open(AppSettings(window_geometry="not a geometry"))
        self.assertTrue(window._geometry_on_a_screen())

    def test_the_tree_details_split_comes_back_as_it_was_left(self):
        # A window within the offscreen platform's 800px screen: a wider one would come back
        # clamped, and the split with it.
        window = self._open(AppSettings())
        window.resize(800, 600)
        window._tree_splitter.setSizes([250, 550])
        left_at = window._tree_splitter.sizes()
        self._close(window)
        reopened = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, reopened)
        reopened.show()
        self.assertEqual(reopened._tree_splitter.sizes(), left_at)

    def test_the_settings_dialogs_reset_button_resets_the_window(self):
        window = self._open(AppSettings())
        dialog = SettingsDialog(window._settings, window)
        self.addCleanup(dialog.deleteLater)
        dialog.window_reset_requested.connect(window._reset_window_size)
        window._tree_splitter.setSizes([250, 850])
        self.assertGreater(window._tree_splitter.sizes()[1], window._tree_splitter.sizes()[0])
        window.resize(700, 500)
        dialog.window_reset_requested.emit()
        self.assertEqual((window.width(), window.height()), DEFAULT_WINDOW_SIZE)
        # The split stands at the build's proportions again — the tree the wider side.
        sizes = window._tree_splitter.sizes()
        self.assertGreater(sizes[0], sizes[1])
        saved = load_settings(self.settings_path)
        self.assertEqual(saved.window_geometry, "")
        self.assertEqual(saved.splitter_state, "")

    def test_a_dialog_apply_does_not_restore_a_reset_layout(self):
        window = self._open(AppSettings(window_geometry="stale-geometry", splitter_state="stale-split"))
        window._reset_window_size()
        # The dialog opened under the old layout and hands it back; the live reset stands.
        window._apply_settings(
            AppSettings(window_geometry="stale-geometry", splitter_state="stale-split")
        )
        saved = load_settings(self.settings_path)
        self.assertEqual(saved.window_geometry, "")
        self.assertEqual(saved.splitter_state, "")

    # -- catalog cache ------------------------------------------------------------------------------

    def test_the_settings_dialogs_cache_button_clears_the_cache_and_reports(self):
        window = self._open(AppSettings())
        dialog = SettingsDialog(window._settings, window)
        self.addCleanup(dialog.deleteLater)
        dialog.cache_clear_requested.connect(window._clear_catalog_cache)
        cache_dir = Path(self._tmp.name) / "cache"
        cache = FileCache(cache_dir)
        cache.set("dvdcompare", "film-1", {"n": 1})
        cache.set("thediscdb", "title-1", {"n": 2})
        with mock.patch("discpilot.ui.main_window.default_cache_dir", return_value=cache_dir):
            dialog.clear_cache_button.click()
        self.assertFalse(cache_dir.exists())
        self.assertIn("2 entries removed", window.log_view.toPlainText())

    def test_clearing_an_empty_cache_says_so(self):
        window = self._open(AppSettings())
        cache_dir = Path(self._tmp.name) / "cache"
        with mock.patch("discpilot.ui.main_window.default_cache_dir", return_value=cache_dir):
            window._clear_catalog_cache()
        self.assertIn("already empty", window.log_view.toPlainText())

    # -- applying -------------------------------------------------------------------------------

    def test_applying_settings_persists_and_updates_the_window_and_worker(self):
        window = self._open(AppSettings())
        window._apply_settings(
            AppSettings(
                naming_style="kodi",
                extras_style="suffix",
                cut_preference="theatrical",
                play_all_mode="play_all",
                play_all_minutes=20,
                rename_commentary=False,
                use_forced_subs_sheet=True,
                output_folder="/movies",
            )
        )
        self.assertEqual(window.output_edit.text(), "/movies")
        style = window._catalog_worker.naming_style
        self.assertEqual((style.key, style.extras_style), ("kodi", "suffix"))
        preferences = window._catalog_worker.preferences
        self.assertEqual(
            (preferences.cut_preference, preferences.play_all_mode, preferences.play_all_minutes),
            ("theatrical", "play_all", 20),
        )
        self.assertFalse(window._catalog_worker.rename_commentary)
        self.assertTrue(window._catalog_worker.use_forced_subs_sheet)
        self.assertEqual(
            load_settings(self.settings_path),
            AppSettings(
                naming_style="kodi",
                extras_style="suffix",
                cut_preference="theatrical",
                play_all_mode="play_all",
                play_all_minutes=20,
                rename_commentary=False,
                use_forced_subs_sheet=True,
                output_folder="/movies",
            ),
        )

    def test_applying_settings_updates_the_engine_workers_minimum_title_length(self):
        window = self._open(AppSettings())
        window._apply_settings(AppSettings(min_title_length=30))
        self.assertEqual(window._worker.min_title_length, 30)

    def test_typing_in_the_output_row_persists_the_folder(self):
        window = self._open(AppSettings(output_folder="/movies"))
        window.output_edit.setText("/other")
        window._output_folder_edited()
        self.assertEqual(load_settings(self.settings_path).output_folder, "/other")

    def test_typing_in_the_output_row_normalizes_the_folder(self):
        window = self._open(AppSettings(output_folder="/movies"))
        window.output_edit.setText(os.path.join("/movies", "", "trailers") + os.sep)
        window._output_folder_edited()
        expected = os.path.join("/movies", "trailers")
        self.assertEqual(window.output_edit.text(), expected)
        self.assertEqual(load_settings(self.settings_path).output_folder, expected)

    def test_an_unchanged_output_row_edit_rewrites_nothing(self):
        window = self._open(AppSettings(output_folder="/movies"))
        before = self.settings_path.read_bytes()
        window._output_folder_edited()
        self.assertEqual(self.settings_path.read_bytes(), before)

    # -- re-rendering the current scan --------------------------------------------------------------

    def _open_analyzed(self, settings=None):
        window = self._open(settings)
        window._show_titles([_MOVIE, _TRAILER])
        window._show_analysis(_analysis())
        self.app.processEvents()
        return window

    def test_saving_a_new_style_rerenders_the_naming_on_screen(self):
        window = self._open_analyzed(AppSettings(naming_style="jellyfin"))
        self.assertEqual(window._library_folder(), "The Example Movie (1999) [tmdbid-123]")
        window._apply_settings(AppSettings(naming_style="kodi"))
        # Kodi files no id tag by default: the folder and the rip's names follow at once, no rescan.
        self.assertEqual(window._library_folder(), "The Example Movie (1999)")
        _, _, _, output_names, title_folders, _ = window._rip_edits([0])
        self.assertEqual(output_names[0], "The Example Movie (1999).mkv")
        self.assertEqual(title_folders[0], "The Example Movie (1999)")

    def test_a_knob_change_rerenders_on_screen(self):
        window = self._open_analyzed(AppSettings())
        window._apply_settings(AppSettings(include_id=False, year_in_folder=False))
        # The folder template carries the year and the id only: both knobs off, the folder is the bare title.
        self.assertEqual(window._library_folder(), "The Example Movie")
        _, _, _, output_names, _, _ = window._rip_edits([0])
        # The file keeps its year: year_in_file is untouched.
        self.assertEqual(output_names[0], "The Example Movie (1999).mkv")

    def test_the_movie_field_rerenders_under_the_new_style(self):
        window = self._open_analyzed(AppSettings())
        window._apply_settings(AppSettings(naming_style="kodi"))
        window.movie_edit.setText("A Better Movie")
        window._movie_name_edited()
        # The re-render stands under the new preset, not the one the scan proposed under.
        self.assertEqual(window._library_folder(), "A Better Movie (1999)")
        _, _, _, output_names, _, _ = window._rip_edits([0])
        self.assertEqual(output_names[0], "A Better Movie (1999).mkv")

    def test_an_edited_main_feature_keeps_its_label_under_the_new_style(self):
        window = self._open_analyzed(AppSettings())
        window.title_tree.topLevelItem(0).setText(0, "The Example Movie - Theatrical Cut")
        window._apply_settings(AppSettings(naming_style="kodi"))
        # The row re-parses to the same text; the rip re-renders it without the id tag.
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "The Example Movie - Theatrical Cut")
        _, _, _, output_names, _, _ = window._rip_edits([0])
        self.assertEqual(output_names[0], "The Example Movie (1999) - Theatrical Cut.mkv")

    def test_an_analysis_landing_under_an_old_style_renders_under_the_current_one(self):
        window = self._open(AppSettings())
        # Settings moved on while the scan ran: the analysis carries the old style.
        window._apply_settings(AppSettings(naming_style="kodi"))
        window._show_titles([_MOVIE, _TRAILER])
        window._show_analysis(_analysis())
        self.app.processEvents()
        self.assertEqual(window._library_folder(), "The Example Movie (1999)")

    def test_saving_settings_without_a_scan_changes_no_naming(self):
        window = self._open(AppSettings())
        window._apply_settings(AppSettings(naming_style="kodi"))
        self.assertEqual(window._library_folder(), "")
        self.assertEqual(window._catalog_worker.naming_style.key, "kodi")

    # -- ripping ---------------------------------------------------------------------------------

    def _rip_setup(self, existing=()):
        out_dir = Path(self._tmp.name) / "output"
        out_dir.mkdir()
        for name in existing:
            (out_dir / name).write_text("", encoding="utf-8")
        window = self._open(AppSettings(output_folder=str(out_dir)))
        window._show_titles([_MOVIE])
        # The worker's rip connection would run the real adapter; the spy replaces it.
        window.rip_requested.disconnect()
        rips = []
        window.rip_requested.connect(rips.append)
        return window, rips

    def test_ripping_asks_before_overwriting_and_yes_proceeds(self):
        # The collision policy: no setting — dedupe by title number, and one
        # confirmation before overwriting files that already sit at a destination.
        window, rips = self._rip_setup(existing=["The Movie.mkv"])
        with mock.patch("discpilot.ui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes) as question:
            window._rip()
        self.assertEqual(question.call_count, 1)
        self.assertIn("The Movie.mkv", question.call_args[0][2])
        self.assertEqual(len(rips), 1)
        self.assertEqual(rips[0].title_numbers, [0])

    def test_declining_the_overwrite_ask_cancels_the_rip(self):
        window, rips = self._rip_setup(existing=["The Movie.mkv"])
        with mock.patch("discpilot.ui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            window._rip()
        self.assertEqual(rips, [])

    def test_a_clean_output_folder_never_asks(self):
        window, rips = self._rip_setup()
        with mock.patch("discpilot.ui.main_window.QMessageBox.question") as question:
            window._rip()
        question.assert_not_called()
        self.assertEqual(len(rips), 1)


if __name__ == "__main__":
    unittest.main()