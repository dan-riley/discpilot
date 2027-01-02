"""Tests for the matching funnel: search, format narrowing, release/disc choice, runtime pairing,
cross-fill (parts expansion, sibling fills, group splits) with rescue, and the TheDiscDB precision layer.

The matcher codes against catalog.base.CatalogSource, so these tests stand in for the catalog with a
scripted fake — no network, no httpx. They cover the funnel's decisions (which page, which release,
which disc) and the honesty of its pairing (runtime bands, ambiguity left unresolved, misses not
guessed, contested runtimes flagged rather than merged).
"""

import unittest

from discpilot.catalog.base import (
    CatalogMiss,
    Disc,
    Feature,
    FilmComparison,
    Release,
    SearchResult,
)
from discpilot.catalog.thediscdb import (
    DiscDbDisc,
    DiscDbItem,
    DiscDbRelease,
    DiscDbTitle,
    FOUND_BY_FINGERPRINT,
    FOUND_BY_TITLE_SIZES,
    PAIRED_BY_SIZE,
    TitlePairing,
    TheDiscDbMatch,
)
from builders import make_disc, make_title
from discpilot.matcher import (
    CONF_HIGH,
    CONF_LOW,
    CONF_MEDIUM,
    CONF_NONE,
    SOURCE_DVDIGNORE,
    SOURCE_THEDISCDB,
    MatchSelection,
    first_title,
    match_disc,
)


# -- model builders -----------------------------------------------------------------------------


def _feature(title, runtime=None, feature_type=None, is_play_all=False, children=(), image_count=None,
             parent_title=None, runtime_parts=(), commentary=None):
    return Feature(
        title=title,
        runtime_seconds=runtime,
        runtime_parts_seconds=tuple(runtime_parts),
        feature_type=feature_type,
        image_count=image_count,
        is_play_all=is_play_all,
        parent_title=parent_title,
        children=tuple(children),
        commentary=commentary,
    )


def _storyboard(images, parent_title=None):
    """An image-only listing: no runtime of its own, the count standing in the feature_type text."""
    return _feature(
        "Storyboard Sequence", feature_type="({:d} images)".format(images), image_count=images,
        parent_title=parent_title,
    )


def _disc_entry(number=1, features=(), is_film=True, format="Blu-ray", commentaries=()):
    return Disc(number=number, format=format, is_film=is_film, title="", features=tuple(features),
                commentaries=tuple(commentaries))


def _release(name="Blu-ray ALL America - Test", discs=(), year=None, commentaries=()):
    return Release(name=name, discs=tuple(discs), year=year, commentaries=tuple(commentaries))


def _film(film_id=1, title="Test Movie", year=2020, format="Blu-ray", releases=()):
    return FilmComparison(title=title, year=year, format=format, film_id=film_id, releases=tuple(releases))


def _search_result(title="Test Movie", film_id=1, year=2020, disc_format="Blu-ray"):
    return SearchResult(title=title, url="", film_id=film_id, year=year, disc_format=disc_format)


class _FakeCatalog:
    """A scripted CatalogSource: records the queries and fetches, returns canned pages."""

    def __init__(self, search_results=(), films=None):
        self._search_results = tuple(search_results)
        self._films = dict(films or {})
        self.searches = []
        self.fetched = []

    def search(self, query):
        self.searches.append(query)
        return self._search_results

    def get_film(self, film_id):
        self.fetched.append(film_id)
        if film_id in self._films:
            return self._films[film_id]
        raise CatalogMiss("no page {:d}".format(film_id))


# -- the funnel ---------------------------------------------------------------------------------


class SingleMovieTests(unittest.TestCase):
    def test_the_longest_title_pairs_with_the_film_feature(self):
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        self.assertEqual(result.confidence, CONF_MEDIUM)
        self.assertEqual(len(result.title_matches), 1)
        match = result.title_matches[0]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.selected.source, SOURCE_DVDIGNORE)
        self.assertEqual(match.feature.title, "Test Movie")
        self.assertEqual(match.runtime_delta, 0)


class FormatTests(unittest.TestCase):
    def test_a_4k_disc_prefers_the_4k_page(self):
        single = _disc_entry(features=[_feature("M", 7200)])
        bd = _film(film_id=10, format="Blu-ray", releases=[_release(discs=[single])])
        uhd = _film(film_id=11, format="Blu-ray 4K", releases=[_release(discs=[single])])
        catalog = _FakeCatalog(
            [_search_result(film_id=10, disc_format="Blu-ray"), _search_result(film_id=11, disc_format="Blu-ray 4K")],
            {10: bd, 11: uhd},
        )

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200, video="3840x2160")]), catalog)

        self.assertEqual(result.candidates[0].film_id, 11)  # 4K ranked first
        self.assertEqual(catalog.fetched[0], 11)            # and it is the one fetched
        self.assertEqual(result.film.film_id, 11)

    def test_a_reported_disc_type_drives_ranking(self):
        single = _disc_entry(features=[_feature("M", 7200)])
        bd = _film(film_id=10, format="Blu-ray", releases=[_release(discs=[single])])
        uhd = _film(film_id=11, format="Blu-ray 4K", releases=[_release(discs=[single])])
        catalog = _FakeCatalog(
            [_search_result(film_id=10, disc_format="Blu-ray"), _search_result(film_id=11, disc_format="Blu-ray 4K")],
            {10: bd, 11: uhd},
        )
        # The drive reports UHD even though the video reads 1080p; the report wins.
        disc = make_disc([make_title(0, "Movie", duration=7200, video="1920x1080")], disc_type="UHD")

        result = match_disc(disc, catalog)

        self.assertEqual(result.film.film_id, 11)

    def test_a_format_hint_overrides_inference(self):
        single = _disc_entry(features=[_feature("M", 7200)])
        bd = _film(film_id=10, format="Blu-ray", releases=[_release(discs=[single])])
        uhd = _film(film_id=11, format="Blu-ray 4K", releases=[_release(discs=[single])])
        catalog = _FakeCatalog(
            [_search_result(film_id=10, disc_format="Blu-ray"), _search_result(film_id=11, disc_format="Blu-ray 4K")],
            {10: bd, 11: uhd},
        )

        disc = make_disc([make_title(0, "Movie", duration=7200, video="1920x1080")])
        result = match_disc(disc, catalog, format_hint="4K")

        self.assertEqual(result.film.film_id, 11)

    def test_an_unknown_format_keeps_the_search_order(self):
        single = _disc_entry(features=[_feature("M", 7200)])
        first = _film(film_id=10, format="DVD", releases=[_release(discs=[single])])
        second = _film(film_id=11, format="Blu-ray", releases=[_release(discs=[single])])
        catalog = _FakeCatalog(
            [_search_result(film_id=10, disc_format="DVD"), _search_result(film_id=11, disc_format="Blu-ray")],
            {10: first, 11: second},
        )
        # No video resolution at all: nothing to infer, so the first page is fetched as-is.
        disc = make_disc([make_title(0, "Movie", duration=7200, video=None)])

        result = match_disc(disc, catalog)

        self.assertEqual(result.candidates[0].film_id, 10)
        self.assertEqual(catalog.fetched[0], 10)

    def test_a_format_matched_page_wins_over_a_busier_mismatched_one(self):
        # Neither page can place the main feature — the film's runtime is not listed — so the
        # pair counts are compared: the 4K page places fewer extras, but the disc is 4K and the
        # format match outranks the count.
        dvd = _film(
            film_id=10, format="DVD",
            releases=[_release(discs=[_disc_entry(features=[
                _feature("M", None), _feature("Extra One", 300), _feature("Extra Two", 120)])])],
        )
        uhd = _film(
            film_id=11, format="Blu-ray 4K",
            releases=[_release(discs=[_disc_entry(features=[
                _feature("M (2160p)", None), _feature("Extra One", 300)])])],
        )
        catalog = _FakeCatalog(
            [_search_result(film_id=10, disc_format="DVD"), _search_result(film_id=11, disc_format="Blu-ray 4K")],
            {10: dvd, 11: uhd},
        )
        disc = make_disc([
            make_title(0, "Movie", duration=7200, video="3840x2160"),
            make_title(1, "Extra One", duration=300),
            make_title(2, "Extra Two", duration=120),
        ])

        result = match_disc(disc, catalog)

        self.assertEqual(catalog.fetched, [11, 10])  # the 4K page ranks first and is paired
        self.assertEqual(result.film.film_id, 11)    # and carries despite placing fewer titles
        self.assertIn("(format match)", " ".join(result.evidence))

    def test_a_4k_disc_keeps_its_page_when_a_blu_ray_page_places_the_film_by_coincidence(self):
        # The 4K page lists the film without a runtime, so it places nothing; the Blu-ray page
        # places the same film at the same runtime — the coincidence every format shares. The
        # scan is 4K: the contradicting page's placement carries below the matched page's nothing.
        uhd = _film(
            film_id=1, format="Blu-ray 4K",
            releases=[_release(discs=[_disc_entry(features=[_feature("The Film (2160p)", None)])])],
        )
        blu_ray = _film(
            film_id=2, format="Blu-ray",
            releases=[_release(discs=[_disc_entry(features=[_feature("The Film (2D)", 7200)])])],
        )
        catalog = _FakeCatalog(
            [_search_result(film_id=1, disc_format="Blu-ray 4K"), _search_result(film_id=2, disc_format="Blu-ray")],
            {1: uhd, 2: blu_ray},
        )
        disc = make_disc([make_title(0, "Movie", duration=7200, video="3840x2160")])

        result = match_disc(disc, catalog)

        self.assertEqual(catalog.fetched, [1, 2])  # the rank puts the 4K page first; nothing stopped the search
        self.assertEqual(result.film.film_id, 1)
        self.assertIn("(format conflict)", " ".join(result.evidence))

    def test_an_unknown_disc_format_keeps_the_placing_page(self):
        # Nothing in the scan states a format: no page contradicts the disc, so the page that
        # places the main feature carries and stops the search as it always has.
        first = _film(film_id=10, releases=[_release(discs=[_disc_entry(features=[_feature("Movie", 7200)])])])
        second = _film(film_id=11, releases=[_release(discs=[_disc_entry(features=[_feature("Movie (2160p)", None)])])])
        catalog = _FakeCatalog(
            [_search_result(film_id=10, disc_format="Blu-ray"), _search_result(film_id=11, disc_format="Blu-ray 4K")],
            {10: first, 11: second},
        )
        disc = make_disc([make_title(0, "Movie", duration=7200, video=None)])

        result = match_disc(disc, catalog)

        self.assertEqual(catalog.fetched, [10])
        self.assertEqual(result.film.film_id, 10)


class RelevanceRankingTests(unittest.TestCase):
    """The Street Fighter ISO shape: the search returned pages alphabetically, format partitioning
    alone put a 2012 page whose title merely contains the query first, and the funnel committed to
    it without ever considering how well its listing fit the scan."""

    def _catalog(self, *results, films=None):
        return _FakeCatalog(list(results), {r.film_id: _film(film_id=r.film_id) for r in results} | (films or {}))

    def _disc(self, name="Street Fighter"):
        return make_disc([make_title(0, name, duration=7200, video="1920x1080")])

    def test_a_contained_title_loses_to_the_exact_one(self):
        arena = _search_result(title="Arena of the Street Fighter AKA Urban Fighter", film_id=38295, year=2012, disc_format="Blu-ray")
        street = _search_result(title="Street Fighter AKA Street Fighter: The Battle", film_id=14806, year=1994, disc_format="Blu-ray")
        catalog = self._catalog(arena, street)

        result = match_disc(self._disc(), catalog)

        self.assertEqual(result.candidates[0].film_id, 14806)
        self.assertEqual(catalog.fetched[0], 14806)

    def test_the_work_year_breaks_a_tie_between_same_named_pages(self):
        # "Street Fighter (The)" (1974) and "Street Fighter" (1994) are the same relevance and
        # format; without a year hint the search order stands, and with one the right era wins.
        japanese = _search_result(title="Street Fighter (The) AKA Gekitotsu! Satsujin Ken", film_id=49969, year=1974, disc_format="Blu-ray")
        american = _search_result(title="Street Fighter AKA Street Fighter: The Battle", film_id=14806, year=1994, disc_format="Blu-ray")
        catalog = self._catalog(japanese, american)
        precision = _precision_match([], item_title="Street Fighter", year=1994)

        result = match_disc(self._disc(), catalog, precision=(precision,))
        self.assertEqual(result.candidates[0].film_id, 14806)

        without = match_disc(self._disc(), catalog)
        self.assertEqual(without.candidates[0].film_id, 49969)

    def test_format_outranks_year_and_search_order(self):
        # The same 1994 film on a page that lists no format (the search listed it first) does not
        # outrank the Blu-ray page of a Blu-ray disc: a mismatching format is a different page.
        unformatted = _search_result(title="Street Fighter AKA Street Fighter: The Battle", film_id=4599, year=1994, disc_format=None)
        blu_ray = _search_result(title="Street Fighter AKA Street Fighter: The Battle", film_id=14806, year=1994, disc_format="Blu-ray")
        catalog = self._catalog(unformatted, blu_ray)
        precision = _precision_match([], item_title="Street Fighter", year=1994)

        result = match_disc(self._disc(), catalog, precision=(precision,))

        self.assertEqual(result.candidates[0].film_id, 14806)

    def test_the_alias_chain_is_scored_not_cut(self):
        # The title a disc carries is often the page's second or third name, so every alias counts
        # — one tier below the page's own name. An alias that merely contains the query is no
        # evidence at all: chains collect franchise names.
        named_exactly = _search_result(title="Night of the Fang", film_id=502, year=1990, disc_format="Blu-ray")
        exact_alias = _search_result(title="Yoru no Kiba AKA Night of the Fang", film_id=501, year=1988, disc_format="Blu-ray")
        contained_name = _search_result(title="Mystery of the Night of the Fang", film_id=504, year=1992, disc_format="Blu-ray")
        contained_alias = _search_result(title="Midnight Matinee AKA Notes on the Night of the Fang", film_id=503, year=1991, disc_format="Blu-ray")
        catalog = self._catalog(contained_alias, contained_name, exact_alias, named_exactly)

        result = match_disc(self._disc("Night of the Fang"), catalog)

        self.assertEqual([c.film_id for c in result.candidates], [502, 501, 504, 503])


class FirstTitleTests(unittest.TestCase):
    """The page title's own name for display: names and the status line default to the first name
    while the combos carry the full alias chain."""

    def test_the_alias_chain_cuts_at_the_first_aka(self):
        self.assertEqual(first_title("Name AKA Alias One AKA Alias Two"), "Name")

    def test_a_title_without_aliases_comes_back_unchanged(self):
        self.assertEqual(first_title("Plain Movie Name"), "Plain Movie Name")

    def test_a_case_variant_of_aka_cuts_too(self):
        self.assertEqual(first_title("Name aka Alias"), "Name")

    def test_a_title_of_only_aliases_keeps_its_text_rather_than_going_empty(self):
        self.assertEqual(first_title("AKA Only Alias"), "AKA Only Alias")


