"""Tests for the DVDCompare adapter: mapping, cache, pacing, error translation.

The library's own suite covers its parser; these tests stand in for `dvdcompare.scraper` with
scripted fakes (patched on the module the adapter reads at call time), plus one end-to-end search
through httpx.MockTransport to prove the client-factory wiring.
"""

import json
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from dvdcompare import models as library_models

from discpilot.catalog import dvdcompare as catalog_module
from discpilot.catalog.base import CatalogMiss, CatalogUnavailable, SearchResult
from discpilot.catalog.cache import FileCache

_SEARCH_HTML = """<html><body>
<a href="film.php?fid=900002">Example Film (Blu-ray)  (2023)</a>
<a href="film.php?fid=900001">Example Film (Blu-ray 4K)  (2023)</a>
</body></html>"""

# The pages' corrupted punctuation: the EF BF BD byte run as latin-1 decodes it.
_MOJIBAKE_RUN = chr(0xEF) + chr(0xBF) + chr(0xBD)


def _library_film(film_id=900001):
    """A library FilmComparison with the nested shapes the mapping and cache must survive."""
    return library_models.FilmComparison(
        title="Example Film",
        year=2023,
        format="Blu-ray 4K",
        director="Jane Doe",
        imdb_url="https://www.imdb.com/title/tt0000000/",
        imdb_id="tt0000000",
        film_id=film_id,
        releases=[
            library_models.Release(
                name="Blu-ray 4K ALL America - Example Studios",
                year=2023,
                discs=[
                    library_models.Disc(
                        number=1,
                        format="Blu-ray 4K",
                        is_film=True,
                        title="Example Film",
                        features=[
                            library_models.Feature(title="Example Film", runtime_seconds=7200),
                            library_models.Feature(
                                title="Featurettes",
                                is_play_all=True,
                                runtime_seconds=1800,
                                children=[
                                    library_models.Feature(
                                        title="Making Of", runtime_seconds=1200, feature_type="featurette"
                                    ),
                                    library_models.Feature(
                                        title="Deleted Scenes", runtime_seconds=600, feature_type="deleted scene"
                                    ),
                                ],
                            ),
                            library_models.Feature(title="Bonus disc pointer", pointer_fid=12345),
                        ],
                    ),
                ],
            ),
        ],
    )


class _ScriptedLibrary:
    """Stands in for dvdcompare.scraper: records calls, returns canned models or raises."""

    def __init__(self, search_results=(), film=None):
        self.search_results = list(search_results)
        self.film = film if film is not None else _library_film()
        self.searches = []
        self.films = []

    async def search(self, query, *, client=None):
        self.searches.append(query)
        return list(self.search_results)

    async def get_film(self, film_id, *, client=None, referer=None, resolve_pointers=False):
        self.films.append((film_id, resolve_pointers))
        return self.film


