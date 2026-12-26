"""Settings dialog tests.

The dialog edits a copy of the settings and hands the result back; these cover the round trip
through the widgets and the one validation the dialog owns — an empty output folder keeps it open.
"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialogButtonBox

from discpilot.naming import BOTH, FOLDERS, SEPARATOR_DOT, SUFFIX
from discpilot.settings import DEFAULT_OUTPUT_FOLDER, AppSettings
from discpilot.ui.settings_dialog import SettingsDialog


def _ok_button(dialog):
    return dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)


def _knob(dialog, field):
    """The dialog's checkbox for a naming knob, keyed by the settings field."""
    return dialog._knob_checks[field]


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

    def test_the_selection_tab_shows_and_returns_the_preferences(self):
        dialog = SettingsDialog(AppSettings(cut_preference="extended", play_all_mode="parts", play_all_minutes=20))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.cut_preference_combo.currentData(), "extended")
        self.assertEqual(dialog.play_all_mode_combo.currentData(), "parts")
        self.assertEqual(dialog.play_all_spin.value(), 20)
        # The length only applies to Automatic, so another mode disables the spin box.
        self.assertFalse(dialog.play_all_spin.isEnabled())
        dialog.cut_preference_combo.setCurrentIndex(dialog.cut_preference_combo.findData("directors"))
        dialog.play_all_mode_combo.setCurrentIndex(dialog.play_all_mode_combo.findData("auto"))
        dialog.play_all_spin.setValue(8)
        edited = dialog.settings()
        self.assertEqual(edited.cut_preference, "directors")
        self.assertEqual(edited.play_all_mode, "auto")
        self.assertEqual(edited.play_all_minutes, 8)
        self.assertTrue(dialog.play_all_spin.isEnabled())

    def test_the_output_folder_seeds_from_the_default_so_ok_cannot_be_empty(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.output_edit.text(), DEFAULT_OUTPUT_FOLDER)
        with mock.patch("discpilot.ui.settings_dialog.QMessageBox.warning") as warning:
            _ok_button(dialog).click()
        warning.assert_not_called()
        self.assertEqual(dialog.result(), 1)  # QDialog.Accepted
        self.assertEqual(dialog.settings().output_folder, DEFAULT_OUTPUT_FOLDER)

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