class SearchFallbackTests(unittest.TestCase):
    """An edition word in the disc's label finds no DVDCompare page — the search drops its tail
    and searches again rather than leaving the disc without pages to compare."""

    class _TailCatalog:
        """A CatalogSource whose search answers only the queries it was scripted with."""

        def __init__(self, answers, films=None):
            self._answers = answers
            self._films = dict(films or {})
            self.searches: list = []

        def search(self, query):
            self.searches.append(query)
            return self._answers.get(query, ())

        def get_film(self, film_id):
            if film_id in self._films:
                return self._films[film_id]
            raise CatalogMiss("no page {:d}".format(film_id))

    def _disc(self):
        return make_disc([make_title(0, "Movie", duration=7200)])

    def _film_page(self):
        return _film(
            film_id=5,
            releases=[_release(discs=[_disc_entry(features=[_feature("Movie", 7200)])])],
        )

    def test_the_full_query_wins_and_no_retry_runs(self):
        catalog = self._TailCatalog({"Test Movie": (_search_result(film_id=5),)}, {5: self._film_page()})
        result = match_disc(self._disc(), catalog, query="Test Movie")
        self.assertEqual(catalog.searches, ["Test Movie"])
        self.assertEqual(result.film.film_id, 5)

    def test_an_edition_word_that_finds_nothing_is_dropped_and_searched_again(self):
        catalog = self._TailCatalog({"Test Movie": (_search_result(film_id=5),)}, {5: self._film_page()})
        result = match_disc(self._disc(), catalog, query="Test Movie Remastered")
        self.assertEqual(catalog.searches, ["Test Movie Remastered", "Test Movie"])
        self.assertEqual(result.query, "Test Movie")
        self.assertEqual(result.film.film_id, 5)

    def test_the_tail_drops_one_word_at_a_time(self):
        catalog = self._TailCatalog({"Test Movie": (_search_result(film_id=5),)}, {5: self._film_page()})
        match_disc(self._disc(), catalog, query="Test Movie Extended Remastered Edition")
        self.assertEqual(
            catalog.searches,
            [
                "Test Movie Extended Remastered Edition",
                "Test Movie Extended Remastered",
                "Test Movie Extended",
                "Test Movie",
            ],
        )

    def test_every_shortening_misses_leaves_the_none_match_on_the_original_query(self):
        catalog = self._TailCatalog({})
        result = match_disc(self._disc(), catalog, query="Test Movie Remastered")
        self.assertEqual(catalog.searches, ["Test Movie Remastered", "Test Movie", "Test"])
        self.assertEqual(result.query, "Test Movie Remastered")
        self.assertEqual(result.confidence, CONF_NONE)

    def test_a_two_word_query_shortens_to_its_single_word(self):
        # The tail drop keeps the leading words: "Test Movie" reaches "Test", the single word
        # whose search a one-word film title answers to.
        catalog = self._TailCatalog({"Test": (_search_result(film_id=5),)}, {5: self._film_page()})
        result = match_disc(self._disc(), catalog, query="Test Movie")
        self.assertEqual(catalog.searches, ["Test Movie", "Test"])
        self.assertEqual(result.film.film_id, 5)

    def test_a_three_word_query_falls_to_a_single_word(self):
        # An edition-laden label whose film's page answers only the bare title: the tail drops
        # one word at a time until "Movie" answers.
        catalog = self._TailCatalog({"Movie": (_search_result(film_id=5),)}, {5: self._film_page()})
        result = match_disc(self._disc(), catalog, query="Movie Special Edition")
        self.assertEqual(catalog.searches, ["Movie Special Edition", "Movie Special", "Movie"])
        self.assertEqual(result.film.film_id, 5)

    def test_an_article_only_remainder_is_not_searched(self):
        # "The" off "The Test Movie" would spend a paced request on every page whose title
        # carries the article; the tail stops at the last meaningful word instead.
        catalog = self._TailCatalog({})
        match_disc(self._disc(), catalog, query="The Test Movie")
        self.assertEqual(catalog.searches, ["The Test Movie", "The Test"])

    def test_punctuation_is_cleaned_to_words_before_the_drop_runs(self):
        # A colon glued to a word survives the tail drop ("Test Movie:") and no page answers to
        # it — the query is cleaned first, so the drop sheds whole words as usual.
        catalog = self._TailCatalog({"Test Movie": (_search_result(film_id=5),)}, {5: self._film_page()})
        result = match_disc(self._disc(), catalog, query="Test Movie: Special Edition")
        self.assertEqual(
            catalog.searches,
            ["Test Movie Special Edition", "Test Movie Special", "Test Movie"],
        )
        self.assertEqual(result.query, "Test Movie")
        self.assertEqual(result.film.film_id, 5)

    def test_a_label_less_disc_falls_back_to_the_work_the_discdb_named(self):
        # The disc carries no label: its longest title is authoring scaffolding that names no film,
        # so no name derives a query — TheDiscDB named the work, and the search runs on it.
        catalog = self._TailCatalog(
            {"Real Movie Title": (_search_result(title="Real Movie Title", film_id=5),)},
            {5: self._film_page()},
        )
        disc = make_disc([make_title(0, "FPL MainFeature", duration=7200)])
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(description="Feature Film"))], item_title="Real Movie Title"
        )

        result = match_disc(disc, catalog, precision=(precision,))

        self.assertEqual(catalog.searches, ["Real Movie Title"])
        self.assertEqual(result.query, "Real Movie Title")
        self.assertEqual(result.film.film_id, 5)

    def test_a_disc_that_derives_no_query_searches_the_work_the_discdb_named(self):
        # No label and no title names: nothing derives a query, and the match would come up empty
        # without ever searching — TheDiscDB's exact-size identity is what the search runs on.
        catalog = self._TailCatalog(
            {"Real Movie Title": (_search_result(title="Real Movie Title", film_id=5),)},
            {5: self._film_page()},
        )
        disc = make_disc([make_title(0, "", duration=7200)])
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(description="Feature Film"))], item_title="Real Movie Title"
        )

        result = match_disc(disc, catalog, precision=(precision,))

        self.assertEqual(catalog.searches, ["Real Movie Title"])
        self.assertEqual(result.query, "Real Movie Title")
        self.assertEqual(result.film.film_id, 5)

    def test_a_disc_that_derives_no_query_and_names_no_work_stays_empty(self):
        # Without a TheDiscDB identity there is nothing to search with: the empty match stands,
        # and no request is spent proving it.
        catalog = self._TailCatalog({})
        disc = make_disc([make_title(0, "", duration=7200)])

        result = match_disc(disc, catalog)

        self.assertEqual(catalog.searches, [])
        self.assertEqual(result.confidence, CONF_NONE)

    def test_a_disc_query_that_pairs_nothing_falls_back_to_the_work_title(self):
        # The disc's derived name matches pages carrying none of the disc's titles — the search
        # finds pages, pairs nothing — and TheDiscDB named the work: the work's title is searched,
        # and its pages carry the match.
        catalog = self._TailCatalog(
            {
                "Assembly Name": (_search_result(title="Some Other Film", film_id=6),),
                "Real Movie Title": (_search_result(title="Real Movie Title", film_id=5),),
            },
            {
                5: self._film_page(),
                6: _film(
                    film_id=6, title="Some Other Film",
                    releases=[_release(discs=[_disc_entry(features=[_feature("Unrelated", 3000)])])],
                ),
            },
        )
        disc = make_disc([make_title(0, "Assembly Name", duration=7200)])
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(description="Feature Film"))], item_title="Real Movie Title"
        )

        result = match_disc(disc, catalog, precision=(precision,))

        self.assertEqual(catalog.searches, ["Assembly Name", "Real Movie Title"])
        self.assertEqual(result.query, "Real Movie Title")
        self.assertEqual(result.film.film_id, 5)
        self.assertEqual(result.title_matches[0].feature.title, "Movie")

    def test_a_disc_query_that_pairs_the_film_never_reaches_the_work_title(self):
        # The disc's own query placed the film on a page — even one the query's words did not
        # name — so the work's title is not searched: the disc is placed.
        catalog = self._TailCatalog(
            {
                "Assembly Name": (_search_result(title="Real Movie Title", film_id=5),),
                "Real Movie Title": (_search_result(title="Real Movie Title", film_id=5),),
            },
            {5: self._film_page()},
        )
        disc = make_disc([make_title(0, "Assembly Name", duration=7200)])
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(description="Feature Film"))], item_title="Real Movie Title"
        )

        result = match_disc(disc, catalog, precision=(precision,))

        self.assertEqual(catalog.searches, ["Assembly Name"])
        self.assertEqual(result.film.film_id, 5)

    def test_the_work_title_is_searched_once_when_its_pages_pair_nothing_either(self):
        # The scaffolding name derives no query; the work's title is searched once, and its pages
        # placing nothing does not search a second time — the work's title has had its one search.
        catalog = self._TailCatalog(
            {"Real Movie Title": (_search_result(title="Real Movie Title", film_id=5),)},
            {
                5: _film(
                    film_id=5, title="Real Movie Title",
                    releases=[_release(discs=[_disc_entry(features=[_feature("Unrelated", 3000)])])],
                )
            },
        )
        disc = make_disc([make_title(0, "FPL MainFeature", duration=7200)])
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(description="Feature Film"))], item_title="Real Movie Title"
        )

        match_disc(disc, catalog, precision=(precision,))

        self.assertEqual(catalog.searches, ["Real Movie Title"])

    def test_a_re_match_that_pairs_nothing_never_spends_a_second_search(self):
        # A re-match ranks the scan's own results and never puts a search on the wire: pairing
        # nothing on them does not start the work-title search either.
        catalog = self._TailCatalog({}, {})
        candidates = (_search_result(title="Real Movie Title", film_id=5),)

        match_disc(
            make_disc([make_title(0, "FPL MainFeature", duration=7200)]),
            catalog,
            selection=MatchSelection(release="Blu-ray ALL America - Test"),
            candidates=candidates,
        )

        self.assertEqual(catalog.searches, [])


