"""Selection wiring tests: the Movie row's page combo — the combined-match entry leading, then the
TheDiscDB entry and the candidate pages — appears only when there is a choice to compare, stands at
the pick that produced the analysis, and a pick reads the memoized version when the app has already
computed it, running the pipeline through the worker (`rematch_requested`) only for a version never
computed; the row's Search button (and Enter in the Movie field) takes the field's text to the
catalog as a fresh search (`search_requested`). The chain tests run the real analyze_disc against
local fakes to see the whole pick-to-re-render path at once."""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import List, Optional, Tuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from builders import make_disc, make_title
from discpilot.analysis import DiscAnalysis, analyze_disc
from discpilot.catalog.base import CatalogMiss, Disc, Feature, FilmComparison, Release, SearchResult
from discpilot.catalog.thediscdb import (
    FOUND_BY_FINGERPRINT,
    PAIRED_BY_SIZE,
    DiscDbDisc,
    DiscDbItem,
    DiscDbRelease,
    DiscDbTitle,
    TheDiscDbCatalog,
    TheDiscDbMatch,
    TitlePairing,
)
from discpilot.classify import KEEP, MAIN_FEATURE, TitleAssessment
from discpilot.discinfo import DiscFacts
from discpilot.engine.adapter import ScannedTitle
from discpilot.matcher import CONF_MEDIUM, CONF_HIGH, CONF_NONE, SOURCE_THEDISCDB, DiscMatch, MatchSelection
from discpilot.naming import JELLYFIN, WorkInfo, propose_names
from discpilot.ui.main_window import _COMBINED_ITEM, _THEDISCDB_ITEM, MainWindow

_SCANNED = [
    ScannedTitle(
        number=0,
        name="The Movie",
        duration="1:30:00",
        size="20 GB",
        chapters="8",
        source="00502.mpls",
        output_name="The Movie.mkv",
        selected=True,
        tracks=[],
        tree_info="Title 0: The Movie",
    ),
    ScannedTitle(
        number=1,
        name="Raw trailer title",
        duration="0:02:00",
        size="300 MB",
        chapters="2",
        source="00501.mpls",
        output_name="Raw trailer title.mkv",
        selected=True,
        tracks=[],
        tree_info="Title 1: Raw trailer title",
    ),
]

_WORK = WorkInfo(title="The Example Movie", year=1999, external_id="123", external_source="tmdb")


def _candidates(*film_ids):
    return tuple(
        SearchResult(title="Page {:d}".format(fid), url="", film_id=fid, year=1999, disc_format="Blu-ray")
        for fid in film_ids
    )


def _film(film_id, *release_names):
    disc = Disc(number=1, format="Blu-ray", is_film=True, title="", features=())
    return FilmComparison(
        title="The Example Movie",
        year=1999,
        format="Blu-ray",
        film_id=film_id,
        releases=tuple(Release(name=name, discs=(disc,)) for name in release_names),
    )


def _precision_match():
    """A carried TheDiscDbMatch: the wiring reads only its item's title and year."""
    item = DiscDbItem(
        title="The Example Movie", year=1999, item_type="movie", tmdb_id="123", imdb_id="", tvdb_id="", releases=()
    )
    release = DiscDbRelease(title="The Example Movie", slug="the-example-movie", year=1999, discs=())
    disc = DiscDbDisc(name="Disc 1", format="4K", content_hash="AB12", titles=())
    return TheDiscDbMatch(
        item=item,
        release=release,
        disc=disc,
        found_by=FOUND_BY_FINGERPRINT,
        pairings=(),
        exact_size_hits=0,
        paired_bytes=0,
    )


def _timed_titles():
    """The scanned titles with the runtimes the pairing needs: the feature at 5400s, the trailer at 120."""
    return [replace(_SCANNED[0], duration_seconds=5400), replace(_SCANNED[1], duration_seconds=120)]


def _release_with_feature(name, feature_title):
    """A release whose one feature carries a distinct title, so a pairing's origin is visible."""
    feature = Feature(title=feature_title, runtime_seconds=5400)
    disc = Disc(number=1, format="Blu-ray", is_film=True, title="", features=(feature,))
    return Release(name=name, discs=(disc,))


