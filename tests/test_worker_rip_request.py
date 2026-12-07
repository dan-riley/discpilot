import os
import unittest
from typing import Dict, List, Optional, Tuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication
from discpilot.application.worker import EngineWorker, RipRequest
from discpilot.engine.adapter import EngineAdapter


class _RipRequestSender(QObject):
    requested = Signal(object)


class _FakeAdapter(EngineAdapter):
    def __init__(self):
        self.rip_args = None

    def rip(
        self,
        title_numbers: List[int],
        output_folder: str,
        track_selections: Optional[Dict[Tuple[int, int], bool]] = None,
        title_names: Optional[Dict[int, str]] = None,
        track_names: Optional[Dict[Tuple[int, int], str]] = None,
        output_names: Optional[Dict[int, str]] = None,
    ):
        self.rip_args = (
            title_numbers,
            output_folder,
            track_selections,
            title_names,
            track_names,
            output_names,
        )
        return []


class WorkerRipRequestTests(unittest.TestCase):
    def test_queued_rip_request_preserves_track_and_name_edits(self):
        app = QApplication.instance() or QApplication([])
        worker = EngineWorker()
        adapter = _FakeAdapter()
        worker._adapter = adapter
        sender = _RipRequestSender()
        sender.requested.connect(worker.rip, Qt.ConnectionType.QueuedConnection)
        request = RipRequest(
            title_numbers=[2],
            output_folder="/tmp/rips",
            track_selections={(2, 1): False},
            title_names={2: "Renamed title"},
            track_names={(2, 1): "Alternate audio"},
            output_names={2: "Renamed title.mkv"},
        )

        sender.requested.emit(request)
        app.processEvents()

        self.assertEqual(
            adapter.rip_args,
            (
                [2],
                "/tmp/rips",
                {(2, 1): False},
                {2: "Renamed title"},
                {(2, 1): "Alternate audio"},
                {2: "Renamed title.mkv"},
            ),
        )


if __name__ == "__main__":
    unittest.main()
