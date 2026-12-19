"""Settings wiring tests: the main window loads the settings at startup, persists
changes, and keeps the worker's naming style current.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from discpilot.engine.adapter import ScannedTitle
from discpilot.settings import (
    DEFAULT_OUTPUT_FOLDER,
    AppSettings,
    load_settings,
    save_settings,
)
from discpilot.ui.main_window import MainWindow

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

    def test_without_a_settings_file_the_output_folder_starts_at_the_default(self):
        window = self._open()
        self.assertEqual(window.output_edit.text(), DEFAULT_OUTPUT_FOLDER)

    # -- applying -------------------------------------------------------------------------------

    def test_applying_settings_persists_and_updates_the_window_and_worker(self):
        window = self._open(AppSettings())
        window._apply_settings(
            AppSettings(
                naming_style="kodi",
                extras_style="suffix",
                output_folder="/movies",
            )
        )
        self.assertEqual(window.output_edit.text(), "/movies")
        style = window._worker.naming_style
        self.assertEqual((style.key, style.extras_style), ("kodi", "suffix"))
        self.assertEqual(
            load_settings(self.settings_path),
            AppSettings(
                naming_style="kodi",
                extras_style="suffix",
                output_folder="/movies",
            ),
        )

    def test_typing_in_the_output_row_persists_the_folder(self):
        window = self._open(AppSettings(output_folder="/movies"))
        window.output_edit.setText("/other")
        window._output_folder_edited()
        self.assertEqual(load_settings(self.settings_path).output_folder, "/other")

    def test_an_unchanged_output_row_edit_rewrites_nothing(self):
        window = self._open(AppSettings(output_folder="/movies"))
        before = self.settings_path.read_bytes()
        window._output_folder_edited()
        self.assertEqual(self.settings_path.read_bytes(), before)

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