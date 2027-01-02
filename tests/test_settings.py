"""Settings persistence and resolution tests.

The settings module is Qt-free: these cover the JSON round trip, the fallbacks a missing or
corrupt file gets, and how a setting resolves to a naming preset.
"""

import json
import tempfile
import unittest
from pathlib import Path

from discpilot.classify import SelectionPreferences
from discpilot.naming import BOTH, FOLDERS, JELLYFIN, KODI, PLEX, SEPARATOR_DOT, SEPARATOR_HYPHEN, SUFFIX
from discpilot.track_selection import TrackSelection
from discpilot.settings import DEFAULT_MIN_TITLE_LENGTH, AppSettings, load_settings, save_settings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "settings.json"

    def test_defaults_resolve_to_jellyfin_folders(self):
        settings = AppSettings()
        self.assertEqual(settings.naming_style, "jellyfin")
        style = settings.resolved_style()
        self.assertEqual(style.key, "jellyfin")
        self.assertEqual(style.extras_style, FOLDERS)

    def test_a_saved_settings_file_comes_back_unchanged(self):
        settings = AppSettings(
            tmdb_api_key="key-123",
            naming_style="kodi",
            extras_style=SUFFIX,
            output_folder="/movies",
        )
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)

    def test_the_window_layout_round_trips(self):
        # The layout the window saves on close rides the same file as plain strings, so the
        # module stays Qt-free.
        settings = AppSettings(window_geometry="AQB4nHmeAWfZ/p0G", splitter_state="AQAAAAA=")
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)

    def test_a_loaded_key_is_stripped(self):
        # A pasted key carries stray whitespace; loading trims it so the stored value is clean.
        self.path.write_text(json.dumps({"tmdb_api_key": "  key-123  "}), encoding="utf-8")
        self.assertEqual(load_settings(self.path).tmdb_api_key, "key-123")

    def test_the_file_is_plain_json(self):
        save_settings(self.path, AppSettings(output_folder="/movies"))
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["output_folder"], "/movies")
        self.assertEqual(raw["naming_style"], "jellyfin")

    def test_a_missing_file_loads_defaults(self):
        self.assertEqual(load_settings(self.path), AppSettings())

    def test_a_corrupt_file_loads_defaults(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(load_settings(self.path), AppSettings())

    def test_invalid_values_fall_back_to_their_defaults(self):
        self.path.write_text(
            json.dumps(
                {
                    "tmdb_api_key": 42,
                    "naming_style": "emby",
                    "extras_style": "folders-ish",
                    "tag_separator": "slashes",
                    "output_folder": None,
                    "cut_preference": "boxoffice",
                    "play_all_mode": "bogus",
                    "play_all_minutes": 999,
                    "seed_selection": "bogus",
                    "track_codec_names": "yes",
                }
            ),
            encoding="utf-8",
        )
        settings = load_settings(self.path)
        self.assertEqual(settings, AppSettings())

    def test_the_selection_preferences_round_trip(self):
        settings = AppSettings(cut_preference="theatrical", play_all_mode="play_all", play_all_minutes=15)
        save_settings(self.path, settings)
        loaded = load_settings(self.path)
        self.assertEqual(loaded, settings)
        self.assertEqual(
            loaded.selection_preferences(),
            SelectionPreferences(cut_preference="theatrical", play_all_mode="play_all", play_all_minutes=15),
        )

    def test_the_seed_selection_round_trips(self):
        settings = AppSettings(seed_selection="named")
        save_settings(self.path, settings)
        loaded = load_settings(self.path)
        self.assertEqual(loaded, settings)
        self.assertEqual(loaded.seed_selection, "named")

    def test_the_codec_name_mapping_round_trips(self):
        settings = AppSettings(track_codec_names={"DD": "Dolby Digital", "DTS": "DTS-HD"})
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)

    def test_a_corrupt_mapping_row_is_dropped_not_the_mapping(self):
        self.path.write_text(
            json.dumps({"track_codec_names": {"DD": "Dolby Digital", "AC3": 42, "DTS": "  "}}),
            encoding="utf-8",
        )
        self.assertEqual(load_settings(self.path).track_codec_names, {"DD": "Dolby Digital"})

    def test_the_audio_settings_round_trip(self):
        settings = AppSettings(
            rename_audio_tracks=False,
            rename_commentary=False,
            audio_name_codec=False,
            audio_name_language=True,
            language_only_for_non_preferred=False,
            preferred_language="English",
            descriptive_audio_name="Audio Description",
        )
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)

    def test_an_invalid_audio_value_falls_back_to_its_default(self):
        self.path.write_text(
            json.dumps(
                {
                    "rename_audio_tracks": "yes",
                    "rename_commentary": None,
                    "audio_name_codec": 1,
                    "audio_name_language": "true",
                    "preferred_language": 42,
                    "descriptive_audio_name": 42,
                }
            ),
            encoding="utf-8",
        )
        settings = load_settings(self.path)
        self.assertTrue(settings.rename_audio_tracks)
        self.assertTrue(settings.rename_commentary)
        self.assertTrue(settings.audio_name_codec)
        self.assertFalse(settings.audio_name_language)
        self.assertEqual(settings.preferred_language, "")
        self.assertEqual(settings.descriptive_audio_name, "Descriptive Audio")

    def test_an_emptied_descriptive_label_falls_back_to_the_default(self):
        self.path.write_text(json.dumps({"descriptive_audio_name": "  "}), encoding="utf-8")
        self.assertEqual(load_settings(self.path).descriptive_audio_name, "Descriptive Audio")

    def test_the_audio_options_carry_the_persisted_values(self):
        settings = AppSettings(
            audio_name_codec=False, audio_name_language=True, preferred_language="Japanese",
            descriptive_audio_name="Audio Description",
        )
        options = settings.audio_name_options()
        self.assertFalse(options.include_codec)
        self.assertTrue(options.include_channels)
        self.assertTrue(options.include_language)
        self.assertEqual(options.preferred_language, "Japanese")
        self.assertEqual(options.descriptive_name, "Audio Description")

    def test_a_stale_collision_setting_is_ignored(self):
        self.path.write_text(
            json.dumps({"collision_handling": "warn", "output_folder": "/movies"}), encoding="utf-8"
        )
        self.assertEqual(load_settings(self.path), AppSettings(output_folder="/movies"))

    def test_a_non_object_file_loads_defaults(self):
        self.path.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(load_settings(self.path), AppSettings())

    def test_the_extras_override_beats_the_preset(self):
        settings = AppSettings(naming_style="plex", extras_style=SUFFIX)
        style = settings.resolved_style()
        self.assertEqual(style.key, "plex")
        self.assertEqual(style.extras_style, SUFFIX)

    def test_the_folder_and_suffix_style_resolves(self):
        settings = AppSettings(naming_style="plex", extras_style=BOTH)
        self.assertEqual(settings.resolved_style().extras_style, BOTH)

    def test_the_separator_pin_overrides_the_preset_default(self):
        self.assertEqual(AppSettings().resolved_style().tag_separator, SEPARATOR_HYPHEN)
        pinned = AppSettings(tag_separator=SEPARATOR_DOT).resolved_style()
        self.assertEqual(pinned.tag_separator, SEPARATOR_DOT)

    def test_an_unknown_style_key_resolves_to_jellyfin(self):
        # load_settings already filters unknown keys; resolved_style is the second line of
        # defence for settings built in code.
        self.assertEqual(AppSettings(naming_style="emby").resolved_style(), JELLYFIN)

    def test_save_creates_the_config_directory(self):
        path = Path(self._tmp.name) / "discpilot" / "settings.json"
        save_settings(path, AppSettings(output_folder="/movies"))
        self.assertTrue(path.exists())
        self.assertEqual(load_settings(path).output_folder, "/movies")

    def test_kodi_stays_kodi_with_the_folders_override(self):
        settings = AppSettings(naming_style=KODI.key, extras_style=FOLDERS)
        style = settings.resolved_style()
        self.assertEqual(style.key, "kodi")
        self.assertEqual(style.extras_style, FOLDERS)