class AdapterTestCase(unittest.TestCase):
    def setUp(self):
        # Pacing state is process-wide; start each test with a clean slate.
        self._saved_last_request_at = catalog_module._last_request_at
        catalog_module._last_request_at = None
        self.addCleanup(self._restore_pacing)
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _restore_pacing(self):
        catalog_module._last_request_at = self._saved_last_request_at

    def _adapter(self, script=None, **kwargs):
        kwargs.setdefault("min_interval_seconds", 0)
        adapter = catalog_module.DvdCompareCatalog(**kwargs)
        patches = [
            patch.object(catalog_module._library, "search", script.search),
            patch.object(catalog_module._library, "get_film", script.get_film),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return adapter


class SearchTests(AdapterTestCase):
    def test_search_maps_results(self):
        script = _ScriptedLibrary(
            search_results=[
                library_models.SearchResult(
                    title="Example Film (Blu-ray 4K)  (2023)",
                    url="https://www.dvdcompare.net/comparisons/film.php?fid=900001",
                    film_id=900001,
                    year=2023,
                    disc_format="Blu-ray 4K",
                ),
            ]
        )
        adapter = self._adapter(script)
        results = adapter.search("Example Film")
        self.assertEqual(
            results,
            (
                SearchResult(
                    title="Example Film (Blu-ray 4K) (2023)",
                    url="https://www.dvdcompare.net/comparisons/film.php?fid=900001",
                    film_id=900001,
                    year=2023,
                    disc_format="Blu-ray 4K",
                ),
            ),
        )

    def test_search_collapses_irregular_whitespace(self):
        # dvdcompare.net's HTML leaves runs of spaces and tabs in the extracted text; every field is
        # collapsed on the way in so the UI never shows the ragged spacing.
        script = _ScriptedLibrary(
            search_results=[
                library_models.SearchResult(
                    title="Example\tFilm   (Blu-ray)\t (2023)",
                    url="https://www.dvdcompare.net/comparisons/film.php?fid=900001",
                    film_id=900001,
                    year=2023,
                    disc_format=" Blu-ray ",
                ),
            ]
        )
        adapter = self._adapter(script)
        results = adapter.search("Example Film")
        self.assertEqual(results[0].title, "Example Film (Blu-ray) (2023)")
        self.assertEqual(results[0].disc_format, "Blu-ray")

    def test_search_with_no_results_returns_empty(self):
        adapter = self._adapter(_ScriptedLibrary())
        self.assertEqual(adapter.search("Nonexistent Movie"), ())

    def test_search_http_error_is_unavailable(self):
        script = _ScriptedLibrary()

        async def fail(query, **kwargs):
            raise _http_status_error(403)

        adapter = self._adapter(script)
        with patch.object(catalog_module._library, "search", fail):
            with self.assertRaises(CatalogUnavailable):
                adapter.search("Example Film")

    def test_search_network_error_is_unavailable(self):
        script = _ScriptedLibrary()

        async def fail(query, **kwargs):
            raise httpx.ConnectError("down", request=httpx.Request("POST", "https://www.dvdcompare.net"))

        adapter = self._adapter(script)
        with patch.object(catalog_module._library, "search", fail):
            with self.assertRaises(CatalogUnavailable):
                adapter.search("Example Film")


class GetFilmTests(AdapterTestCase):
    def test_get_film_maps_the_nested_model(self):
        adapter = self._adapter(_ScriptedLibrary())
        film = adapter.get_film(900001)
        self.assertEqual(film.title, "Example Film")
        self.assertEqual(film.year, 2023)
        self.assertEqual(film.imdb_id, "tt0000000")
        disc = film.releases[0].discs[0]
        self.assertTrue(disc.is_film)
        main, featurettes, pointer = disc.features
        self.assertEqual(main.runtime_seconds, 7200)
        self.assertTrue(featurettes.is_play_all)
        self.assertEqual([child.title for child in featurettes.children], ["Making Of", "Deleted Scenes"])
        self.assertEqual(pointer.pointer_fid, 12345)

    def test_get_film_404_is_a_miss(self):
        script = _ScriptedLibrary()

        async def fail(film_id, **kwargs):
            raise _http_status_error(404)

        adapter = self._adapter(script)
        with patch.object(catalog_module._library, "get_film", fail):
            with self.assertRaises(CatalogMiss):
                adapter.get_film(999999)

    def test_get_film_http_error_is_unavailable(self):
        script = _ScriptedLibrary()

        async def fail(film_id, **kwargs):
            raise _http_status_error(403)

        adapter = self._adapter(script)
        with patch.object(catalog_module._library, "get_film", fail):
            with self.assertRaises(CatalogUnavailable):
                adapter.get_film(900001)

    def test_resolve_pointers_reaches_the_library(self):
        script = _ScriptedLibrary()
        adapter = self._adapter(script)
        adapter.get_film(900001)
        adapter.get_film(900001, resolve_pointers=False)
        self.assertEqual(script.films, [(900001, True), (900001, False)])


class FeatureDetailTests(AdapterTestCase):
    """The detail fields the mapping carries: `image_count` parsed out of the feature_type text,
    `parent_title` the heading a feature is listed under, `runtime_parts_seconds` the parts
    of a "+"-joined runtime, and `commentary` the audio note stripped out of a title and stated
    as DiscPilot states it."""

    def _film_with(self, *features):
        return library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    discs=[
                        library_models.Disc(number=1, format="Blu-ray", is_film=True, title="Example Film",
                                            features=list(features)),
                    ],
                ),
            ],
        )

    def test_the_image_count_is_parsed_out_of_the_feature_type(self):
        film = self._film_with(
            library_models.Feature(title="Storyboard Sequence", feature_type="(16 images)"),
            library_models.Feature(title="Gallery Sequence", feature_type="(22 images)"),
            library_models.Feature(title="Making Of", runtime_seconds=1200, feature_type="featurette"),
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].image_count, 16)
        self.assertEqual(features[1].image_count, 22)
        self.assertIsNone(features[2].image_count)

    def test_a_plus_joined_runtime_arrives_as_parts(self):
        film = self._film_with(
            library_models.Feature(title="Gallery with Audio Introduction", runtime_parts_seconds=[163, 1095]),
            library_models.Feature(title="Mask Test", runtime_seconds=203),
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].runtime_parts_seconds, (163, 1095))
        self.assertIsNone(features[0].runtime_seconds)
        self.assertEqual(features[1].runtime_parts_seconds, ())

    def test_a_commentary_parenthetical_leaves_the_title_and_rides_in_commentary(self):
        # The pages run the note in the title or append it to the feature_type text; naming wants
        # the bare name and the commentary matching reads the note. The word must sit inside the
        # parentheses: a parenthetical about something else stays where it is.
        film = self._film_with(
            library_models.Feature(title="Interview (with optional commentary by Casey Mercer)", runtime_seconds=203),
            library_models.Feature(
                title="Alternate Scenes (with commentary by director Casey Mercer on 10 scenes)",
                runtime_seconds=1399,
            ),
            library_models.Feature(
                title="Making Of", feature_type="featurette (with optional Mercer commentary)", runtime_seconds=327
            ),
            library_models.Feature(
                title="Screen Tests", feature_type="(with optional Mercer commentary)", runtime_seconds=624
            ),
            library_models.Feature(title="Finale (on both Theatrical and Extended Versions)", runtime_seconds=1785),
            library_models.Feature(
                title="Archives (with optional commentary by Casey Mercer)",
                children=[library_models.Feature(title="Teaser Trailer", runtime_seconds=101)],
            ),
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].title, "Interview")
        self.assertEqual(features[0].commentary, "Commentary by Casey Mercer")
        self.assertEqual(features[1].title, "Alternate Scenes")
        self.assertEqual(features[1].commentary, "Commentary by director Casey Mercer on 10 scenes")
        self.assertEqual(features[2].title, "Making Of")
        self.assertEqual(features[2].feature_type, "featurette")
        # The fillers do not run straight into the word here: the note loses them and stands as
        # the rest reads.
        self.assertEqual(features[2].commentary, "Mercer commentary")
        self.assertEqual(features[3].title, "Screen Tests")
        self.assertIsNone(features[3].feature_type)
        self.assertEqual(features[3].commentary, "Mercer commentary")
        self.assertEqual(features[4].title, "Finale (on both Theatrical and Extended Versions)")
        self.assertIsNone(features[4].commentary)
        # A heading's note strips from the heading too, so the pieces' parent_title matches it.
        self.assertEqual(features[5].title, "Archives")
        self.assertEqual(features[5].children[0].parent_title, "Archives")

    def test_a_free_commentary_statement_leaves_the_name_and_rides_in_commentary(self):
        # The statement runs free with no parentheses to cage it: the pages append it to the
        # feature_type or run it after the name in the title. A title that IS the statement — or a
        # "with" that merely follows the word — carries no free statement and stands whole.
        film = self._film_with(
            library_models.Feature(
                title="Storyboard Sequence", runtime_seconds=127,
                feature_type="storyboards with optional audio commentary by Casey Mercer",
            ),
            library_models.Feature(title="Alternate Opening with optional commentary by Casey Mercer", runtime_seconds=194),
            library_models.Feature(title="Deleted scenes with director's optional audio commentary", runtime_seconds=88),
            library_models.Feature(title="Commentary with director Casey Mercer and the cast", runtime_seconds=203),
            library_models.Feature(title="Gallery with Audio Introduction", runtime_seconds=163),
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].title, "Storyboard Sequence")
        self.assertEqual(features[0].feature_type, "storyboards")
        self.assertEqual(features[0].commentary, "Commentary by Casey Mercer")
        self.assertEqual(features[1].title, "Alternate Opening")
        self.assertEqual(features[1].commentary, "Commentary by Casey Mercer")
        # The statement's fillers do not run straight into the word here: it stands as it reads.
        self.assertEqual(features[2].title, "Deleted scenes")
        self.assertEqual(features[2].commentary, "director's optional audio commentary")
        self.assertEqual(features[3].title, "Commentary with director Casey Mercer and the cast")
        self.assertIsNone(features[3].commentary)
        # No commentary word at all: the "with" phrase stands where it is.
        self.assertEqual(features[4].title, "Gallery with Audio Introduction")
        self.assertIsNone(features[4].commentary)

    def test_commentary_phrasing_loses_its_leading_fillers(self):
        # "Audio", "with" and "optional" say nothing the word "commentary" does not: a note's
        # leading filler run goes and the phrase starts "Commentary". A disc feature's own title
        # is never restated — only commentary text is.
        film = self._film_with(
            library_models.Feature(title="Interview", feature_type="(optional audio commentary by Casey Mercer)"),
            library_models.Feature(title="Q&A", feature_type="(audio commentary by Casey Mercer)"),
            library_models.Feature(title="Intro", feature_type="(Commentary by Casey Mercer)"),
            library_models.Feature(title="Audio commentary by Casey Mercer", runtime_seconds=60),
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].commentary, "Commentary by Casey Mercer")
        self.assertEqual(features[1].commentary, "Commentary by Casey Mercer")
        self.assertEqual(features[2].commentary, "Commentary by Casey Mercer")
        # The disc lists the commentary itself as a title: carried faithfully, not restated.
        self.assertEqual(features[3].title, "Audio commentary by Casey Mercer")
        self.assertIsNone(features[3].commentary)

    def test_a_child_carries_the_heading_it_is_listed_under(self):
        # Timed and play-all headings group too: a piece selected on its own needs the heading's
        # name to say what group it belongs to ("Deleted Scenes - Deleted scene #1").
        film = self._film_with(
            library_models.Feature(
                title="Archives",
                children=[library_models.Feature(title="Teaser Trailer", feature_type="(22 images)")],
            ),
            library_models.Feature(
                title="Featurettes",
                runtime_seconds=1800,
                children=[library_models.Feature(title="Making Of", runtime_seconds=1200)],
            ),
            library_models.Feature(
                title="Deleted Scenes",
                runtime_seconds=257,
                is_play_all=True,
                children=[library_models.Feature(title="Deleted scene #1", runtime_seconds=58)],
            ),
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].children[0].parent_title, "Archives")
        self.assertEqual(features[1].children[0].parent_title, "Featurettes")
        self.assertEqual(features[2].children[0].parent_title, "Deleted Scenes")
        # The heading itself carries no parent of its own at the top level.
        self.assertIsNone(features[0].parent_title)


