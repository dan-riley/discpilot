"""Portable data-dir tests: a portable build keeps settings and cache next to the executable;
source runs keep the platform conventions."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from discpilot.catalog.cache import default_cache_dir
from discpilot.paths import normalize_output_folder, portable_data_dir
from discpilot.ui.main_window import _default_settings_path


class PortableDataDirTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _as_portable(self, exe_dir):
        return (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(sys, "executable", str(exe_dir / "DiscPilot.exe")),
        )

    def test_a_source_run_has_no_portable_dir(self):
        self.assertIsNone(portable_data_dir())

    def test_a_portable_build_uses_the_executables_folder(self):
        exe_dir = self.root / "app"
        exe_dir.mkdir()
        first, second = self._as_portable(exe_dir)
        with first, second:
            data = portable_data_dir()
        self.assertEqual(data, exe_dir / "data")
        self.assertTrue(data.is_dir())

    def test_the_working_directory_does_not_move_the_portable_dir(self):
        exe_dir = self.root / "app"
        exe_dir.mkdir()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        old_cwd = os.getcwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, old_cwd)
        first, second = self._as_portable(exe_dir)
        with first, second:
            data = portable_data_dir()
        self.assertEqual(data, exe_dir / "data")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores directory permissions")
    def test_an_unwritable_executable_folder_falls_back_to_none(self):
        exe_dir = self.root / "app"
        exe_dir.mkdir()
        exe_dir.chmod(0o555)
        self.addCleanup(exe_dir.chmod, 0o755)
        first, second = self._as_portable(exe_dir)
        with first, second:
            self.assertIsNone(portable_data_dir())


class NormalizeOutputFolderTests(unittest.TestCase):
    """The output-folder text joins the platform's separator style, so the field, the saved
    settings and the rip never disagree about separators."""

    def test_empty_text_stays_empty(self):
        self.assertEqual(normalize_output_folder(""), "")
        self.assertEqual(normalize_output_folder("   "), "")

    def test_a_trailing_separator_drops_and_a_bare_root_keeps_it(self):
        self.assertEqual(normalize_output_folder("movies" + os.sep), "movies")
        self.assertEqual(normalize_output_folder(os.sep), os.sep)

    def test_separator_runs_collapse(self):
        typed = "movies" + os.sep * 2 + "trailers" + os.sep
        self.assertEqual(normalize_output_folder(typed), os.path.join("movies", "trailers"))

    def test_dot_segments_resolve(self):
        typed = os.path.join(os.sep, "movies", ".", "studios", "..", "trailers")
        self.assertEqual(normalize_output_folder(typed), os.path.join(os.sep, "movies", "trailers"))

    @unittest.skipIf(sys.platform == "win32", "a backslash is the separator on Windows")
    def test_a_posix_backslash_is_a_filename_character_and_stays(self):
        name = os.path.join("movies", "side\\kick")
        self.assertEqual(normalize_output_folder(name), name)

    def test_windows_style_text_unifies_to_backslashes(self):
        import ntpath

        with mock.patch.object(os, "path", ntpath):
            self.assertEqual(normalize_output_folder("C:/Movies\\Trailers/"), "C:\\Movies\\Trailers")
            self.assertEqual(normalize_output_folder("~/Videos"), "~\\Videos")
            self.assertEqual(normalize_output_folder("C:/"), "C:\\")
            self.assertEqual(normalize_output_folder("\\\\server\\share/folder/"), "\\\\server\\share\\folder")


class ConsumerPathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _as_portable(self, exe_dir):
        return (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(sys, "executable", str(exe_dir / "DiscPilot.exe")),
        )

    def test_a_portable_build_keeps_settings_and_cache_in_one_data_dir(self):
        exe_dir = self.root / "app"
        exe_dir.mkdir()
        first, second = self._as_portable(exe_dir)
        with first, second:
            self.assertEqual(_default_settings_path(), exe_dir / "data" / "settings.json")
            self.assertEqual(default_cache_dir(), exe_dir / "data" / "cache")

    def test_a_source_run_keeps_the_platform_settings_dir(self):
        path = _default_settings_path()
        self.assertEqual(path.name, "settings.json")
        self.assertEqual(path.parent.name, "DiscPilot")

    @unittest.skipIf(sys.platform == "darwin", "the macOS cache dir is not environment-injected")
    def test_a_source_run_keeps_the_platform_cache_dir(self):
        if sys.platform == "win32":
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}):
                self.assertEqual(default_cache_dir(), self.root / "DiscPilot" / "cache")
        else:
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root)}):
                self.assertEqual(default_cache_dir(), self.root / "discpilot")


if __name__ == "__main__":
    unittest.main()