class CrossPageFallbackTests(unittest.TestCase):
    """The Street Fighter ISO shape again, one step further: the ranked page was fetched, paired
    nothing that mattered, and the funnel committed to it anyway — the page that lists the film was
    never looked at."""

    def _disc(self, name="Night of the Fang"):
        return make_disc([make_title(0, name, duration=7200, video="1920x1080"), make_title(1, "Making Of", duration=600)])

    def test_a_page_that_places_the_film_wins_over_one_that_lists_only_extras(self):
        extras_only = _film(
            film_id=1, releases=[_release(discs=[_disc_entry(features=[_feature("Making Of", 600)])])]
        )
        places_the_film = _film(
            film_id=2,
            releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200), _feature("Making Of", 600)])])],
        )
        catalog = _FakeCatalog(
            [_search_result(title="Night of the Fang", film_id=1), _search_result(title="Night of the Fang", film_id=2)],
            {1: extras_only, 2: places_the_film},
        )

        result = match_disc(self._disc(), catalog)

        self.assertEqual(catalog.fetched, [1, 2])
        self.assertEqual(result.film.film_id, 2)
        self.assertEqual(result.title_matches[0].feature.title, "Night of the Fang")

    def test_a_page_that_places_the_film_stops_the_search(self):
        places_the_film = _film(film_id=1, releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200)])])])
        other = _film(film_id=2, releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200)])])])
        catalog = _FakeCatalog(
            [_search_result(title="Night of the Fang", film_id=1), _search_result(title="Night of the Fang", film_id=2)],
            {1: places_the_film, 2: other},
        )

        match_disc(self._disc(), catalog)

        self.assertEqual(catalog.fetched, [1])

    def test_a_conflicting_page_that_places_the_film_does_not_stop_the_search(self):
        # The Blu-ray page ranks first on a stronger name match and places the main feature, but
        # the disc is 4K: a contradicting format has not placed the disc, so fetching carries on
        # to the 4K page and the format match carries.
        blu_ray = _film(
            film_id=1, title="Night of the Fang", format="Blu-ray",
            releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200)])])],
        )
        uhd = _film(
            film_id=2, title="The Night of the Fang Story", format="Blu-ray 4K",
            releases=[_release(discs=[_disc_entry(features=[_feature("The Film (2160p)", None)])])],
        )
        catalog = _FakeCatalog(
            [
                _search_result(title="Night of the Fang", film_id=1, disc_format="Blu-ray"),
                _search_result(title="The Night of the Fang Story", film_id=2, disc_format="Blu-ray 4K"),
            ],
            {1: blu_ray, 2: uhd},
        )
        disc = make_disc([make_title(0, "Night of the Fang", duration=7200, video="3840x2160")])

        result = match_disc(disc, catalog)

        self.assertEqual(catalog.fetched, [1, 2])
        self.assertEqual(result.film.film_id, 2)

    def test_a_page_dated_away_from_the_work_is_not_fetched(self):
        # The precision layer names the work's year, so the older page — ranked first, being the only
        # one in the disc's format — is another film and costs nothing to skip.
        old = _film(film_id=1, releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200)])])])
        right_era = _film(film_id=2, releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200)])])])
        catalog = _FakeCatalog(
            [
                _search_result(title="Night of the Fang", film_id=1, year=1974, disc_format="Blu-ray"),
                _search_result(title="Night of the Fang", film_id=2, year=1994, disc_format="DVD"),
            ],
            {1: old, 2: right_era},
        )
        precision = _precision_match([], item_title="Night of the Fang", year=1994)

        result = match_disc(self._disc(), catalog, precision=(precision,))

        self.assertEqual(catalog.fetched, [2])
        self.assertEqual(result.film.film_id, 2)

    def test_a_year_that_rules_out_every_page_leaves_the_ranking_alone(self):
        # Both pages sit as far from the work's year as each other, so the search order stands; the
        # year rules them both out, and fetching the ranked first is still better than fetching nothing.
        first = _film(
            film_id=1, title="Night of the Fang",
            releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200)])])],
        )
        second = _film(
            film_id=2, title="Night of the Fang",
            releases=[_release(discs=[_disc_entry(features=[_feature("Night of the Fang", 7200)])])],
        )
        catalog = _FakeCatalog(
            [
                _search_result(title="Night of the Fang", film_id=1, year=1974),
                _search_result(title="Night of the Fang", film_id=2, year=1974),
            ],
            {1: first, 2: second},
        )
        precision = _precision_match([], item_title="Night of the Fang", year=1994)

        match_disc(self._disc(), catalog, precision=(precision,))

        self.assertEqual(catalog.fetched, [1])

    def test_without_a_precision_hit_no_year_narrows_what_is_fetched(self):
        # Most discs get no TheDiscDB match, so there is no work year to narrow by: the ranking
        # stands and the pages are tried in it, old era and new alike.
        old = _film(film_id=1, releases=[_release(discs=[_disc_entry(features=[_feature("Making Of", 600)])])])
        new = _film(film_id=2, releases=[_release(discs=[_disc_entry(features=[_feature("Making Of", 600)])])])
        catalog = _FakeCatalog(
            [
                _search_result(title="Night of the Fang", film_id=1, year=1974),
                _search_result(title="Night of the Fang", film_id=2, year=1994),
            ],
            {1: old, 2: new},
        )

        match_disc(self._disc(), catalog)

        self.assertEqual(catalog.fetched, [1, 2])

    def test_the_fetch_cap_holds_when_no_page_places_the_film(self):
        pages = {
            number: _film(film_id=number, releases=[_release(discs=[_disc_entry(features=[_feature("Making Of", 600)])])])
            for number in (1, 2, 3, 4)
        }
        catalog = _FakeCatalog([_search_result(title="Night of the Fang", film_id=n) for n in (1, 2, 3, 4)], pages)

        match_disc(self._disc(), catalog)

        self.assertEqual(catalog.fetched, [1, 2, 3])

    def test_a_same_year_sequel_cannot_outplace_the_work(self):
        # The precision work is "Night of the Fang" (1994). The sequel page — the same year, so the
        # year filter keeps it — lists a feature 13s from the disc's film and places the main
        # feature there; a page that does not name the work carries below one that does.
        the_work = _film(
            film_id=1, title="Night of the Fang",
            releases=[_release(discs=[_disc_entry(features=[_feature("Making Of", 600)])])],
        )
        sequel = _film(
            film_id=2, title="Night of the Fang II",
            releases=[_release(discs=[
                _disc_entry(features=[_feature("Night of the Fang II", 7187), _feature("Making Of", 600)])])],
        )
        catalog = _FakeCatalog(
            [
                _search_result(title="Night of the Fang", film_id=1, year=1994),
                _search_result(title="Night of the Fang II", film_id=2, year=1994),
            ],
            {1: the_work, 2: sequel},
        )
        precision = _precision_match([], item_title="Night of the Fang", year=1994)

        result = match_disc(self._disc(), catalog, precision=(precision,))

        self.assertEqual(catalog.fetched, [1, 2])
        self.assertEqual(result.film.film_id, 1)
        self.assertIn("(not the work)", " ".join(result.evidence))

    def test_a_page_that_is_not_the_work_does_not_stop_the_search(self):
        # The sequel page places the main feature by runtime coincidence, but it is not the work,
        # so fetching carries on and the work's other page — ranked behind it on an alias — wins.
        extras = _film(
            film_id=1, title="Night of the Fang",
            releases=[_release(discs=[_disc_entry(features=[_feature("Making Of", 600)])])],
        )
        sequel = _film(
            film_id=2, title="Night of the Fang II",
            releases=[_release(discs=[
                _disc_entry(features=[_feature("Night of the Fang II", 7187), _feature("Making Of", 600)])])],
        )
        alias_page = _film(
            film_id=3, title="Night Falls AKA Night of the Fang",
            releases=[_release(discs=[
                _disc_entry(features=[_feature("Night of the Fang", 7200), _feature("Making Of", 600)])])],
        )
        catalog = _FakeCatalog(
            [
                _search_result(title="Night of the Fang", film_id=1, year=1994),
                _search_result(title="Night of the Fang II", film_id=2, year=1994),
                _search_result(title="Night Falls AKA Night of the Fang", film_id=3, year=1994),
            ],
            {1: extras, 2: sequel, 3: alias_page},
        )
        precision = _precision_match([], item_title="Night of the Fang", year=1994)

        result = match_disc(self._disc(), catalog, precision=(precision,))

        self.assertEqual(catalog.fetched, [1, 2, 3])
        self.assertEqual(result.film.film_id, 3)

    def test_without_a_precision_hit_a_placing_page_wins_whatever_its_name(self):
        # No TheDiscDB match, so no work name to guard by: the sequel page places the main feature
        # and carries, exactly as it always has.
        the_work = _film(
            film_id=1, title="Night of the Fang",
            releases=[_release(discs=[_disc_entry(features=[_feature("Making Of", 600)])])],
        )
        sequel = _film(
            film_id=2, title="Night of the Fang II",
            releases=[_release(discs=[
                _disc_entry(features=[_feature("Night of the Fang II", 7187), _feature("Making Of", 600)])])],
        )
        catalog = _FakeCatalog(
            [
                _search_result(title="Night of the Fang", film_id=1, year=1994),
                _search_result(title="Night of the Fang II", film_id=2, year=1994),
            ],
            {1: the_work, 2: sequel},
        )

        result = match_disc(self._disc(), catalog)

        self.assertEqual(result.film.film_id, 2)


class ReleaseSelectionTests(unittest.TestCase):
    def test_the_american_release_is_preferred(self):
        releases = [
            _release(name="Blu-ray ALL Europe - Test"),
            _release(name="Blu-ray ALL America - Test"),
        ]
        film = _film(releases=releases)
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        self.assertEqual(result.release.name, "Blu-ray ALL America - Test")

    def test_without_an_american_release_the_first_is_chosen(self):
        releases = [
            _release(name="Blu-ray ALL Europe - Test"),
            _release(name="Blu-ray ALL Japan - Test"),
        ]
        film = _film(releases=releases)
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        self.assertEqual(result.release.name, "Blu-ray ALL Europe - Test")


