"""Tests for the pipeline wiring: analyze_disc over a scan, with the catalog and the precision
layer injected as fakes — no network, no httpx, no engine session.

They cover the shape of the chain (facts → precision → match → classify → name), the honest
degradation when a source cannot be reached (the scan alone still classifies and names), the
work-info naming builds from the film page or the precision item, and the summary line the
message log carries.
"""

import unittest
from typing import List, Optional, Tuple

from discpilot.analysis import DiscAnalysis, analyze_disc
from discpilot.catalog.base import (
    CatalogMiss,
    CatalogUnavailable,
    Disc,
    Feature,
    FilmComparison,
    Release,
    SearchResult,
)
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
from discpilot.classify import BEHIND_THE_SCENES, MAIN_FEATURE
from discpilot.engine.adapter import ScannedTitle, ScannedTrack
from discpilot.matcher import CONF_HIGH, CONF_MEDIUM


# -- scan builders -------------------------------------------------------------------------------


def _scanned_title(number, name, duration_seconds, resolution="1920x1080", source="00800.mpls"):
    """One scanned title with a video track, the shape adapter.scan returns."""
    tracks = []
    if resolution:
        tracks.append(
            ScannedTrack(
                number=1,
                kind="Video",
                name="",
                selected=True,
                tree_info="",
                label="Video",
                type="",
                stream_flags=0,
                resolution=resolution,
            )
        )
    return ScannedTitle(
        number=number,
        name=name,
        duration="",
        size="",
        chapters="",
        source=source,
        output_name="title{:05d}.mkv".format(number),
        selected=True,
        tracks=tracks,
        tree_info="",
        duration_seconds=duration_seconds,
        size_bytes=None,
        chapter_count=None,
    )


def _titles():
    return [_scanned_title(0, "The Movie", 7200), _scanned_title(1, "Making Of", 120)]


# -- catalog and precision fakes ------------------------------------------------------------------


class _FakeCatalog:
    """A scripted CatalogSource: canned search results and pages, or a canned failure."""

    def __init__(self, search_results=(), films=None, search_error=None):
        self._search_results = tuple(search_results)
        self._films = dict(films or {})
        self._search_error = search_error
        self.searches: List[str] = []

    def search(self, query):
        self.searches.append(query)
        if self._search_error is not None:
            raise self._search_error
        return self._search_results

    def get_film(self, film_id):
        if film_id in self._films:
            return self._films[film_id]
        raise CatalogMiss("no page {:d}".format(film_id))


class _FakeDiscDb(TheDiscDbCatalog):
    """A scripted TheDiscDbCatalog: pairs every title of the disc to a canned item, or fails."""

    def __init__(self, item=None, error=None, described=True):
        self._item = item
        self._error = error
        self._described = described
        self.calls: List[Tuple[object, Optional[object]]] = []

    def lookup(self, disc, *, fingerprint=None):
        self.calls.append((disc, fingerprint))
        if self._error is not None:
            raise self._error
        if self._item is None:
            return ()
        rows = tuple(
            DiscDbTitle(
                index=index,
                source_file=title.source_file,
                segment_map=title.segment_map,
                duration_seconds=title.duration_seconds,
                size_bytes=title.size_bytes,
                item_type="movie" if index == 0 else "extra",
                description=title.original_name if self._described else "",
                season=None,
                episode=None,
            )
            for index, title in enumerate(disc.titles)
        )
        disc_entry = DiscDbDisc(name="Disc 1", format="4K", content_hash="abc123", titles=rows)
        release = DiscDbRelease(title=self._item.title, slug="test", year=self._item.year, discs=(disc_entry,))
        pairings = tuple(
            TitlePairing(scan_local_key=row_index, discdb_title=row, matched_by=PAIRED_BY_SIZE)
            for row_index, row in zip((title.scan_local_key for title in disc.titles), rows)
        )
        return (
            TheDiscDbMatch(
                item=self._item,
                release=release,
                disc=disc_entry,
                found_by=FOUND_BY_FINGERPRINT,
                pairings=pairings,
                exact_size_hits=len(pairings),
            ),
        )


def _item(title="Precision Movie", year=2019, tmdb_id="603", imdb_id=""):
    return DiscDbItem(title=title, year=year, item_type="movie", tmdb_id=tmdb_id, imdb_id=imdb_id, tvdb_id="", releases=())


def _film_page(film_id=1, title="Test Movie", year=2020, imdb_id="tt0000001"):
    features = (
        Feature(title="The Film", runtime_seconds=7200),
        Feature(title="Making Of Documentary", runtime_seconds=120, feature_type="Making Of Documentary"),
    )
    disc = Disc(number=1, format="Blu-ray", is_film=True, title="", features=features)
    release = Release(name="Blu-ray ALL America - Test", discs=(disc,))
    return FilmComparison(title=title, year=year, format="Blu-ray", film_id=film_id, imdb_id=imdb_id, releases=(release,))