def _chain_film():
    """The chain's one page: two releases, each listing one distinctively titled feature."""
    return FilmComparison(
        title="The Example Movie",
        year=1999,
        format="Blu-ray",
        film_id=8,
        releases=(
            _release_with_feature("Blu-ray ALL America - Test", "The Feature"),
            _release_with_feature("Blu-ray ALL Germany - Test", "Der Feature"),
        ),
    )


class _ChainCatalog:
    """A one-page catalog: the search finds film 8 and get_film serves it; nothing else exists."""

    def __init__(self, film):
        self._film = film

    def search(self, query):
        return (SearchResult(title="The Example Movie (1999)", url="", film_id=8, year=1999, disc_format="Blu-ray"),)

    def get_film(self, film_id):
        if film_id != self._film.film_id:
            raise CatalogMiss("no page {:d}".format(film_id))
        return self._film


class _ChainDiscDb(TheDiscDbCatalog):
    """A TheDiscDB stand-in: serves one canned winner, or nothing."""

    def __init__(self, winner: Optional[TheDiscDbMatch] = None):
        self._winner = winner

    def lookup(self, disc: DiscFacts, *, fingerprint=None, title_query=None) -> Tuple[TheDiscDbMatch, ...]:
        return (self._winner,) if self._winner is not None else ()


def _precision_winner():
    """A TheDiscDB hit on the chain scan: both titles paired exactly to the disc's rows."""
    rows = (
        DiscDbTitle(
            index=0, source_file="00502.mpls", segment_map="", duration_seconds=5400, size_bytes=20_000_000_000,
            item_type="movie", description="The Example Movie", season=None, episode=None,
        ),
        DiscDbTitle(
            index=1, source_file="00501.mpls", segment_map="", duration_seconds=120, size_bytes=300_000_000,
            item_type="extra", description="", season=None, episode=None,
        ),
    )
    item = DiscDbItem(
        title="The Example Movie", year=1999, item_type="movie", tmdb_id="123", imdb_id="", tvdb_id="", releases=()
    )
    release = DiscDbRelease(title="The Example Movie", slug="the-example-movie", year=1999, discs=())
    disc = DiscDbDisc(name="Disc 1", format="4K", content_hash="AB12", titles=rows)
    pairings = tuple(
        TitlePairing(scan_local_key="chain:{:d}".format(index), discdb_title=row, matched_by=PAIRED_BY_SIZE)
        for index, row in enumerate(rows)
    )
    return TheDiscDbMatch(
        item=item,
        release=release,
        disc=disc,
        found_by=FOUND_BY_FINGERPRINT,
        pairings=pairings,
        exact_size_hits=2,
        paired_bytes=0,
    )


def _analysis(match=None):
    facts = make_disc(
        [make_title(0, "Raw movie title", duration=5400), make_title(1, "Raw trailer title", duration=120)],
        label="The Example Movie",
    )
    assessments = (
        TitleAssessment(scan_local_key="scan-1:0", classification=MAIN_FEATURE, selection_recommendation=KEEP),
        TitleAssessment(scan_local_key="scan-1:1", classification="trailers", selection_recommendation=KEEP),
    )
    naming = propose_names(facts, assessments, JELLYFIN, work=_WORK)
    return DiscAnalysis(facts=facts, match=match, assessments=assessments, naming=naming, work=_WORK)