class StatedCutRuntimesTests(AdapterTestCase):
    """The page's CUTS section states each cut's runtime where the disc's own entry names the cut
    and lists none: the mapping joins the two by their content words and fills the runtime, and
    stands down whenever the join is not one cut to one feature."""

    def _film_with(self, features, cuts):
        return library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    discs=[
                        library_models.Disc(number=1, format="Blu-ray", is_film=True, title="Example Film",
                                            features=list(features)),
                    ],
                    cuts=[library_models.Cut(name=name, runtime_seconds=runtime) for name, runtime in cuts],
                ),
            ],
        )

    def test_the_stated_cut_runtime_fills_the_feature_it_names(self):
        film = self._film_with(
            [
                library_models.Feature(title="The Film - Theatrical Cut"),
                library_models.Feature(title="The Film - Director's Cut"),
                library_models.Feature(title="Gag Reel", runtime_seconds=180),
            ],
            [("theatrical cut", 6596), ("director's cut", 6801)],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].runtime_seconds, 6596)
        self.assertEqual(features[1].runtime_seconds, 6801)
        self.assertEqual(features[2].runtime_seconds, 180)

    def test_the_section_saying_cut_where_the_disc_says_version_still_joins(self):
        film = self._film_with(
            [library_models.Feature(title="The Film - Theatrical Version")],
            [("theatrical cut", 6596)],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].runtime_seconds, 6596)

    def test_an_apostrophe_spelled_differently_on_either_side_still_joins(self):
        film = self._film_with(
            [library_models.Feature(title="The Film - Director\u2019s Cut")],
            [("the director's cut", 6801)],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].runtime_seconds, 6801)

    def test_a_cut_stated_twice_states_no_usable_runtime(self):
        # "The Final Cut in 4K" and "The Final Cut" reduce to the same content words: which
        # transfer the disc's entry carries, the join cannot tell, and neither fills.
        film = self._film_with(
            [library_models.Feature(title="The Film (The Final Cut)")],
            [("The Final Cut in 4K", 7051), ("The Final Cut", 7056)],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertIsNone(features[0].runtime_seconds)

    def test_one_cut_naming_two_features_fills_neither(self):
        film = self._film_with(
            [
                library_models.Feature(title="The Film - Extended Version"),
                library_models.Feature(title="The Film - Extended Version Redux"),
            ],
            [("extended cut", 8163)],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertIsNone(features[0].runtime_seconds)
        self.assertIsNone(features[1].runtime_seconds)

    def test_parts_of_one_cut_are_never_filled_with_the_whole(self):
        # The collector's shape: the section's extended-cut runtime is the parts' sum, and the
        # discs spread the parts one per disc — a part alone must not take the sum.
        film = library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    discs=[
                        library_models.Disc(number=1, format="Blu-ray", is_film=True, title="Example Film",
                                            features=[library_models.Feature(title="The Film - Extended Version Part 1")]),
                        library_models.Disc(number=2, format="Blu-ray", is_film=True, title="Example Film",
                                            features=[library_models.Feature(title="The Film - Extended Version Part 2")]),
                    ],
                    cuts=[library_models.Cut(name="extended cut", runtime_seconds=8163)],
                ),
            ],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        discs = adapter.get_film(900001).releases[0].discs

        self.assertIsNone(discs[0].features[0].runtime_seconds)
        self.assertIsNone(discs[1].features[0].runtime_seconds)

    def test_an_entry_carrying_its_own_runtime_is_left_alone(self):
        film = self._film_with(
            [library_models.Feature(title="The Film - Theatrical Cut", runtime_seconds=7200)],
            [("theatrical cut", 6596)],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertEqual(features[0].runtime_seconds, 7200)

    def test_an_entry_stating_its_runtime_as_parts_is_left_alone(self):
        film = self._film_with(
            [library_models.Feature(title="The Film - Extended Version", runtime_parts_seconds=[6343, 7354])],
            [("extended cut", 8163)],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        features = adapter.get_film(900001).releases[0].discs[0].features

        self.assertIsNone(features[0].runtime_seconds)
        self.assertEqual(features[0].runtime_parts_seconds, (6343, 7354))

    def test_the_fill_reaches_every_disc_of_the_release(self):
        # The section states the cuts per release, not per disc: a combo's discs each carrying
        # the film's cuts fill from the same statement.
        film = library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    discs=[
                        library_models.Disc(number=1, format="Blu-ray", is_film=True, title="Example Film",
                                            features=[library_models.Feature(title="The Film - Theatrical Cut")]),
                        library_models.Disc(number=2, format="Blu-ray", title="Extras",
                                            features=[library_models.Feature(title="The Film - Theatrical Cut")]),
                    ],
                    cuts=[library_models.Cut(name="theatrical cut", runtime_seconds=6596)],
                ),
            ],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        releases = adapter.get_film(900001).releases

        self.assertEqual(releases[0].discs[0].features[0].runtime_seconds, 6596)
        self.assertEqual(releases[0].discs[1].features[0].runtime_seconds, 6596)