class AnalyzeDiscTests(unittest.TestCase):
    def _run(self, source="disc:0", titles=None, **kwargs):
        messages: List[str] = []
        analysis = analyze_disc(source, titles if titles is not None else _titles(), on_message=messages.append, **kwargs)
        return analysis, messages

    def test_catalog_hit_classifies_names_and_reports(self):
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="Test Movie", url="", film_id=1, year=2020, disc_format="Blu-ray"),),
            films={1: _film_page()},
        )
        analysis, messages = self._run(catalog=catalog, thediscdb=_FakeDiscDb())

        self.assertIsInstance(analysis, DiscAnalysis)
        self.assertIsNotNone(analysis.match)
        assert analysis.match is not None
        self.assertEqual(analysis.match.film.title, "Test Movie")
        self.assertEqual(analysis.match.confidence, CONF_MEDIUM)
        paired = sum(1 for tm in analysis.match.title_matches if tm.selected is not None)
        self.assertEqual(paired, 2)

        self.assertEqual(analysis.assessments[0].classification, MAIN_FEATURE)
        self.assertEqual(analysis.assessments[1].classification, BEHIND_THE_SCENES)

        # The film page names the work: jellyfin files the year and the page's imdb id on folder
        # and file alike.
        self.assertEqual(analysis.naming.style.key, "jellyfin")
        self.assertEqual(analysis.naming.folder, "Test Movie (2020) [imdbid-tt0000001]")
        main = analysis.naming.proposals[0]
        self.assertEqual(main.display_name, "Test Movie")
        self.assertEqual(main.filename_stem, "Test Movie (2020) [imdbid-tt0000001]")

        # The summary line carries confidence, pairing count and how many of those pairings name a
        # title, the chosen page and release, the category tally and the folder.
        self.assertTrue(messages[-1].startswith("analysis: confidence medium; 2/2 title(s) paired, 2 named;"))
        self.assertIn("page 'Test Movie' (2020)", messages[-1])
        self.assertIn("folder 'Test Movie (2020) [imdbid-tt0000001]'", messages[-1])

    def test_precision_identity_wins_over_a_conflicting_film_page(self):
        # The Street Fighter ISO case: the search placed the disc on a page whose title merely
        # contains the query, while TheDiscDB paired the disc's content exactly to the real work.
        # The precision item is the disc's identity, so naming must follow it.
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="Arena of the Street Fighter", url="", film_id=38295, year=2012, disc_format="Blu-ray"),),
            films={38295: _film_page(film_id=38295, title="Arena of the Street Fighter", year=2012)},
        )
        thediscdb = _FakeDiscDb(item=_item(title="Street Fighter", year=1994, tmdb_id="11667"))
        analysis, messages = self._run(catalog=catalog, thediscdb=thediscdb)

        assert analysis.match is not None
        self.assertEqual(analysis.match.film.title, "Arena of the Street Fighter")
        self.assertIsNotNone(analysis.match.precision)
        self.assertEqual(analysis.naming.folder, "Street Fighter (1994) [tmdbid-11667]")
        self.assertEqual(analysis.naming.proposals[0].display_name, "Street Fighter")

    def test_catalog_unavailable_degrades_to_the_scan_alone(self):
        catalog = _FakeCatalog(search_error=CatalogUnavailable("site down"))
        analysis, messages = self._run(catalog=catalog, thediscdb=_FakeDiscDb())

        self.assertIsNone(analysis.match)
        # The scan alone still classifies: the 2-hour title is the main feature by duration.
        self.assertEqual(analysis.assessments[0].classification, MAIN_FEATURE)
        # And names from the scan: no work info, so the main feature's own name.
        self.assertEqual(analysis.naming.folder, "The Movie")
        self.assertTrue(any("catalog match failed" in message for message in messages))
        self.assertIn("no match (catalog unreachable)", messages[-1])

    def test_precision_only_lifts_the_disc_and_names_the_work(self):
        catalog = _FakeCatalog()  # a miss: the catalog has no page for the disc
        item = _item()
        thediscdb = _FakeDiscDb(item=item)
        analysis, messages = self._run(source="file:/movies/some-folder", catalog=catalog, thediscdb=thediscdb)

        assert analysis.match is not None
        self.assertIsNone(analysis.match.film)
        self.assertIsNotNone(analysis.match.precision)
        # Every title paired exactly: the precision layer lifts the disc to high confidence.
        self.assertEqual(analysis.match.confidence, CONF_HIGH)
        # The precision item names the work, with its TMDb id.
        self.assertEqual(analysis.naming.folder, "Precision Movie (2019) [tmdbid-603]")
        # A "file:" source with no fingerprintable layout falls back to the size probe, reported.
        self.assertTrue(any("no fingerprintable layout" in message for message in messages))
        self.assertEqual(len(thediscdb.calls), 1)
        self.assertIsNone(thediscdb.calls[0][1])

    def test_pairings_that_name_no_title_count_as_paired_but_not_named(self):
        # TheDiscDB pairs rows that carry no description: the disc is identified title for title,
        # but those rows are clutter as far as naming goes, so the summary must not read as though
        # every title came back with a name.
        catalog = _FakeCatalog()
        thediscdb = _FakeDiscDb(item=_item(), described=False)
        analysis, messages = self._run(source="file:/movies/some-folder", catalog=catalog, thediscdb=thediscdb)

        assert analysis.match is not None
        self.assertEqual(analysis.match.confidence, CONF_HIGH)
        self.assertTrue(messages[-1].startswith("analysis: confidence high; 2/2 title(s) paired, 0 named;"))

    def test_thediscdb_failure_does_not_sink_the_analysis(self):
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="Test Movie", url="", film_id=1, year=2020, disc_format="Blu-ray"),),
            films={1: _film_page()},
        )
        thediscdb = _FakeDiscDb(error=CatalogUnavailable("service down"))
        analysis, messages = self._run(catalog=catalog, thediscdb=thediscdb)

        self.assertTrue(any("TheDiscDB lookup failed" in message for message in messages))
        self.assertIsNotNone(analysis.match)
        assert analysis.match is not None
        self.assertEqual(analysis.match.precision, None)
        self.assertEqual(analysis.assessments[0].classification, MAIN_FEATURE)

    def test_disc_source_looks_thediscdb_up_without_a_fingerprint(self):
        thediscdb = _FakeDiscDb()
        self._run(source="disc:0", catalog=_FakeCatalog(), thediscdb=thediscdb)
        self.assertEqual(len(thediscdb.calls), 1)
        self.assertIsNone(thediscdb.calls[0][1])


if __name__ == "__main__":
    unittest.main()