class NamingKnobDialogTests(unittest.TestCase):
    """The customization knobs: widgets seeded from the settings, edited values handed back,
    and the preview line rebuilt from the current widgets. The Extras folder combo's indices:
    0 follow preset, 1 category folders, 2 one folder with a name."""

    def setUp(self):
        QApplication.instance() or QApplication([])

    def test_the_widgets_show_the_naming_knobs(self):
        dialog = SettingsDialog(
            AppSettings(
                naming_style="kodi",
                year_in_folder=False,
                include_resolution=True,
                extras_folder="Bonus",
            )
        )
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(_knob(dialog, "year_in_folder").isChecked())
        self.assertTrue(_knob(dialog, "year_in_file").isChecked())
        self.assertTrue(_knob(dialog, "include_resolution").isChecked())
        self.assertEqual(dialog.extras_folder_combo.currentIndex(), 2)
        self.assertEqual(dialog.extras_folder_edit.text(), "Bonus")
        self.assertTrue(dialog.extras_folder_edit.isEnabled())

    def test_settings_hands_back_the_edited_knobs(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        _knob(dialog, "year_in_file").setChecked(False)
        _knob(dialog, "include_resolution").setChecked(True)
        dialog.extras_folder_combo.setCurrentIndex(1)
        edited = dialog.settings()
        self.assertFalse(edited.year_in_file)
        self.assertTrue(edited.include_resolution)
        self.assertEqual(edited.extras_folder, "")

    def test_one_folder_with_an_empty_name_falls_back_to_extras(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        dialog.extras_folder_combo.setCurrentIndex(2)
        dialog.extras_folder_edit.setText("   ")
        self.assertEqual(dialog.settings().extras_folder, "Extras")

    def test_following_the_preset_keeps_the_folder_setting_unset(self):
        dialog = SettingsDialog(AppSettings(naming_style="kodi", extras_folder="Bonus"))
        self.addCleanup(dialog.deleteLater)
        dialog.extras_folder_combo.setCurrentIndex(0)
        self.assertIsNone(dialog.settings().extras_folder)

    def test_the_inline_suffix_style_disables_the_folder_controls(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        dialog.extras_folder_combo.setCurrentIndex(2)
        self.assertTrue(dialog.extras_folder_combo.isEnabled())
        dialog.extras_combo.setCurrentIndex(dialog.extras_combo.findData(SUFFIX))
        self.assertFalse(dialog.extras_folder_combo.isEnabled())
        self.assertFalse(dialog.extras_folder_edit.isEnabled())

    def test_the_preview_shows_folder_movie_and_extras(self):
        dialog = SettingsDialog(AppSettings(naming_style="kodi", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.preview_labels["Folder"].text(), "Example Movie (1999)")
        self.assertEqual(dialog.preview_labels["Movie"].text(), "Example Movie (1999) - Director's Cut.mkv")
        self.assertEqual(dialog.preview_labels["Extras"].text(), "Extras/Deleted Scene.mkv")

    def test_the_preview_reflects_the_knobs(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.preview_labels["Folder"].text(), "Example Movie (1999) [tmdbid-603]")

        # Resolution labels the file; the folder carries only the year and the id.
        _knob(dialog, "include_resolution").setChecked(True)
        self.assertIn("2160p", dialog.preview_labels["Movie"].text())
        self.assertNotIn("2160p", dialog.preview_labels["Folder"].text())

        _knob(dialog, "year_in_folder").setChecked(False)
        self.assertNotIn("(1999)", dialog.preview_labels["Folder"].text())

    def test_the_preview_follows_the_server_style(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        self.assertIn("[tmdbid-603]", dialog.preview_labels["Folder"].text())
        dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("plex"))
        self.assertIn("{tmdb-603}", dialog.preview_labels["Folder"].text())

    def test_folder_and_suffix_keeps_the_folder_controls_and_combines_both(self):
        dialog = SettingsDialog(AppSettings(naming_style="kodi", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        dialog.extras_combo.setCurrentIndex(dialog.extras_combo.findData(BOTH))
        self.assertTrue(dialog.extras_folder_combo.isEnabled())
        self.assertEqual(dialog.settings().extras_style, BOTH)
        self.assertEqual(dialog.preview_labels["Extras"].text(), "Extras/Deleted Scene-deleted.mkv")

    def test_untouched_knobs_hand_back_no_pin(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        edited = dialog.settings()
        self.assertIsNone(edited.include_id)
        self.assertIsNone(edited.year_in_file)
        self.assertIsNone(edited.include_resolution)
        self.assertIsNone(edited.tag_separator)

    def test_the_separator_combo_pins_and_a_style_change_releases_it(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.separator_combo.currentIndex(), 0)

        dialog.separator_combo.setCurrentIndex(dialog.separator_combo.findData(SEPARATOR_DOT))
        self.assertEqual(dialog.settings().tag_separator, SEPARATOR_DOT)
        self.assertIn(".Director's Cut", dialog.preview_labels["Movie"].text())

        dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("plex"))
        self.assertEqual(dialog.separator_combo.currentIndex(), 0)
        self.assertIsNone(dialog.settings().tag_separator)

    def test_changing_the_server_style_follows_the_new_preset(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        # Jellyfin's preset carries the id tag; Kodi's does not.
        self.assertTrue(_knob(dialog, "include_id").isChecked())
        _knob(dialog, "include_resolution").setChecked(True)  # a pin
        dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("kodi"))
        self.assertFalse(_knob(dialog, "include_id").isChecked())
        # The style change releases the pin: the checkbox shows Kodi's default, not the pin.
        self.assertFalse(_knob(dialog, "include_resolution").isChecked())
        self.assertIsNone(dialog.settings().include_resolution)
        # Switching back follows Jellyfin again.
        dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("jellyfin"))
        self.assertTrue(_knob(dialog, "include_id").isChecked())
        self.assertFalse(_knob(dialog, "include_resolution").isChecked())

    def test_changing_the_server_style_releases_the_extras_choices(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        dialog.extras_combo.setCurrentIndex(dialog.extras_combo.findData(SUFFIX))
        dialog.extras_folder_combo.setCurrentIndex(2)
        dialog.extras_folder_edit.setText("Bonus")
        dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("kodi"))
        self.assertIsNone(dialog.extras_combo.currentData())
        self.assertIsNone(dialog.extras_folder_combo.currentData())
        self.assertIsNone(dialog.settings().extras_folder)
        self.assertEqual(dialog.extras_folder_edit.text(), "")

    def test_the_follow_entries_name_the_selected_server(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.extras_combo.itemText(0), "Jellyfin default")
        self.assertEqual(dialog.extras_folder_combo.itemText(0), "Jellyfin default")
        self.assertEqual(dialog.separator_combo.itemText(0), "Jellyfin default")
        dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("kodi"))
        self.assertEqual(dialog.extras_combo.itemText(0), "Kodi default")
        self.assertEqual(dialog.extras_folder_combo.itemText(0), "Kodi default")
        self.assertEqual(dialog.separator_combo.itemText(0), "Kodi default")

    def test_each_groups_reset_button_returns_it_to_the_preset(self):
        dialog = SettingsDialog(AppSettings(naming_style="jellyfin", output_folder="/movies"))
        self.addCleanup(dialog.deleteLater)
        _knob(dialog, "include_id").setChecked(False)  # a pin
        dialog.separator_combo.setCurrentIndex(dialog.separator_combo.findData(SEPARATOR_DOT))
        dialog.extras_combo.setCurrentIndex(dialog.extras_combo.findData(SUFFIX))
        dialog.extras_folder_combo.setCurrentIndex(2)
        dialog.extras_folder_edit.setText("Bonus")

        dialog.knobs_reset_button.click()
        self.assertIsNone(dialog.settings().include_id)
        self.assertTrue(_knob(dialog, "include_id").isChecked())  # re-seeded to the preset

        dialog.separator_reset_button.click()
        self.assertEqual(dialog.separator_combo.currentIndex(), 0)
        self.assertIsNone(dialog.settings().tag_separator)

        dialog.extras_reset_button.click()
        self.assertIsNone(dialog.extras_combo.currentData())
        self.assertIsNone(dialog.extras_folder_combo.currentData())
        self.assertEqual(dialog.extras_folder_edit.text(), "")


class GroupingDialogTests(unittest.TestCase):
    """The grouping checkboxes: seeded from the settings, the trailers check beneath the grouping
    toggle, edited values handed back."""

    def setUp(self):
        QApplication.instance() or QApplication([])

    def test_the_checks_seed_from_the_settings(self):
        dialog = SettingsDialog(AppSettings(group_features=False, group_trailers=True))
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.group_features_check.isChecked())
        self.assertTrue(dialog.group_trailers_check.isChecked())
        # Flattening turns the trailers prefix off: its check stands disabled.
        self.assertFalse(dialog.group_trailers_check.isEnabled())

    def test_turning_grouping_off_disables_the_trailers_check(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.group_trailers_check.isEnabled())
        dialog.group_features_check.setChecked(False)
        self.assertFalse(dialog.group_trailers_check.isEnabled())

    def test_settings_hands_back_the_grouping_checks(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        dialog.group_trailers_check.setChecked(False)
        edited = dialog.settings()
        self.assertTrue(edited.group_features)
        self.assertFalse(edited.group_trailers)


if __name__ == "__main__":
    unittest.main()