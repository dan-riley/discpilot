"""Tests for the pipeline wiring: analyze_disc over a scan, with the catalog and the precision
layer injected as fakes — no network, no httpx, no engine session.

They cover the shape of the chain (facts → precision → match → classify → name), the honest
degradation when a source cannot be reached (the scan alone still classifies and names), the
work-info naming builds from the film page or the precision item, and the summary line the
message log carries.
"""

import unittest
from dataclasses import replace
from typing import List, Optional, Tuple

from builders import make_disc, make_title
from discpilot.analysis import DEFAULT_STYLE, DiscAnalysis, _attach_commentaries, analyze_disc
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
from discpilot.classify import BEHIND_THE_SCENES, EXTRA, KEEP, MAIN_FEATURE, REVIEW, TitleAssessment
from discpilot.commentary import BASIS_SHAPE, CommentaryIdentification
from discpilot.discinfo import TrackFacts
from discpilot.engine.adapter import ScannedTitle, ScannedTrack
from discpilot.matcher import CONF_HIGH, CONF_MEDIUM, SOURCE_DVDIGNORE, SOURCE_THEDISCDB, MatchSelection
from discpilot.sheet import ForcedSheet, SheetError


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
        self.fetched: List[int] = []

    def search(self, query):
        self.searches.append(query)
        if self._search_error is not None:
            raise self._search_error
        return self._search_results

    def get_film(self, film_id):
        self.fetched.append(film_id)
        if film_id in self._films:
            return self._films[film_id]
        raise CatalogMiss("no page {:d}".format(film_id))


