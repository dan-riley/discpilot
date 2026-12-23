import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from discpilot.engine.adapter import DiscDrive, ScannedTitle
from discpilot.ui.main_window import MainWindow
from discpilot.ui.source_selector import SourceSelector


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

    def test_disc_label_reports_the_engine_s_label_for_the_named_drive(self):
        selector = SourceSelector()
        selector.set_drives(
            [
                DiscDrive(number=0, description="Bluray drive", has_disc=True, label="MY DISC"),
                DiscDrive(number=1, description="Another drive", has_disc=True, label=""),
            ]
        )
        self.assertEqual(selector.disc_label("disc:0"), "MY DISC")
        # A disc whose engine reported no label carries the empty one.
        self.assertEqual(selector.disc_label("disc:1"), "")

    def test_disc_label_is_empty_for_a_file_source_or_an_unknown_drive(self):
        selector = SourceSelector()
        selector.set_drives([DiscDrive(number=0, description="Bluray drive", has_disc=True, label="MY DISC")])
        self.assertEqual(selector.disc_label("iso:/movies/film.iso"), "")
        self.assertEqual(selector.disc_label("dev:/dev/sr0"), "")
        self.assertEqual(selector.disc_label("disc:7"), "")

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
                type("P", (), {"current": 65536, "maximum": 65536,
                               "current_name": "Scanning CD-ROM devices",
                               "total_name": ""})()
            )
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            self.assertEqual(window.progress_bar.value(), 0)
            self.assertEqual(window.progress_bar.format(), "")
            # Suppression ends with the drive-scan result; later scans show
            # progress as usual.
            window._suppress_progress = False
            window._list_drives_in_flight = False
            window._show_progress(
                type("P", (), {"current": 32768, "maximum": 65536,
                               "current_name": "Scanning", "total_name": ""})()
            )
            self.assertTrue(window.progress_bar.isVisibleTo(window))
            self.assertEqual(window.progress_bar.value(), 500)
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
                type("P", (), {"current": 65536, "maximum": 65536,
                               "current_name": "", "total_name": ""})()
            )
            self.assertEqual(window.progress_bar.value(), 1000)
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
            self.assertEqual(window.progress_bar.value(), 1000)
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


if __name__ == "__main__":
    unittest.main()