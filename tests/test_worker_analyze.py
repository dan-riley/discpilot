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
from discpilot.matcher import MatchSelection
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
        self.stages: List[str] = []
        self.failures: List[str] = []
        self.finished: List[None] = []
        self.worker.scan_completed.connect(self.scanned.append)
        self.worker.analysis_completed.connect(self.analyses.append)
        self.worker.message_received.connect(self.messages.append)
        self.worker.analysis_progress.connect(self.stages.append)
        self.worker.operation_failed.connect(self.failures.append)
        self.worker.operation_finished.connect(lambda: self.finished.append(None))

    def test_scan_runs_the_analysis_and_emits_both_results(self):
        # The worker reads the analysis's precision hit, so the stand-in carries one (none here).
        sentinel = mock.Mock()
        sentinel.match = mock.Mock(precision=None)
        calls = []

        def fake_analyze(source, titles, on_message=None, on_progress=None, style=None):
            calls.append((source, titles))
            if on_progress is not None:
                on_progress("Checking TheDiscDB for this disc…")
            if on_message is not None:
                on_message("analysis: fake summary")
            return sentinel

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.scan("file:/movies/the-movie")

        self.assertEqual(len(self.scanned), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "file:/movies/the-movie")
        self.assertEqual(self.analyses, [sentinel])
        self.assertEqual(self.stages, ["Checking TheDiscDB for this disc…"])
        self.assertEqual(self.messages, ["analysis: fake summary"])
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_pipeline_failure_reports_on_the_message_log_and_does_not_sink_the_scan(self):
        def fake_analyze(source, titles, on_message=None, on_progress=None, style=None):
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


def _prior_analysis(candidates=(), precision=None, scan_id="scan-77"):
    """A stand-in DiscAnalysis: the worker's rematch reads its match's candidates and its facts'
    scan_id (so the reused precision pairings keep their keys); the precision hit it carries into
    the re-match rides separately on `_last_precision`, not on this analysis's match."""
    analysis = mock.Mock()
    analysis.match = mock.Mock(candidates=tuple(candidates), precision=precision)
    analysis.facts = mock.Mock(scan_id=scan_id)
    return analysis


class WorkerRematchTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        self.worker = EngineWorker()
        self.worker._adapter = _FakeAdapter()
        self.analyses: List[object] = []
        self.messages: List[str] = []
        self.failures: List[str] = []
        self.finished: List[None] = []
        self.worker.analysis_completed.connect(self.analyses.append)
        self.worker.message_received.connect(self.messages.append)
        self.worker.operation_failed.connect(self.failures.append)
        self.worker.operation_finished.connect(lambda: self.finished.append(None))

    def test_rematch_pins_the_page_and_reuses_the_last_precision_hit(self):
        candidate = mock.Mock()
        winner = mock.Mock()
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis(candidates=[candidate])
        self.worker._last_precision = winner
        sentinel = object()
        with mock.patch.object(worker_module, "analyze_disc", return_value=sentinel) as analyze:
            self.worker.rematch(MatchSelection(page_id=14806))
        kwargs = analyze.call_args.kwargs
        self.assertEqual(kwargs["selection"].page_id, 14806)
        self.assertIsNone(kwargs["selection"].release)
        # No new search or TheDiscDB round trip: the scan's candidates and the earlier precision
        # winner carry into the re-match.
        self.assertEqual(kwargs["candidates"], (candidate,))
        self.assertEqual(kwargs["precision"], (winner,))
        # The scan's own id carries too: the reused pairings are keyed by it, so a fresh id would
        # drop every pairing.
        self.assertEqual(kwargs["scan_id"], "scan-77")
        self.assertEqual(self.analyses, [sentinel])
        self.assertIs(self.worker._last_analysis, sentinel)
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_rematch_without_a_precision_hit_passes_an_empty_layer(self):
        # An empty tuple, not None: the pipeline must not look a precision layer up again.
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()
        with mock.patch.object(worker_module, "analyze_disc", return_value=object()) as analyze:
            self.worker.rematch(MatchSelection(page_id=7, release="Blu-ray ALL America"))
        kwargs = analyze.call_args.kwargs
        self.assertEqual(kwargs["selection"].release, "Blu-ray ALL America")
        self.assertEqual(kwargs["candidates"], ())
        self.assertEqual(kwargs["precision"], ())
        self.assertEqual(len(self.finished), 1)

    def test_a_pinned_re_match_keeps_the_scan_s_hit_for_the_next_combined_one(self):
        # The flow that broke: a scan hits TheDiscDB, the user pins a bare page — whose result
        # carries no precision of its own — then re-selects the combined entry. The re-match must
        # carry the scan's hit, not the pinned result's.
        winner = mock.Mock()
        hit = mock.Mock()
        hit.match = mock.Mock(candidates=(), precision=winner)
        hit.facts = mock.Mock(scan_id="scan-77")
        self.worker._last_scan = ("disc:0", [])
        with mock.patch.object(worker_module, "analyze_disc", return_value=hit):
            self.worker.analyze("disc:0")
        self.assertIs(self.worker._last_precision, winner)

        pinned = _prior_analysis()
        with mock.patch.object(worker_module, "analyze_disc", return_value=pinned) as analyze:
            self.worker.rematch(MatchSelection(page_id=14806))
        self.assertEqual(analyze.call_args.kwargs["precision"], (winner,))

        with mock.patch.object(worker_module, "analyze_disc", return_value=pinned) as analyze:
            self.worker.rematch(MatchSelection())
        self.assertEqual(analyze.call_args.kwargs["precision"], (winner,))
        self.assertIs(self.worker._last_precision, winner)

    def test_a_combined_re_match_carries_the_query_the_last_search_used(self):
        # The flow that broke: a disc with no label and no title names derives no query of its own,
        # so its load match finds no page; a manual search does; a click through the page combo
        # re-matches — the combined one must re-search with the query the search answered with, or
        # every DVDCompare result is lost again.
        searched = mock.Mock()
        searched.match = mock.Mock(candidates=(), precision=None, query="The Movie")
        searched.facts = mock.Mock(scan_id="scan-77")
        self.worker._last_scan = ("disc:0", [])
        with mock.patch.object(worker_module, "analyze_disc", return_value=searched):
            self.worker.search("The Movie")
        with mock.patch.object(worker_module, "analyze_disc", return_value=searched) as analyze:
            self.worker.rematch(MatchSelection())
        self.assertEqual(analyze.call_args.kwargs["query"], "The Movie")

    def test_a_fresh_analyze_sets_or_clears_the_carried_query(self):
        # Like the carried hit: a fresh analyze replaces whatever the old scan carried — the new
        # analysis's query, or nothing when its match never landed.
        hit = mock.Mock()
        hit.match = mock.Mock(precision=None, query="The Movie")
        hit.facts = mock.Mock(scan_id="scan-77")
        self.worker._last_scan = ("disc:0", [])
        with mock.patch.object(worker_module, "analyze_disc", return_value=hit):
            self.worker.analyze("disc:0")
        self.assertEqual(self.worker._last_query, "The Movie")

        never = mock.Mock()
        never.match = None
        with mock.patch.object(worker_module, "analyze_disc", return_value=never):
            self.worker.analyze("disc:0")
        self.assertIsNone(self.worker._last_query)

    def test_a_fresh_analyze_sets_or_clears_the_carried_hit(self):
        # A re-analyze looks the layer up anew: its outcome replaces whatever the old scan carried.
        winner = mock.Mock()
        hit = mock.Mock()
        hit.match = mock.Mock(precision=winner)
        self.worker._last_scan = ("disc:0", [])
        with mock.patch.object(worker_module, "analyze_disc", return_value=hit):
            self.worker.analyze("disc:0")
        self.assertIs(self.worker._last_precision, winner)

        with mock.patch.object(worker_module, "analyze_disc", return_value=_prior_analysis()):
            self.worker.analyze("disc:0")
        self.assertIsNone(self.worker._last_precision)

    def test_rematch_failure_reports_on_the_message_log_and_still_finishes(self):
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()

        def fake_analyze(*args, **kwargs):
            raise RuntimeError("boom")

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.rematch(MatchSelection(page_id=7))
        self.assertEqual(self.messages, ["re-match failed: boom"])
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_rematch_without_a_scan_is_refused_but_finishes(self):
        # The UI waits busy on a re-match, so even the refusal must end the operation.
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.rematch(MatchSelection(page_id=7))
        analyze.assert_not_called()
        self.assertEqual(self.failures, ["scan a source before re-matching it"])
        self.assertEqual(len(self.finished), 1)