class _FakeDiscDb(TheDiscDbCatalog):
    """A scripted TheDiscDbCatalog: pairs every title of the disc to a canned item, or fails."""

    def __init__(self, item=None, error=None, described=True):
        self._item = item
        self._error = error
        self._described = described
        self.calls: List[Tuple[object, Optional[object], Optional[str]]] = []

    def lookup(self, disc, *, fingerprint=None, title_query=None):
        self.calls.append((disc, fingerprint, title_query))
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
                paired_bytes=sum(title.size_bytes or 0 for title in disc.titles),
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

        # The summary line leads with how many titles the match named for us, then the paired count,
        # the chosen page and release, the category tally and the folder.
        self.assertTrue(messages[-1].startswith("analysis: confidence medium; 2/2 title(s) named, 2/2 paired;"))
        self.assertIn("page 'Test Movie' (2020)", messages[-1])
        self.assertIn("folder 'Test Movie (2020) [imdbid-tt0000001]'", messages[-1])

    def test_an_alias_chain_page_names_the_work_with_its_first_name(self):
        # A DVDCompare page title carries its whole AKA chain; the work info, the folder and the
        # summary default to the page's own name, leaving the chain to the combos and any edit.
        catalog = _FakeCatalog(
            search_results=(
                SearchResult(title="Test Movie AKA Alias One", url="", film_id=1, year=2020, disc_format="Blu-ray"),
            ),
            films={1: _film_page(title="Test Movie AKA Alias One AKA Alias Two")},
        )
        analysis, messages = self._run(catalog=catalog, thediscdb=_FakeDiscDb())

        assert analysis.work is not None
        self.assertEqual(analysis.work.title, "Test Movie")
        self.assertEqual(analysis.naming.folder, "Test Movie (2020) [imdbid-tt0000001]")
        self.assertIn("page 'Test Movie' (2020)", messages[-1])
        self.assertNotIn("Alias", messages[-1])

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

    def test_the_grouping_setting_reaches_the_matcher(self):
        # analyze_disc threads the style's grouping flag into matching: a TheDiscDB row whose
        # name a page also lists under a heading selects the grouped candidate with grouping on
        # and keeps the row's bare label with it off.
        page = FilmComparison(
            title="Test Movie", year=2020, format="Blu-ray", film_id=1, imdb_id="tt0000001",
            releases=(
                Release(
                    name="Blu-ray ALL America - Test",
                    discs=(
                        Disc(
                            number=1, format="Blu-ray", is_film=True, title="",
                            features=(
                                Feature(title="The Film", runtime_seconds=7200),
                                Feature(title="Making Of", runtime_seconds=120, parent_title="Archives"),
                            ),
                        ),
                    ),
                ),
            ),
        )
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="Test Movie", url="", film_id=1, year=2020, disc_format="Blu-ray"),),
            films={1: page},
        )
        flat = replace(DEFAULT_STYLE, group_features=False)

        thediscdb = _FakeDiscDb(item=_item(title="Test Movie", year=2020))
        grouped, _ = self._run(catalog=catalog, thediscdb=thediscdb, scan_id="scan-1")
        plain, _ = self._run(catalog=catalog, thediscdb=thediscdb, style=flat, scan_id="scan-1")

        assert grouped.match is not None and plain.match is not None
        grouped_selected = {tm.scan_local_key: tm for tm in grouped.match.title_matches}["scan-1:1"].selected
        self.assertEqual(grouped_selected.source, SOURCE_DVDIGNORE)
        self.assertEqual(grouped_selected.parent_title, "Archives")
        plain_selected = {tm.scan_local_key: tm for tm in plain.match.title_matches}["scan-1:1"].selected
        self.assertEqual(plain_selected.source, SOURCE_THEDISCDB)
        self.assertIsNone(plain_selected.parent_title)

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
        self.assertTrue(messages[-1].startswith("analysis: confidence high; 0/2 title(s) named, 2/2 paired;"))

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
        self.assertIsNone(thediscdb.calls[0][2])

    def test_a_typed_query_reaches_the_title_search(self):
        # A manual search's text is the TheDiscDB title path's query when the lookup runs: the
        # fingerprint and size queries are cached, so the typed text is what reaches the wire.
        thediscdb = _FakeDiscDb()
        self._run(source="disc:0", catalog=_FakeCatalog(), thediscdb=thediscdb, query="Typed Name")
        self.assertEqual(thediscdb.calls[0][2], "Typed Name")

    def test_on_progress_reports_the_lookup_stages(self):
        # The multi-second catalog phase reports a stage line as it runs, so the UI never looks
        # frozen between the scan landing and the analysis arriving.
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="Test Movie", url="", film_id=1, year=2020, disc_format="Blu-ray"),),
            films={1: _film_page()},
        )
        stages: List[str] = []
        analyze_disc(
            "disc:0",
            _titles(),
            catalog=catalog,
            thediscdb=_FakeDiscDb(),
            on_progress=stages.append,
        )
        self.assertTrue(any("TheDiscDB" in stage for stage in stages))
        self.assertTrue(any("Searching DVDCompare" in stage for stage in stages))
        self.assertTrue(any("Fetching film page 1" in stage for stage in stages))

    def test_selection_pins_the_match_and_skips_the_search(self):
        # The user's page pick re-runs the pipeline without a search: the pinned page is fetched
        # directly and the earlier search's candidates carry into the result.
        first = _film_page(film_id=1, title="First Movie")
        second = _film_page(film_id=2, title="Second Movie")
        candidates = (
            SearchResult(title="First Movie", url="", film_id=1, year=2020, disc_format="Blu-ray"),
            SearchResult(title="Second Movie", url="", film_id=2, year=2020, disc_format="Blu-ray"),
        )
        catalog = _FakeCatalog(list(candidates), {1: first, 2: second})

        analysis, _ = self._run(
            catalog=catalog,
            thediscdb=_FakeDiscDb(),
            selection=MatchSelection(page_id=2),
            candidates=candidates,
            precision=(),
        )

        self.assertEqual(catalog.searches, [])
        self.assertEqual(catalog.fetched, [2])
        assert analysis.match is not None
        self.assertEqual(analysis.match.film.film_id, 2)
        self.assertEqual(analysis.match.candidates, candidates)

    def test_given_precision_skips_the_lookup_entirely(self):
        # A re-match reuses the scan's earlier precision hit: an empty tuple means "no precision
        # layer, do not look one up", and a given winner is applied as-is.
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="Test Movie", url="", film_id=1, year=2020, disc_format="Blu-ray"),),
            films={1: _film_page()},
        )
        thediscdb = _FakeDiscDb(item=_item())
        winner = TheDiscDbMatch(
            item=_item(),
            release=DiscDbRelease(title="Precision Movie", slug="test", year=2019, discs=()),
            disc=DiscDbDisc(name="Disc 1", format="4K", content_hash="abc", titles=()),
            found_by=FOUND_BY_FINGERPRINT,
            pairings=(),
            exact_size_hits=0,
            paired_bytes=0,
        )

        analysis, _ = self._run(catalog=catalog, thediscdb=thediscdb, precision=(winner,))

        self.assertEqual(thediscdb.calls, [])
        assert analysis.match is not None
        self.assertIs(analysis.match.precision, winner)

    def test_scan_id_keeps_the_scan_identity(self):
        # A re-match passes the scan's own id so its titles keep their scan_local_keys; a fresh id
        # would renumber every key and orphan the reused precision pairings.
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="Test Movie", url="", film_id=1, year=2020, disc_format="Blu-ray"),),
            films={1: _film_page()},
        )
        analysis, _ = self._run(catalog=catalog, thediscdb=_FakeDiscDb(), scan_id="fixed-scan")
        self.assertEqual(analysis.facts.scan_id, "fixed-scan")
        self.assertEqual(
            [title.scan_local_key for title in analysis.facts.titles],
            ["fixed-scan:0", "fixed-scan:1"],
        )

    def test_disc_label_rides_into_the_facts_and_stands_by_when_no_title_is_named(self):
        # The drive-reported label reaches the facts; the search leads with the longest title's
        # name — a volume label is often an abbreviation of it — and the label derives the query
        # only when no title is named.
        catalog = _FakeCatalog()
        analysis, _ = self._run(catalog=catalog, thediscdb=_FakeDiscDb(), disc_label="SOME_MOVIE_TITLE")
        self.assertEqual(analysis.facts.disc_label, "SOME_MOVIE_TITLE")
        self.assertEqual(catalog.searches[0], "The Movie")

        unnamed = _FakeCatalog()
        self._run(
            titles=[_scanned_title(0, "", 7200)], catalog=unnamed, thediscdb=_FakeDiscDb(),
            disc_label="SOME_MOVIE_TITLE",
        )
        self.assertEqual(unnamed.searches[0], "SOME MOVIE TITLE")

    def test_thediscdb_selection_matches_on_the_pairing_alone(self):
        # The user chose the TheDiscDB match: no page is fetched and no search runs. The bare
        # none-match result is lifted by the reused precision pairings — keyed by this scan's id —
        # into a full high-confidence hit with no film page at all.
        catalog = _FakeCatalog()  # nothing to search or fetch
        winner = TheDiscDbMatch(
            item=_item(),
            release=DiscDbRelease(title="Precision Movie", slug="test", year=2019, discs=()),
            disc=DiscDbDisc(name="Disc 1", format="4K", content_hash="abc", titles=()),
            found_by=FOUND_BY_FINGERPRINT,
            pairings=(
                TitlePairing(
                    scan_local_key="fixed:0", discdb_title=_discdb_row(0, "The Movie"), matched_by=PAIRED_BY_SIZE
                ),
                TitlePairing(
                    scan_local_key="fixed:1", discdb_title=_discdb_row(1, "Making Of"), matched_by=PAIRED_BY_SIZE
                ),
            ),
            exact_size_hits=2,
            paired_bytes=0,
        )

        analysis, _ = self._run(
            catalog=catalog,
            thediscdb=_FakeDiscDb(),
            selection=MatchSelection(thediscdb=True),
            precision=(winner,),
            scan_id="fixed",
        )

        self.assertEqual(catalog.searches, [])
        self.assertEqual(catalog.fetched, [])
        assert analysis.match is not None
        self.assertIsNone(analysis.match.film)
        self.assertIs(analysis.match.precision, winner)
        self.assertEqual(analysis.match.confidence, CONF_HIGH)