class TitlePairingTests(unittest.TestCase):
    def test_multiple_titles_pair_one_to_one(self):
        features = [_feature("Test Movie", 7200), _feature("Making Of", 1200, feature_type="featurette")]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Test Movie")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Making Of")
        self.assertEqual(result.confidence, CONF_MEDIUM)

    def test_play_all_children_can_pair(self):
        featurettes = _feature(
            "Featurettes", 1800, is_play_all=True,
            children=[_feature("Making Of", 1200, feature_type="featurette")],
        )
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200), featurettes])])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        # The 1200s title pairs with the child, not the 1800s play-all that groups it.
        self.assertEqual(by_key["scan-1:1"].feature.title, "Making Of")

    def test_a_title_with_no_close_feature_is_unmatched(self):
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Short", duration=60)]), catalog)

        match = result.title_matches[0]
        self.assertEqual(match.candidates, ())
        self.assertIsNone(match.selected)
        self.assertEqual(result.confidence, CONF_NONE)

    def test_the_absolute_bound_alone_does_not_bridge_a_stub_to_a_longer_extra(self):
        # 71s of slack is inside the flat 120s bound but is three times the stub's own length: on a
        # short feature the bound only pairs a delta that is also a fraction of the feature's runtime.
        features = [_feature("Test Movie", 7200), _feature("Interview", 94)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Stub", duration=23)]), catalog)

        match = result.title_matches[0]
        self.assertEqual(match.candidates, ())
        self.assertIsNone(match.selected)

    def test_a_short_feature_still_pairs_at_a_near_length(self):
        # The ratio bound tightens short features, it does not close them: 5s of slack on a 100s
        # feature passes both bounds.
        features = [_feature("Test Movie", 7200), _feature("Teaser", 100)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Teaser", duration=105)]), catalog)

        match = result.title_matches[0]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.feature.title, "Teaser")
        self.assertEqual(match.runtime_delta, 5)

    def test_a_delta_beyond_a_tenth_of_the_feature_does_not_pair(self):
        # 45s of slack on a 400s feature is inside the flat 120s bound but past a tenth of the
        # feature: the bound alone does not bridge it, so the title takes no name.
        features = [_feature("Test Movie", 7200), _feature("Teaser", 400)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Teaser", duration=445)]), catalog)

        match = result.title_matches[0]
        self.assertEqual(match.candidates, ())
        self.assertIsNone(match.selected)

    def test_a_delta_within_a_tenth_of_the_feature_still_pairs(self):
        # 36s of slack on a 400s feature is inside a tenth of it: the tightened bound still pairs.
        features = [_feature("Test Movie", 7200), _feature("Teaser", 400)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Teaser", duration=436)]), catalog)

        match = result.title_matches[0]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.feature.title, "Teaser")
        self.assertEqual(match.runtime_delta, 36)

    def test_a_long_feature_keeps_the_absolute_bound(self):
        # 120s of slack on a two-hour feature is inside the bound and a rounding error against the
        # runtime: the long-feature behaviour is unchanged.
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7320)]), catalog)

        match = result.title_matches[0]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.runtime_delta, 120)

    def test_runtime_band_sets_candidate_confidence(self):
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        tight = match_disc(make_disc([make_title(0, "Movie", duration=7203)]), catalog).title_matches[0]
        loose = match_disc(make_disc([make_title(0, "Movie", duration=7260)]), catalog).title_matches[0]

        self.assertAlmostEqual(tight.selected.confidence, 0.95)
        self.assertAlmostEqual(loose.selected.confidence, 0.4)
        # The candidate carries the feature's runtime so the review UI can tell candidates apart.
        self.assertEqual(tight.selected.runtime_seconds, 7200)

    def test_equidistant_features_leave_the_title_unresolved(self):
        # The title sits midway between two features within the ambiguity margin, so runtime picks neither.
        features = [_feature("Version A", 7200), _feature("Version B", 7204)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7202)]), catalog)

        match = result.title_matches[0]
        self.assertIsNone(match.selected)
        self.assertEqual(len(match.candidates), 2)
        self.assertIn("ambiguous", " ".join(match.evidence))

    def test_an_exact_match_resolves_despite_a_close_runner_up(self):
        # The title matches Version A to the second; Version B is 4s further, so runtime separates them.
        features = [_feature("Version A", 7200), _feature("Version B", 7204)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        match = result.title_matches[0]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.feature.title, "Version A")
        self.assertEqual(match.runtime_delta, 0)

    def test_features_with_identical_runtimes_stay_ambiguous(self):
        # Two features at the same runtime cannot be told apart even by an exact match.
        features = [_feature("Version A", 7200), _feature("Version B", 7200)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        match = result.title_matches[0]
        self.assertIsNone(match.selected)
        self.assertEqual(len(match.candidates), 2)
        self.assertIn("ambiguous", " ".join(match.evidence))

    def test_a_feature_held_by_another_title_is_not_an_ambiguity(self):
        # The intro title sits 8s from the intro and 6s from a trailer, but the trailer is held by a
        # title that matches it to the second — the only feature left for this one is the intro.
        features = [_feature("Test Movie", 7200), _feature("Teaser Trailer", 169), _feature("Audio Intro", 171)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Movie", duration=7200), make_title(1, "Trailer", duration=169),
                 make_title(2, "Intro", duration=163)]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Teaser Trailer")
        self.assertEqual(by_key["scan-1:2"].feature.title, "Audio Intro")
        self.assertEqual(by_key["scan-1:2"].runtime_delta, 8)

    def test_a_partial_pairing_is_low_confidence(self):
        features = [_feature("Test Movie", 7200)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Mystery", duration=60)]), catalog
        )

        self.assertEqual(result.confidence, CONF_LOW)


class NamePairingTests(unittest.TestCase):
    """The name-overlap pass: a page feature with neither runtime nor image count pairs on its
    label's words against the title's names — the precision row's description among them."""

    def _cuts_catalog(self):
        features = [_feature("Movie - Director's Cut"), _feature("Movie - Theatrical Cut")]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        return _FakeCatalog([_search_result()], {1: film})

    def test_the_name_bridge_places_runtime_less_cuts(self):
        # The page lists both cuts without runtimes; the precision rows name them, and each title
        # pairs with the cut its names carry.
        catalog = self._cuts_catalog()
        precision = _precision_match(
            [
                _pairing("scan-1:0", _discdb_title(index=0, description="Movie - Director's Cut")),
                _pairing("scan-1:1", _discdb_title(index=1, description="Movie - Theatrical Cut")),
            ]
        )
        disc = make_disc(
            [
                make_title(0, "Movie", duration=8158, video="3840x2160"),
                make_title(1, "Movie", duration=7800, video="3840x2160"),
            ]
        )

        result = match_disc(disc, catalog, precision=(precision,))

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Movie - Director's Cut")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Movie - Theatrical Cut")
        # The precision row names the cut, so it becomes the selected evidence.
        self.assertEqual(by_key["scan-1:0"].selected.source, SOURCE_THEDISCDB)
        self.assertIn("no runtime", " ".join(by_key["scan-1:0"].evidence))

    def test_without_a_naming_source_the_bridge_has_nothing_to_pair(self):
        # The same page without precision: the title's own name overlaps one word ("Movie"), below
        # the minimum, so the name pass places nothing — the cut-order guess places the cuts instead
        # (see CutOrderTests).
        catalog = self._cuts_catalog()
        disc = make_disc(
            [
                make_title(0, "Movie", duration=8158, video="3840x2160"),
                make_title(1, "Movie", duration=7800, video="3840x2160"),
            ]
        )

        result = match_disc(disc, catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Movie - Director's Cut")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Movie - Theatrical Cut")

    def test_a_tied_name_overlap_stands_down(self):
        # Two features whose labels carry the same words fit the title equally: the overlap is no
        # better than runtime at telling them apart, so the title is left unresolved.
        features = [_feature("Movie Remastered"), _feature("Remastered Movie")]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie Remastered", duration=7200)]), catalog)

        match = result.title_matches[0]
        self.assertIsNone(match.selected)
        self.assertEqual(match.candidates, ())


class NameCorroborationTests(unittest.TestCase):
    """Ambiguity corroboration: when runtime leaves an assigned title between free features, a unique
    token overlap — the title's names against a feature's label, the precision row's description
    among them — singles the selection out instead of the review wait."""

    def test_a_unique_name_overlap_resolves_a_runtime_tie(self):
        # The title sits 1s from either trailer, but only "Teaser Trailer" shares the title's words.
        features = [_feature("Teaser Trailer", 169), _feature("Final Trailer", 171)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Teaser Trailer", duration=170)]), catalog)

        match = result.title_matches[0]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.feature.title, "Teaser Trailer")
        self.assertEqual(match.runtime_delta, 1)
        self.assertIn("match the title's names", " ".join(match.evidence))

    def test_a_tied_name_overlap_stays_for_review(self):
        # Both features carry the title's words, so the overlap tells them apart no better than
        # runtime does — the title waits for review.
        features = [_feature("Scene Extended", 7200), _feature("Extended Scene", 7204)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Extended Scene", duration=7202)]), catalog)

        match = result.title_matches[0]
        self.assertIsNone(match.selected)
        self.assertIn("ambiguous", " ".join(match.evidence))

    def test_an_overlap_below_the_minimum_stays_for_review(self):
        # One shared word is below the name pass's bar, so corroboration singles nothing out.
        features = [_feature("Teaser Trailer", 169), _feature("Something Else", 171)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Trailer", duration=170)]), catalog)

        match = result.title_matches[0]
        self.assertIsNone(match.selected)
        self.assertIn("ambiguous", " ".join(match.evidence))

    def test_the_precision_names_join_the_overlap(self):
        # The title's own name shares one word with each feature; the precision row's description
        # carries the second word that separates them, and the row stays the selected evidence.
        features = [_feature("Director Interview", 7200), _feature("Cast Interview", 7204)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(index=0, description="Director Interview"))]
        )

        result = match_disc(
            make_disc([make_title(0, "Interview", duration=7202)]), catalog, precision=(precision,)
        )

        match = result.title_matches[0]
        self.assertEqual(match.feature.title, "Director Interview")
        self.assertEqual(match.selected.source, SOURCE_THEDISCDB)
        # Without the precision row the overlap is 1-to-1 and the title waits for review.
        plain = match_disc(make_disc([make_title(0, "Interview", duration=7202)]), catalog)
        self.assertIsNone(plain.title_matches[0].selected)

    def test_an_earlier_title_keeps_the_singled_out_feature(self):
        # Both titles sit ambiguously among the same features. The earlier one's names single out
        # "Documentary Special"; the later one's no longer single anything out, so it waits for
        # review rather than taking the feature the earlier title claimed.
        features = [
            _feature("Making Of", 197),
            _feature("Documentary Special", 200),
            _feature("Making Of Extended", 204),
        ]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Documentary Special Preview", duration=198),
                 make_title(1, "Documentary Special Featurette", duration=203)]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Documentary Special")
        self.assertIn("match the title's names", " ".join(by_key["scan-1:0"].evidence))
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertIn("ambiguous", " ".join(by_key["scan-1:1"].evidence))


class CutOrderTests(unittest.TestCase):
    """The cut-order guess: the page lists the disc's cuts without runtimes and the disc's leftover
    feature-length titles mirror them — the shortest stands as the theatrical cut, and the page's
    other cut pairs when it names exactly two."""

    def _catalog(self, *features):
        film = _film(releases=[_release(discs=[_disc_entry(features=list(features))])])
        return _FakeCatalog([_search_result()], {1: film})

    def _two_cut_catalog(self):
        return self._catalog(_feature("Movie - Director's Cut"), _feature("Movie - Theatrical Cut"))

    def _disc(self, *durations):
        return make_disc(
            [
                make_title(index, "Movie", duration=duration, video="3840x2160")
                for index, duration in enumerate(durations)
            ]
        )

    def test_the_guess_places_the_shorter_title_as_the_theatrical_cut(self):
        catalog = self._two_cut_catalog()

        result = match_disc(self._disc(8158, 7800), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Movie - Director's Cut")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Movie - Theatrical Cut")
        self.assertTrue(by_key["scan-1:0"].selected.named)
        self.assertIn("the longer title stands as the other cut", " ".join(by_key["scan-1:0"].evidence))
        self.assertIn("the shorter title stands as the theatrical cut", " ".join(by_key["scan-1:1"].evidence))

    def test_the_guess_fires_on_version_worded_features_too(self):
        # "Version" and "cut" say the same thing: a page whose entries say "Version" places its
        # cuts like one that says "Cut".
        catalog = self._catalog(
            _feature("Movie - Director's Version"), _feature("Movie - Theatrical Version")
        )

        result = match_disc(self._disc(8158, 7800), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Movie - Director's Version")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Movie - Theatrical Version")
        self.assertTrue(by_key["scan-1:1"].selected.named)

    def test_the_guess_fires_on_edition_worded_features_too(self):
        # "Edition" is the third word for the same thing: a page whose entries say "Edition"
        # places its cuts like one that says "Cut".
        catalog = self._catalog(
            _feature("Movie - Director's Edition"), _feature("Movie - Theatrical Edition")
        )

        result = match_disc(self._disc(8158, 7800), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Movie - Director's Edition")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Movie - Theatrical Edition")
        self.assertTrue(by_key["scan-1:1"].selected.named)

    def test_the_guess_stands_down_without_a_theatrical_anchor(self):
        # Two cuts, neither theatrical: nothing the page says fixes which cut runs shorter.
        catalog = self._catalog(_feature("Movie - Director's Cut"), _feature("Movie - Extended Cut"))

        result = match_disc(self._disc(8158, 7800), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertIsNone(by_key["scan-1:0"].selected)
        self.assertIsNone(by_key["scan-1:1"].selected)

    def test_the_guess_stands_down_when_a_third_title_clutters_the_window(self):
        # Three feature-length titles within the window: the shape no longer says which two are
        # the cuts, and the third may be a featurette rather than a cut.
        catalog = self._two_cut_catalog()

        result = match_disc(self._disc(8158, 7800, 7000), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertIsNone(by_key["scan-1:0"].selected)
        self.assertIsNone(by_key["scan-1:1"].selected)

    def test_a_title_outside_the_window_no_longer_clutters_the_guess(self):
        # A third title further than half an hour under the film is no cut of it: the two real
        # cuts still cluster, and the far title stays unplaced.
        catalog = self._two_cut_catalog()

        result = match_disc(self._disc(8158, 7800, 5000), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Movie - Director's Cut")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Movie - Theatrical Cut")
        self.assertIsNone(by_key["scan-1:2"].selected)

    def test_the_guess_stands_down_when_the_titles_do_not_cluster(self):
        # One feature-length title and one short one: the short title is no cut of the film.
        catalog = self._two_cut_catalog()
        disc = make_disc([make_title(0, "Movie", duration=8158, video="3840x2160"),
                          make_title(1, "Trailer", duration=180)])

        result = match_disc(disc, catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertIsNone(by_key["scan-1:0"].selected)

    def test_the_guess_stands_down_when_the_runtimes_tie(self):
        # Two titles at one runtime: shorter and longer say nothing about which stands for which.
        catalog = self._two_cut_catalog()

        result = match_disc(self._disc(8158, 8158), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertIsNone(by_key["scan-1:0"].selected)
        self.assertIsNone(by_key["scan-1:1"].selected)

    def test_three_cuts_place_the_theatrical_and_leave_the_rest_unnamed(self):
        # The page names three cuts and the disc mirrors them: the shortest stands as the
        # theatrical cut, and which of the disc's other titles carries the director's or the
        # extended cut, nothing says — those wait unnamed.
        catalog = self._catalog(
            _feature("Movie - Director's Cut"),
            _feature("Movie - Theatrical Cut"),
            _feature("Movie - Extended Cut"),
        )

        result = match_disc(self._disc(8158, 7800, 7500), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:2"].feature.title, "Movie - Theatrical Cut")
        self.assertTrue(by_key["scan-1:2"].selected.named)
        self.assertIn("the shorter title stands as the theatrical cut", " ".join(by_key["scan-1:2"].evidence))
        self.assertIsNone(by_key["scan-1:0"].selected)
        self.assertIsNone(by_key["scan-1:1"].selected)

    def test_three_cuts_on_a_disc_holding_two_stand_down(self):
        # The page names three cuts but the disc carries two feature-length titles: the shape does
        # not mirror, and even the theatrical placement waits.
        catalog = self._catalog(
            _feature("Movie - Director's Cut"),
            _feature("Movie - Theatrical Cut"),
            _feature("Movie - Extended Cut"),
        )

        result = match_disc(self._disc(8158, 7500), catalog)

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertIsNone(by_key["scan-1:0"].selected)
        self.assertIsNone(by_key["scan-1:1"].selected)


class CommentaryEntryPairingTests(unittest.TestCase):
    def test_a_title_at_an_entries_exact_runtime_pairs_to_it(self):
        # The page lists the disc's alternate opening under its commentaries — it carries optional
        # commentary — with the entry's runtime; the features list holds no such feature.
        entries = (_feature("Alternate Opening", 194, commentary="Commentary by Casey Mercer"),)
        film = _film(
            releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)], commentaries=entries)])]
        )
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Alternate Opening", duration=194)]),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        match = by_key["scan-1:1"]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.selected.label, "Alternate Opening")
        self.assertEqual(match.feature.title, "Alternate Opening")
        self.assertEqual(match.feature.commentary, "Commentary by Casey Mercer")
        self.assertEqual(match.runtime_delta, 0)

    def test_an_untimed_entry_pairs_no_title(self):
        # An untimed entry names a track of a title already placed, not a title of its own: with no
        # runtime to match, it places nothing.
        entries = (_feature("Commentary by Casey Mercer and the cast"),)
        film = _film(
            releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)], commentaries=entries)])]
        )
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Alternate Opening", duration=194)]),
            catalog,
        )

        self.assertIsNone(result.title_matches[1].feature)
        self.assertIsNone(result.title_matches[1].selected)

    def test_a_near_but_not_exact_runtime_does_not_take_an_entry(self):
        # The entry pass pairs on the exact second only: a title a few seconds off is no more the
        # entry than any other near title, and the loose runtime tolerance would mis-pair it.
        entries = (_feature("Alternate Opening", 194, commentary="Commentary by Casey Mercer"),)
        film = _film(
            releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)], commentaries=entries)])]
        )
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Alternate Opening", duration=190)]),
            catalog,
        )

        self.assertIsNone(result.title_matches[1].feature)
        self.assertIsNone(result.title_matches[1].selected)

    def test_an_entry_is_used_once(self):
        # Two titles at the entry's exact runtime: the first in title order takes it, the second
        # finds the entry used and stands unmatched.
        entries = (_feature("Alternate Opening", 194, commentary="Commentary by Casey Mercer"),)
        film = _film(
            releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)], commentaries=entries)])]
        )
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([
                make_title(0, "Movie", duration=7200),
                make_title(1, "Alternate Opening", duration=194),
                make_title(2, "Alternate Opening", duration=194),
            ]),
            catalog,
        )

        self.assertEqual(result.title_matches[1].feature.title, "Alternate Opening")
        self.assertIsNone(result.title_matches[2].feature)

    def test_an_entry_placed_title_is_not_rescued_from_a_sibling(self):
        # Two discs of one release: the scan's disc lists the title under its commentaries, the
        # sibling lists it as a feature. The entry placement stands — rescue leaves placed titles
        # alone, and the entry's note tells it from the sibling's feature.
        entries = (_feature("Alternate Opening", 194, commentary="Commentary by Casey Mercer"),)
        film = _film(releases=[_release(discs=[
            _disc_entry(number=1, features=[_feature("Test Movie", 7200)], commentaries=entries),
            _disc_entry(number=2, features=[_feature("Test Movie", 7200), _feature("Alternate Opening", 194)]),
        ])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Alternate Opening", duration=194)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertEqual(match.feature.title, "Alternate Opening")
        self.assertEqual(match.feature.commentary, "Commentary by Casey Mercer")


class DiscSelectionTests(unittest.TestCase):
    def test_the_disc_that_fits_the_titles_wins(self):
        # Disc 1 is the extras disc; disc 2 holds the film. The scan is the film disc.
        extras = _disc_entry(number=1, is_film=False, features=[_feature("Trailer", 120)])
        movie = _disc_entry(number=2, is_film=True, features=[_feature("Test Movie", 7200)])
        film = _film(releases=[_release(discs=[extras, movie])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        self.assertEqual(result.disc.number, 2)
        self.assertEqual(result.title_matches[0].feature.title, "Test Movie")

    def test_a_disc_placing_the_film_beats_a_busier_extras_disc(self):
        # The extras disc pairs more titles, but not the scan's longest one: placing the film
        # decides the disc, and the extras it left behind are rescued from the siblings.
        film_disc = _disc_entry(number=1, is_film=True, features=[_feature("Test Movie", 7200)])
        extras = _disc_entry(
            number=2, is_film=False,
            features=[_feature("Making Of", 1200), _feature("Teaser", 100), _feature("Trailer", 120)],
        )
        film = _film(releases=[_release(discs=[film_disc, extras])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200),
                 make_title(2, "Teaser", duration=100)]
            ),
            catalog,
        )

        self.assertEqual(result.disc.number, 1)
        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Making Of")
        self.assertEqual(by_key["scan-1:2"].feature.title, "Teaser")
        self.assertIn("2 title(s) matched from sibling discs", " ".join(result.evidence))

    def test_a_4k_scan_prefers_the_4k_disc_of_the_same_release(self):
        # Both discs place the film; the plain Blu-ray disc lists more extras, but the scan is 4K
        # and the format match outranks the pair count.
        uhd = _disc_entry(
            number=1, format="Blu-ray 4K",
            features=[_feature("Test Movie", 7200), _feature("Extra One", 300)],
        )
        plain = _disc_entry(
            number=2, format="Blu-ray",
            features=[
                _feature("Test Movie", 7200), _feature("Extra One", 300),
                _feature("Extra Two", 120), _feature("Extra Three", 90),
            ],
        )
        film = _film(releases=[_release(discs=[uhd, plain])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [
                    make_title(0, "Movie", duration=7200, video="3840x2160"),
                    make_title(1, "Extra One", duration=300),
                    make_title(2, "Extra Two", duration=120),
                    make_title(3, "Extra Three", duration=90),
                ]
            ),
            catalog,
        )

        self.assertEqual(result.disc.number, 1)


class CrossFillTests(unittest.TestCase):
    def test_a_missing_runtime_is_cross_filled_from_a_sibling_disc(self):
        # The chosen disc's page lists the featurette without a runtime; the extras disc of the
        # same release lists it with one, so the title pairs instead of going unmatched.
        disc_1 = _disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Making Of", None)])
        disc_2 = _disc_entry(number=2, is_film=False, features=[_feature("Making Of", 1200)])
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 1)
        self.assertEqual(by_key["scan-1:1"].feature.title, "Making Of")
        self.assertIn("cross-filled", " ".join(by_key["scan-1:1"].evidence))
        self.assertIn("cross-filled from sibling discs", " ".join(result.evidence))

    def test_siblings_that_disagree_leave_the_runtime_unfilled_and_flagged(self):
        disc_1 = _disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Making Of", None)])
        disc_2 = _disc_entry(number=2, is_film=False, features=[_feature("Making Of", 1200)])
        disc_3 = _disc_entry(number=3, is_film=False, features=[_feature("Making Of", 1300)])
        film = _film(releases=[_release(discs=[disc_1, disc_2, disc_3])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 1)  # the film disc wins the tie on is_film
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertIn("disagree", " ".join(result.evidence))
        self.assertIn("1200s", " ".join(result.evidence))
        self.assertIn("1300s", " ".join(result.evidence))

    def test_the_closest_sibling_is_cited_first(self):
        # The same release's disc 2 and the other release's disc both list the featurette at 1200s;
        # the fill note cites the same-release sibling.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[
                _disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Making Of", None)]),
                _disc_entry(number=2, is_film=False, features=[_feature("Making Of", 1200)]),
            ],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, features=[_feature("Making Of", 1200)])],
        )
        film = _film(releases=[europe, america])  # Europe listed first; America still preferred
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.release.name, "Blu-ray ALL America - Test")
        evidence = " ".join(by_key["scan-1:1"].evidence)
        self.assertIn("disc 2 of 'Blu-ray ALL America - Test'", evidence)
        self.assertNotIn("Europe", evidence)

    def test_parentheticals_do_not_break_feature_identity(self):
        disc_1 = _disc_entry(
            number=1,
            features=[_feature("Mask Test", 6000), _feature("Bonus Mask (with optional commentary)", None)],
        )
        disc_2 = _disc_entry(number=2, is_film=False, features=[_feature("Bonus Mask", 900)])
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=6000), make_title(1, "Bonus", duration=900)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Bonus Mask (with optional commentary)")
        self.assertIn("cross-filled", " ".join(by_key["scan-1:1"].evidence))

    def test_an_existing_runtime_is_never_overwritten(self):
        disc_1 = _disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Making Of", 1200)])
        disc_2 = _disc_entry(number=2, is_film=False, features=[_feature("Making Of", 9999)])
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 1)
        self.assertEqual(by_key["scan-1:1"].feature.runtime_seconds, 1200)
        self.assertNotIn("cross-filled", " ".join(result.evidence))

    def test_a_grouped_feature_is_split_into_its_siblings_pieces(self):
        # The chosen disc groups two extras into one entry without a runtime; the same release's
        # extras disc lists them separately, so the group is replaced by its pieces and both pair.
        disc_1 = _disc_entry(
            number=1,
            features=[_feature("Test Movie", 7200), _feature("Gallery with Intro (3:00 + 5:00)", None)],
        )
        disc_2 = _disc_entry(number=2, is_film=False, features=[_feature("Gallery", 300), _feature("Intro", 180)])
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Movie", duration=7200), make_title(1, "Gallery", duration=300),
                 make_title(2, "Intro", duration=180)]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 1)
        self.assertEqual(by_key["scan-1:1"].feature.title, "Gallery")
        self.assertEqual(by_key["scan-1:2"].feature.title, "Intro")
        self.assertIn("split in from disc 2 of 'Blu-ray ALL America - Test'", " ".join(by_key["scan-1:1"].evidence))
        self.assertIn("split into 2 piece(s) from disc 2", " ".join(result.evidence))

    def test_a_group_split_reaches_across_releases(self):
        # The chosen disc's group entry names pieces a regional release lists separately; the split
        # comes from that release, cited even though it is listed after the chosen one.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[
                _disc_entry(
                    number=1, features=[_feature("Test Movie", 7200), _feature("Photo Gallery with Audio Intro", None)]
                )
            ],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, features=[_feature("Photo Gallery", 600), _feature("Audio Intro", 171)])],
        )
        film = _film(releases=[europe, america])  # Europe listed first; America still preferred
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Movie", duration=7200), make_title(1, "Gallery", duration=602),
                 make_title(2, "Intro", duration=169)]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.release.name, "Blu-ray ALL America - Test")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Photo Gallery")
        self.assertIn("split in from disc 1 of 'Blu-ray ALL Europe - Test'", " ".join(by_key["scan-1:2"].evidence))
        self.assertIn("split into 2 piece(s) from disc 1 of 'Blu-ray ALL Europe - Test'", " ".join(result.evidence))

    def test_a_group_split_ignores_sibling_copies_without_a_runtime(self):
        # One release carries another copy of the group without a runtime — it names nothing the
        # split can use; the pieces come from the farther release that lists them with runtimes.
        europe = _release(
            name="Blu-ray ALL Europe - Test", discs=[_disc_entry(number=1, features=[_feature("Gallery with Intro", None)])]
        )
        japan = _release(
            name="Blu-ray ALL Japan - Test", discs=[_disc_entry(number=1, features=[_feature("Gallery", 600), _feature("Intro", 180)])]
        )
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[_disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Gallery with Intro", None)])],
        )
        film = _film(releases=[europe, japan, america])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Movie", duration=7200), make_title(1, "Gallery", duration=600),
                 make_title(2, "Intro", duration=180)]
            ),
            catalog,
        )

        self.assertEqual(result.release.name, "Blu-ray ALL America - Test")
        self.assertEqual(result.disc.number, 1)
        self.assertIn("split into 2 piece(s) from disc 1 of 'Blu-ray ALL Japan - Test'", " ".join(result.evidence))
        self.assertNotIn("Europe", " ".join(result.evidence))

    def test_a_group_whose_pieces_are_not_named_stays_unfilled(self):
        # A group of trailers is not the same feature as one trailer listed separately: without
        # stemming, "Trailers" does not name "Unreleased Teaser Trailer", so nothing splits in.
        disc_1 = _disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Trailers", None)])
        disc_2 = _disc_entry(
            number=2, is_film=False, features=[_feature("Unreleased Teaser Trailer", 101), _feature("Gag Reel", 300)]
        )
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Mystery", duration=500)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 1)
        self.assertNotIn("split", " ".join(result.evidence))
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertEqual(by_key["scan-1:1"].candidates, ())

    def test_an_exact_name_fills_before_a_group_splits(self):
        # A sibling that lists the group under its own name with a runtime fills it; the pieces the
        # same sibling lists separately do not split in — the exact name wins.
        disc_1 = _disc_entry(
            number=1, features=[_feature("Test Movie", 7200), _feature("Gallery with Intro", None)]
        )
        disc_2 = _disc_entry(
            number=2,
            is_film=False,
            features=[_feature("Gallery with Intro", 1200), _feature("Gallery", 300), _feature("Intro", 180)],
        )
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Gallery", duration=1200)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Gallery with Intro")
        self.assertIn("cross-filled", " ".join(by_key["scan-1:1"].evidence))
        self.assertNotIn("split", " ".join(result.evidence))

    def test_a_plus_joined_runtime_expands_into_parts_that_pair(self):
        # The listing carries the combined entry with no runtime of its own; its "+"-joined parts are
        # the disc's separate titles, so the entry expands and both scan titles pair at delta 0,
        # each keeping the entry's full title.
        disc_1 = _disc_entry(
            number=1,
            features=[_feature("Test Movie", 7200), _feature("Gallery with Intro", None, runtime_parts=(300, 180))],
        )
        film = _film(releases=[_release(discs=[disc_1])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [
                    make_title(0, "Movie", duration=7200),
                    make_title(1, "Gallery", duration=300),
                    make_title(2, "Intro", duration=180),
                ]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Gallery with Intro")
        self.assertEqual(by_key["scan-1:2"].feature.title, "Gallery with Intro")
        self.assertEqual(by_key["scan-1:1"].runtime_delta, 0)
        self.assertEqual(by_key["scan-1:2"].runtime_delta, 0)
        self.assertIn("part 1 of 2", " ".join(by_key["scan-1:1"].evidence))
        self.assertIn("part 2 of 2", " ".join(by_key["scan-1:2"].evidence))
        self.assertIn("combined-runtime feature 'Gallery with Intro' expanded into 2 part(s)", " ".join(result.evidence))

    def test_parts_precede_a_sibling_runtime_for_the_same_entry(self):
        # A sibling lists the combined title with one runtime, but the entry's own parts are the
        # more direct evidence: they expand, and no cross-fill is cited.
        disc_1 = _disc_entry(
            number=1,
            features=[_feature("Test Movie", 7200), _feature("Gallery with Intro", None, runtime_parts=(300, 180))],
        )
        disc_2 = _disc_entry(number=2, is_film=False, features=[_feature("Gallery with Intro", 480)])
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [
                    make_title(0, "Movie", duration=7200),
                    make_title(1, "Gallery", duration=300),
                    make_title(2, "Intro", duration=180),
                ]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Gallery with Intro")
        self.assertEqual(by_key["scan-1:2"].feature.title, "Gallery with Intro")
        self.assertIn("expanded into 2 part(s)", " ".join(result.evidence))
        self.assertNotIn("cross-filled", " ".join(result.evidence))

    def test_a_known_disc_type_combines_only_with_same_type_siblings(self):
        # A 4K scan on a combo page whose extras disc is the Blu-ray layer: the fill has no
        # same-type sibling to draw on, so the featurette stays unresolved rather than taking the
        # other type's runtime — a 4K disc's extras are not the Blu-ray's.
        disc_1 = _disc_entry(
            number=1, format="4K", features=[_feature("Test Movie", 7200), _feature("Making Of", None)]
        )
        disc_2 = _disc_entry(number=2, is_film=False, format="Blu-ray", features=[_feature("Making Of", 1200)])
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [
                    make_title(0, "Movie", duration=7200, video="3840x2160"),
                    make_title(1, "Making Of", duration=1200),
                ]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 1)
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertNotIn("cross-filled", " ".join(result.evidence))
        self.assertNotIn("matched from sibling discs", " ".join(result.evidence))

    def test_combined_mode_fills_from_same_type_siblings_of_other_releases(self):
        # The page's other release carries the same type's extras disc: combined mode spans the
        # releases, so the 4K scan's missing runtime fills from the Europe release's 4K disc.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[
                _disc_entry(
                    number=1, format="4K",
                    features=[_feature("Test Movie", 7200), _feature("Making Of", None)],
                )
            ],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, format="4K", is_film=False, features=[_feature("Making Of", 1200)])],
        )
        film = _film(releases=[europe, america])  # Europe listed first; America still preferred
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [
                    make_title(0, "Movie", duration=7200, video="3840x2160"),
                    make_title(1, "Making Of", duration=1200),
                ]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.release.name, "Blu-ray ALL America - Test")
        self.assertEqual(by_key["scan-1:1"].feature.title, "Making Of")
        self.assertIn("disc 1 of 'Blu-ray ALL Europe - Test'", " ".join(by_key["scan-1:1"].evidence))

    def test_a_scan_of_unknown_type_keeps_every_sibling(self):
        # No resolution and no drive type: there is no basis to filter on, so the Blu-ray sibling
        # still fills the 4K-formatted disc's gap — the filter only stands on a known type.
        disc_1 = _disc_entry(number=1, format="4K", features=[_feature("Test Movie", 7200), _feature("Making Of", None)])
        disc_2 = _disc_entry(number=2, is_film=False, format="Blu-ray", features=[_feature("Making Of", 1200)])
        film = _film(releases=[_release(discs=[disc_1, disc_2])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [
                    make_title(0, "Movie", duration=7200, video=None),
                    make_title(1, "Making Of", duration=1200, video=None),
                ]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Making Of")
        self.assertIn("cross-filled", " ".join(by_key["scan-1:1"].evidence))


class SiblingRescueTests(unittest.TestCase):
    def test_a_title_the_release_lists_nothing_for_is_matched_from_a_sibling(self):
        # The chosen disc's page lists no gallery entry at all; a sibling release lists the
        # feature, so the scan's gallery title pairs from there instead of going unmatched.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[_disc_entry(number=1, features=[_feature("Test Movie", 7200)])],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, features=[_feature("Gallery", 600), _feature("Intro", 171)])],
        )
        film = _film(releases=[america, europe])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Movie", duration=7200), make_title(1, "Gallery", duration=602),
                 make_title(2, "Intro", duration=169)]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 1)
        self.assertEqual(by_key["scan-1:1"].feature.title, "Gallery")
        self.assertEqual(by_key["scan-1:1"].runtime_delta, 2)
        self.assertIn("not on the chosen disc", " ".join(by_key["scan-1:1"].evidence))
        self.assertIn("disc 1 of 'Blu-ray ALL Europe - Test'", " ".join(by_key["scan-1:1"].evidence))
        self.assertEqual(by_key["scan-1:2"].feature.title, "Intro")
        self.assertIn("2 title(s) matched from sibling discs", " ".join(result.evidence))

    def test_rescue_does_not_bridge_a_stub_to_a_longer_sibling_feature(self):
        # The same ratio bound guards the rescue: a 23s title is inside the flat 120s bound of a
        # 94s sibling feature but three times its own length, so nothing is rescued.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[_disc_entry(number=1, features=[_feature("Test Movie", 7200)])],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, features=[_feature("Interview", 94)])],
        )
        film = _film(releases=[america, europe])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Stub", duration=23)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Test Movie")
        self.assertEqual(by_key["scan-1:1"].selected, None)
        self.assertEqual(by_key["scan-1:1"].candidates, ())
        self.assertNotIn("matched from sibling", " ".join(result.evidence))

    def test_a_sibling_feature_goes_to_the_closest_title(self):
        # Two scan titles sit near one sibling feature; the closer takes it and the other stays
        # unmatched — a feature is not handed to a worse fit just because it is free.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[_disc_entry(number=1, features=[_feature("Test Movie", 7200)])],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, features=[_feature("Gallery", 600)])],
        )
        film = _film(releases=[america, europe])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc(
                [make_title(0, "Movie", duration=7200), make_title(1, "Gallery Near", duration=600),
                 make_title(2, "Gallery Further", duration=590)]
            ),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Gallery")
        self.assertEqual(by_key["scan-1:1"].runtime_delta, 0)
        self.assertIsNone(by_key["scan-1:2"].selected)
        self.assertIn("1 title(s) matched from sibling discs", " ".join(result.evidence))

    def test_a_rescue_skips_a_feature_the_discs_listing_already_covers(self):
        # The disc lists the gallery itself and another title holds it; a sibling's copy of the
        # same feature is not offered to the leftover title — the listing already covers the name.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[_disc_entry(number=1, features=[_feature("Gallery", 1093)])],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, features=[_feature("Gallery", 1093)])],
        )
        film = _film(releases=[america, europe])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Gallery One", duration=1093), make_title(1, "Gallery Two", duration=1095)]),
            catalog,
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].feature.title, "Gallery")
        self.assertEqual(by_key["scan-1:0"].runtime_delta, 0)
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertIn("paired to another title", " ".join(by_key["scan-1:1"].evidence))
        self.assertNotIn("matched from sibling", " ".join(result.evidence))

    def test_an_ambiguous_sibling_choice_is_left_for_review(self):
        # Two sibling features sit within the margin of each other for one title; runtime cannot
        # separate them, so the title is left unresolved with both options visible.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[_disc_entry(number=1, features=[_feature("Test Movie", 7200)])],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[
                _disc_entry(number=1, features=[_feature("Gallery Part One", 600), _feature("Gallery Part Two", 604)])
            ],
        )
        film = _film(releases=[america, europe])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Mystery", duration=602)]), catalog
        )

        match = {m.scan_local_key: m for m in result.title_matches}["scan-1:1"]
        self.assertIsNone(match.selected)
        self.assertEqual(len(match.candidates), 2)
        self.assertIn("ambiguous", " ".join(match.evidence))

    def test_duplicate_listings_of_one_feature_do_not_make_a_rescue_ambiguous(self):
        # Two pressings of the page list the same gallery, one with a parenthetical: the listings
        # collapse to one feature, so the title pairs instead of falling into the ambiguity margin.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[_disc_entry(number=1, features=[_feature("Test Movie", 7200)])],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, features=[_feature("Gallery", 201)])],
        )
        asia = _release(
            name="Blu-ray ALL Asia - Test",
            discs=[_disc_entry(number=1, features=[_feature("Gallery (Extended)", 200)])],
        )
        film = _film(releases=[america, europe, asia])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Gallery", duration=202)]), catalog
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].feature.title, "Gallery")
        self.assertEqual(by_key["scan-1:1"].runtime_delta, 1)
        self.assertIn("disc 1 of 'Blu-ray ALL Europe - Test'", " ".join(by_key["scan-1:1"].evidence))
        self.assertIn("1 title(s) matched from sibling discs", " ".join(result.evidence))


