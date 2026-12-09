import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from discpilot.engine.adapter import ScannedTitle, ScannedTrack
from discpilot.application.worker import RipRequest
from discpilot.ui.main_window import MainWindow


class _RipRequestCapture(QObject):
    def __init__(self):
        super().__init__()
        self.request = None

    @Slot(object)
    def receive(self, request):
        self.request = request


class MainWindowTreeTests(unittest.TestCase):
    def test_keyboard_navigation_single_click_edit_and_collapsed_titles(self):
        app = QApplication.instance() or QApplication([])
        # auto_scan_drives=False keeps the test from spawning a real engine process.
        window = MainWindow(auto_scan_drives=False)
        try:
            window.show()
            window._show_titles(
                [
                    ScannedTitle(
                        number=3,
                        name="First title",
                        duration="1:00",
                        size="1 GB",
                        chapters="4",
                        source="00003.mpls",
                        output_name="first.mkv",
                        selected=True,
                        tracks=[],
                        tree_info="Title 3: First title",
                    ),
                    ScannedTitle(
                        number=4,
                        name="Second title",
                        duration="0:45",
                        size="800 MB",
                        chapters="2",
                        source="00004.mpls",
                        output_name="second.mkv",
                        selected=True,
                        tracks=[
                            ScannedTrack(
                                number=0,
                                kind="Audio",
                                name="English",
                                selected=True,
                                tree_info="Audio: English, DTS-HD MA 5.1",
                            )
                        ],
                        tree_info="Title 4: Second title",
                    ),
                ]
            )
            app.processEvents()

            first = window.title_tree.topLevelItem(0)
            second = window.title_tree.topLevelItem(1)
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertFalse(first.isExpanded())
            self.assertFalse(second.isExpanded())

            QTest.keyClick(window.title_tree, Qt.Key.Key_Down)
            self.assertIs(window.title_tree.currentItem(), second)
            rect = window.title_tree.visualRect(window.title_tree.indexFromItem(second, 1))
            QTest.mouseClick(
                window.title_tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center()
            )
            app.processEvents()
            editor = app.focusWidget()
            self.assertIsInstance(editor, QLineEdit)
            editor.selectAll()
            QTest.keyClicks(editor, "Edited title")
            QTest.keyClick(editor, Qt.Key.Key_Return)
            app.processEvents()

            second.child(0).setCheckState(0, Qt.CheckState.Unchecked)
            self.assertEqual(
                window._rip_edits([3, 4]),
                (
                    {(4, 0): False},
                    {4: "Edited title"},
                    {},
                    {4: "Edited title.mkv"},
                ),
            )
            window.rip_requested.disconnect(window._worker.rip)
            capture = _RipRequestCapture()
            window.rip_requested.connect(
                capture.receive, Qt.ConnectionType.DirectConnection
            )
            output_folder = tempfile.gettempdir()
            window.output_edit.setText(output_folder)
            window._rip()
            self.assertEqual(
                capture.request,
                RipRequest(
                    title_numbers=[3, 4],
                    output_folder=output_folder,
                    track_selections={(4, 0): False},
                    title_names={4: "Edited title"},
                    track_names={},
                    output_names={4: "Edited title.mkv"},
                ),
            )
        finally:
            window._thread.quit()
            self.assertTrue(window._thread.wait(2000))
            window._allow_close = True
            window.close()


if __name__ == "__main__":
    unittest.main()