class WorkerSearchTests(unittest.TestCase):
    """The worker's search() slot: a manual search re-runs the pipeline with the given title as
    the catalog query, reusing the scan's titles and — when the scan found one — its TheDiscDB
    hit; with no hit the lookup re-runs, so the typed title can reach TheDiscDB's title search.
    analyze_disc itself is patched here — its own tests live in test_analysis.py."""

    def setUp(self):
        QApplication.instance() or QApplication([])
        self.worker = EngineWorker()
        self.worker._adapter = _FakeAdapter()
        self.analyses: List[object] = []
        self.messages: List[str] = []
        self.failures: List[str] = []
        self.finished: List[None] = []
        self.worker.analysis_completed.connect(self.analyses.append)
        self.worker.message_received.connect(self.messages.append)
        self.worker.operation_failed.connect(self.failures.append)
        self.worker.operation_finished.connect(lambda: self.finished.append(None))

    def test_search_carries_the_query_and_reuses_the_scan_and_its_hit(self):
        winner = mock.Mock()
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()
        self.worker._last_precision = winner
        # The search's own analysis carries the hit back on its match, as the pipeline does.
        sentinel = _prior_analysis(precision=winner)
        with mock.patch.object(worker_module, "analyze_disc", return_value=sentinel) as analyze:
            self.worker.search("The Movie")
        args, kwargs = analyze.call_args
        self.assertEqual(args[:2], ("disc:0", []))
        # A fresh search: no selection and no carried candidates pin the funnel.
        self.assertEqual(kwargs["query"], "The Movie")
        self.assertIsNone(kwargs.get("selection"))
        self.assertEqual(kwargs.get("candidates", ()), ())
        # The scan's hit and its id ride along, as in a re-match.
        self.assertEqual(kwargs["precision"], (winner,))
        self.assertEqual(kwargs["scan_id"], "scan-77")
        self.assertEqual(self.analyses, [sentinel])
        self.assertIs(self.worker._last_analysis, sentinel)
        self.assertIs(self.worker._last_precision, winner)
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_an_empty_query_falls_back_to_the_disc_s_own_label(self):
        # An empty field re-runs the default matching: None, so the pipeline derives the query
        # from the disc's label. No precision hit: None re-runs the TheDiscDB lookup — the typed
        # (here derived) title can reach its title search — and a fresh scan id.
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()
        with mock.patch.object(worker_module, "analyze_disc", return_value=_prior_analysis()) as analyze:
            self.worker.search("   ")
        self.assertIsNone(analyze.call_args.kwargs["query"])
        self.assertIsNone(analyze.call_args.kwargs["precision"])

    def test_search_without_a_prior_analysis_searches_from_the_scan_alone(self):
        # A scan whose analysis never landed still searches: a fresh scan id, and the lookup runs
        # again from scratch (None, not an empty layer).
        self.worker._last_scan = ("disc:0", [])
        with mock.patch.object(worker_module, "analyze_disc", return_value=_prior_analysis()) as analyze:
            self.worker.search("The Movie")
        self.assertIsNone(analyze.call_args.kwargs["scan_id"])
        self.assertIsNone(analyze.call_args.kwargs["precision"])
        self.assertEqual(len(self.finished), 1)

    def test_a_search_that_finds_a_new_hit_carries_it_into_later_re_matches(self):
        # The title path can find a TheDiscDB hit the scan missed; it must ride `_last_precision`
        # into the re-matches that follow, as the scan's own hit does.
        found = mock.Mock()
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()
        with mock.patch.object(worker_module, "analyze_disc", return_value=_prior_analysis(precision=found)):
            self.worker.search("The Movie")
        self.assertIs(self.worker._last_precision, found)

    def test_a_search_whose_match_never_landed_keeps_the_scans_hit(self):
        # An unreachable DVDCompare catalog leaves the search without a match; the hit the scan
        # carried must survive for the re-matches that follow.
        carried = mock.Mock()
        analysis = mock.Mock()
        analysis.match = None
        analysis.facts = mock.Mock(scan_id="scan-77")
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()
        self.worker._last_precision = carried
        with mock.patch.object(worker_module, "analyze_disc", return_value=analysis):
            self.worker.search("The Movie")
        self.assertIs(self.worker._last_precision, carried)
        self.assertEqual(self.messages, [])

    def test_a_search_that_never_landed_keeps_the_carried_query(self):
        # The hit's rule applies to the query too: with no match there is nothing new to carry,
        # and the re-matches that follow still re-search with the query the disc last answered to.
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()
        self.worker._last_query = "The Movie"
        analysis = mock.Mock()
        analysis.match = None
        analysis.facts = mock.Mock(scan_id="scan-77")
        with mock.patch.object(worker_module, "analyze_disc", return_value=analysis):
            self.worker.search("The Other")
        self.assertEqual(self.worker._last_query, "The Movie")

    def test_search_failure_reports_on_the_message_log_and_still_finishes(self):
        self.worker._last_scan = ("disc:0", [])
        self.worker._last_analysis = _prior_analysis()

        def fake_analyze(*args, **kwargs):
            raise RuntimeError("boom")

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.search("The Movie")
        self.assertEqual(self.messages, ["search failed: boom"])
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_search_without_a_scan_is_refused_but_finishes(self):
        # The UI waits busy on a search, so even the refusal must end the operation.
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.search("The Movie")
        analyze.assert_not_called()
        self.assertEqual(self.failures, ["scan a source before searching it"])
        self.assertEqual(len(self.finished), 1)


if __name__ == "__main__":
    unittest.main()