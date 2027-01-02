import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from discpilot.engine.adapter import DiscDrive, ScannedTitle
from discpilot.ui.main_window import MainWindow
from discpilot.ui.source_selector import SourceSelector


def _progress_with_info(read_rate="42.5 M/s [9.9X]"):
    """A rip progress event carrying the engine's full info layout, in engine order."""
    return type("P", (), {
        "current": 32768, "total": 16384, "maximum": 65536,
        "current_name": "Saving to MKV file", "total_name": "Saving all titles to MKV files",
        "no_time": False,
        "info": (
            (5026, "Source", "/media/fictional/disc"),
            (5027, "Source file", "/media/fictional/disc/00800.m2ts"),
            (5028, "Source size", "22.3 G"),
            (5029, "Read rate", read_rate),
            (5030, "Output file", "/media/fictional/out/title_t00.mkv"),
            (5031, "Output size", "293.1 M"),
            (5033, "Free space", "/media/fictional/out"),
        ),
    })()


class SourceSelectorTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])

    def test_defaults_to_first_drive_with_a_disc(self):
        selector = SourceSelector()
        chosen = []
        selector.source_chosen.connect(chosen.append)
        selector.set_drives(
            [
                DiscDrive(number=0, description="Empty drive", has_disc=False),
                DiscDrive(number=1, description="Bluray drive", has_disc=True),
                DiscDrive(number=2, description="Another drive", has_disc=False),
            ]
        )
        self.assertEqual(selector.source, "disc:1")
        self.assertEqual(selector.source_edit.text(), "disc:1")
        # The default selection is a choice, so it asks for a scan too.
        self.assertEqual(chosen, ["disc:1"])

    def test_falls_back_to_first_drive_when_no_disc_is_inserted(self):
        selector = SourceSelector()
        selector.set_drives(
            [
                DiscDrive(number=0, description="Empty drive", has_disc=False),
                DiscDrive(number=2, description="Also empty", has_disc=False),
            ]
        )
        self.assertEqual(selector.source, "disc:0")

    def test_does_not_override_a_manually_typed_source(self):
        selector = SourceSelector()
        selector.source_edit.setText("iso:/movies/film.iso")
        selector.source_edit.editingFinished.emit()
        selector.set_drives(
            [DiscDrive(number=0, description="Drive", has_disc=True)]
        )
        self.assertEqual(selector.source, "iso:/movies/film.iso")

    def test_manual_edit_is_reported_through_the_signal(self):
        selector = SourceSelector()
        received = []
        selector.source_selected.connect(received.append)
        selector.source_edit.setText("dev:/dev/sr0")
        selector.source_edit.editingFinished.emit()
        self.assertEqual(received, ["dev:/dev/sr0"])
        self.assertEqual(selector.source, "dev:/dev/sr0")

    def test_file_dialogs_remember_the_last_folder(self):
        from PySide6.QtWidgets import QFileDialog

        selector = SourceSelector()
        opened = []

        def fake_get_open_name(parent, title, directory, filter):
            opened.append(directory)
            return "", ""

        def fake_get_existing_directory(parent, title, directory):
            opened.append(directory)
            return directory

        original_open = QFileDialog.getOpenFileName
        original_dir = QFileDialog.getExistingDirectory
        QFileDialog.getOpenFileName = staticmethod(fake_get_open_name)
        QFileDialog.getExistingDirectory = staticmethod(fake_get_existing_directory)
        try:
            selector._last_folder = "/start"
            selector._choose_iso()
            self.assertEqual(opened[-1], "/start")
            # A cancelled dialog does not move the remembered folder.
            selector._choose_media_file()
            self.assertEqual(selector._last_folder, "/start")
            selector._choose_folder()
            self.assertEqual(selector._last_folder, "/start")
            # An accepted pick moves it.
            QFileDialog.getOpenFileName = staticmethod(
                lambda parent, title, directory, filter: ("/start/movies/film.iso", "")
            )
            selector._choose_iso()
            self.assertEqual(selector._last_folder, "/start/movies")
            self.assertEqual(selector.source, "iso:/start/movies/film.iso")
        finally:
            QFileDialog.getOpenFileName = original_open
            QFileDialog.getExistingDirectory = original_dir


class SourceSeparatorStyleTests(unittest.TestCase):
    """Sources settle in the platform's separator style: the placeholder examples, a dialog's
    returned path and typed text all reach the field and the scan in one style."""

    def setUp(self):
        QApplication.instance() or QApplication([])

    def test_the_placeholder_examples_use_the_platform_separator(self):
        selector = SourceSelector()
        self.assertEqual(
            selector.source_edit.placeholderText(),
            "disc:0, iso:{}path, file:{}path, or dev:{}device".format(os.sep, os.sep, os.sep),
        )

    def test_a_dialog_path_in_slashes_settles_in_backslashes_on_windows(self):
        import ntpath

        selector = SourceSelector()
        with mock.patch.object(os, "path", ntpath):
            selector._choose("iso:C:/Movies\\movie.iso")
        self.assertEqual(selector.source, "iso:C:\\Movies\\movie.iso")
        self.assertEqual(selector.source_edit.text(), selector.source)

    def test_typed_mixed_style_text_settles_and_reports_normalized(self):
        import ntpath

        selector = SourceSelector()
        received = []
        selector.source_selected.connect(received.append)
        selector.source_edit.setText("file:C:/Movies\\trailers/")
        with mock.patch.object(os, "path", ntpath):
            selector.source_edit.editingFinished.emit()
        self.assertEqual(selector.source, "file:C:\\Movies\\trailers")
        self.assertEqual(selector.source_edit.text(), "file:C:\\Movies\\trailers")
        self.assertEqual(received, ["file:C:\\Movies\\trailers"])

    def test_disc_and_already_native_sources_pass_through(self):
        native = "iso:" + os.path.join(os.sep, "movies", "film.iso")
        selector = SourceSelector()
        selector._choose("disc:0")
        self.assertEqual(selector.source, "disc:0")
        selector._choose(native)
        self.assertEqual(selector.source, native)


