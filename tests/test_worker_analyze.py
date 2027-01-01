"""Tests for the two workers' slots: the engine's scan reads the disc's titles and hands them
over — it never runs the pipeline — while the catalog worker's analyze, rematch and search run
it, the analysis result reaching analysis_completed and a pipeline failure reported on the
message log without sinking the scan. The version precompute that follows an analysis is covered
too: the wire-free versions a combo switch can show arrive as version_ready. analyze_disc itself
is patched here — its own tests live in test_analysis.py — so these cover only the workers'
wiring."""

import os
import unittest
from unittest import mock
from typing import List, Optional, Tuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import discpilot.application.worker as worker_module
from discpilot.application.worker import CatalogWorker, EngineWorker
from discpilot.classify import SelectionPreferences
from discpilot.engine.adapter import EngineAdapter, ScannedTitle
from discpilot.matcher import MatchSelection
from discpilot.naming import KODI
from discpilot.sheet import ForcedSheet


class _FakeAdapter(EngineAdapter):
    """An adapter whose scan returns one canned title without an engine session."""

    def __init__(self) -> None:
        super().__init__(on_message=lambda message: None, on_progress=lambda progress: None)
        self.min_title_length: Optional[int] = None

    def scan(self, source: str, min_title_length: Optional[int] = None) -> Tuple[List[ScannedTitle], str]:
        self.min_title_length = min_title_length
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
        ], "DISC LABEL"


class EngineScanTests(unittest.TestCase):
    """The engine worker's scan: it reads the titles and ends its own half of the operation. The
    pipeline is the catalog worker's — the window hands the titles over when they land."""

    def setUp(self):
        QApplication.instance() or QApplication([])
        self.worker = EngineWorker()
        self.worker._adapter = _FakeAdapter()
        self.scanned: List[Tuple[List[ScannedTitle], str]] = []
        self.messages: List[str] = []
        self.failures: List[str] = []
        self.finished: List[None] = []
        self.worker.scan_completed.connect(lambda titles, disc_label: self.scanned.append((titles, disc_label)))
        self.worker.message_received.connect(self.messages.append)
        self.worker.operation_failed.connect(self.failures.append)
        self.worker.operation_finished.connect(lambda: self.finished.append(None))

    def test_scan_reads_the_titles_and_ends_its_operation(self):
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.scan("file:/movies/the-movie")
        # The engine never runs the pipeline: the titles reach scan_completed and the operation
        # ends, for the window to hand on to the catalog worker.
        analyze.assert_not_called()
        self.assertEqual(len(self.scanned), 1)
        self.assertEqual([title.name for title in self.scanned[0][0]], ["The Movie"])
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_scan_carries_the_disc_label_the_adapter_reported(self):
        with mock.patch.object(worker_module, "analyze_disc"):
            self.worker.scan("disc:0")
        # The label the engine reported for the disc rides the scan to the window, which hands it
        # to the catalog worker — not a cached drive list's, which can be a previous disc's.
        self.assertEqual(self.scanned[0][1], "DISC LABEL")

    def test_scan_passes_the_minimum_title_length_to_the_adapter(self):
        self.worker.min_title_length = 20
        with mock.patch.object(worker_module, "analyze_disc"):
            self.worker.scan("file:/movies/the-movie")
        self.assertEqual(self.worker._adapter.min_title_length, 20)

    def test_a_failed_scan_reports_the_failure_and_still_finishes(self):
        self.worker._adapter.scan = lambda source, min_title_length=None: (_ for _ in ()).throw(RuntimeError("boom"))
        with mock.patch.object(worker_module, "analyze_disc"):
            self.worker.scan("file:/movies/the-movie")
        self.assertEqual(self.scanned, [])
        self.assertEqual(self.failures, ["boom"])
        self.assertEqual(len(self.finished), 1)