# -- the chapter pass ------------------------------------------------------------------------------


class ChapterPairingTests(unittest.TestCase):
    """A storyboard's disc title carries no runtime the page lists — image-only features have none —
    so the chapter count stands in: an image listing's count pairs to a title's chapters, exact
    counts first and a few off tolerated, each feature used at most once."""

    def _catalog(self, *features):
        film = _film(releases=[_release(discs=[_disc_entry(features=list(features))])])
        return _FakeCatalog([_search_result()], {1: film})

    def test_an_exact_chapter_count_pairs_with_an_image_only_feature(self):
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(16))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Storyboard", duration=20, chapters=16)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.selected.label, "Storyboard Sequence")
        self.assertIsNone(match.runtime_delta)  # chapters placed it, not a runtime
        self.assertEqual(match.selected.confidence, 0.7)
        self.assertIn("chapter count matches the feature's 16 images", " ".join(match.evidence))

    def test_a_near_chapter_count_pairs_weaker(self):
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(16))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Storyboard", duration=20, chapters=17)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.selected.confidence, 0.4)
        self.assertIn("chapter count within 1 of the feature's 16 images", " ".join(match.evidence))

    def test_a_chapter_count_beyond_the_tolerance_pairs_nothing(self):
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(16))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Storyboard", duration=20, chapters=20)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertIsNone(match.selected)
        self.assertIsNone(match.feature)

    def test_two_equal_counts_leave_the_title_for_review(self):
        # Two image-only features one chapter apart cannot be told apart for a title between them.
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(15), _storyboard(17))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Storyboard", duration=20, chapters=16)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertIsNone(match.selected)
        self.assertEqual(len(match.candidates), 2)
        self.assertIn("ambiguous", " ".join(match.evidence))

    def test_an_exact_count_separates_from_a_close_one(self):
        # The exact count with a strictly worse runner-up separates, as in the runtime pass.
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(16), _storyboard(18))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Storyboard", duration=20, chapters=16)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.selected.confidence, 0.7)

    def test_a_runtime_pairing_wins_over_a_chapter_count(self):
        # The title's chapters also fit the storyboard's count, but its runtime placed it on the
        # film: the selection stands. The storyboard still rides along among the candidates — an
        # exact runtime pairing can be a coincidence the chapter count exposes, and the review UI
        # can only offer what it sees.
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(16))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200, chapters=16)]),
            catalog,
        )

        match = result.title_matches[0]
        self.assertEqual(match.selected.label, "Test Movie")
        self.assertEqual(match.runtime_delta, 0)
        self.assertEqual(
            [candidate.label for candidate in match.candidates], ["Test Movie", "Storyboard Sequence"]
        )
        self.assertEqual(match.candidates[1].confidence, 0.7)
        self.assertIn("chapter count also matches Storyboard Sequence (16 images)", " ".join(match.evidence))

    def test_a_near_chapter_count_also_rides_along_as_an_alternative(self):
        # One chapter off still fits the storyboard's count: offered as the weaker alternative,
        # with the evidence saying it is a near fit rather than an exact one.
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(16))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200, chapters=17)]),
            catalog,
        )

        match = result.title_matches[0]
        self.assertEqual(match.selected.label, "Test Movie")
        self.assertEqual(
            [candidate.label for candidate in match.candidates], ["Test Movie", "Storyboard Sequence"]
        )
        self.assertEqual(match.candidates[1].confidence, 0.4)
        self.assertIn("chapter count is also within 1 of Storyboard Sequence (16 images)", " ".join(match.evidence))

    def test_a_title_the_runtime_left_unpaired_still_chapter_pairs(self):
        # The storyboard title's runtime is near nothing the page lists; the chapter count places it.
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(22))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Storyboard", duration=30, chapters=22)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.selected.label, "Storyboard Sequence")

    def test_the_evidence_notes_when_runtime_saw_features_but_placed_none(self):
        # The storyboard title's one runtime candidate is held by another title; the chapter count
        # places it, and the evidence says the runtime saw the feature but placed none on it.
        catalog = self._catalog(
            _feature("Test Movie", 7200), _feature("Extra One", 600), _feature("Far Extra", 2000),
            _storyboard(16),
        )

        result = match_disc(
            make_disc([
                make_title(0, "Movie", duration=7200, chapters=24),
                make_title(1, "Extra A", duration=600, chapters=10),
                make_title(2, "Extra B", duration=602, chapters=16),
            ]),
            catalog,
        )

        match = result.title_matches[2]
        self.assertIsNotNone(match.selected)
        self.assertEqual(match.selected.label, "Storyboard Sequence")
        self.assertIn(
            "runtime saw 1 feature(s) within tolerance but placed none on this title",
            " ".join(match.evidence),
        )

    def test_a_chapter_candidate_carries_its_parent_heading(self):
        # The heading a storyboard is listed under rides on the candidate, so the naming layer can
        # group the title under it.
        catalog = self._catalog(_feature("Test Movie", 7200), _storyboard(16, parent_title="Archives"))

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Storyboard", duration=20, chapters=16)]),
            catalog,
        )

        match = result.title_matches[1]
        self.assertEqual(match.selected.parent_title, "Archives")
        self.assertEqual(match.candidates[0].parent_title, "Archives")