class _WindowHarness(unittest.TestCase):
    """A MainWindow whose worker round trip stays out of the tests: the pick is observed on the
    signal, and the worker's own rematch coverage lives in test_worker_analyze.py."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_path = Path(self._tmp.name) / "settings.json"
        self.window = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, self.window)
        self.window.show()
        self.window.rematch_requested.disconnect()
        self.picked: List[MatchSelection] = []
        self.window.rematch_requested.connect(self.picked.append)

    @staticmethod
    def _close(window):
        window._thread.quit()
        window._thread.wait(2000)
        # A pick or a search may have started the catalog thread; its loop ends with the engine's.
        window._catalog_thread.quit()
        window._catalog_thread.wait(2000)
        window._allow_close = True
        window.close()


class SelectionComboTests(_WindowHarness):
    def _open_analyzed(self, match):
        self.window._show_titles(_SCANNED)
        self.window._show_analysis(_analysis(match))
        self.app.processEvents()

    # -- when the combos appear -------------------------------------------------------------------

    def test_without_a_match_the_combos_stay_hidden(self):
        self._open_analyzed(None)
        self.assertFalse(self.window.page_combo.isVisible())
        self.assertFalse(self.window.release_combo.isVisible())

    def test_a_single_candidate_still_offers_the_page_against_the_combined_match(self):
        # Even one DVDCompare page is worth a pick: the user compares the combined match against
        # the page's raw result. The single release leaves nothing to choose in the release combo.
        match = DiscMatch(
            query="q",
            candidates=_candidates(7),
            film=_film(7, "Blu-ray ALL America - Test"),
            release=None,
            disc=None,
            title_matches=(),
            confidence=CONF_MEDIUM,
            evidence=(),
        )
        self._open_analyzed(match)
        self.assertTrue(self.window.page_combo.isVisible())
        self.assertEqual(self.window.page_combo.count(), 2)
        self.assertEqual(self.window.page_combo.itemData(0), _COMBINED_ITEM)
        self.assertEqual(self.window.page_combo.itemData(1), 7)
        self.assertFalse(self.window.release_combo.isVisible())

    def test_several_candidates_and_releases_fill_both_combos(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        match = DiscMatch(
            query="q",
            candidates=_candidates(7, 8),
            film=film,
            release=film.releases[0],
            disc=None,
            title_matches=(),
            confidence=CONF_MEDIUM,
            evidence=(),
        )
        self._open_analyzed(match)
        self.assertTrue(self.window.page_combo.isVisible())
        # The combined entry leads, then the two candidate pages.
        self.assertEqual(self.window.page_combo.count(), 3)
        self.assertEqual(self.window.page_combo.itemData(0), _COMBINED_ITEM)
        self.assertTrue(self.window.release_combo.isVisible())
        self.assertEqual(self.window.release_combo.count(), 2)

    def test_without_a_pick_the_page_combo_stands_at_the_combined_entry(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        match = DiscMatch(
            query="q",
            candidates=_candidates(7, 8),
            film=film,
            release=film.releases[1],
            disc=None,
            title_matches=(),
            confidence=CONF_MEDIUM,
            evidence=(),
        )
        self._open_analyzed(match)
        self.assertEqual(self.window.page_combo.currentData(), _COMBINED_ITEM)
        # The release combo stands at the release the analysis settled on.
        self.assertEqual(self.window.release_combo.currentText(), "Blu-ray ALL Germany - Test")

    def test_a_page_pick_stands_at_its_page(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        match = DiscMatch(
            query="q",
            candidates=_candidates(7, 8),
            film=film,
            release=film.releases[0],
            disc=None,
            title_matches=(),
            confidence=CONF_MEDIUM,
            evidence=(),
        )
        # The analysis was produced by the running page pick: `_running` tags it so it memoizes
        # and renders under that pick.
        self.window._pick = MatchSelection(page_id=8)
        self.window._running = MatchSelection(page_id=8)
        self._open_analyzed(match)
        self.assertEqual(self.window.page_combo.currentData(), 8)

    def test_a_new_scan_clears_the_combos(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(7, 8),
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.window._clear_selection_combos()
        self.assertEqual(self.window.page_combo.count(), 0)
        self.assertFalse(self.window.page_combo.isVisible())
        self.assertFalse(self.window.release_combo.isVisible())

    # -- picking re-matches ------------------------------------------------------------------------

    def test_picking_another_page_re_matches_against_it(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(7, 8),
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.window.page_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])

    def test_picking_the_combined_entry_reads_the_memoized_default_matching(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(7, 8),
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        # The combined entry is the analysis already on screen: picking away to a page runs that
        # page's match, and picking combined back is a read of the memo — no second round trip,
        # nothing queued.
        self.window.page_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])
        self.window.page_combo.setCurrentIndex(0)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])
        self.assertEqual(self.window.page_combo.currentData(), _COMBINED_ITEM)
        self.assertIsNone(self.window._pending_rematch)

    def test_a_release_pick_under_the_combined_entry_biases_the_combined_match(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(7, 8),
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.window.release_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(release="Blu-ray ALL Germany - Test")])

    def test_a_release_pick_under_a_pinned_page_keeps_the_page(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        self.window._pick = MatchSelection(page_id=8)
        self.window._running = MatchSelection(page_id=8)
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(7, 8),
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.window.release_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(page_id=8, release="Blu-ray ALL Germany - Test")])

    def test_pressings_sharing_a_release_name_carry_their_year_and_pick_exactly(self):
        # A page listing a 2013 and a 2022 pressing under one name: the identical labels carry
        # their years to tell them apart, and the pick carries the year so the re-match pairs
        # against that pressing and not the first of the name.
        disc = Disc(number=1, format="Blu-ray", is_film=True, title="", features=())
        film = FilmComparison(
            title="The Example Movie",
            year=1999,
            format="Blu-ray",
            film_id=8,
            releases=(
                Release(name="Blu-ray ALL America - Test", year=2013, discs=(disc,)),
                Release(name="Blu-ray ALL America - Test", year=2022, discs=(disc,)),
            ),
        )
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(7, 8),
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.assertEqual(
            [self.window.release_combo.itemText(index) for index in (0, 1)],
            ["Blu-ray ALL America - Test (2013)", "Blu-ray ALL America - Test (2022)"],
        )
        self.window.release_combo.setCurrentIndex(1)
        self.assertEqual(
            self.picked, [MatchSelection(release="Blu-ray ALL America - Test", release_year=2022)]
        )

    def test_the_combo_stands_at_the_pressing_the_analysis_settled_on(self):
        # A re-match on the 2022 pressing pairs against it; the combo stands at 2022, not at the
        # first of the shared name — a name-only landing made the later pressing look unselectable.
        disc = Disc(number=1, format="Blu-ray", is_film=True, title="", features=())
        film = FilmComparison(
            title="The Example Movie",
            year=1999,
            format="Blu-ray",
            film_id=8,
            releases=(
                Release(name="Blu-ray ALL America - Test", year=2013, discs=(disc,)),
                Release(name="Blu-ray ALL America - Test", year=2022, discs=(disc,)),
            ),
        )
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(8),
                film=film,
                release=film.releases[1],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.assertEqual(self.window.release_combo.currentIndex(), 1)
        self.assertEqual(self.window.release_combo.currentText(), "Blu-ray ALL America - Test (2022)")

    # -- the disc combo ----------------------------------------------------------------------------

    def test_the_disc_combo_appears_for_a_multi_disc_release_and_stands_at_the_matched_disc(self):
        # A release holding more than one disc: the combo names each with its format and stands at
        # the disc the analysis paired against — which disc you're looking at, visible.
        disc_1 = Disc(number=1, format="4K", is_film=True, title="", features=())
        disc_2 = Disc(number=2, format="Blu-ray", is_film=False, title="", features=())
        film = FilmComparison(
            title="The Example Movie",
            year=1999,
            format="Blu-ray",
            film_id=8,
            releases=(Release(name="Blu-ray ALL America - Test", year=2022, discs=(disc_1, disc_2)),),
        )
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(8),
                film=film,
                release=film.releases[0],
                disc=disc_2,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.assertTrue(self.window.disc_combo.isVisible())
        self.assertEqual(
            [self.window.disc_combo.itemText(index) for index in (0, 1)],
            ["Disc 1 — 4K", "Disc 2 — Blu-ray"],
        )
        self.assertEqual(self.window.disc_combo.currentIndex(), 1)

    def test_the_disc_combo_stays_hidden_for_a_single_disc_release(self):
        # One disc has nothing to switch to, and the evidence already names it.
        film = _film(8, "Blu-ray ALL America - Test")
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(8),
                film=film,
                release=film.releases[0],
                disc=film.releases[0].discs[0],
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.assertFalse(self.window.disc_combo.isVisible())

    def test_picking_a_disc_pins_its_page_release_and_year_and_isolates_to_it(self):
        disc_1 = Disc(number=1, format="4K", is_film=True, title="", features=())
        disc_2 = Disc(number=2, format="Blu-ray", is_film=False, title="", features=())
        film = FilmComparison(
            title="The Example Movie",
            year=1999,
            format="Blu-ray",
            film_id=8,
            releases=(Release(name="Blu-ray ALL America - Test", year=2022, discs=(disc_1, disc_2)),),
        )
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(8),
                film=film,
                release=film.releases[0],
                disc=disc_1,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.window.disc_combo.setCurrentIndex(1)
        self.assertEqual(
            self.picked,
            [MatchSelection(page_id=8, release="Blu-ray ALL America - Test", release_year=2022, disc=2)],
        )

    # -- the TheDiscDB entry -------------------------------------------------------------------------

    def test_the_thediscdb_entry_follows_the_combined_entry_when_precision_hit(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        match = DiscMatch(
            query="q",
            candidates=_candidates(7, 8),
            film=film,
            release=film.releases[0],
            disc=None,
            title_matches=(),
            confidence=CONF_MEDIUM,
            evidence=(),
            precision=_precision_match(),
        )
        self._open_analyzed(match)
        self.assertEqual(self.window.page_combo.count(), 4)
        self.assertEqual(self.window.page_combo.itemData(0), _COMBINED_ITEM)
        self.assertEqual(self.window.page_combo.itemData(1), _THEDISCDB_ITEM)
        self.assertIn("TheDiscDB:", self.window.page_combo.itemText(1))
        # Without a pick the combo stands at the combined entry, not at the TheDiscDB entry.
        self.assertEqual(self.window.page_combo.currentData(), _COMBINED_ITEM)

    def test_a_thediscdb_only_match_stands_at_the_thediscdb_entry(self):
        match = DiscMatch(
            query="q",
            candidates=_candidates(7, 8),
            film=None,
            release=None,
            disc=None,
            title_matches=(),
            confidence=CONF_HIGH,
            evidence=(),
            precision=_precision_match(),
        )
        self.window._pick = MatchSelection(thediscdb=True)
        self.window._running = MatchSelection(thediscdb=True)
        self._open_analyzed(match)
        self.assertTrue(self.window.page_combo.isVisible())
        self.assertEqual(self.window.page_combo.currentData(), _THEDISCDB_ITEM)

    def test_picking_the_thediscdb_entry_re_matches_on_the_pairing(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=_candidates(7, 8),
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
                precision=_precision_match(),
            )
        )
        self.window.page_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(thediscdb=True)])

    def test_the_thediscdb_entry_survives_a_pinned_page_analysis(self):
        # A pinned-page result carries no precision of its own, but the scan's TheDiscDB hit is the
        # disc's: the dropdown keeps offering it under the pin and when the combined entry returns.
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        pinned = DiscMatch(
            query="q",
            candidates=_candidates(8),
            film=film,
            release=film.releases[0],
            disc=None,
            title_matches=(),
            confidence=CONF_HIGH,
            evidence=(),
        )
        combined = replace(pinned, precision=_precision_match())
        self._open_analyzed(combined)
        self.assertEqual(self.window.page_combo.itemData(1), _THEDISCDB_ITEM)
        self._open_analyzed(pinned)
        self.assertTrue(self.window.page_combo.isVisible())
        self.assertEqual(self.window.page_combo.itemData(1), _THEDISCDB_ITEM)
        self._open_analyzed(combined)
        self.assertEqual(self.window.page_combo.itemData(1), _THEDISCDB_ITEM)

    def test_a_fresh_scan_drops_the_carried_thediscdb_hit(self):
        # The hit attaches to one scan: the next scan looks the layer up anew, so the entry may not
        # outlive its scan.
        self.window._precision = _precision_match()
        self.window.source_selector._set_source("file:/movies/the-example-movie")
        self.window.scan_requested.disconnect()  # no real engine scan: the reset is what's under test
        self.window._scan()
        self.assertIsNone(self.window._precision)

    # -- the labels -----------------------------------------------------------------------------------

    def test_the_page_labels_do_not_double_the_year(self):
        # DVDCompare search titles already carry their year (and often their format), so the label
        # is the title as-is: appending either would show it twice.
        candidates = (
            SearchResult(title="Some Movie (1999)", url="", film_id=7, year=1999, disc_format=None),
            SearchResult(title="Another Movie (1999)", url="", film_id=8, year=1999, disc_format=None),
        )
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        self._open_analyzed(
            DiscMatch(
                query="q",
                candidates=candidates,
                film=film,
                release=film.releases[0],
                disc=None,
                title_matches=(),
                confidence=CONF_MEDIUM,
                evidence=(),
            )
        )
        self.assertEqual(self.window.page_combo.itemText(0), "Combined match")
        self.assertEqual(self.window.page_combo.itemText(1), "Some Movie (1999)")
        self.assertEqual(self.window.page_combo.itemText(2), "Another Movie (1999)")


class VersionMemoTests(_WindowHarness):
    """The memo of computed versions: a switch to a version the app has already computed is a read —
    idle or mid-operation. Only a version never computed yet runs the pipeline: on the catalog
    worker, beside a rip; queued behind it only when another catalog job holds the worker."""

    def _open_combined(self):
        film = _film(8, "Blu-ray ALL America - Test", "Blu-ray ALL Germany - Test")
        match = DiscMatch(
            query="q",
            candidates=_candidates(7, 8),
            film=film,
            release=film.releases[0],
            disc=None,
            title_matches=(),
            confidence=CONF_MEDIUM,
            evidence=(),
        )
        self.window._show_titles(_SCANNED)
        analysis = _analysis(match)
        self.window._show_analysis(analysis)
        self.app.processEvents()
        return analysis

    def test_a_computed_version_comes_back_from_the_memo_without_the_worker(self):
        first = self._open_combined()
        film7 = _film(7, "Blu-ray ALL America - Test")
        pinned = DiscMatch(
            query="q",
            candidates=_candidates(7, 8),
            film=film7,
            release=film7.releases[0],
            disc=None,
            title_matches=(),
            confidence=CONF_HIGH,
            evidence=(),
        )
        second = _analysis(pinned)
        # Page 7 has never been computed: the pick runs the pipeline on the worker…
        self.window.page_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])
        # …whose analysis lands under the running pick…
        self.window._show_analysis(second)
        self.assertIs(self.window._analysis, second)
        # …and switching back to the combined match is a read of the memo, not another round trip.
        self.window.page_combo.setCurrentIndex(0)
        self.assertIs(self.window._analysis, first)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])
        # Forward again: still a read.
        self.window.page_combo.setCurrentIndex(1)
        self.assertIs(self.window._analysis, second)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])

    def test_a_memoized_version_applies_at_once_while_an_operation_runs(self):
        self._open_combined()
        # A precomputed version memoizes without showing: the screen stands at the combined match.
        view = _analysis()
        self.window._memoize_version(MatchSelection(thediscdb=True), view)
        # A page pick starts the operation, and the window runs busy…
        self.window.page_combo.setCurrentIndex(1)
        self.assertTrue(self.window._busy)
        # …while a pick for the memoized version is a read at once: no emit, nothing queued.
        self.window._select_version(MatchSelection(thediscdb=True))
        self.assertIs(self.window._analysis, view)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])
        self.assertIsNone(self.window._pending_rematch)

    def test_a_version_never_computed_runs_beside_a_rip(self):
        self._open_combined()
        # An engine operation — a rip — never holds a pick: the catalog worker runs beside it.
        self.window._engine_job = True
        self.window._set_busy(True)
        self.window.page_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])
        self.assertTrue(self.window._catalog_job)
        self.assertIsNone(self.window._pending_rematch)

    def test_a_version_never_computed_queues_behind_a_catalog_job_with_a_notice(self):
        self._open_combined()
        self.window._catalog_job = True
        self.window._set_busy(True)
        self.window.page_combo.setCurrentIndex(1)
        # Another catalog job holds the worker: the never-computed page queues, with a word in
        # the log so the wait reads.
        self.assertEqual(self.picked, [])
        self.assertEqual(self.window._pending_rematch, MatchSelection(page_id=7))
        self.assertIn("waits for the running operation", self.window.log_view.toPlainText())
        # The queued pick fires when the running job finishes.
        self.window._catalog_finished()
        self.assertEqual(self.picked, [MatchSelection(page_id=7)])

    def test_a_fresh_search_drops_the_memoized_versions(self):
        # The memoized versions belonged to the old candidates and drop with them.
        self._open_combined()
        self.assertTrue(self.window._analyses)
        self.window.search_requested.disconnect()  # no real search: the memo reset is what's under test
        self.window.movie_edit.setText("The Other Movie")
        self.window._search()
        self.assertEqual(self.window._analyses, {})

    def test_a_fresh_scan_drops_the_memoized_versions(self):
        self._open_combined()
        self.assertTrue(self.window._analyses)
        self.window.source_selector._set_source("file:/movies/the-example-movie")
        self.window.scan_requested.disconnect()  # no real engine scan: the reset is what's under test
        self.window._scan()
        self.assertEqual(self.window._analyses, {})


class SearchButtonTests(_WindowHarness):
    """The Movie row's manual search: the Search button (and Enter in the Movie field) takes the
    field's text to the catalog as a fresh search — `search_requested` carries it, the page pick
    resets to the combined entry, and a search that finds no work keeps its query in the field for
    a corrected retry. The worker's own search coverage lives in test_worker_analyze.py."""

    def setUp(self):
        super().setUp()
        self.searches: List[str] = []
        self.window.search_requested.disconnect()
        self.window.search_requested.connect(self.searches.append)

    def test_the_search_button_stays_disabled_until_a_scan_lands(self):
        self.assertFalse(self.window.search_button.isEnabled())

    def test_the_search_button_carries_the_field_text(self):
        self.window._show_titles(_SCANNED)
        self.window.movie_edit.setText("The Other Movie")
        self.window.search_button.click()
        self.assertEqual(self.searches, ["The Other Movie"])

    def test_enter_in_the_movie_field_searches(self):
        self.window._show_titles(_SCANNED)
        self.window.movie_edit.setText("The Other Movie")
        self.window.movie_edit.returnPressed.emit()
        self.assertEqual(self.searches, ["The Other Movie"])

    def test_an_empty_field_searches_with_no_query(self):
        # The default matching's query derives from the disc's label; the worker decides that.
        self.window._show_titles(_SCANNED)
        self.window.movie_edit.setText("")
        self.window.search_button.click()
        self.assertEqual(self.searches, [""])

    def test_a_search_resets_the_page_pick_to_the_combined_entry(self):
        film = _film(8, "Blu-ray ALL America - Test")
        self.window._show_titles(_SCANNED)
        self.window._show_analysis(
            _analysis(
                DiscMatch(
                    query="q",
                    candidates=_candidates(7, 8),
                    film=film,
                    release=film.releases[0],
                    disc=None,
                    title_matches=(),
                    confidence=CONF_MEDIUM,
                    evidence=(),
                )
            )
        )
        # A pick from the previous search's list stands; the fresh search brings fresh candidates.
        self.window.page_combo.setCurrentIndex(2)
        self.assertIsNotNone(self.window._pick)
        self.window._set_busy(False)
        self.window.movie_edit.setText("The Other Movie")
        self.window.search_button.click()
        self.assertIsNone(self.window._pick)
        self.assertEqual(self.searches, ["The Other Movie"])

    def test_a_search_that_finds_no_work_keeps_its_query_in_the_field(self):
        none_match = DiscMatch(
            query="The Other Movie",
            candidates=(),
            film=None,
            release=None,
            disc=None,
            title_matches=(),
            confidence=CONF_NONE,
            evidence=(),
        )
        self.window._show_titles(_SCANNED)
        self.window.movie_edit.setText("The Other Movie")
        self.window.search_button.click()
        self.window._show_analysis(replace(_analysis(none_match), work=None))
        self.assertEqual(self.window.movie_edit.text(), "The Other Movie")
        self.assertEqual(self.window._search_query, "The Other Movie")

    def test_a_matched_search_seeds_the_field_with_the_work_title(self):
        self.window._show_titles(_SCANNED)
        self.window.movie_edit.setText("The Other Movie")
        self.window.search_button.click()
        self.window._show_analysis(_analysis())
        self.assertEqual(self.window.movie_edit.text(), "The Example Movie")
        self.assertIsNone(self.window._search_query)