class ReleaseSectionTests(AdapterTestCase):
    """The release-level data: the standalone "Commentaries:" entries as features, and the page's
    other labeled sections as ordered (label, text) pairs — the soundtrack list among them."""

    def test_commentaries_and_sections_arrive_on_the_release(self):
        film = library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    year=2023,
                    discs=[
                        library_models.Disc(
                            number=1, format="Blu-ray", is_film=True, title="Example Film",
                            features=[library_models.Feature(title="Example Film", runtime_seconds=7200)],
                            commentaries=[library_models.Feature(title="Audio commentary by composer Robin Vale")],
                        ),
                    ],
                    commentaries=[
                        library_models.Feature(title="Audio commentary by director Casey Mercer"),
                        library_models.Feature(title="Audio commentary by the cast (on the Extended Version)"),
                    ],
                    sections={
                        "Subtitles": "English\nSpanish",
                        "Soundtrack(s)": "English DTS-HD Master Audio 5.1\nGerman Dolby Digital 5.1",
                    },
                ),
            ],
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        release = adapter.get_film(900001).releases[0]

        # The entries' titles stand as DiscPilot states commentary: the leading "Audio" goes and
        # the phrase starts "Commentary"; a parenthetical without the word stays where it is.
        self.assertEqual(
            [commentary.title for commentary in release.commentaries],
            ["Commentary by director Casey Mercer", "Commentary by the cast (on the Extended Version)"],
        )
        # The disc's own Extras entries stay on the disc that lists them, phrasing restated too.
        self.assertEqual(
            [commentary.title for commentary in release.discs[0].commentaries],
            ["Commentary by composer Robin Vale"],
        )
        # Page order is kept: the pairs arrive as the section tuple, text with its line breaks.
        self.assertEqual(
            release.sections,
            (
                ("Subtitles", "English\nSpanish"),
                ("Soundtrack(s)", "English DTS-HD Master Audio 5.1\nGerman Dolby Digital 5.1"),
            ),
        )


