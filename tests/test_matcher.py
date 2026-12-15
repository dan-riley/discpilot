"""Tests for the matching funnel: search, format narrowing, release/disc choice, runtime pairing.

The matcher codes against catalog.base.CatalogSource, so these tests stand in for the catalog with a
scripted fake — no network, no httpx. They cover the funnel's decisions (which page, which release,
which disc) and the honesty of its pairing (runtime bands, ambiguity left unresolved, misses not
guessed).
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
from builders import make_disc, make_title
from discpilot.matcher import (
    CONF_LOW,
    CONF_MEDIUM,
    CONF_NONE,
    SOURCE_DVDIGNORE,
    match_disc,
)


# -- model builders -----------------------------------------------------------------------------


def _feature(title, runtime=None, feature_type=None, is_play_all=False, children=()):
    return Feature(
        title=title,
        runtime_seconds=runtime,
        feature_type=feature_type,
        is_play_all=is_play_all,
        children=tuple(children),
    )


def _disc_entry(number=1, features=(), is_film=True, format="Blu-ray"):
    return Disc(number=number, format=format, is_film=is_film, title="", features=tuple(features))


def _release(name="Blu-ray ALL America - Test", discs=()):
    return Release(name=name, discs=tuple(discs))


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

    def test_runtime_band_sets_candidate_confidence(self):
        film = _film(releases=[_release(discs=[_disc_entry(features=[_feature("Test Movie", 7200)])])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        tight = match_disc(make_disc([make_title(0, "Movie", duration=7203)]), catalog).title_matches[0]
        loose = match_disc(make_disc([make_title(0, "Movie", duration=7260)]), catalog).title_matches[0]

        self.assertAlmostEqual(tight.selected.confidence, 0.95)
        self.assertAlmostEqual(loose.selected.confidence, 0.4)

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

    def test_a_partial_pairing_is_low_confidence(self):
        features = [_feature("Test Movie", 7200)]
        film = _film(releases=[_release(discs=[_disc_entry(features=features)])])
        catalog = _FakeCatalog([_search_result()], {1: film})

        result = match_disc(
            make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Mystery", duration=60)]), catalog
        )

        self.assertEqual(result.confidence, CONF_LOW)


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

    def test_query_is_derived_from_the_disc_label(self):
        catalog = _FakeCatalog([], {})

        match_disc(make_disc([make_title(0, "Movie", duration=7200)], label="TEST_MOVIE_2"), catalog)

        # The label is normalized and the sequel number kept: the film, not disc 2 of another.
        self.assertEqual(catalog.searches, ["TEST MOVIE 2"])


if __name__ == "__main__":
    unittest.main()