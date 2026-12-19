"""Settings dialog tests.

The dialog edits a copy of the settings and hands the result back; these cover the round trip
through the widgets and the one validation the dialog owns — an empty output folder keeps it open.
"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialogButtonBox

from discpilot.naming import FOLDERS, SUFFIX
from discpilot.settings import AppSettings
from discpilot.ui.settings_dialog import SettingsDialog


def _ok_button(dialog):
    return dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)


class SettingsDialogTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])

    def test_the_widgets_show_the_opening_settings(self):
        dialog = SettingsDialog(
            AppSettings(
                tmdb_api_key="key-123",
                naming_style="kodi",
                extras_style=SUFFIX,
                output_folder="/movies",
            )
        )
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.tmdb_key_edit.text(), "key-123")
        self.assertEqual(dialog.style_combo.currentData(), "kodi")
        self.assertEqual(dialog.extras_combo.currentData(), SUFFIX)
        self.assertEqual(dialog.output_edit.text(), "/movies")

    def test_settings_returns_the_edited_values(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        dialog.tmdb_key_edit.setText("  key-9  ")
        dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("plex"))
        dialog.extras_combo.setCurrentIndex(dialog.extras_combo.findData(FOLDERS))
        dialog.output_edit.setText("  /other  ")
        self.assertEqual(
            dialog.settings(),
            AppSettings(
                tmdb_api_key="key-9",
                naming_style="plex",
                extras_style=FOLDERS,
                output_folder="/other",
            ),
        )

    def test_an_empty_output_folder_keeps_the_dialog_open(self):
        dialog = SettingsDialog(AppSettings(output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        dialog.output_edit.setText("   ")
        with mock.patch("discpilot.ui.settings_dialog.QMessageBox.warning") as warning:
            _ok_button(dialog).click()
        self.assertEqual(dialog.result(), 0)  # QDialog.Rejected is 0; the dialog is still open
        warning.assert_called_once()

    def test_accepting_hands_back_the_edited_settings(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        dialog.output_edit.setText("/movies")
        with mock.patch("discpilot.ui.settings_dialog.QMessageBox.warning") as warning:
            _ok_button(dialog).click()
        warning.assert_not_called()
        self.assertEqual(dialog.result(), 1)  # QDialog.Accepted
        self.assertEqual(dialog.settings().output_folder, "/movies")


if __name__ == "__main__":
    unittest.main()