class TextCleanupTests(AdapterTestCase):
    """The pages send replacement-character bytes where punctuation belonged; every field is
    repaired on the way in and again when a cached entry is read back."""

    def _film(self, *releases, title="Example Film"):
        return library_models.FilmComparison(
            title=title, year=2023, format="Blu-ray", film_id=900001, releases=list(releases)
        )

    def _release(self, name, features=()):
        return library_models.Release(
            name=name,
            discs=[
                library_models.Disc(
                    number=1, format="Blu-ray", is_film=True, title="Example Film", features=list(features)
                )
            ],
        )

    def test_replacement_runs_become_the_punctuation_they_stood_for(self):
        film = self._film(
            self._release(
                "Blu-ray ALL America - Example Studios",
                [
                    library_models.Feature(title="Chapter " + _MOJIBAKE_RUN + " Two"),
                    library_models.Feature(
                        title="Act" + _MOJIBAKE_RUN + " Two",
                        children=[library_models.Feature(title="-" + _MOJIBAKE_RUN + "Scene" + _MOJIBAKE_RUN)],
                    ),
                ],
            ),
            title="The Captain" + _MOJIBAKE_RUN + "s Log",
        )
        adapter = self._adapter(_ScriptedLibrary(film=film))

        mapped = adapter.get_film(900001)

        self.assertEqual(mapped.title, "The Captain's Log")
        chapter, act = mapped.releases[0].discs[0].features
        self.assertEqual(chapter.title, "Chapter - Two")
        self.assertEqual(act.title, "Act Two")
        self.assertEqual(act.children[0].title, "-Scene")

    def test_a_replacement_character_from_a_utf8_page_is_repaired_too(self):
        # Decoded as UTF-8 the same corruption arrives as a bare U+FFFD.
        film = self._film(title="The Captain\ufffds Log")
        adapter = self._adapter(_ScriptedLibrary(film=film))
        self.assertEqual(adapter.get_film(900001).title, "The Captain's Log")

    def test_cached_entries_are_repaired_on_read_back(self):
        # Entries written before the repair existed still carry the raw runs; the loader repairs
        # them on the way out rather than refetching.
        script = _ScriptedLibrary()
        cache = FileCache(Path(self._tmp.name))
        adapter = catalog_module.DvdCompareCatalog(cache=cache, min_interval_seconds=0)
        key = cache.hash_key("film|900001")
        entry = cache.root / catalog_module.FILM_CACHE_NAMESPACE / (key + ".json")
        old_film = {
            "title": "The Captain" + _MOJIBAKE_RUN + "s Log",
            "releases": [
                {
                    "name": "R1 America - Example Studios Collector" + _MOJIBAKE_RUN + "s Edition",
                    "discs": [
                        {"number": 1, "features": [{"title": "Chapter " + _MOJIBAKE_RUN + " Two"}]},
                    ],
                },
            ],
        }
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(
            json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(), "data": old_film}),
            encoding="utf-8",
        )
        with patch.object(catalog_module._library, "get_film", script.get_film):
            film = adapter.get_film(900001)
        self.assertEqual(script.films, [])  # served from the cache, nothing refetched
        self.assertEqual(film.title, "The Captain's Log")
        self.assertEqual(film.releases[0].name, "R1 America - Example Studios Collector's Edition")
        self.assertEqual(film.releases[0].discs[0].features[0].title, "Chapter - Two")


