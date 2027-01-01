import os
import tempfile
import unittest
from typing import Dict, FrozenSet, List, Optional, Tuple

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
        track_flags: Optional[Dict[Tuple[int, int], FrozenSet[str]]] = None,
    ):
        self.rip_args = (
            title_numbers,
            output_folder,
            track_selections,
            title_names,
            track_names,
            output_names,
            track_flags,
        )
        return []


class _RecordingAdapter(EngineAdapter):
    """An adapter that records every rip call and can fail a chosen destination folder."""

    def __init__(self, fail_folder=None):
        super().__init__(on_message=lambda message: None, on_progress=lambda progress: None)
        self.calls = []
        self._fail_folder = fail_folder

    def rip(
        self,
        title_numbers: List[int],
        output_folder: str,
        track_selections: Optional[Dict[Tuple[int, int], bool]] = None,
        title_names: Optional[Dict[int, str]] = None,
        track_names: Optional[Dict[Tuple[int, int], str]] = None,
        output_names: Optional[Dict[int, str]] = None,
        track_flags: Optional[Dict[Tuple[int, int], FrozenSet[str]]] = None,
    ):
        self.calls.append((title_numbers, output_folder, title_names, output_names, track_flags))
        if output_folder == self._fail_folder:
            raise RuntimeError("save failed")
        return [output_folder + "/" + name for name in (output_names or {}).values()]


class WorkerRipRequestTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_queued_rip_request_preserves_track_and_name_edits(self):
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
        self.app.processEvents()

        self.assertEqual(
            adapter.rip_args,
            (
                [2],
                "/tmp/rips",
                {(2, 1): False},
                {2: "Renamed title"},
                {(2, 1): "Alternate audio"},
                {2: "Renamed title.mkv"},
                {},
            ),
        )

    def test_titles_group_by_destination_and_each_folder_gets_its_own_job(self):
        worker = EngineWorker()
        adapter = _RecordingAdapter()
        worker._adapter = adapter
        worker.rip(
            RipRequest(
                title_numbers=[1, 0],
                output_folder="/tmp/rips",
                track_selections={(0, 0): True, (1, 0): True},
                title_names={0: "The Movie", 1: "Trailer"},
                track_names={},
                output_names={0: "The Movie.mkv", 1: "Trailer.mkv"},
                title_folders={0: "The Movie", 1: os.path.join("The Movie", "Trailers")},
            )
        )

        # The output folder itself sorts first, then the subfolders; each job carries only its
        # own group's names.
        self.assertEqual(
            adapter.calls,
            [
                ([0], "/tmp/rips/The Movie", {0: "The Movie"}, {0: "The Movie.mkv"}, {}),
                (
                    [1],
                    os.path.join("/tmp/rips", "The Movie", "Trailers"),
                    {1: "Trailer"},
                    {1: "Trailer.mkv"},
                    {},
                ),
            ],
        )

    def test_track_flags_travel_with_their_group(self):
        worker = EngineWorker()
        adapter = _RecordingAdapter()
        worker._adapter = adapter
        worker.rip(
            RipRequest(
                title_numbers=[0, 1],
                output_folder="/tmp/rips",
                track_selections={},
                title_names={},
                track_names={},
                output_names={0: "The Movie.mkv", 1: "Trailer.mkv"},
                title_folders={0: "The Movie", 1: os.path.join("The Movie", "Trailers")},
                track_flags={(0, 2): frozenset({"forced"}), (1, 1): frozenset({"default"})},
            )
        )
        self.assertEqual(
            [call[4] for call in adapter.calls],
            [{(0, 2): frozenset({"forced"})}, {(1, 1): frozenset({"default"})}],
        )

    def test_a_title_without_a_folder_rips_into_the_output_folder(self):
        worker = EngineWorker()
        adapter = _RecordingAdapter()
        worker._adapter = adapter
        worker.rip(
            RipRequest(
                title_numbers=[0, 1],
                output_folder="/tmp/rips",
                track_selections={},
                title_names={},
                track_names={},
                output_names={0: "A.mkv", 1: "B.mkv"},
                title_folders={0: "The Movie"},
            )
        )
        self.assertEqual(
            [call[1] for call in adapter.calls], ["/tmp/rips", "/tmp/rips/The Movie"]
        )

    def test_an_existing_file_at_the_destination_is_removed_before_the_engine_call(self):
        # The collision policy: the main window confirms the overwrites, then the rip replaces them.
        # The engine refuses to save over an existing output, so the worker clears the destinations
        # first — the probe below proves the file is gone by the time the adapter would be called.
        worker = EngineWorker()
        adapter = _RecordingAdapter()
        worker._adapter = adapter
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "The Movie"))
            target = os.path.join(tmp, "The Movie", "The Movie.mkv")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("previous rip")
            present_when_called = []
            rip = adapter.rip

            def probe(*args, **kwargs):
                present_when_called.append(os.path.exists(target))
                return rip(*args, **kwargs)

            adapter.rip = probe
            completed = []
            worker.rip_completed.connect(completed.append)
            worker.rip(
                RipRequest(
                    title_numbers=[0],
                    output_folder=tmp,
                    track_selections={},
                    title_names={},
                    track_names={},
                    output_names={0: "The Movie.mkv"},
                    title_folders={0: "The Movie"},
                )
            )
            self.assertEqual(present_when_called, [False])
            self.assertEqual(completed, [[os.path.join(tmp, "The Movie", "The Movie.mkv")]])
            self.assertFalse(os.path.exists(target))

    def test_a_failure_after_a_landed_folder_says_what_was_already_saved(self):
        worker = EngineWorker()
        adapter = _RecordingAdapter(fail_folder=os.path.join("/tmp/rips", "The Movie", "Trailers"))
        worker._adapter = adapter
        failures = []
        completed = []
        worker.operation_failed.connect(failures.append)
        worker.rip_completed.connect(completed.append)
        worker.rip(
            RipRequest(
                title_numbers=[0, 1],
                output_folder="/tmp/rips",
                track_selections={},
                title_names={},
                track_names={},
                output_names={0: "The Movie.mkv", 1: "Trailer.mkv"},
                title_folders={0: "The Movie", 1: os.path.join("The Movie", "Trailers")},
            )
        )
        self.assertEqual(completed, [])
        self.assertEqual(len(failures), 1)
        self.assertIn("1 file(s) were already saved", failures[0])

    def test_a_first_folder_failure_reports_plainly(self):
        worker = EngineWorker()
        adapter = _RecordingAdapter(fail_folder="/tmp/rips/The Movie")
        worker._adapter = adapter
        failures = []
        worker.operation_failed.connect(failures.append)
        worker.rip(
            RipRequest(
                title_numbers=[0],
                output_folder="/tmp/rips",
                track_selections={},
                title_names={},
                track_names={},
                output_names={0: "The Movie.mkv"},
                title_folders={0: "The Movie"},
            )
        )
        self.assertEqual(failures, ["save failed"])


if __name__ == "__main__":
    unittest.main()
