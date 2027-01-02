"""Settings dialog tests.

The dialog edits a copy of the settings and hands the result back; these cover the round trip
through the widgets and the one validation the dialog owns — an empty output folder keeps it open.
"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPushButton

from discpilot.naming import BOTH, FOLDERS, SEPARATOR_DOT, SUFFIX
from discpilot.settings import DEFAULT_MIN_TITLE_LENGTH, DEFAULT_OUTPUT_FOLDER, AppSettings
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

    def test_the_forced_subs_sheet_check_seeds_and_returns_the_setting(self):
        # Off by default so the sheet is never a surprise; the checkbox reflects the setting and
        # hands the edited value back.
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.forced_subs_sheet_check.isChecked())
        dialog.forced_subs_sheet_check.setChecked(True)
        self.assertTrue(dialog.settings().use_forced_subs_sheet)

        opened = SettingsDialog(AppSettings(use_forced_subs_sheet=True))
        self.addCleanup(opened.deleteLater)
        self.assertTrue(opened.forced_subs_sheet_check.isChecked())

    def test_the_selection_tab_shows_and_returns_the_preferences(self):
        dialog = SettingsDialog(AppSettings(cut_preference="extended", play_all_mode="parts",
                                            play_all_minutes=20, seed_selection="named"))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.cut_preference_combo.currentData(), "extended")
        self.assertEqual(dialog.play_all_mode_combo.currentData(), "parts")
        self.assertEqual(dialog.play_all_spin.value(), 20)
        self.assertEqual(dialog.seed_selection_combo.currentData(), "named")
        # The length only applies to Automatic, so another mode disables the spin box.
        self.assertFalse(dialog.play_all_spin.isEnabled())
        dialog.cut_preference_combo.setCurrentIndex(dialog.cut_preference_combo.findData("directors"))
        dialog.play_all_mode_combo.setCurrentIndex(dialog.play_all_mode_combo.findData("auto"))
        dialog.play_all_spin.setValue(8)
        dialog.seed_selection_combo.setCurrentIndex(dialog.seed_selection_combo.findData("all"))
        edited = dialog.settings()
        self.assertEqual(edited.cut_preference, "directors")
        self.assertEqual(edited.play_all_mode, "auto")
        self.assertEqual(edited.play_all_minutes, 8)
        self.assertEqual(edited.seed_selection, "all")
        self.assertTrue(dialog.play_all_spin.isEnabled())

    def test_the_selection_tab_seeds_edits_and_returns_the_track_selection(self):
        dialog = SettingsDialog(AppSettings(min_title_length=30, audio_language="preferred",
                                            subtitle_selection="none", core_audio="required",
                                            select_secondary_video=True))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.min_title_spin.value(), 30)
        self.assertEqual(dialog.audio_language_combo.currentData(), "preferred")
        self.assertEqual(dialog.subtitle_selection_combo.currentData(), "none")
        self.assertEqual(dialog.core_audio_combo.currentData(), "required")
        self.assertFalse(dialog.prefer_multichannel_check.isChecked())
        dialog.min_title_spin.setValue(5)
        dialog.audio_language_combo.setCurrentIndex(dialog.audio_language_combo.findData("all"))
        dialog.core_audio_combo.setCurrentIndex(dialog.core_audio_combo.findData("none"))
        dialog.prefer_multichannel_check.setChecked(True)
        edited = dialog.settings()
        self.assertEqual(edited.min_title_length, 5)
        self.assertEqual(edited.audio_language, "all")
        self.assertEqual(edited.core_audio, "none")
        self.assertTrue(edited.prefer_multichannel)

    def test_the_reset_button_returns_every_tab_to_the_defaults(self):
        dialog = SettingsDialog(AppSettings(min_title_length=30, audio_language="all",
                                            core_audio="required", cut_preference="theatrical",
                                            rename_audio_tracks=False, rename_commentary=False))
        self.addCleanup(dialog.deleteLater)
        spin_before = dialog.min_title_spin
        reset = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Reset)
        reset.click()
        # The tabs rebuild as fresh widgets standing at the app defaults; the dialog stays open.
        self.assertIsNot(spin_before, dialog.min_title_spin)
        self.assertEqual(dialog._tabs.count(), 5)
        self.assertEqual(dialog.min_title_spin.value(), DEFAULT_MIN_TITLE_LENGTH)
        self.assertEqual(dialog.audio_language_combo.currentData(), "default")
        self.assertEqual(dialog.core_audio_combo.currentData(), "all")
        self.assertEqual(dialog.cut_preference_combo.currentData(), "all")
        self.assertTrue(dialog.rename_audio_check.isChecked())
        self.assertTrue(dialog.rename_commentary_check.isChecked())
        edited = dialog.settings()
        self.assertEqual(edited.min_title_length, DEFAULT_MIN_TITLE_LENGTH)
        self.assertEqual(edited.audio_language, "default")
        self.assertEqual(edited.core_audio, "all")
        self.assertTrue(edited.rename_commentary)

    def test_the_audio_tab_seeds_edits_and_returns_the_codec_mapping(self):
        dialog = SettingsDialog(AppSettings(track_codec_names={"DD": "Dolby Digital"}))
        self.addCleanup(dialog.deleteLater)
        table = dialog.codec_table
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 0).text(), "DD")
        self.assertEqual(table.item(0, 1).text(), "Dolby Digital")
        dialog._add_codec_row("AC3", "Dolby Digital AC-3")
        dialog._add_codec_row("", "")  # An empty row carries nothing back.
        self.assertEqual(table.rowCount(), 3)
        table.selectRow(0)
        dialog._remove_codec_rows()
        self.assertEqual(table.rowCount(), 2)
        self.assertEqual(dialog.settings().track_codec_names, {"AC3": "Dolby Digital AC-3"})

    def test_the_audio_tab_seeds_and_returns_the_renaming_settings(self):
        dialog = SettingsDialog(
            AppSettings(
                rename_audio_tracks=False,
                rename_commentary=False,
                audio_name_codec=False,
                audio_name_channels=True,
                audio_name_language=True,
                language_only_for_non_preferred=False,
                preferred_language="Japanese",
                descriptive_audio_name="Audio Description",
            )
        )
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.rename_audio_check.isChecked())
        self.assertFalse(dialog.rename_commentary_check.isChecked())
        self.assertFalse(dialog.audio_codec_check.isChecked())
        self.assertTrue(dialog.audio_channels_check.isChecked())
        self.assertTrue(dialog.audio_language_check.isChecked())
        self.assertFalse(dialog.language_for_others_check.isChecked())
        self.assertEqual(dialog.preferred_language_combo.currentText(), "Japanese")
        self.assertEqual(dialog.descriptive_name_edit.text(), "Audio Description")
        dialog.rename_audio_check.setChecked(True)
        dialog.audio_codec_check.setChecked(True)
        dialog.audio_language_check.setChecked(False)
        # The combo is editable: a language that is not on the list types in and persists.
        dialog.preferred_language_combo.setCurrentText("Czech")
        dialog.descriptive_name_edit.setText("Audio Description Track")
        edited = dialog.settings()
        self.assertTrue(edited.rename_audio_tracks)
        self.assertFalse(edited.rename_commentary)
        self.assertTrue(edited.audio_name_codec)
        self.assertFalse(edited.audio_name_language)
        self.assertEqual(edited.preferred_language, "Czech")
        self.assertEqual(edited.descriptive_audio_name, "Audio Description Track")

    def test_the_parts_stand_only_while_renaming_is_on(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.audio_codec_check.isEnabled())
        self.assertTrue(dialog.codec_table.isEnabled())
        # The language tag's filter stands only while the language part itself is on; the
        # preferred language is its own setting and stands enabled throughout.
        self.assertFalse(dialog.language_for_others_check.isEnabled())
        self.assertTrue(dialog.preferred_language_combo.isEnabled())
        # The descriptive label rides the renaming, so it stands down with everything else.
        self.assertTrue(dialog.descriptive_name_edit.isEnabled())
        dialog.audio_language_check.setChecked(True)
        self.assertTrue(dialog.language_for_others_check.isEnabled())
        # Renaming off stands every part, the filter and the mapping down.
        dialog.rename_audio_check.setChecked(False)
        self.assertFalse(dialog.audio_codec_check.isEnabled())
        self.assertFalse(dialog.codec_table.isEnabled())
        self.assertFalse(dialog.language_for_others_check.isEnabled())
        self.assertFalse(dialog.descriptive_name_edit.isEnabled())
        self.assertTrue(dialog.preferred_language_combo.isEnabled())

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

    def test_the_window_size_reset_button_announces_the_reset(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        resets = mock.Mock()
        dialog.window_reset_requested.connect(resets)
        button = next(
            b for b in dialog.findChild(QDialogButtonBox).buttons() if b.text() == "Reset window size"
        )
        button.click()
        resets.assert_called_once_with()

    def test_the_catalog_cache_button_announces_the_clear(self):
        dialog = SettingsDialog(AppSettings())
        self.addCleanup(dialog.deleteLater)
        clears = mock.Mock()
        dialog.cache_clear_requested.connect(clears)
        button = next(
            b for b in dialog.findChildren(QPushButton) if b.text() == "Clear catalog cache"
        )
        button.click()
        clears.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()