class CacheTests(AdapterTestCase):
    def test_fetched_film_is_served_from_cache(self):
        script = _ScriptedLibrary()
        cache = FileCache(Path(self._tmp.name))
        adapter = catalog_module.DvdCompareCatalog(cache=cache, min_interval_seconds=0)
        with patch.object(catalog_module._library, "get_film", script.get_film):
            first = adapter.get_film(900001)
            second = adapter.get_film(900001)
        self.assertEqual(len(script.films), 1)
        self.assertEqual(first, second)
        # The nested shapes survived the JSON round trip.
        featurettes = first.releases[0].discs[0].features[1]
        self.assertTrue(featurettes.is_play_all)
        self.assertEqual(featurettes.children[0].title, "Making Of")
        self.assertEqual(first.releases[0].discs[0].features[2].pointer_fid, 12345)

    def test_without_a_cache_every_call_fetches(self):
        script = _ScriptedLibrary()
        adapter = self._adapter(script)
        adapter.get_film(900001)
        adapter.get_film(900001)
        self.assertEqual(len(script.films), 2)

    def test_the_image_count_and_parent_title_survive_the_round_trip(self):
        film = library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    discs=[
                        library_models.Disc(
                            number=1, format="Blu-ray", is_film=True, title="Example Film",
                            features=[
                                library_models.Feature(
                                    title="Archives",
                                    children=[library_models.Feature(title="Teaser Trailer",
                                                                     feature_type="(22 images)")],
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        )
        script = _ScriptedLibrary(film=film)
        cache = FileCache(Path(self._tmp.name))
        adapter = catalog_module.DvdCompareCatalog(cache=cache, min_interval_seconds=0)
        with patch.object(catalog_module._library, "get_film", script.get_film):
            first = adapter.get_film(900001)
            second = adapter.get_film(900001)
        self.assertEqual(len(script.films), 1)
        trailer = second.releases[0].discs[0].features[0].children[0]
        self.assertEqual(trailer.image_count, 22)
        self.assertEqual(trailer.parent_title, "Archives")
        self.assertEqual(first, second)

    def test_runtime_parts_survive_the_round_trip(self):
        film = library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    discs=[
                        library_models.Disc(
                            number=1, format="Blu-ray", is_film=True, title="Example Film",
                            features=[
                                library_models.Feature(
                                    title="Gallery with Audio Introduction",
                                    runtime_parts_seconds=[163, 1095],
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        )
        script = _ScriptedLibrary(film=film)
        cache = FileCache(Path(self._tmp.name))
        adapter = catalog_module.DvdCompareCatalog(cache=cache, min_interval_seconds=0)
        with patch.object(catalog_module._library, "get_film", script.get_film):
            first = adapter.get_film(900001)
            second = adapter.get_film(900001)
        self.assertEqual(len(script.films), 1)
        gallery = second.releases[0].discs[0].features[0]
        self.assertEqual(gallery.runtime_parts_seconds, (163, 1095))
        self.assertIsNone(gallery.runtime_seconds)
        self.assertEqual(first, second)

    def test_commentaries_and_sections_survive_the_round_trip(self):
        film = library_models.FilmComparison(
            title="Example Film",
            year=2023,
            format="Blu-ray",
            film_id=900001,
            releases=[
                library_models.Release(
                    name="Blu-ray ALL America - Example Studios",
                    discs=[
                        library_models.Disc(
                            number=1, format="Blu-ray", is_film=True, title="Example Film",
                            features=[
                                library_models.Feature(
                                    title="Interview (with optional commentary by Casey Mercer)",
                                    runtime_seconds=203,
                                ),
                            ],
                            commentaries=[library_models.Feature(title="Audio commentary by composer Robin Vale")],
                        ),
                    ],
                    commentaries=[library_models.Feature(title="Audio commentary by director Casey Mercer")],
                    sections={"Soundtrack(s)": "English DTS-HD Master Audio 5.1\nGerman Dolby Digital 5.1"},
                ),
            ],
        )
        script = _ScriptedLibrary(film=film)
        cache = FileCache(Path(self._tmp.name))
        adapter = catalog_module.DvdCompareCatalog(cache=cache, min_interval_seconds=0)
        with patch.object(catalog_module._library, "get_film", script.get_film):
            first = adapter.get_film(900001)
            second = adapter.get_film(900001)
        self.assertEqual(len(script.films), 1)
        release = second.releases[0]
        feature = release.discs[0].features[0]
        self.assertEqual(feature.title, "Interview")
        self.assertEqual(feature.commentary, "Commentary by Casey Mercer")
        self.assertEqual([c.title for c in release.commentaries], ["Commentary by director Casey Mercer"])
        self.assertEqual([c.title for c in release.discs[0].commentaries], ["Commentary by composer Robin Vale"])
        self.assertEqual(release.sections, (("Soundtrack(s)", "English DTS-HD Master Audio 5.1\nGerman Dolby Digital 5.1"),))
        self.assertEqual(first, second)

    def test_an_entry_from_before_the_fields_rederives_them(self):
        # Entries written before image_count and parent_title existed carry neither key; the loader
        # re-derives them from the feature_type text and the tree rather than refetching.
        script = _ScriptedLibrary()
        cache = FileCache(Path(self._tmp.name))
        adapter = catalog_module.DvdCompareCatalog(cache=cache, min_interval_seconds=0)
        key = cache.hash_key("film|900001")
        entry = cache.root / catalog_module.FILM_CACHE_NAMESPACE / (key + ".json")
        old_film = {
            "title": "Example Film",
            "releases": [
                {
                    "name": "Blu-ray ALL America - Example Studios",
                    "discs": [
                        {
                            "number": 1,
                            "features": [
                                {"title": "Storyboard Sequence", "feature_type": "(16 images)"},
                                {"title": "Archives", "children": [
                                    {"title": "Teaser Trailer", "feature_type": "(22 images)"},
                                ]},
                                {"title": "Bloopers (with optional Mercer commentary)"},
                                {"title": "Making Of", "feature_type": "featurette (with optional Mercer commentary)"},
                                {"title": "Screening", "commentary": "with optional commentary by Casey Mercer"},
                            ],
                        },
                    ],
                },
            ],
        }
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(
            json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(), "data": old_film}),
            encoding="utf-8",
        )
        with patch.object(catalog_module._library, "get_film", script.get_film):
            film = adapter.get_film(900001)
        self.assertEqual(script.films, [])  # served from the cache, nothing refetched
        features = film.releases[0].discs[0].features
        self.assertEqual(features[0].image_count, 16)
        self.assertIsNone(features[0].parent_title)
        # An entry written before runtime_parts_seconds existed reads back with empty parts.
        self.assertEqual(features[0].runtime_parts_seconds, ())
        trailer = features[1].children[0]
        self.assertEqual(trailer.image_count, 22)
        self.assertEqual(trailer.parent_title, "Archives")
        # An entry written before commentary/commentaries/sections existed reads back with the
        # note re-derived from the title or the feature_type text and the commentary data empty.
        self.assertEqual(features[2].title, "Bloopers")
        self.assertEqual(features[2].commentary, "Mercer commentary")
        self.assertEqual(features[3].title, "Making Of")
        self.assertEqual(features[3].feature_type, "featurette")
        self.assertEqual(features[3].commentary, "Mercer commentary")
        # A stored note written before the phrasing rule is restated on read.
        self.assertEqual(features[4].commentary, "Commentary by Casey Mercer")
        self.assertEqual(film.releases[0].commentaries, ())
        self.assertEqual(film.releases[0].discs[0].commentaries, ())
        self.assertEqual(film.releases[0].sections, ())

    def test_corrupt_cache_entry_is_refetched(self):
        script = _ScriptedLibrary()
        cache = FileCache(Path(self._tmp.name))
        adapter = catalog_module.DvdCompareCatalog(cache=cache, min_interval_seconds=0)
        key = cache.hash_key("film|900001")
        entry = cache.root / catalog_module.FILM_CACHE_NAMESPACE / (key + ".json")
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text('{"title": ')  # truncated JSON
        with patch.object(catalog_module._library, "get_film", script.get_film):
            film = adapter.get_film(900001)
        self.assertEqual(film.title, "Example Film")
        self.assertEqual(len(script.films), 1)


class PacingTests(AdapterTestCase):
    def test_consecutive_calls_are_spaced(self):
        script = _ScriptedLibrary()
        adapter = catalog_module.DvdCompareCatalog(min_interval_seconds=0.25)
        with patch.object(catalog_module._library, "search", script.search):
            start = time.monotonic()
            adapter.search("one")
            adapter.search("two")
            elapsed = time.monotonic() - start
        self.assertGreaterEqual(elapsed, 0.25)


class TransportWiringTests(AdapterTestCase):
    """One end-to-end search through the real library code path, over a mock transport."""

    def test_search_posts_to_the_search_endpoint_and_parses(self):
        seen = []
        created = []

        def handle(request):
            seen.append(request)
            return httpx.Response(
                200, request=request, headers={"Content-Type": "text/html; charset=utf-8"}, text=_SEARCH_HTML
            )

        def factory():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
            created.append(client)
            return client

        adapter = catalog_module.DvdCompareCatalog(client_factory=factory, min_interval_seconds=0)
        results = adapter.search("Example")

        self.assertEqual([result.film_id for result in results], [900002, 900001])
        self.assertEqual(results[1].disc_format, "Blu-ray 4K")
        self.assertEqual(results[1].year, 2023)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].method, "POST")
        self.assertEqual(seen[0].url.path, "/comparisons/search.php")
        self.assertIn(b"param=Example", seen[0].content)
        self.assertTrue(created[0].is_closed)


def _http_status_error(status):
    request = httpx.Request("GET", "https://www.dvdcompare.net/comparisons/film.php?fid=1")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("HTTP {}".format(status), request=request, response=response)


if __name__ == "__main__":
    unittest.main()