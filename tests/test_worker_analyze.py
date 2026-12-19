"""Tests for the worker's analyze() slot: scan runs the pipeline automatically, the analysis
result reaches analysis_completed, and a pipeline failure is reported on the message log
without sinking the scan. analyze_disc itself is patched here — its own tests live in
test_analysis.py — so these cover only the worker's wiring.
"""

import os
import unittest
from unittest import mock
from typing import List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import discpilot.application.worker as worker_module
from discpilot.application.worker import EngineWorker
from discpilot.engine.adapter import EngineAdapter, ScannedTitle
from discpilot.naming import KODI


class _FakeAdapter(EngineAdapter):
    """An adapter whose scan returns one canned title without an engine session."""

    def __init__(self) -> None:
        super().__init__(on_message=lambda message: None, on_progress=lambda progress: None)

    def scan(self, source: str) -> List[ScannedTitle]:
        return [
            ScannedTitle(
                number=0,
                name="The Movie",
                duration="2:00:00",
                size="20.0 GB",
                chapters="10",
                source="00800.mpls",
                output_name="title00000.mkv",
                selected=True,
                tracks=[],
                tree_info="",
                duration_seconds=7200,
                size_bytes=20 * 1000 ** 3,
                chapter_count=10,
            )
        ]


class WorkerAnalyzeTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        self.worker = EngineWorker()
        self.worker._adapter = _FakeAdapter()
        self.scanned: List[object] = []
        self.analyses: List[object] = []
        self.messages: List[str] = []
        self.failures: List[str] = []
        self.finished: List[None] = []
        self.worker.scan_completed.connect(self.scanned.append)
        self.worker.analysis_completed.connect(self.analyses.append)
        self.worker.message_received.connect(self.messages.append)
        self.worker.operation_failed.connect(self.failures.append)
        self.worker.operation_finished.connect(lambda: self.finished.append(None))

    def test_scan_runs_the_analysis_and_emits_both_results(self):
        sentinel = object()
        calls = []

        def fake_analyze(source, titles, on_message=None, style=None):
            calls.append((source, titles))
            if on_message is not None:
                on_message("analysis: fake summary")
            return sentinel

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.scan("file:/movies/the-movie")

        self.assertEqual(len(self.scanned), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "file:/movies/the-movie")
        self.assertEqual(self.analyses, [sentinel])
        self.assertEqual(self.messages, ["analysis: fake summary"])
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_pipeline_failure_reports_on_the_message_log_and_does_not_sink_the_scan(self):
        def fake_analyze(source, titles, on_message=None, style=None):
            raise RuntimeError("boom")

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.scan("disc:0")

        self.assertEqual(len(self.scanned), 1)
        self.assertEqual(self.analyses, [])
        self.assertEqual(self.messages, ["analysis failed: boom"])
        # The scan itself succeeded: no operation failure, and the operation still finishes.
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_analyze_proposes_for_the_workers_naming_style(self):
        # The main window sets the style from the settings before each job; analyze() carries it
        # into the pipeline.
        self.worker.naming_style = KODI
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker._last_scan = ("disc:0", [])
            self.worker.analyze("disc:0")
        self.assertEqual(analyze.call_args.kwargs["style"], KODI)

    def test_analyze_without_a_scan_is_refused(self):
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.analyze("disc:0")
        analyze.assert_not_called()
        self.assertEqual(self.failures, ["scan disc:0 before analyzing it"])

    def test_analyze_of_another_source_is_refused(self):
        self.worker._last_scan = ("file:/movies/other", [])
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.analyze("disc:0")
        analyze.assert_not_called()
        self.assertEqual(len(self.failures), 1)


if __name__ == "__main__":
    unittest.main()