class CatalogAnalyzeTests(unittest.TestCase):
    """The catalog worker's analyze() slot: the window calls it with the titles the engine's scan
    returned, and the analysis lands on analysis_completed with the operation ending after it."""

    def setUp(self):
        QApplication.instance() or QApplication([])
        self.worker = CatalogWorker()
        self.analyses: List[object] = []
        self.messages: List[str] = []
        self.stages: List[str] = []
        self.failures: List[str] = []
        self.finished: List[None] = []
        self.worker.analysis_completed.connect(self.analyses.append)
        self.worker.message_received.connect(self.messages.append)
        self.worker.analysis_progress.connect(self.stages.append)
        self.worker.operation_failed.connect(self.failures.append)
        self.worker.operation_finished.connect(lambda: self.finished.append(None))

    def test_analyze_runs_the_pipeline_and_emits_the_analysis(self):
        # The worker reads the analysis's precision hit and its candidates, so the stand-in
        # carries both (none here — no view precomputes off an analysis with neither).
        sentinel = mock.Mock()
        sentinel.match = mock.Mock(precision=None, candidates=())
        calls = []

        def fake_analyze(source, titles, on_message=None, on_progress=None, style=None,
                         disc_label="", preferences=None, rename_commentary=True, sheet=None):
            calls.append((source, titles))
            if on_progress is not None:
                on_progress("Checking TheDiscDB for this disc…")
            if on_message is not None:
                on_message("analysis: fake summary")
            return sentinel

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.analyze("disc:0", [])

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "disc:0")
        self.assertEqual(self.analyses, [sentinel])
        self.assertEqual(self.stages, ["Checking TheDiscDB for this disc…"])
        self.assertEqual(self.messages, ["analysis: fake summary"])
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_a_pipeline_failure_reports_on_the_message_log_and_still_finishes(self):
        def fake_analyze(source, titles, on_message=None, on_progress=None, style=None,
                         disc_label="", preferences=None, rename_commentary=True, sheet=None):
            raise RuntimeError("boom")

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.analyze("disc:0", [])

        self.assertEqual(self.analyses, [])
        self.assertEqual(self.messages, ["analysis failed: boom"])
        # A catalog failure is not an operation failure: the scan itself succeeded.
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.finished), 1)

    def test_analyze_proposes_for_the_workers_naming_style(self):
        # The main window sets the style from the settings before each job; analyze() carries it
        # into the pipeline.
        self.worker.naming_style = KODI
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.analyze("disc:0", [])
        self.assertEqual(analyze.call_args.kwargs["style"], KODI)

    def test_analyze_carries_the_workers_selection_preferences(self):
        # The main window sets the preferences from the settings before each job; analyze() carries
        # them into the pipeline the way it carries the style.
        preferences = SelectionPreferences(cut_preference="theatrical", play_all_minutes=15)
        self.worker.preferences = preferences
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.analyze("disc:0", [])
        self.assertEqual(analyze.call_args.kwargs["preferences"], preferences)

    def test_analyze_carries_the_workers_commentary_renaming(self):
        # The main window sets the flag from the settings before each job; analyze() carries it into
        # the pipeline the way it carries the style and the preferences.
        self.worker.rename_commentary = False
        with mock.patch.object(worker_module, "analyze_disc") as analyze:
            self.worker.analyze("disc:0", [])
        self.assertEqual(analyze.call_args.kwargs["rename_commentary"], False)

    def test_analyze_gates_the_forced_subs_sheet_on_the_setting(self):
        # The sheet rides analyze only when the setting is on. Off by default the worker never
        # builds it, so the pipeline gets None; turned on, analyze_disc receives a ForcedSheet.
        sentinel = mock.Mock()
        sentinel.match = mock.Mock(precision=None, candidates=())
        with mock.patch.object(worker_module, "analyze_disc", return_value=sentinel) as analyze:
            self.worker.analyze("disc:0", [])
            self.assertIsNone(analyze.call_args.kwargs["sheet"])
            analyze.reset_mock()
            self.worker.use_forced_subs_sheet = True
            self.worker.analyze("disc:0", [])
            self.assertIsInstance(analyze.call_args.kwargs["sheet"], ForcedSheet)

    def test_the_drive_label_rides_into_every_pipeline_run(self):
        # analyze stores the drive-reported label with the scan; the re-match, the search, and the
        # precomputed views all rebuild the facts from it, so every analyze_disc call carries the
        # same label — a disc identified by its label keeps that identity across the session.
        sentinel = mock.Mock()
        sentinel.match = mock.Mock(precision=None, candidates=(), query="")
        labels: List[str] = []

        def fake_analyze(*args, **kwargs):
            labels.append(kwargs.get("disc_label"))
            return sentinel

        with mock.patch.object(worker_module, "analyze_disc", fake_analyze):
            self.worker.analyze("disc:0", [], "MY DISC")
            self.worker.rematch(MatchSelection())
            self.worker.search("")

        self.assertEqual(labels, ["MY DISC", "MY DISC", "MY DISC"])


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
        self.worker = CatalogWorker()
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
        self.worker._last_scan = ("disc:0", [], "")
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
        self.worker._last_scan = ("disc:0", [], "")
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
        self.worker._last_scan = ("disc:0", [], "")
        with mock.patch.object(worker_module, "analyze_disc", return_value=hit):
            self.worker.analyze("disc:0", [])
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
        self.worker._last_scan = ("disc:0", [], "")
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
        self.worker._last_scan = ("disc:0", [], "")
        with mock.patch.object(worker_module, "analyze_disc", return_value=hit):
            self.worker.analyze("disc:0", [])
        self.assertEqual(self.worker._last_query, "The Movie")

        never = mock.Mock()
        never.match = None
        with mock.patch.object(worker_module, "analyze_disc", return_value=never):
            self.worker.analyze("disc:0", [])
        self.assertIsNone(self.worker._last_query)

    def test_a_fresh_analyze_sets_or_clears_the_carried_hit(self):
        # A re-analyze looks the layer up anew: its outcome replaces whatever the old scan carried.
        winner = mock.Mock()
        hit = mock.Mock()
        hit.match = mock.Mock(precision=winner)
        self.worker._last_scan = ("disc:0", [], "")
        with mock.patch.object(worker_module, "analyze_disc", return_value=hit):
            self.worker.analyze("disc:0", [])
        self.assertIs(self.worker._last_precision, winner)

        with mock.patch.object(worker_module, "analyze_disc", return_value=_prior_analysis()):
            self.worker.analyze("disc:0", [])
        self.assertIsNone(self.worker._last_precision)

    def test_rematch_failure_reports_on_the_message_log_and_still_finishes(self):
        self.worker._last_scan = ("disc:0", [], "")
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
        self.worker = CatalogWorker()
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
        self.worker._last_scan = ("disc:0", [], "")
        self.worker._last_analysis = _prior_analysis()
        self.worker._last_precision = winner
        # The search's own analysis carries the hit back on its match, as the pipeline does.
        sentinel = _prior_analysis(precision=winner)
        with mock.patch.object(worker_module, "analyze_disc", return_value=sentinel) as analyze:
            self.worker.search("The Movie")
        # The first call is the search itself; the precomputed TheDiscDB view runs after it.
        args, kwargs = analyze.call_args_list[0]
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
        self.worker._last_scan = ("disc:0", [], "")
        self.worker._last_analysis = _prior_analysis()
        with mock.patch.object(worker_module, "analyze_disc", return_value=_prior_analysis()) as analyze:
            self.worker.search("   ")
        self.assertIsNone(analyze.call_args.kwargs["query"])
        self.assertIsNone(analyze.call_args.kwargs["precision"])

    def test_search_without_a_prior_analysis_searches_from_the_scan_alone(self):
        # A scan whose analysis never landed still searches: a fresh scan id, and the lookup runs
        # again from scratch (None, not an empty layer).
        self.worker._last_scan = ("disc:0", [], "")
        with mock.patch.object(worker_module, "analyze_disc", return_value=_prior_analysis()) as analyze:
            self.worker.search("The Movie")
        self.assertIsNone(analyze.call_args.kwargs["scan_id"])
        self.assertIsNone(analyze.call_args.kwargs["precision"])
        self.assertEqual(len(self.finished), 1)

    def test_a_search_that_finds_a_new_hit_carries_it_into_later_re_matches(self):
        # The title path can find a TheDiscDB hit the scan missed; it must ride `_last_precision`
        # into the re-matches that follow, as the scan's own hit does.
        found = mock.Mock()
        self.worker._last_scan = ("disc:0", [], "")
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
        self.worker._last_scan = ("disc:0", [], "")
        self.worker._last_analysis = _prior_analysis()
        self.worker._last_precision = carried
        with mock.patch.object(worker_module, "analyze_disc", return_value=analysis):
            self.worker.search("The Movie")
        self.assertIs(self.worker._last_precision, carried)
        self.assertEqual(self.messages, [])

    def test_a_search_that_never_landed_keeps_the_carried_query(self):
        # The hit's rule applies to the query too: with no match there is nothing new to carry,
        # and the re-matches that follow still re-search with the query the disc last answered to.
        self.worker._last_scan = ("disc:0", [], "")
        self.worker._last_analysis = _prior_analysis()
        self.worker._last_query = "The Movie"
        analysis = mock.Mock()
        analysis.match = None
        analysis.facts = mock.Mock(scan_id="scan-77")
        with mock.patch.object(worker_module, "analyze_disc", return_value=analysis):
            self.worker.search("The Other")
        self.assertEqual(self.worker._last_query, "The Movie")

    def test_search_failure_reports_on_the_message_log_and_still_finishes(self):
        self.worker._last_scan = ("disc:0", [], "")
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