class GroupFlowTests(unittest.TestCase):
    """Two titles whose chapter counts equal two image-only features' counts tie at the same fit,
    and the chapter greedy settles the tie in page order — arbitrary. Disc titles flow through the
    page's groups in order, so the immediate neighbors' matched headings decide: one side's
    neighbors flowing with the other feature's heading, and neither side's arguing for keeping,
    exchanges the two placements."""

    def _catalog(self, *features):
        film = _film(releases=[_release(discs=[_disc_entry(features=list(features))])])
        return _FakeCatalog([_search_result()], {1: film})

    def _features(self):
        return (
            _feature("Test Movie", 7200),
            _feature("Reel One", image_count=16, parent_title="Reel Sequences"),
            _feature("Reel Two", image_count=22, parent_title="Reel Sequences"),
            _feature("Vault Print", image_count=30, parent_title="Archive Vault"),
            _feature("Vault Card", image_count=8, parent_title="Archive Vault"),
            _feature("Vault Reel", image_count=12, parent_title="Archive Vault"),
            _feature("Vault Token", image_count=16, parent_title="Archive Vault"),
            _feature("Lobby Tour", 17, parent_title="Guided Tours"),
        )

    def _titles(self):
        return [
            make_title(0, "Movie", duration=7200, chapters=20),
            make_title(1, "Extra A", duration=3600, chapters=30),
            make_title(2, "Extra B", duration=3600, chapters=8),
            make_title(3, "Extra C", duration=16, chapters=16),
            make_title(4, "Extra D", duration=3600, chapters=12),
            make_title(5, "Extra E", duration=17, chapters=17),
            make_title(6, "Extra F", duration=16, chapters=16),
            make_title(7, "Extra G", duration=3600, chapters=22),
        ]

    def _disc(self):
        return make_disc(self._titles())

    def test_the_neighbors_groups_exchange_two_tied_placements(self):
        # The mirror of the wide test's swapped pair: a mid-run title sits among vault listings
        # and the second tied title beside the reel listing that follows, while the page order —
        # reel group first — places them the wrong way round.
        result = match_disc(self._disc(), self._catalog(*self._features()))

        # The greedy placed the mid-run title on the reel group's listing; the neighbors' vault
        # headings exchange it for the vault group's tied listing, and the second title takes the
        # reel one. The confident titles around them do not move.
        self.assertEqual(result.title_matches[3].selected.label, "Vault Token")
        self.assertEqual(result.title_matches[3].selected.parent_title, "Archive Vault")
        self.assertEqual(result.title_matches[3].selected.confidence, 0.7)
        self.assertEqual(result.title_matches[6].selected.label, "Reel One")
        self.assertEqual(result.title_matches[6].selected.parent_title, "Reel Sequences")
        self.assertEqual(result.title_matches[4].selected.label, "Vault Reel")
        self.assertEqual(result.title_matches[7].selected.label, "Reel Two")
        self.assertEqual(result.title_matches[5].selected.label, "Lobby Tour")
        for index in (3, 6):
            self.assertIn(
                "neighboring titles group with this feature's heading",
                " ".join(result.title_matches[index].evidence),
            )

    def test_one_groups_side_is_enough_to_exchange(self):
        # The mid-run title's vault neighbors flow the other way while the second tied title's
        # only neighbor is a third group's: one side flowing is enough — the two tied features
        # split between the two titles either way.
        result = match_disc(make_disc(self._titles()[:7]), self._catalog(*self._features()))

        self.assertEqual(result.title_matches[3].selected.label, "Vault Token")
        self.assertEqual(result.title_matches[6].selected.label, "Reel One")
        for index in (3, 6):
            self.assertIn(
                "neighboring titles group with this feature's heading",
                " ".join(result.title_matches[index].evidence),
            )

    def test_without_neighbor_evidence_the_page_order_stands(self):
        # The same tie with the neighbors' listings carrying no heading: nothing flows either way,
        # so the page order's placement stands and no exchange note rides the evidence.
        features = (
            _feature("Test Movie", 7200),
            _feature("Reel One", image_count=16, parent_title="Reel Sequences"),
            _feature("Reel Two", image_count=22),
            _feature("Vault Print", image_count=30),
            _feature("Vault Card", image_count=8),
            _feature("Vault Reel", image_count=12),
            _feature("Vault Token", image_count=16, parent_title="Archive Vault"),
            _feature("Lobby Tour", 17),
        )

        result = match_disc(self._disc(), self._catalog(*features))

        self.assertEqual(result.title_matches[3].selected.label, "Reel One")
        self.assertEqual(result.title_matches[6].selected.label, "Vault Token")
        for index in (3, 6):
            self.assertNotIn(
                "neighboring titles group with this feature's heading",
                " ".join(result.title_matches[index].evidence),
            )

    def test_neighbors_that_argue_for_keeping_block_the_exchange(self):
        # The same tie placed where each tied title sits beside a listing of the group it is
        # already placed in: both sides argue for keeping, and the exchange does not happen.
        features = (
            _feature("Test Movie", 7200),
            _feature("Reel One", image_count=16, parent_title="Reel Sequences"),
            _feature("Reel Two", image_count=22, parent_title="Reel Sequences"),
            _feature("Vault Card", image_count=8, parent_title="Archive Vault"),
            _feature("Vault Token", image_count=16, parent_title="Archive Vault"),
        )
        disc = make_disc([
            make_title(0, "Movie", duration=7200, chapters=20),
            make_title(1, "Extra A", duration=3600, chapters=22),
            make_title(2, "Extra B", duration=16, chapters=16),
            make_title(3, "Extra C", duration=16, chapters=16),
            make_title(4, "Extra D", duration=3600, chapters=8),
        ])

        result = match_disc(disc, self._catalog(*features))

        self.assertEqual(result.title_matches[2].selected.label, "Reel One")
        self.assertEqual(result.title_matches[3].selected.label, "Vault Token")
        for index in (2, 3):
            self.assertNotIn(
                "neighboring titles group with this feature's heading",
                " ".join(result.title_matches[index].evidence),
            )


# -- the precision layer ------------------------------------------------------------------------------


def _discdb_title(index=0, description="", item_type="movie", size=None, duration=None):
    return DiscDbTitle(
        index=index, source_file="", segment_map="", duration_seconds=duration, size_bytes=size,
        item_type=item_type, description=description, season=None, episode=None,
    )


def _pairing(key, row=(), matched_by=PAIRED_BY_SIZE):
    row = row or _discdb_title()
    return TitlePairing(scan_local_key=key, discdb_title=row, matched_by=matched_by)


def _precision_match(pairings, found_by=FOUND_BY_FINGERPRINT, item_title="Test Movie", year=2020):
    """A trusted TheDiscDbMatch shaped the way TheDiscDbCatalog.lookup returns one."""
    item = DiscDbItem(
        title=item_title, year=year, item_type="movie", tmdb_id="123", imdb_id="", tvdb_id="", releases=()
    )
    release = DiscDbRelease(title="Test release", slug="test-release", year=year, discs=())
    disc = DiscDbDisc(name="Disc 1", format="Blu-ray", content_hash="AB12", titles=())
    return TheDiscDbMatch(
        item=item, release=release, disc=disc, found_by=found_by, pairings=tuple(pairings),
        exact_size_hits=sum(1 for p in pairings if p.matched_by == PAIRED_BY_SIZE), paired_bytes=0,
    )