class CommentaryAttachmentTests(unittest.TestCase):
    def test_the_analysis_attaches_the_identifications_to_the_assessments(self):
        # The rules run on the classification's output whatever the match brought: with no catalog
        # the two-track shape still identifies the extra's commentary, unlabeled.
        facts = make_disc(
            [
                make_title(0, "Movie", duration=7200, audio_tracks=(TrackFacts(1, "Audio"),)),
                make_title(1, "Scenes", audio_tracks=(TrackFacts(1, "Audio"), TrackFacts(2, "Audio"))),
            ]
        )
        assessments = (
            TitleAssessment("scan-1:0", MAIN_FEATURE, KEEP),
            TitleAssessment("scan-1:1", EXTRA, REVIEW),
        )
        attached = _attach_commentaries(facts, None, assessments)
        self.assertEqual(attached[0].commentary_tracks, ())
        self.assertEqual(
            attached[1].commentary_tracks, (CommentaryIdentification(2, None, BASIS_SHAPE),)
        )

    def test_renaming_commentaries_off_skips_the_identification_entirely(self):
        facts = make_disc(
            [
                make_title(0, "Movie", duration=7200, audio_tracks=(TrackFacts(1, "Audio"),)),
                make_title(1, "Scenes", audio_tracks=(TrackFacts(1, "Audio"), TrackFacts(2, "Audio"))),
            ]
        )
        assessments = (
            TitleAssessment("scan-1:0", MAIN_FEATURE, KEEP),
            TitleAssessment("scan-1:1", EXTRA, REVIEW),
        )
        self.assertEqual(_attach_commentaries(facts, None, assessments, rename_commentary=False), assessments)