class ReleaseChainTests(_WindowHarness):
    """The whole chain a release pick runs — the pick reaches the matcher, the re-run matches with
    that release preferred, and the window re-renders under it — through the real analyze_disc
    against local fakes, which the per-stage unit tests cannot see."""

    AMERICAN = "Blu-ray ALL America - Test"
    GERMAN = "Blu-ray ALL Germany - Test"

    def _first_analysis(self, catalog, thediscdb, messages):
        self.window._show_titles(_timed_titles())
        analysis = analyze_disc(
            "disc:0", _timed_titles(), catalog=catalog, thediscdb=thediscdb, scan_id="chain",
            on_message=messages.append,
        )
        self.window._show_analysis(analysis)
        self.app.processEvents()
        return analysis

    def _re_match(self, catalog, thediscdb, first, selection, messages, precision=()):
        assert first.match is not None
        analysis = analyze_disc(
            "disc:0", _timed_titles(), catalog=catalog, thediscdb=thediscdb, selection=selection,
            candidates=first.match.candidates, precision=precision, scan_id="chain",
            on_message=messages.append,
        )
        self.window._show_analysis(analysis)
        self.app.processEvents()
        return analysis

    def test_a_release_pick_re_renders_under_the_chosen_release(self):
        catalog = _ChainCatalog(_chain_film())
        messages: List[str] = []
        first = self._first_analysis(catalog, _ChainDiscDb(), messages)
        assert first.match is not None
        self.assertEqual(first.match.release.name, self.AMERICAN)
        self.assertEqual(self.window.release_combo.currentText(), self.AMERICAN)

        self.window.release_combo.setCurrentIndex(1)
        self.assertEqual(self.picked, [MatchSelection(release=self.GERMAN)])

        second = self._re_match(catalog, _ChainDiscDb(), first, self.picked[0], messages)
        assert second.match is not None
        # The bias lands: the re-run funnel prefers the chosen release, pairs against its listing,
        # and the window stands under it.
        self.assertEqual(second.match.release.name, self.GERMAN)
        self.assertEqual(self.window.release_combo.currentText(), self.GERMAN)
        self.assertEqual(second.match.title_matches[0].selected.label, "Der Feature")
        self.assertIn("release '{:s}'".format(self.GERMAN), messages[-1])
        # The status line carries the pick too, so the re-match reads as honored without the log.
        self.assertIn("release '{:s}'".format(self.GERMAN), self.window.status_label.text())

    def test_a_precision_hit_keeps_the_names_alike_whatever_the_release(self):
        # What a TheDiscDB-hit disc shows when its release changes under the combined entry: the
        # bias lands — the re-run funnel prefers the chosen release, and the summary and the combo
        # carry it — but the precision pairings replace every title's selected match, so the names
        # and the match info stand as the precision layer's. The release change is visible in the
        # log, the combo's position and the status line, not in the names.
        winner = _precision_winner()
        catalog = _ChainCatalog(_chain_film())
        messages: List[str] = []
        first = self._first_analysis(catalog, _ChainDiscDb(winner), messages)

        self.window.release_combo.setCurrentIndex(1)
        second = self._re_match(catalog, _ChainDiscDb(winner), first, self.picked[0], messages, precision=(winner,))
        assert first.match is not None and second.match is not None
        self.assertEqual(second.match.release.name, self.GERMAN)
        self.assertEqual(self.window.release_combo.currentText(), self.GERMAN)
        self.assertEqual(
            [proposal.display_name for proposal in second.naming.proposals],
            [proposal.display_name for proposal in first.naming.proposals],
        )
        self.assertEqual(second.match.title_matches[0].selected.source, SOURCE_THEDISCDB)
        # The names stand, but the pick still shows: the status line carries the chosen release.
        self.assertIn("release '{:s}'".format(self.GERMAN), self.window.status_label.text())


if __name__ == "__main__":
    unittest.main()