class NamingKnobTests(unittest.TestCase):
    """The customization knobs: defaults resolve to the bare preset, set values override it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "settings.json"

    def test_the_default_settings_resolve_to_the_bare_preset(self):
        self.assertEqual(AppSettings().resolved_style(), JELLYFIN)
        self.assertEqual(AppSettings(naming_style="kodi").resolved_style(), KODI)

    def test_the_knobs_override_the_preset(self):
        settings = AppSettings(
            naming_style="plex", year_in_file=False, include_resolution=True, include_audio=True
        )
        style = settings.resolved_style()
        self.assertEqual(style.key, "plex")
        self.assertFalse(style.year_in_file)
        self.assertTrue(style.include_resolution)
        self.assertTrue(style.include_audio)

    def test_the_extras_folder_none_follows_the_preset(self):
        # Kodi's preset names a single "Extras" folder; an unset override keeps it.
        self.assertEqual(AppSettings(naming_style="kodi").resolved_style().extras_folder_name, "Extras")
        self.assertIsNone(AppSettings().resolved_style().extras_folder_name)

    def test_the_extras_folder_empty_string_forces_category_folders(self):
        style = AppSettings(naming_style="kodi", extras_folder="").resolved_style()
        self.assertIsNone(style.extras_folder_name)

    def test_a_named_extras_folder_overrides_any_preset(self):
        style = AppSettings(naming_style="jellyfin", extras_folder="Bonus").resolved_style()
        self.assertEqual(style.extras_folder_name, "Bonus")

    def test_the_knobs_survive_a_round_trip(self):
        settings = AppSettings(
            naming_style="kodi",
            extras_folder="Bonus",
            year_in_folder=False,
            include_resolution=True,
            include_audio=True,
        )
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)

    def test_invalid_knob_values_fall_back_to_following_the_preset(self):
        self.path.write_text(
            json.dumps({"year_in_folder": "yes", "extras_folder": 42, "include_id": None}),
            encoding="utf-8",
        )
        settings = load_settings(self.path)
        self.assertIsNone(settings.year_in_folder)
        self.assertIsNone(settings.include_id)
        self.assertIsNone(settings.extras_folder)

    def test_the_presets_differ_where_the_servers_differ(self):
        # Jellyfin and Plex docs recommend the id tag; Kodi's scrapers read it since v21 but
        # rarely use it, so its preset keeps the tag off.
        self.assertTrue(JELLYFIN.include_id)
        self.assertTrue(PLEX.include_id)
        self.assertFalse(KODI.include_id)

    def test_an_unpinned_knob_resolves_to_the_selected_preset(self):
        self.assertFalse(AppSettings(naming_style="kodi").resolved_style().include_id)
        self.assertTrue(AppSettings().resolved_style().include_id)
        # A pin beats the preset either way.
        pinned = AppSettings(naming_style="kodi", include_id=True)
        self.assertTrue(pinned.resolved_style().include_id)


class GroupingSettingTests(unittest.TestCase):
    """The grouping knobs are app behaviour, not preset values: they default to on, carry onto
    every resolved style, and survive a round trip."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "settings.json"

    def test_grouping_defaults_to_on(self):
        settings = AppSettings()
        self.assertTrue(settings.group_features)
        self.assertTrue(settings.group_trailers)

    def test_the_grouping_settings_reach_every_resolved_style(self):
        style = AppSettings(naming_style="kodi", group_features=False).resolved_style()
        self.assertFalse(style.group_features)
        self.assertTrue(style.group_trailers)

    def test_the_grouping_settings_survive_a_round_trip(self):
        settings = AppSettings(group_features=False, group_trailers=False)
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)

    def test_a_missing_or_invalid_grouping_value_defaults_to_on(self):
        self.path.write_text(json.dumps({"group_features": "yes"}), encoding="utf-8")
        settings = load_settings(self.path)
        self.assertTrue(settings.group_features)
        self.assertTrue(settings.group_trailers)


class TrackSelectionSettingsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "settings.json"

    def test_the_defaults_ask_for_the_ten_second_floor_and_the_default_selection(self):
        self.assertEqual(AppSettings().min_title_length, DEFAULT_MIN_TITLE_LENGTH)
        # Commentary renaming is on by default, so the commentary tracks ride into the selection.
        self.assertEqual(AppSettings().track_selection(), TrackSelection(select_commentary=True))

    def test_the_preferred_language_rides_along_into_the_selection(self):
        selection = AppSettings(preferred_language="English").track_selection()
        self.assertEqual(selection.preferred_language, "English")

    def test_the_selection_settings_survive_a_round_trip(self):
        settings = AppSettings(min_title_length=30, audio_language="all", subtitle_selection="none",
                               core_audio="required", prefer_multichannel=True, prefer_lossless=True,
                               select_forced_subtitles=True, select_secondary_video=True)
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)

    def test_invalid_selection_values_fall_back_to_their_defaults(self):
        self.path.write_text(json.dumps({"min_title_length": "x", "audio_language": "weird",
                                         "subtitle_selection": 5, "core_audio": "weird"}), encoding="utf-8")
        loaded = load_settings(self.path)
        self.assertEqual(loaded.min_title_length, DEFAULT_MIN_TITLE_LENGTH)
        self.assertEqual(loaded.audio_language, "default")
        self.assertEqual(loaded.subtitle_selection, "default")
        self.assertEqual(loaded.core_audio, "all")


if __name__ == "__main__":
    unittest.main()