class PrecisionTests(unittest.TestCase):
    def test_a_fingerprint_hit_that_pairs_every_title_is_high(self):
        # The page pairs only the short title; the precision layer pairs both titles exactly.
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match(
            [_pairing("scan-1:0"), _pairing("scan-1:1", _discdb_title(index=1, description="Making Of"))]
        )

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Extra", duration=600)]),
            catalog, precision=(precision,),
        )

        self.assertEqual(result.confidence, CONF_HIGH)
        self.assertEqual(result.precision, precision)
        for match in result.title_matches:
            self.assertIsNotNone(match.precision)
        # The named row carries the selection; the unnamed one keeps the name the page gave it.
        self.assertEqual(result.title_matches[0].selected.source, SOURCE_DVDIGNORE)
        self.assertEqual(result.title_matches[1].selected.source, SOURCE_THEDISCDB)

    def test_a_pairing_is_named_only_when_the_row_gives_a_title(self):
        # The unnamed row names itself by index alone: the pairing is real, but it is not a
        # catalog title, so classification must not treat it as identification.
        film = _film(releases=[_release(discs=[_disc_entry(number=1, features=())])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match([
            _pairing("scan-1:0"),
            _pairing("scan-1:1", _discdb_title(index=1, description="Making Of")),
        ])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Extra", duration=600)]),
            catalog, precision=(precision,),
        )

        self.assertFalse(result.title_matches[0].selected.named)
        self.assertEqual(result.title_matches[0].selected.label, "movie")
        self.assertTrue(result.title_matches[1].selected.named)

    def test_precision_carries_when_the_pages_disc_lists_no_features(self):
        # A format-preferred page whose disc 1 carries no features at all: DVDCompare pairs
        # nothing and the disc would stay low; the precision layer pairs it all.
        film = _film(releases=[_release(discs=[_disc_entry(number=1, features=())])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match([_pairing("scan-1:0")])

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog, precision=(precision,))

        self.assertEqual(result.film.film_id, 1)  # the page is still the chosen one
        self.assertEqual(result.confidence, CONF_HIGH)
        self.assertEqual(result.title_matches[0].feature, None)
        self.assertEqual(result.title_matches[0].selected.source, SOURCE_THEDISCDB)

    def test_precision_upgrades_even_without_a_film_page(self):
        catalog = _FakeCatalog([], {})  # DVDCompare has nothing for this disc
        precision = _precision_match([_pairing("scan-1:0")], found_by=FOUND_BY_TITLE_SIZES)

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog, precision=(precision,))

        self.assertIsNone(result.film)
        self.assertEqual(result.confidence, CONF_HIGH)

    def test_a_partial_precision_hit_lifts_none_to_low(self):
        # No page pairs anything; the precision layer pairs one of two titles — some exact identity
        # is worth more than nothing, but not a confident match.
        catalog = _FakeCatalog([], {})
        precision = _precision_match([_pairing("scan-1:0")])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Mystery", duration=60)]),
            catalog, precision=(precision,),
        )

        self.assertEqual(result.confidence, CONF_LOW)

    def test_precision_lifts_but_never_lowers_the_dvdcompare_result(self):
        # DVDCompare pairs both titles (medium); the precision layer pairs one — medium stands.
        features = [_feature("Test Movie", 7200), _feature("Making Of", 1200)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match([_pairing("scan-1:0")])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]),
            catalog, precision=(precision,),
        )

        self.assertEqual(result.confidence, CONF_MEDIUM)
        by_key = {match.scan_local_key: match for match in result.title_matches}
        # The unnamed pairing never displaces the named page pairing it lands on.
        self.assertEqual(by_key["scan-1:0"].selected.source, SOURCE_DVDIGNORE)
        self.assertEqual(by_key["scan-1:1"].selected.source, SOURCE_DVDIGNORE)
        # The runtime candidates stay visible behind the precision one.
        self.assertEqual(len(by_key["scan-1:0"].candidates), 2)

    def test_a_named_pairing_displaces_the_pages_pairing(self):
        # The page pairs the title by runtime; the precision row names it exactly — the exact
        # identification becomes the selection, the page's candidate staying visible behind it.
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match([_pairing("scan-1:0", _discdb_title(description="Feature Film"))])

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog, precision=(precision,))

        match = result.title_matches[0]
        self.assertEqual(match.selected.source, SOURCE_THEDISCDB)
        self.assertEqual(match.selected.label, "Feature Film")
        self.assertIsNotNone(match.precision)
        self.assertEqual(len(match.candidates), 2)

    def test_a_precision_hit_with_no_pairings_changes_nothing(self):
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match([])

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog, precision=(precision,))

        self.assertEqual(result.confidence, CONF_MEDIUM)
        self.assertEqual(result.title_matches[0].selected.source, SOURCE_DVDIGNORE)
        self.assertIsNone(result.title_matches[0].precision)

    def test_the_best_candidate_wins(self):
        # lookup ranks best-first; the matcher takes the first and ignores the rest.
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        best = _precision_match([_pairing("scan-1:0")], item_title="Test Movie")
        worse = _precision_match([_pairing("scan-1:0")], item_title="Other Movie")

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog, precision=(best, worse))

        self.assertEqual(result.precision.item.title, "Test Movie")

    def test_a_grouped_page_candidate_wins_over_the_rows_bare_label(self):
        # TheDiscDB names the piece but not the heading; the page lists the same name under a
        # heading. With grouping on, the grouped candidate is the selection, so the name carries
        # its group without the user picking it from the dropdown.
        film = _film(releases=[_release(discs=[_disc_entry(features=[
            _feature("Cabinet Demo", 62, parent_title="Archives")
        ])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(description="Cabinet Demo", duration=60))]
        )

        result = match_disc(make_disc([make_title(0, "Movie", duration=60)]), catalog, precision=(precision,))

        selected = result.title_matches[0].selected
        self.assertEqual(selected.source, SOURCE_DVDIGNORE)
        self.assertEqual(selected.label, "Cabinet Demo")
        self.assertEqual(selected.parent_title, "Archives")

    def test_grouping_off_keeps_the_rows_bare_label(self):
        # The grouped preference stands on the grouping setting: with it off, the exact pairing
        # stays the selection and the page candidate remains behind it.
        film = _film(releases=[_release(discs=[_disc_entry(features=[
            _feature("Cabinet Demo", 62, parent_title="Archives")
        ])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match(
            [_pairing("scan-1:0", _discdb_title(description="Cabinet Demo", duration=60))]
        )

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=60)]), catalog, precision=(precision,), group_features=False
        )

        selected = result.title_matches[0].selected
        self.assertEqual(selected.source, SOURCE_THEDISCDB)
        self.assertIsNone(selected.parent_title)
        self.assertEqual(len(result.title_matches[0].candidates), 2)


class ContestedFeatureTests(unittest.TestCase):
    """Two titles selecting the same named feature is a dispute: the stronger claim keeps it —
    the exact pairing first, then the closer runtime, then the earlier title — and the other is
    released: its candidates stay for the dropdown, and its chapter count places it on an
    image-only feature no other title holds when the counts separate cleanly."""

    def test_an_exact_pairing_keeps_the_feature_over_a_runtime_claim(self):
        # Title 0 pairs the page's "Deleted scene #1" by runtime; title 1's TheDiscDB row names
        # the same piece exactly. The exact pairing keeps it; title 0 is released, its candidates
        # and the dispute noted for the review UI.
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Deleted scene #1", 58)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match(
            [_pairing("scan-1:1", _discdb_title(index=1, description="Deleted Scene #1", duration=56))]
        )

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=59), make_title(1, "Extra", duration=56)]),
            catalog, precision=(precision,),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].selected.label, "Deleted Scene #1")
        self.assertIsNone(by_key["scan-1:0"].selected)
        self.assertTrue(
            any(candidate.label == "Deleted scene #1" for candidate in by_key["scan-1:0"].candidates),
            "the disputed feature stays among the released title's candidates",
        )
        self.assertTrue(
            any("title 1" in note and "through its TheDiscDB pairing" in note for note in by_key["scan-1:0"].evidence),
            "the evidence names the winner and why it kept the feature",
        )

    def test_a_released_title_is_placed_by_its_chapter_count(self):
        # Two titles of one runtime: the exact TheDiscDB pairing keeps the timed feature for the
        # later title, releasing the earlier one — whose chapter count also fits an image-only
        # feature exactly. The release voids the runtime claim the dispute settled, so the chapter
        # match is uncontested and selects; the disputed feature stays among the candidates.
        film = _film(releases=[_release(discs=[_disc_entry(features=[
            _feature("Archive Reel", 32), _storyboard(32, parent_title="Archives")
        ])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match(
            [_pairing("scan-1:1", _discdb_title(index=1, description="Archive Reel", duration=32))]
        )

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=32, chapters=32), make_title(1, "Extra", duration=32)]),
            catalog, precision=(precision,),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].selected.label, "Archive Reel")
        placed = by_key["scan-1:0"]
        self.assertEqual(placed.selected.label, "Storyboard Sequence")
        self.assertEqual(placed.selected.source, SOURCE_DVDIGNORE)
        self.assertEqual(placed.selected.parent_title, "Archives")
        self.assertEqual(placed.feature.title, "Storyboard Sequence")
        self.assertEqual(
            [candidate.label for candidate in placed.candidates], ["Archive Reel", "Storyboard Sequence"]
        )
        self.assertTrue(
            any("title 1" in note and "released" in note for note in placed.evidence),
            "the evidence still says the dispute released the runtime claim",
        )
        self.assertTrue(
            any("chapter count matches the feature's 32 images" in note for note in placed.evidence),
        )

    def test_two_released_titles_share_one_chapter_feature(self):
        # Two disputes release two titles, and one image-only feature fits both chapters: the
        # earlier title takes it in title order and the later one stays released for review. Both
        # released titles were runtime-paired, so the page's chapter pass never touched the free
        # feature — the fallback is what offers it to them.
        film = _film(releases=[_release(discs=[_disc_entry(features=[
            _feature("Reel One", 40), _feature("Reel Two", 44),
            _feature("Sketch Gallery", image_count=30, parent_title="Archives"),
        ])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match([
            _pairing("scan-1:1", _discdb_title(index=1, description="Reel One", duration=40)),
            _pairing("scan-1:3", _discdb_title(index=3, description="Reel Two", duration=44)),
        ])

        result = match_disc(
            make_disc([
                make_title(0, "Movie", duration=40, chapters=30),
                make_title(1, "Extra", duration=40, chapters=None),
                make_title(2, "More", duration=44, chapters=30),
                make_title(3, "Yet More", duration=44, chapters=None),
            ]),
            catalog, precision=(precision,),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].selected.label, "Reel One")
        self.assertEqual(by_key["scan-1:3"].selected.label, "Reel Two")
        self.assertEqual(by_key["scan-1:0"].selected.label, "Sketch Gallery")
        self.assertIsNone(by_key["scan-1:2"].selected)
        self.assertTrue(any("released" in note for note in by_key["scan-1:2"].evidence))
        self.assertFalse(
            any("chapter count matches the feature's" in note for note in by_key["scan-1:2"].evidence),
            "the title with no free feature left is not placed",
        )

    def test_a_released_title_with_ambiguous_chapters_stays_released(self):
        # The released title's chapter count fits two image-only features equally: no count
        # separates them, so the title stays released for review rather than guessing one.
        film = _film(releases=[_release(discs=[_disc_entry(features=[
            _feature("Archive Reel", 32),
            _feature("Plate Gallery", image_count=30, parent_title="Archives"),
            _feature("Sketch Gallery", image_count=30, parent_title="Archives"),
        ])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match(
            [_pairing("scan-1:1", _discdb_title(index=1, description="Archive Reel", duration=32))]
        )

        result = match_disc(
            make_disc([
                make_title(0, "Movie", duration=32, chapters=30),
                make_title(1, "Extra", duration=32, chapters=None),
            ]),
            catalog, precision=(precision,),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:1"].selected.label, "Archive Reel")
        released = by_key["scan-1:0"]
        self.assertIsNone(released.selected)
        self.assertTrue(any("released" in note for note in released.evidence))
        self.assertFalse(any("chapter count matches" in note for note in released.evidence))
        self.assertEqual(
            sorted(candidate.label for candidate in released.candidates),
            ["Archive Reel", "Plate Gallery", "Sketch Gallery"],
        )

    def test_the_closer_runtime_keeps_it_between_two_exact_pairings(self):
        # Two TheDiscDB rows name the same piece; the title whose runtime the row matches exactly
        # keeps it, the further one is released.
        catalog = _FakeCatalog([], {})
        precision = _precision_match([
            _pairing("scan-1:0", _discdb_title(index=0, description="Deleted Scene #1", duration=56)),
            _pairing("scan-1:1", _discdb_title(index=1, description="Deleted Scene #1", duration=56)),
        ])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=56), make_title(1, "Extra", duration=59)]),
            catalog, precision=(precision,),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].selected.label, "Deleted Scene #1")
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertTrue(
            any("title 0" in note and "at a closer runtime" in note for note in by_key["scan-1:1"].evidence),
        )

    def test_a_true_tie_goes_to_the_earlier_title(self):
        # Both rows sit exactly on their title's runtime: no runtime separates them, so the
        # earlier title number keeps the feature.
        catalog = _FakeCatalog([], {})
        precision = _precision_match([
            _pairing("scan-1:0", _discdb_title(index=0, description="Deleted Scene #1", duration=56)),
            _pairing("scan-1:1", _discdb_title(index=1, description="Deleted Scene #1", duration=59)),
        ])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=56), make_title(1, "Extra", duration=59)]),
            catalog, precision=(precision,),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].selected.label, "Deleted Scene #1")
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertTrue(
            any("title 0" in note and "at the same runtime" in note for note in by_key["scan-1:1"].evidence),
        )

    def test_distinct_features_are_never_disputed(self):
        # One feature each: no dispute, nothing released.
        film = _film(releases=[_release(discs=[
            _disc_entry(features=[_feature("Deleted scene #1", 58)]),
            _disc_entry(number=2, features=[_feature("Deleted scene #2", 70)]),
        ])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        precision = _precision_match([
            _pairing("scan-1:0", _discdb_title(index=0, description="Deleted Scene #1", duration=58)),
            _pairing("scan-1:1", _discdb_title(index=1, description="Deleted Scene #2", duration=70)),
        ])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=58), make_title(1, "Extra", duration=70)]),
            catalog, precision=(precision,),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(by_key["scan-1:0"].selected.label, "Deleted Scene #1")
        self.assertEqual(by_key["scan-1:1"].selected.label, "Deleted Scene #2")
        self.assertEqual(
            sum(1 for match in result.title_matches if "is claimed by title" in " ".join(match.evidence)), 0
        )