def _discdb_row(index, description):
    """One TheDiscDB title row for a pairing: the per-title identity the precision layer pairs to."""
    return DiscDbTitle(
        index=index,
        source_file="00800.mpls",
        segment_map="",
        duration_seconds=7200,
        size_bytes=None,
        item_type="movie",
        description=description,
        season=None,
        episode=None,
    )


# -- the forced-subtitles sheet ---------------------------------------------------------------------

SHEET_CSV = (
    "Type,Region,Title,TimeStamp,Description,Separate/Hardcoded/Forced,Track#,Main Title Stream/Playlist,IMDB\n"
    "Movie,US,The Movie (2019),,1st English track has forced subs,Forced,2,,,\n"
    "Movie,US,The Film (2020),,1st English track has forced subs,Forced,2,,,\n"
    "Movie,US,The Film (1994),,older era,Forced,9,,,\n"
    "Movie,UK,The Film (2020),,uk forced track,Separate,4,,,\n"
)


class SheetHintTests(unittest.TestCase):
    """The forced-subtitles sheet through the pipeline: the rows ride the matched
    title's assessment under the name the title answers to, the lookups gate on the work's year,
    and a sheet that cannot be fetched degrades the analysis like any other source."""

    def _run(self, titles=None, **kwargs):
        messages: List[str] = []
        analysis = analyze_disc("disc:0", titles if titles is not None else _titles(), on_message=messages.append, **kwargs)
        return analysis, messages

    def test_the_scan_named_title_carries_the_sheet_rows(self):
        # The catalog is unreachable: every title is looked up under its own scanned name.
        catalog = _FakeCatalog(search_error=CatalogUnavailable("site down"))
        sheet = ForcedSheet(fetch=lambda: SHEET_CSV)
        analysis, messages = self._run(catalog=catalog, thediscdb=_FakeDiscDb(), sheet=sheet)

        self.assertEqual([row.title for row in analysis.assessments[0].sheet_rows], ["The Movie (2019)"])
        self.assertEqual(analysis.assessments[1].sheet_rows, ())
        self.assertTrue(any("forced-subtitles sheet: 'The Movie'" in message for message in messages))

    def test_the_work_title_is_the_lookup_name_and_the_year_gates(self):
        # The DiscDB layer does not pair, so the work names from the film page; the main feature
        # answers under the work's title, the 1994 row of the same title drops under the work's
        # year, and the UK row trails the US one.
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="The Film", url="", film_id=1, year=2020, disc_format="Blu-ray"),),
            films={1: _film_page(title="The Film", year=2020)},
        )
        sheet = ForcedSheet(fetch=lambda: SHEET_CSV)
        analysis, messages = self._run(catalog=catalog, thediscdb=_FakeDiscDb(), sheet=sheet)

        rows = analysis.assessments[0].sheet_rows
        self.assertEqual([row.region for row in rows], ["US", "UK"])
        self.assertEqual([row.classification for row in rows], ["Forced", "Separate"])
        self.assertEqual(analysis.assessments[1].sheet_rows, ())
        self.assertTrue(any("forced-subtitles sheet: 'The Film'" in message for message in messages))

    def test_an_unpaired_main_feature_still_answers_under_the_work_title(self):
        # The shape Letters from Iwo Jima surfaced: the page lists no main-feature row, so the main
        # feature pairs with nothing and answers under its disc wording ("MAIN FEATURE"), which the
        # sheet never carries. The sheet is keyed by the movie, so the main feature is looked up
        # under the work's title instead — the trailer still pairs and stays named.
        page = FilmComparison(
            title="The Movie", year=2019, format="Blu-ray", film_id=1, imdb_id="tt0000001",
            releases=(Release(
                name="Blu-ray ALL America - Test",
                discs=(Disc(number=1, format="Blu-ray", is_film=True, title="",
                            features=(Feature(title="Theatrical Trailer", runtime_seconds=137),)),),
            ),),
        )
        catalog = _FakeCatalog(
            search_results=(SearchResult(title="The Movie", url="", film_id=1, year=2019, disc_format="Blu-ray"),),
            films={1: page},
        )
        sheet = ForcedSheet(fetch=lambda: SHEET_CSV)
        titles = [_scanned_title(0, "MAIN FEATURE", 7200), _scanned_title(1, "Theatrical Trailer", 137)]
        analysis, messages = self._run(titles=titles, catalog=catalog, thediscdb=_FakeDiscDb(), sheet=sheet)

        self.assertEqual(analysis.assessments[0].classification, MAIN_FEATURE)
        self.assertEqual([row.title for row in analysis.assessments[0].sheet_rows], ["The Movie (2019)"])
        self.assertEqual(analysis.assessments[1].sheet_rows, ())
        self.assertTrue(any("forced-subtitles sheet: 'The Movie'" in message for message in messages))

    def test_without_a_sheet_the_assessments_stand_plain(self):
        analysis, messages = self._run(catalog=_FakeCatalog(), thediscdb=_FakeDiscDb())
        self.assertTrue(all(assessment.sheet_rows == () for assessment in analysis.assessments))
        self.assertFalse(any("forced-subtitles sheet" in message for message in messages))

    def test_a_sheet_that_cannot_be_fetched_degrades_the_analysis(self):
        def boom():
            raise SheetError("the forced-subtitles sheet could not be fetched: ConnectError")

        catalog = _FakeCatalog(search_error=CatalogUnavailable("site down"))
        analysis, messages = self._run(catalog=catalog, thediscdb=_FakeDiscDb(), sheet=ForcedSheet(fetch=boom))

        self.assertTrue(any("continuing without sheet hints" in message for message in messages))
        self.assertTrue(all(assessment.sheet_rows == () for assessment in analysis.assessments))
        # The analysis still stands: the scan alone classifies.
        self.assertEqual(analysis.assessments[0].classification, MAIN_FEATURE)


if __name__ == "__main__":
    unittest.main()