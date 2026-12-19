"""Settings persistence and resolution tests.

The settings module is Qt-free: these cover the JSON round trip, the fallbacks a missing or
corrupt file gets, and how a setting resolves to a naming preset.
"""

import json
import tempfile
import unittest
from pathlib import Path

from discpilot.naming import FOLDERS, JELLYFIN, KODI, SUFFIX
from discpilot.settings import AppSettings, load_settings, save_settings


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
                    "output_folder": None,
                }
            ),
            encoding="utf-8",
        )
        settings = load_settings(self.path)
        self.assertEqual(settings, AppSettings())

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


if __name__ == "__main__":
    unittest.main()