class WorkerPrecomputeTests(unittest.TestCase):
    """The version precompute: after an analysis lands, the worker quietly computes the versions
    a combo switch can show without the wire — the TheDiscDB pairing when the scan found a hit,
    and every candidate page whose content the cache already holds — emitting each as
    version_ready under the pick that produces it, so switching to it is a read of the UI's memo."""

    def setUp(self):
        QApplication.instance() or QApplication([])
        self.worker = CatalogWorker()
        self.analyses: List[object] = []
        self.views: List[Tuple[object, object]] = []
        self.messages: List[str] = []
        self.finished: List[None] = []
        self.worker.analysis_completed.connect(self.analyses.append)
        self.worker.version_ready.connect(lambda selection, view: self.views.append((selection, view)))
        self.worker.message_received.connect(self.messages.append)
        self.worker.operation_finished.connect(lambda: self.finished.append(None))

    def test_a_scan_hit_precomputes_the_thediscdb_view(self):
        hit = mock.Mock()
        hit.item.title = "The Example Movie"
        analysis = _prior_analysis(precision=hit)
        view = object()
        with mock.patch.object(worker_module, "analyze_disc", side_effect=[analysis, view]) as analyze:
            self.worker._last_scan = ("disc:0", [], "")
            self.worker.analyze("disc:0", [])
        self.assertEqual(self.views, [(MatchSelection(thediscdb=True), view)])
        # The view reuses the scan's hit and id — no TheDiscDB round trip, pairings keyed as they
        # were by the scan.
        kwargs = analyze.call_args.kwargs
        self.assertEqual(kwargs["precision"], (hit,))
        self.assertEqual(kwargs["scan_id"], "scan-77")
        self.assertEqual(kwargs["style"], self.worker.naming_style)

    def test_without_a_hit_there_is_no_thediscdb_view(self):
        analysis = _prior_analysis()
        with mock.patch.object(worker_module, "analyze_disc", return_value=analysis) as analyze:
            self.worker._last_scan = ("disc:0", [], "")
            self.worker.analyze("disc:0", [])
        self.assertEqual(self.views, [])
        self.assertEqual(analyze.call_count, 1)

    def test_only_pages_the_cache_holds_are_precomputed(self):
        # Deduplicated, best-first: a page listed twice is peeked once, and only the page the
        # cache holds gets a view — an uncached page's view computes on its first pick instead.
        candidates = (mock.Mock(film_id=7), mock.Mock(film_id=8), mock.Mock(film_id=7))
        analysis = _prior_analysis(candidates=candidates)
        cache = mock.Mock()
        cache.cached_film.side_effect = lambda film_id: object() if film_id == 8 else None
        view = object()
        with mock.patch.object(worker_module, "analyze_disc", side_effect=[analysis, view]):
            with mock.patch.object(worker_module, "_film_cache", return_value=cache):
                self.worker._last_scan = ("disc:0", [], "")
                self.worker.analyze("disc:0", [])
        self.assertEqual(self.views, [(MatchSelection(page_id=8), view)])
        self.assertEqual([call.args[0] for call in cache.cached_film.call_args_list], [7, 8])

    def test_a_failing_view_is_logged_and_never_sinks_the_analysis(self):
        analysis = _prior_analysis(candidates=(mock.Mock(film_id=7),))
        with mock.patch.object(worker_module, "analyze_disc", return_value=analysis):
            with mock.patch.object(worker_module, "_film_cache", side_effect=RuntimeError("boom")):
                self.worker._last_scan = ("disc:0", [], "")
                self.worker.analyze("disc:0", [])
        self.assertEqual(self.analyses, [analysis])
        self.assertEqual(self.views, [])
        # The failure is a log line, not an operation failure: the analysis stands, and the
        # analyze's own `operation_finished` still ends the operation.
        self.assertEqual(self.messages, ["precomputing versions failed: boom"])

    def test_a_search_precomputes_its_views_too(self):
        # A fresh search brings fresh candidates: their wire-free versions precompute the same
        # way a scan's do, under the hit the search settled on.
        self.worker._last_scan = ("disc:0", [], "")
        self.worker._last_analysis = _prior_analysis()
        hit = mock.Mock()
        hit.item.title = "The Movie"
        found = _prior_analysis(precision=hit)
        view = object()
        with mock.patch.object(worker_module, "analyze_disc", side_effect=[found, view]):
            self.worker.search("The Movie")
        self.assertEqual(self.views, [(MatchSelection(thediscdb=True), view)])


if __name__ == "__main__":
    unittest.main()