class MissHandlingTests(unittest.TestCase):
    def test_no_search_results_is_a_none_match(self):
        catalog = _FakeCatalog([], {})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        self.assertEqual(result.confidence, CONF_NONE)
        self.assertIsNone(result.film)
        self.assertEqual(len(result.title_matches), 1)
        self.assertIsNone(result.title_matches[0].selected)

    def test_a_missing_page_falls_through_to_the_next(self):
        good = _film(film_id=2, releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog(
            [_search_result(film_id=1), _search_result(film_id=2)], {2: good}  # page 1 is gone
        )

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        self.assertEqual(catalog.fetched, [1, 2])
        self.assertEqual(result.film.film_id, 2)

    def test_query_falls_back_to_the_disc_label_when_no_title_is_named(self):
        catalog = _FakeCatalog([], {})

        match_disc(make_disc([make_title(0, "", duration=7200)], label="TEST_MOVIE_2"), catalog)

        # No title is named, so the label derives the query, normalized with the sequel number
        # kept: the film, not disc 2 of another. The search finds nothing, so the retry drops the
        # tail one word at a time, to the single word.
        self.assertEqual(catalog.searches, ["TEST MOVIE 2", "TEST MOVIE", "TEST"])

    def test_query_leads_with_the_title_name_when_one_is_named(self):
        catalog = _FakeCatalog([], {})

        match_disc(make_disc([make_title(0, "Movie", duration=7200)], label="TEST_MOVIE_2"), catalog)

        # The playlist name is the authored title; the label's abbreviation stands by.
        self.assertEqual(catalog.searches, ["Movie"])


class ManualSelectionTests(unittest.TestCase):
    """The user's pick: a page or TheDiscDB selection skips the search and the ranking, with the
    pinned page's result standing alone; a release-only selection biases the combined match."""

    def test_a_pinned_page_is_fetched_without_a_search(self):
        first = _film(
            film_id=1,
            title="First Movie",
            releases=[_release(discs=[_disc_entry(features=[_feature("First Movie", 3600)])])],
        )
        second = _film(
            film_id=2,
            title="Second Movie",
            releases=[_release(discs=[_disc_entry(features=[_feature("Second Movie", 7200)])])],
        )
        candidates = (_search_result(title="First Movie", film_id=1), _search_result(title="Second Movie", film_id=2))
        catalog = _FakeCatalog(list(candidates), {1: first, 2: second})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(page_id=2),
            candidates=candidates,
        )

        self.assertEqual(catalog.searches, [])
        self.assertEqual(catalog.fetched, [2])
        self.assertEqual(result.film.film_id, 2)
        self.assertIsNotNone(result.title_matches[0].selected)
        # The search results the pick came from carry into the result for the UI's lists.
        self.assertEqual(result.candidates, candidates)
        self.assertTrue(any("user chose film page 2" in line for line in result.evidence))

    def test_a_pinned_release_wins_over_the_american_preference(self):
        american = _release(name="Blu-ray ALL America - Test", discs=[_disc_entry(features=[_feature("Movie", 7200)])])
        german = _release(name="Blu-ray ALL Germany - Test", discs=[_disc_entry(features=[_feature("Movie", 7200)])])
        film = _film(film_id=1, releases=[american, german])
        catalog = _FakeCatalog([], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(page_id=1, release="Blu-ray ALL Germany - Test"),
        )

        self.assertEqual(result.release.name, "Blu-ray ALL Germany - Test")
        self.assertTrue(any("user chose the release" in line for line in result.evidence))

    def test_two_pressings_sharing_a_release_name_are_told_apart_by_the_year(self):
        # The page lists a 2013 and a 2022 pressing under one name: the pick's year narrows the
        # name to that pressing, and the evidence cites which one was chosen.
        first = _release(
            name="Blu-ray ALL America - Test", year=2013,
            discs=[_disc_entry(features=[_feature("Movie", 7200)])],
        )
        second = _release(
            name="Blu-ray ALL America - Test", year=2022,
            discs=[_disc_entry(features=[_feature("Movie", 7200)])],
        )
        film = _film(film_id=1, releases=[first, second])
        catalog = _FakeCatalog([], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(page_id=1, release="Blu-ray ALL America - Test", release_year=2022),
        )

        self.assertEqual(result.release.year, 2022)
        self.assertTrue(
            any("user chose the release: Blu-ray ALL America - Test (2022)" in line for line in result.evidence)
        )

    def test_a_release_the_page_no_longer_lists_falls_back_citing_it(self):
        american = _release(name="Blu-ray ALL America - Test", discs=[_disc_entry(features=[_feature("Movie", 7200)])])
        film = _film(film_id=1, releases=[american])
        catalog = _FakeCatalog([], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(page_id=1, release="Blu-ray ALL Nowhere - Test"),
        )

        self.assertEqual(result.release.name, "Blu-ray ALL America - Test")
        self.assertTrue(any("no longer on the page" in line for line in result.evidence))

    def test_several_american_releases_rank_by_the_pairing_they_place(self):
        # The sibling rescue fills a release's missing runtimes from the page, so what separates
        # releases is their own listing: a runtime outside tolerance places nothing.
        thin = _release(name="Blu-ray ALL America - Thin", discs=[_disc_entry(features=[_feature("Movie", 3600), _feature("Making Of", 600)])])
        rich = _release(
            name="Blu-ray ALL America - Rich",
            discs=[_disc_entry(features=[_feature("Movie", 7200), _feature("Making Of", 600)])],
        )
        film = _film(film_id=1, releases=[thin, rich])
        catalog = _FakeCatalog([_search_result(film_id=1)], {1: film})
        disc = make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=600)])

        result = match_disc(disc, catalog)

        self.assertEqual(result.release.name, "Blu-ray ALL America - Rich")
        self.assertTrue(any("compared 2 release(s)" in line for line in result.evidence))

    def test_a_tie_between_american_releases_keeps_the_earlier_one(self):
        first = _release(name="Blu-ray ALL America - First", discs=[_disc_entry(features=[_feature("Movie", 7200)])])
        second = _release(name="Blu-ray ALL America - Second", discs=[_disc_entry(features=[_feature("Movie", 7200)])])
        film = _film(film_id=1, releases=[first, second])
        catalog = _FakeCatalog([_search_result(film_id=1)], {1: film})

        result = match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog)

        self.assertEqual(result.release.name, "Blu-ray ALL America - First")

    def test_the_users_release_pick_wins_even_when_it_places_less(self):
        thin = _release(name="Blu-ray ALL America - Thin", discs=[_disc_entry(features=[_feature("Making Of", 600)])])
        rich = _release(
            name="Blu-ray ALL America - Rich",
            discs=[_disc_entry(features=[_feature("Movie", 7200), _feature("Making Of", 600)])],
        )
        film = _film(film_id=1, releases=[thin, rich])
        catalog = _FakeCatalog([], {1: film})
        disc = make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=600)])

        result = match_disc(disc, catalog, selection=MatchSelection(page_id=1, release=thin.name))

        self.assertEqual(result.release.name, thin.name)

    def test_with_no_american_release_every_release_on_the_page_is_ranked(self):
        australia = _release(
            name="Blu-ray ALL Australia - Test",
            discs=[_disc_entry(features=[_feature("Movie", 7200), _feature("Making Of", 600)])],
        )
        canada = _release(name="Blu-ray ALL Canada - Test", discs=[_disc_entry(features=[_feature("Movie", 3600)])])
        film = _film(film_id=1, releases=[australia, canada])
        catalog = _FakeCatalog([_search_result(film_id=1)], {1: film})
        disc = make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=600)])

        result = match_disc(disc, catalog)

        self.assertEqual(result.release.name, australia.name)

    def test_a_pinned_page_that_no_longer_exists_is_a_none_match(self):
        catalog = _FakeCatalog([], {})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]), catalog, selection=MatchSelection(page_id=9)
        )

        self.assertEqual(result.confidence, CONF_NONE)
        self.assertIsNone(result.film)
        self.assertEqual(len(result.title_matches), 1)
        self.assertIsNone(result.title_matches[0].selected)

    def test_a_pinned_page_stands_alone_without_the_precision_layer(self):
        # The pinned page shows its own pairing: the precision layer does not ride on top, so the
        # raw DVDCompare result can be compared against the combined match.
        film = _film(film_id=1, releases=[_release(discs=[_disc_entry(features=[_feature("Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result(film_id=1)], {1: film})
        precision = _precision_match([_pairing("scan-1:0")])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(page_id=1),
            precision=(precision,),
        )

        self.assertEqual(catalog.searches, [])
        self.assertEqual(catalog.fetched, [1])
        self.assertIsNone(result.precision)
        self.assertIsNone(result.title_matches[0].precision)
        self.assertEqual(result.title_matches[0].selected.source, SOURCE_DVDIGNORE)

    def test_a_release_only_selection_biases_the_combined_match(self):
        # A release pick with no page biases the combined match instead of pinning: the search and
        # the ranking run, the chosen release wins over the American preference, and the precision
        # layer still rides on top.
        american = _release(name="Blu-ray ALL America - Test", discs=[_disc_entry(features=[_feature("Movie", 7200)])])
        german = _release(name="Blu-ray ALL Germany - Test", discs=[_disc_entry(features=[_feature("Movie", 7200)])])
        film = _film(film_id=1, releases=[american, german])
        catalog = _FakeCatalog([_search_result(film_id=1)], {1: film})
        precision = _precision_match([_pairing("scan-1:0", _discdb_title(index=0, description="Movie"))])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(release="Blu-ray ALL Germany - Test"),
            precision=(precision,),
        )

        self.assertEqual(catalog.searches, ["Movie"])
        self.assertEqual(result.release.name, "Blu-ray ALL Germany - Test")
        self.assertEqual(result.precision, precision)
        self.assertEqual(result.title_matches[0].selected.source, SOURCE_THEDISCDB)

    def test_the_stage_report_names_the_search_and_each_fetch(self):
        film = _film(film_id=1, releases=[_release(discs=[_disc_entry(features=[_feature("Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})
        stages: list = []

        match_disc(make_disc([make_title(0, "Movie", duration=7200)]), catalog, report=stages.append)

        self.assertEqual(len(stages), 2)
        self.assertIn("Searching DVDCompare", stages[0])
        self.assertIn("Fetching film page 1", stages[1])

    def test_thediscdb_selection_matches_on_the_pairing_alone(self):
        # The user chose the TheDiscDB match: no search and no page fetch. With no precision
        # candidates to pair, the result is the bare none-match — it says so rather than guessing
        # at a page.
        catalog = _FakeCatalog([], {})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(thediscdb=True),
        )

        self.assertEqual(catalog.searches, [])
        self.assertEqual(catalog.fetched, [])
        self.assertIsNone(result.film)
        self.assertEqual(result.confidence, CONF_NONE)
        self.assertTrue(any("user chose the TheDiscDB match" in line for line in result.evidence))

    def test_thediscdb_selection_is_lifted_by_the_precision_pairings(self):
        # The chosen TheDiscDB match carries on its own: the reused precision pairings — keyed by
        # the scan's title keys — become the selected evidence and lift the bare result to high.
        catalog = _FakeCatalog([], {})
        precision = _precision_match([_pairing("scan-1:0")])

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200)]),
            catalog,
            selection=MatchSelection(thediscdb=True),
            precision=(precision,),
        )

        self.assertEqual(catalog.searches, [])
        self.assertEqual(catalog.fetched, [])
        self.assertIsNone(result.film)
        self.assertEqual(result.confidence, CONF_HIGH)
        self.assertEqual(result.precision, precision)
        self.assertIsNotNone(result.title_matches[0].selected)
        self.assertEqual(result.title_matches[0].selected.source, SOURCE_THEDISCDB)


class IsolationTests(unittest.TestCase):
    """How far sibling combining reaches under the user's navigation: a disc pick isolates to the
    disc's own listing — no fill, split, or rescue — and a release pick confines combining to that
    release's discs. The combined match spans the page (its type filter lives in CrossFillTests)."""

    def test_a_pinned_disc_isolates_to_its_own_listing(self):
        # The user picked the extras disc: the film disc of the same release lists the featurette
        # with a runtime, but the pinned disc's gaps stay gaps — nothing stands in for its listing.
        film_disc = _disc_entry(
            number=1, features=[_feature("Test Movie", 7200), _feature("Making Of", 1200)]
        )
        extras_disc = _disc_entry(
            number=2, is_film=False, features=[_feature("Trailer", 300), _feature("Making Of", None)]
        )
        release = _release(discs=[film_disc, extras_disc])
        film = _film(film_id=1, releases=[release])
        catalog = _FakeCatalog([], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]),
            catalog,
            selection=MatchSelection(page_id=1, release="Blu-ray ALL America - Test", disc=2),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.disc.number, 2)
        self.assertIsNone(by_key["scan-1:0"].selected)  # the film disc's listing is not this disc's
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertTrue(any("isolated to disc 2" in line for line in result.evidence))
        self.assertNotIn("cross-filled", " ".join(result.evidence))
        self.assertNotIn("matched from sibling discs", " ".join(result.evidence))

    def test_a_pinned_release_confines_combining_to_that_release(self):
        # The pin's release lists the featurette without a runtime; the page's other release names
        # it with one — but combining is confined to the pinned release, so the gap stays a gap.
        america = _release(
            name="Blu-ray ALL America - Test",
            discs=[
                _disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Making Of", None)]),
                _disc_entry(number=2, is_film=False, features=[_feature("Trailer", 300)]),
            ],
        )
        europe = _release(
            name="Blu-ray ALL Europe - Test",
            discs=[_disc_entry(number=1, is_film=False, features=[_feature("Making Of", 1200)])],
        )
        film = _film(film_id=1, releases=[europe, america])
        catalog = _FakeCatalog([], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]),
            catalog,
            selection=MatchSelection(page_id=1, release="Blu-ray ALL America - Test"),
        )

        by_key = {match.scan_local_key: match for match in result.title_matches}
        self.assertEqual(result.release.name, "Blu-ray ALL America - Test")
        self.assertIsNone(by_key["scan-1:1"].selected)
        self.assertNotIn("cross-filled", " ".join(result.evidence))
        self.assertNotIn("matched from sibling discs", " ".join(result.evidence))

    def test_a_pinned_disc_the_release_no_longer_lists_falls_back_to_the_release(self):
        # The pick's disc number is gone from the page: the release's own discs stand, combining
        # confined to the release, and the evidence says so rather than failing the pick.
        release = _release(
            discs=[
                _disc_entry(number=1, features=[_feature("Test Movie", 7200), _feature("Making Of", None)]),
                _disc_entry(number=2, is_film=False, features=[_feature("Making Of", 1200)]),
            ],
        )
        film = _film(film_id=1, releases=[release])
        catalog = _FakeCatalog([], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Making Of", duration=1200)]),
            catalog,
            selection=MatchSelection(page_id=1, release="Blu-ray ALL America - Test", disc=3),
        )

        self.assertTrue(any("lists no disc 3" in line for line in result.evidence))
        by_key = {match.scan_local_key: match for match in result.title_matches}
        # The release's discs stand: disc 1's gap fills from disc 2 as a confined sibling.
        self.assertEqual(by_key["scan-1:1"].feature.title, "Making Of")
        self.assertIn("cross-filled", " ".join(by_key["scan-1:1"].evidence))


if __name__ == "__main__":
    unittest.main()