class MainWindowProgressTests(unittest.TestCase):
    def test_startup_drive_scan_does_not_paint_the_progress_bar(self):
        """The window opens with the bar in the layout but empty and textless
        even though the startup drive scan runs and reports progress; a later
        scan still shows progress normally."""
        app = QApplication.instance() or QApplication([])
        import time
        window = MainWindow(auto_scan_drives=True)
        try:
            # The startup drive scan may still be running on the worker thread
            # (it can complete before the first assert below). Pump events so
            # its result is delivered either way.
            deadline = 25.0
            while window._list_drives_in_flight and deadline > 0:
                app.processEvents()
                time.sleep(0.05)
                deadline -= 0.05
            # Suppression covers the startup drive scan only; once its result
            # arrived it is over.
            self.assertFalse(window._suppress_progress)
            # While a drive scan is in flight (simulated), progress is ignored:
            # the bar stays in the layout at 0% with no text so the UI never
            # jumps.
            window._suppress_progress = True
            window._list_drives_in_flight = True
            window._show_progress(
                type("P", (), {"current": 65536, "total": 65536, "maximum": 65536,
                               "current_name": "Scanning CD-ROM devices",
                               "total_name": "", "info": (), "no_time": False})()
            )
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            self.assertEqual(window.progress_bar.value(), 0)
            self.assertEqual(window.progress_bar.format(), "")
            # Suppression ends with the drive-scan result; later scans show
            # progress as usual.
            window._suppress_progress = False
            window._list_drives_in_flight = False
            window._show_progress(
                type("P", (), {"current": 32768, "total": 32768, "maximum": 65536,
                               "current_name": "Scanning", "total_name": "",
                               "info": (), "no_time": False})()
            )
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            self.assertEqual(window.progress_bar.value(), 32768)
            self.assertEqual(window.total_bar.value(), 32768)
            self.assertEqual(window._current_name_label.text(), "Scanning")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_progress_bar_lives_until_the_next_operation_starts(self):
        """The bar must be in the layout at startup (empty, no text, no job has
        run yet), must show progress while a job runs, and must STAY at its
        final value after the results are shown — so a completed scan is
        visible at 100% — and only reset when the next operation starts."""
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            self.assertEqual(window.progress_bar.value(), 0)
            self.assertEqual(window.progress_bar.format(), "")
            window._show_progress(
                type("P", (), {"current": 65536, "total": 65536, "maximum": 65536,
                               "current_name": "", "total_name": "", "info": (), "no_time": False})()
            )
            self.assertEqual(window.progress_bar.value(), 65536)
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            window._show_titles(
                [
                    ScannedTitle(
                        number=0,
                        name="Title",
                        duration="1:00",
                        size="1 GB",
                        chapters="2",
                        source="00000.mpls",
                        output_name="title.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 0",
                    )
                ]
            )
            # Completed state stays visible.
            self.assertEqual(window.progress_bar.value(), 65536)
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            # Starting a new operation resets the bar. Use _reset_progress()
            # directly: _scan() would dispatch a real engine scan to the
            # worker thread, which the test does not want to wait for.
            window._reset_progress()
            self.assertEqual(window.progress_bar.value(), 0)
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            # Idle: the bar stays in the layout but shows no text.
            self.assertEqual(window.progress_bar.format(), "")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_info_rows_fold_into_compact_lines(self):
        """The read rate rides on the status line; the source/output file pair and the
        source/output size pair fold into one line each under the current bar; the source disc
        and free space fold into one line under the total bar (free space right-justified)."""
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window._show_progress(_progress_with_info())
            self.assertEqual(window._read_rate_label.text(), "Read rate: 42.5 M/s [9.9X]")
            self.assertTrue(window._read_rate_label.isVisibleTo(window))
            file_line = window._file_line_label.text()
            self.assertIn("Source file: /media/fictional/disc/00800.m2ts", file_line)
            self.assertIn("Output file: /media/fictional/out/title_t00.mkv", file_line)
            size_line = window._size_line_label.text()
            self.assertIn("Source size: 22.3 G", size_line)
            self.assertIn("Output size: 293.1 M", size_line)
            self.assertEqual(window._source_line_label.text(), "Source: /media/fictional/disc")
            self.assertEqual(window._free_space_label.text(), "Free space: /media/fictional/out")
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()

    def test_read_rate_changing_leaves_the_other_lines_alone(self):
        """A new read rate updates only the status-line label; the folded file and size lines
        keep their text as the engine re-sends the layout."""
        app = QApplication.instance() or QApplication([])
        window = MainWindow(auto_scan_drives=False)
        try:
            window._show_progress(_progress_with_info())
            file_before = window._file_line_label.text()
            size_before = window._size_line_label.text()
            window._show_progress(_progress_with_info(read_rate="56.0 M/s [13.0X]"))
            self.assertEqual(window._read_rate_label.text(), "Read rate: 56.0 M/s [13.0X]")
            self.assertEqual(window._file_line_label.text(), file_before)
            self.assertEqual(window._size_line_label.text(), size_before)
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


if __name__ == "__main__":
    unittest.main()