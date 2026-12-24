"""Tests for the TheDiscDB client: query shape, mapping, verification, cache, pairing, funnel.

A mock httpx transport stands in for thediscdb.com so everything runs without network; the
expected request bodies pin the GraphQL query shapes ShelfRip verified against the live API.
"""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, List, Sequence

import httpx

from builders import make_disc, make_title
from discpilot.catalog.base import CatalogUnavailable
from discpilot.catalog.cache import FileCache
from discpilot.catalog.thediscdb import (
    FOUND_BY_FINGERPRINT,
    FOUND_BY_TITLE,
    FOUND_BY_TITLE_SIZES,
    PAIRED_BY_DURATION_PLAYLIST,
    PAIRED_BY_SIZE,
    DiscDbTitle,
    TheDiscDbCatalog,
    pair_titles,
    title_size_probe,
)
from discpilot.discinfo import DiscFacts, TitleFacts
from discpilot.fingerprint import DiscFingerprint


# -- GraphQL node builders, mirroring the _ITEM_FIELDS the client asks for --------------------


def _title_node(
    index=0,
    *,
    source_file="00800.m2ts",
    segment_map="",
    duration="2:00:00",
    size=20_000_000_000,
    item_type="movie",
    description="",
    season=None,
    episode=None,
) -> Dict[str, Any]:
    return {
        "index": index,
        "sourceFile": source_file,
        "segmentMap": segment_map,
        "duration": duration,
        "size": size,
        "itemType": item_type,
        "description": description,
        "season": season,
        "episode": episode,
    }


def _disc_node(name="Blu-ray 1", format="Blu-ray", content_hash="ABC123", titles=()) -> Dict[str, Any]:
    return {"name": name, "format": format, "contentHash": content_hash, "titles": list(titles)}


def _release_node(title="Blu-ray ALL America", slug="example-film", year=2023, discs=()) -> Dict[str, Any]:
    return {"title": title, "slug": slug, "year": year, "discs": list(discs)}


def _item_node(
    title="Example Film",
    year=2023,
    item_type="movie",
    releases=(),
    externalids=None,
) -> Dict[str, Any]:
    if externalids is None:
        externalids = {"tmdb": 603, "imdb": "tt0000000", "tvdb": None}
    return {"title": title, "year": year, "type": item_type, "externalids": externalids, "releases": list(releases)}


def _response(nodes: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    return {"data": {"mediaItems": {"nodes": list(nodes)}}}


# -- our scan's facts, in the shape the client consumes ----------------------------------------


def _our_title(
    key="scan-1:0",
    *,
    name=None,
    size_bytes=60_000_000,
    duration_seconds=7200,
    source_file="",
    segment_map="",
) -> TitleFacts:
    scan_id, number = key.split(":", 1)
    return make_title(
        int(number),
        name if name is not None else "Title {:d}".format(int(number)),
        duration=duration_seconds,
        size=size_bytes,
        source=source_file,
        segment_map=segment_map,
        chapters=None,
        video=None,
        scan_id=scan_id,
    )


def _disc(titles: Sequence[TitleFacts], scan_id="scan-1") -> DiscFacts:
    return make_disc(titles, scan_id=scan_id)


def _db_title(
    index=0,
    *,
    source_file="00800.m2ts",
    segment_map="",
    duration_seconds=7200,
    size_bytes=60_000_000,
    item_type="movie",
) -> DiscDbTitle:
    return DiscDbTitle(
        index=index,
        source_file=source_file,
        segment_map=segment_map,
        duration_seconds=duration_seconds,
        size_bytes=size_bytes,
        item_type=item_type,
        description="",
        season=None,
        episode=None,
    )


class _ScriptedTransport:
    """A mock httpx transport returning scripted payloads in order, repeating the last one."""

    def __init__(self, payloads: List[Dict[str, Any]]):
        self.payloads = list(payloads)
        self.requests: List[httpx.Request] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.payloads) - 1)
        return httpx.Response(200, request=request, json=self.payloads[index])

    @property
    def bodies(self) -> List[Dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


class ClientTestCase(unittest.TestCase):
    def _catalog(self, payloads: List[Dict[str, Any]], **kwargs) -> TheDiscDbCatalog:
        self.transport = _ScriptedTransport(payloads)
        return TheDiscDbCatalog(client=self.transport.client(), **kwargs)

    def _catalog_with_handler(self, handler) -> TheDiscDbCatalog:
        return TheDiscDbCatalog(client=httpx.Client(transport=httpx.MockTransport(handler)))


class QueryShapeTests(ClientTestCase):
    def test_hash_query_posts_the_expected_body(self):
        catalog = self._catalog([_response([])])

        catalog.find_by_fingerprint("abc123")

        self.assertEqual(str(self.transport.requests[0].url), "https://thediscdb.com/graphql")
        body = self.transport.bodies[0]
        self.assertIn("contentHash: { eq: $h }", body["query"])
        # The hash is upper-cased before querying: TheDiscDB records upper-case hex.
        self.assertEqual(body["variables"], {"h": "ABC123"})

    def test_size_query_posts_the_expected_body(self):
        catalog = self._catalog([_response([])])

        catalog.find_by_title_sizes([60_000_000, 55_000_000])

        body = self.transport.bodies[0]
        # Title filters only work through ReleaseDisc.disc on the live API.
        self.assertIn("disc: { titles: { some: { or: [", body["query"])
        self.assertIn("{ size: { eq: $s0 } }", body["query"])
        self.assertIn("{ size: { eq: $s1 } }", body["query"])
        self.assertEqual(body["variables"], {"s0": 60_000_000, "s1": 55_000_000})

    def test_empty_size_query_is_not_sent(self):
        catalog = self._catalog([_response([])])

        self.assertEqual(catalog.find_by_title_sizes(()), ())
        self.assertEqual(self.transport.requests, [])

    def test_title_query_posts_the_expected_body(self):
        catalog = self._catalog([_response([])])

        catalog.find_by_title("Example")

        body = self.transport.bodies[0]
        # TheDiscDB's title filter is a case-insensitive substring match on the item title
        # (verified against the live API 2026-12-20).
        self.assertIn("title: { contains: $t }", body["query"])
        self.assertEqual(body["variables"], {"t": "Example"})

    def test_blank_title_query_is_not_sent(self):
        catalog = self._catalog([_response([])])

        self.assertEqual(catalog.find_by_title("   "), ())
        self.assertEqual(self.transport.requests, [])


class MappingTests(ClientTestCase):
    def test_item_maps_the_full_nest(self):
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(0, duration="1.02:03:04", size=20_000_000_000, segment_map="0-65535")
                            ]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([node])])

        hit = catalog.find_by_fingerprint("ABC123")[0]

        item = hit.item
        self.assertEqual(item.title, "Example Film")
        self.assertEqual(item.year, 2023)
        self.assertEqual(item.item_type, "movie")
        self.assertEqual(item.tmdb_id, "603")  # the API's int becomes a string id
        self.assertEqual(item.imdb_id, "tt0000000")
        self.assertEqual(item.tvdb_id, "")  # missing becomes empty, not "None"
        release = item.releases[0]
        self.assertEqual(release.title, "Blu-ray ALL America")
        disc = release.discs[0]
        self.assertEqual(disc.content_hash, "ABC123")
        title = disc.titles[0]
        # "1.02:03:04" is one day, 2h, 3m, 4s — parsed once, so pairing compares numbers.
        self.assertEqual(title.duration_seconds, 86400 + 7384)
        self.assertEqual(title.size_bytes, 20_000_000_000)
        self.assertEqual(title.segment_map, "0-65535")

    def test_missing_and_junk_fields_become_unknown_not_errors(self):
        node = {
            "title": None,
            "year": "not a year",
            "externalids": None,
            "releases": [_release_node(year="junk", discs=[_disc_node(titles=[{"index": "x", "duration": None}])])],
        }
        catalog = self._catalog([_response([node])])

        hit = catalog.find_by_fingerprint("ABC123")[0]
        item = hit.item

        self.assertEqual(item.title, "")
        self.assertIsNone(item.year)
        self.assertEqual(item.item_type, "")
        self.assertEqual(item.tmdb_id, "")
        self.assertEqual(hit.release.year, None)
        title = hit.disc.titles[0]
        self.assertEqual(title.index, 0)  # a junk index becomes 0, not a crash
        self.assertIsNone(title.duration_seconds)
        self.assertIsNone(title.size_bytes)

    def test_episodic_fields_are_carried(self):
        node = _item_node(
            item_type="series",
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(
                                    2,
                                    item_type="episode",
                                    season=3,
                                    episode=5,
                                    description="The fifth episode of season three.",
                                )
                            ]
                        )
                    ]
                )
            ],
        )
        catalog = self._catalog([_response([node])])

        title = catalog.find_by_fingerprint("ABC123")[0].item.releases[0].discs[0].titles[0]

        self.assertEqual(title.item_type, "episode")
        self.assertEqual(title.season, 3)
        self.assertEqual(title.episode, 5)
        self.assertEqual(title.description, "The fifth episode of season three.")


class FingerprintVerificationTests(ClientTestCase):
    def test_disc_with_a_different_hash_is_not_offered(self):
        # The query can return items carrying discs we did not ask about; only the matching disc counts.
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(name="Disc 1", content_hash="OTHER"),
                        _disc_node(name="Disc 2", content_hash="ABC123"),
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([node])])

        hits = catalog.find_by_fingerprint("ABC123")

        self.assertEqual([hit.disc.name for hit in hits], ["Disc 2"])
        self.assertEqual(hits[0].found_by, FOUND_BY_FINGERPRINT)

    def test_hash_comparison_is_case_insensitive(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(content_hash="abc123")])])
        catalog = self._catalog([_response([node])])

        self.assertEqual(len(catalog.find_by_fingerprint("ABC123")), 1)

    def test_no_nodes_is_empty_not_an_error(self):
        catalog = self._catalog([_response([])])

        self.assertEqual(catalog.find_by_fingerprint("ABC123"), ())


class SizeLookupTests(ClientTestCase):
    def test_all_discs_of_a_matched_item_are_offered(self):
        # The probe matches an item, not a disc: which disc is ours is decided by pairing later.
        node = _item_node(
            releases=[_release_node(discs=[_disc_node(name="D1"), _disc_node(name="D2")])]
        )
        catalog = self._catalog([_response([node])])

        hits = catalog.find_by_title_sizes([60_000_000])

        self.assertEqual([hit.disc.name for hit in hits], ["D1", "D2"])
        self.assertTrue(all(hit.found_by == FOUND_BY_TITLE_SIZES for hit in hits))


class ErrorTests(ClientTestCase):
    def test_http_error_is_unavailable_not_a_miss(self):
        def handler(request):
            return httpx.Response(500, request=request)

        catalog = self._catalog_with_handler(handler)
        with self.assertRaises(CatalogUnavailable) as ctx:
            catalog.find_by_fingerprint("ABC123")
        self.assertIn("500", str(ctx.exception))

    def test_graphql_errors_carry_the_message(self):
        def handler(request):
            return httpx.Response(200, request=request, json={"errors": [{"message": "boom"}]})

        catalog = self._catalog_with_handler(handler)
        with self.assertRaises(CatalogUnavailable) as ctx:
            catalog.find_by_fingerprint("ABC123")
        self.assertIn("boom", str(ctx.exception))

    def test_connection_failure_is_unavailable(self):
        def handler(request):
            raise httpx.ConnectError("no route to host", request=request)

        catalog = self._catalog_with_handler(handler)
        with self.assertRaises(CatalogUnavailable):
            catalog.find_by_fingerprint("ABC123")

    def test_non_json_body_is_unavailable(self):
        def handler(request):
            return httpx.Response(200, request=request, text="<html>not json</html>")

        catalog = self._catalog_with_handler(handler)
        with self.assertRaises(CatalogUnavailable):
            catalog.find_by_fingerprint("ABC123")

    def test_non_dict_payload_is_unavailable(self):
        def handler(request):
            return httpx.Response(200, request=request, json=[1, 2, 3])

        catalog = self._catalog_with_handler(handler)
        with self.assertRaises(CatalogUnavailable):
            catalog.find_by_fingerprint("ABC123")


class CacheTests(ClientTestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.cache = FileCache(Path(self._tmp.name))
        self.addCleanup(self._tmp.cleanup)

    def _entry_path(self):
        return self.cache.root / "thediscdb" / (FileCache.hash_key("hash|ABC123") + ".json")

    def test_second_lookup_is_served_from_cache(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node()])])])
        catalog = self._catalog([_response([node])], cache=self.cache)

        first = catalog.find_by_fingerprint("ABC123")
        second = catalog.find_by_fingerprint("ABC123")

        self.assertEqual(len(self.transport.requests), 1)
        # The nested models survived the cache round trip unchanged.
        self.assertEqual(first, second)
        self.assertEqual(second[0].disc.titles[0].source_file, "00800.m2ts")
        self.assertEqual(second[0].disc.titles[0].duration_seconds, 7200)

    def test_truncated_cache_entry_is_refetched(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node()])])
        catalog = self._catalog([_response([node])], cache=self.cache)
        catalog.find_by_fingerprint("ABC123")

        self._entry_path().write_text('{"items": ', encoding="utf-8")  # truncated mid-write
        again = catalog.find_by_fingerprint("ABC123")

        self.assertEqual(len(self.transport.requests), 2)
        self.assertEqual(len(again), 1)

    def test_cache_entry_of_the_wrong_shape_is_refetched(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node()])])
        catalog = self._catalog([_response([node])], cache=self.cache)
        catalog.find_by_fingerprint("ABC123")

        path = self._entry_path()
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["data"] = {"items": [{"title": "x"}]}  # missing item_type and the rest
        path.write_text(json.dumps(payload), encoding="utf-8")

        again = catalog.find_by_fingerprint("ABC123")

        self.assertEqual(len(self.transport.requests), 2)
        self.assertEqual(len(again), 1)

    def test_title_lookup_cache_ignores_case(self):
        # The contains filter is case-insensitive, so "Example" and "EXAMPLE" share one entry.
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node()])])])
        catalog = self._catalog([_response([node])], cache=self.cache)

        first = catalog.find_by_title("Example")
        second = catalog.find_by_title("EXAMPLE")

        self.assertEqual(len(self.transport.requests), 1)
        self.assertEqual(first, second)


class TitleSizeProbeTests(unittest.TestCase):
    def _titles(self, *sizes):
        return tuple(_our_title("scan-1:{:d}".format(i), size_bytes=size) for i, size in enumerate(sizes))

    def test_top_two_over_the_floor_largest_first(self):
        probe = title_size_probe(self._titles(60_000_000, 70_000_000, 55_000_000, 30_000_000))
        self.assertEqual(probe, (70_000_000, 60_000_000))

    def test_unknown_and_small_titles_are_excluded(self):
        probe = title_size_probe(self._titles(None, 10_000_000, 200))
        self.assertEqual(probe, ())

    def test_single_big_title(self):
        probe = title_size_probe(self._titles(60_000_000))
        self.assertEqual(probe, (60_000_000,))


class TitleSearchTests(ClientTestCase):
    """The last-resort path: a title search runs only when both content paths found nothing."""

    def test_title_path_runs_only_after_fingerprint_and_size_miss(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])])
        catalog = self._catalog([_response([]), _response([]), _response([node])])
        disc = _disc([_our_title(size_bytes=60_000_000)])
        fingerprint = DiscFingerprint(content_hash="ABC123", layout="bluray", file_count=300)

        matches = catalog.lookup(disc, fingerprint=fingerprint)

        # The hash query, then the size probe, then the title search on the derived name.
        variables = [body["variables"] for body in self.transport.bodies]
        self.assertEqual(variables, [{"h": "ABC123"}, {"s0": 60_000_000}, {"t": "Title 0"}])
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE)

    def test_fingerprint_hit_sends_no_title_query(self):
        node = _item_node(
            releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])]
        )
        catalog = self._catalog([_response([node])])
        disc = _disc([_our_title(size_bytes=60_000_000)])
        fingerprint = DiscFingerprint(content_hash="ABC123", layout="bluray", file_count=300)

        matches = catalog.lookup(disc, fingerprint=fingerprint)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_FINGERPRINT)
        self.assertEqual(len(self.transport.bodies), 1)

    def test_size_probe_hit_sends_no_title_query(self):
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(index=0, size=60_000_000),
                                _title_node(index=1, size=55_000_000),
                            ]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([node])])
        disc = _disc(
            [
                _our_title("scan-1:0", size_bytes=60_000_000, duration_seconds=7200),
                _our_title("scan-1:1", size_bytes=55_000_000, duration_seconds=3600),
            ]
        )

        matches = catalog.lookup(disc)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE_SIZES)
        self.assertEqual(len(self.transport.bodies), 1)

    def test_typed_title_query_wins_over_the_label_derived_one(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])])
        catalog = self._catalog([_response([]), _response([node])])
        disc = make_disc([_our_title(size_bytes=60_000_000, name="")], label="Some Other Film")

        matches = catalog.lookup(disc, title_query="Typed Name")

        self.assertEqual(
            [body["variables"] for body in self.transport.bodies], [{"s0": 60_000_000}, {"t": "Typed Name"}]
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE)

    def test_label_derived_title_search_drops_its_tail_until_it_answers(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])])
        catalog = self._catalog([_response([]), _response([]), _response([]), _response([node])])
        # No title is named, so the label derives the query.
        disc = make_disc([_our_title(size_bytes=60_000_000, name="")], label="Test Movie Special Edition")

        matches = catalog.lookup(disc)

        # The label is searched as-is first, then one tail word at a time — "TEST MOVIE" answers.
        variables = [body["variables"] for body in self.transport.bodies]
        self.assertEqual(
            variables,
            [
                {"s0": 60_000_000},
                {"t": "TEST MOVIE SPECIAL EDITION"},
                {"t": "TEST MOVIE SPECIAL"},
                {"t": "TEST MOVIE"},
            ],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE)

    def test_a_label_with_punctuation_searches_its_raw_form_before_clean_words(self):
        # The label's raw form goes first: an item whose title carries the colon answers it.
        # A miss falls to the cleaned words, which the tail drop can shed.
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])])
        catalog = self._catalog([_response([]), _response([]), _response([node])])
        disc = make_disc([_our_title(size_bytes=60_000_000, name="")], label="Test Movie: Special Edition")

        matches = catalog.lookup(disc)

        self.assertEqual(
            [body["variables"] for body in self.transport.bodies],
            [
                {"s0": 60_000_000},
                {"t": "TEST MOVIE: SPECIAL EDITION"},
                {"t": "TEST MOVIE SPECIAL EDITION"},
            ],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE)

    def test_a_playlist_name_with_punctuation_searches_it_raw_first(self):
        # The shape a real rip hit: the disc's longest title carries the film's name with a colon,
        # and the item TheDiscDB knows carries the same punctuation — the cleaned query's words
        # run together past the item's colon and match nothing, so the raw form has to go first.
        node = _item_node(
            title="Test Movie: Special Edition",
            releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])],
        )
        catalog = self._catalog([_response([]), _response([node])])
        disc = make_disc([_our_title(size_bytes=60_000_000, duration_seconds=7200, name="Test Movie: Special Edition")])

        matches = catalog.lookup(disc)

        self.assertEqual(
            [body["variables"] for body in self.transport.bodies],
            [{"s0": 60_000_000}, {"t": "Test Movie: Special Edition"}],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE)

    def test_a_disc_with_nothing_to_search_by_sends_no_title_query(self):
        catalog = self._catalog([_response([])])
        disc = _disc([_our_title(size_bytes=10_000_000, name="")])  # under the floor, no label, no name

        self.assertEqual(catalog.lookup(disc), ())
        self.assertEqual(self.transport.requests, [])

    def test_title_hit_with_two_playlist_pairings_is_trusted(self):
        # The re-rip case: the sizes differ from the disc TheDiscDB recorded, so only
        # duration+playlist pairs — two of those still carry the hit.
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(index=0, size=99_000_000, duration="2:00:00", source_file="00800.m2ts"),
                                _title_node(index=1, size=98_000_000, duration="1:00:00", source_file="00801.m2ts"),
                            ]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([]), _response([node])])
        disc = make_disc(
            [
                _our_title("scan-1:0", size_bytes=60_000_000, duration_seconds=7200, source_file="00800.m2ts"),
                _our_title("scan-1:1", size_bytes=55_000_000, duration_seconds=3600, source_file="00801.m2ts"),
            ]
        )

        matches = catalog.lookup(disc)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE)
        self.assertEqual(matches[0].exact_size_hits, 0)
        self.assertEqual(len(matches[0].pairings), 2)

    def test_title_hit_with_one_playlist_pairing_on_a_multi_title_disc_is_dropped(self):
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[_title_node(index=0, size=99_000_000, duration="2:00:00", source_file="00800.m2ts")]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([]), _response([node])])
        disc = make_disc(
            [
                _our_title("scan-1:0", size_bytes=60_000_000, duration_seconds=7200, source_file="00800.m2ts"),
                _our_title("scan-1:1", size_bytes=55_000_000, duration_seconds=3600, source_file="00801.m2ts"),
            ]
        )

        self.assertEqual(catalog.lookup(disc), ())

    def test_title_hit_with_one_pairing_on_a_single_title_disc_is_trusted(self):
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[_title_node(size=99_000_000, duration="2:00:00", source_file="00800.m2ts")]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([]), _response([node])])
        disc = _disc([_our_title(size_bytes=60_000_000, duration_seconds=7200, source_file="00800.m2ts")])

        matches = catalog.lookup(disc)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].exact_size_hits, 0)
        self.assertEqual(len(matches[0].pairings), 1)

    def test_title_hit_that_pairs_nothing_is_dropped(self):
        # The title path finds by name alone; with no pairing evidence the hit proves nothing.
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[_title_node(size=99_000_000, duration="3:00:00", source_file="other.m2ts")]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([]), _response([node])])
        disc = _disc([_our_title(size_bytes=60_000_000, duration_seconds=7200, source_file="00800.m2ts")])

        self.assertEqual(catalog.lookup(disc), ())

    def test_title_hits_pairing_only_the_clutter_are_gated_out(self):
        # The title path's shape of the same false hit: the search matches on the work's name
        # alone, and the hit's disc carries only sizes the studio's discs share — pairings of
        # nothing but clutter pass the counting floor, but their bytes are a rounding error
        # against the feature, and the share gate drops the hit. The tail drop finds nothing either.
        clutter_hit = _item_node(
            title="Example Film",
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(index=0, size=178_000_000, duration="0:02:00"),
                                _title_node(index=1, size=179_000_000, duration="0:01:59"),
                            ]
                        )
                    ]
                )
            ],
        )
        catalog = self._catalog([_response([]), _response([clutter_hit]), _response([])])
        disc = _disc(
            [
                _our_title("scan-1:0", name="Example Film", size_bytes=27_000_000_000, duration_seconds=7200),
                _our_title("scan-1:1", size_bytes=178_000_000, duration_seconds=120),
                _our_title("scan-1:2", size_bytes=179_000_000, duration_seconds=119),
            ]
        )

        self.assertEqual(catalog.lookup(disc), ())


class PairingTests(unittest.TestCase):
    def test_exact_size_pairs_even_when_duration_is_way_off(self):
        ours = [_our_title(size_bytes=60_000_000, duration_seconds=100)]
        theirs = [_db_title(size_bytes=60_000_000, duration_seconds=7200)]
        pairings = pair_titles(ours, theirs)
        self.assertEqual(len(pairings), 1)
        self.assertEqual(pairings[0].matched_by, PAIRED_BY_SIZE)

    def test_one_discdb_row_pairs_to_at_most_one_our_title(self):
        ours = [_our_title("scan-1:0", size_bytes=60_000_000), _our_title("scan-1:1", size_bytes=60_000_000)]
        theirs = [_db_title(index=0, size_bytes=60_000_000)]
        pairings = pair_titles(ours, theirs)
        self.assertEqual(len(pairings), 1)
        self.assertEqual(pairings[0].scan_local_key, "scan-1:0")  # scan order wins

    def test_size_mismatch_falls_to_duration_and_playlist(self):
        ours = [_our_title(size_bytes=60_000_000, duration_seconds=7200, source_file="00800.m2ts")]
        theirs = [_db_title(size_bytes=99_000_000, duration_seconds=7200, source_file="00800.m2ts")]
        pairings = pair_titles(ours, theirs)
        self.assertEqual(len(pairings), 1)
        self.assertEqual(pairings[0].matched_by, PAIRED_BY_DURATION_PLAYLIST)

    def test_duration_tolerance_boundary(self):
        ours = [_our_title(size_bytes=None, duration_seconds=7200, source_file="00800.m2ts")]
        within = [_db_title(size_bytes=None, duration_seconds=7201, source_file="00800.m2ts")]
        beyond = [_db_title(size_bytes=None, duration_seconds=7202, source_file="00800.m2ts")]
        self.assertEqual(len(pair_titles(ours, within)), 1)  # ±1s pairs
        self.assertEqual(pair_titles(ours, beyond), ())  # ±2s does not

    def test_segment_map_ignores_spaces(self):
        ours = [_our_title(size_bytes=None, duration_seconds=None, segment_map="0-100 200-300")]
        theirs = [_db_title(size_bytes=None, duration_seconds=None, segment_map="0-100200-300")]
        self.assertEqual(len(pair_titles(ours, theirs)), 1)

    def test_empty_playlist_never_matches(self):
        ours = [_our_title(size_bytes=None, duration_seconds=None, source_file="", segment_map="")]
        theirs = [_db_title(size_bytes=None, duration_seconds=None, source_file="", segment_map="")]
        self.assertEqual(pair_titles(ours, theirs), ())

    def test_source_annotation_is_stripped(self):
        ours = [_our_title(size_bytes=None, duration_seconds=None, source_file="00800.m2ts (main feature)")]
        theirs = [_db_title(size_bytes=None, duration_seconds=None, source_file="00800.m2ts")]
        self.assertEqual(len(pair_titles(ours, theirs)), 1)

    def test_both_durations_unknown_still_pair_on_source(self):
        ours = [_our_title(size_bytes=None, duration_seconds=None, source_file="00800.m2ts")]
        theirs = [_db_title(size_bytes=None, duration_seconds=None, source_file="00800.m2ts")]
        pairings = pair_titles(ours, theirs)
        self.assertEqual(len(pairings), 1)
        self.assertEqual(pairings[0].matched_by, PAIRED_BY_DURATION_PLAYLIST)

    def test_one_duration_unknown_does_not_pair(self):
        ours = [_our_title(size_bytes=None, duration_seconds=None, source_file="00800.m2ts")]
        theirs = [_db_title(size_bytes=None, duration_seconds=7200, source_file="00800.m2ts")]
        self.assertEqual(pair_titles(ours, theirs), ())


class LookupFunnelTests(ClientTestCase):
    def test_fingerprint_hit_carries_pairings(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])])
        catalog = self._catalog([_response([node])])
        disc = _disc([_our_title(size_bytes=60_000_000, duration_seconds=7200)])
        fingerprint = DiscFingerprint(content_hash="ABC123", layout="bluray", file_count=300)

        matches = catalog.lookup(disc, fingerprint=fingerprint)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_FINGERPRINT)
        self.assertEqual(matches[0].exact_size_hits, 1)
        self.assertEqual(len(matches[0].pairings), 1)

    def test_fingerprint_hit_needs_no_size_gate(self):
        # One exact size hit on a two-title disc would fail the size-hit trust gate, but a
        # fingerprint match is trusted on its own.
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[_title_node(index=0, size=60_000_000), _title_node(index=1, size=70_000_000)]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([node])])
        disc = _disc([_our_title("scan-1:0", size_bytes=60_000_000), _our_title("scan-1:1", size_bytes=999)])
        fingerprint = DiscFingerprint(content_hash="ABC123", layout="bluray", file_count=300)

        matches = catalog.lookup(disc, fingerprint=fingerprint)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].exact_size_hits, 1)

    def test_legacy_hash_tried_when_new_hash_finds_nothing(self):
        catalog = self._catalog([_response([])])  # the empty answer repeats
        fingerprint = DiscFingerprint(content_hash="NEWHASH", layout="dvd", file_count=40, legacy_hash="OLDHASH")

        matches = catalog.lookup(_disc([]), fingerprint=fingerprint)

        self.assertEqual(matches, ())
        variables = [body["variables"] for body in self.transport.bodies]
        self.assertEqual(variables, [{"h": "NEWHASH"}, {"h": "OLDHASH"}])

    def test_legacy_hash_not_tried_when_new_hash_hits(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(content_hash="NEWHASH")])])
        catalog = self._catalog([_response([node])])
        fingerprint = DiscFingerprint(content_hash="NEWHASH", layout="dvd", file_count=40, legacy_hash="OLDHASH")

        matches = catalog.lookup(_disc([]), fingerprint=fingerprint)

        self.assertEqual(len(matches), 1)
        self.assertEqual(len(self.transport.bodies), 1)

    def test_size_fallback_without_fingerprint(self):
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[_title_node(index=0, size=70_000_000), _title_node(index=1, size=60_000_000)]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([node])])
        disc = _disc(
            [
                _our_title("scan-1:0", size_bytes=70_000_000, duration_seconds=7200),
                _our_title("scan-1:1", size_bytes=60_000_000, duration_seconds=7200),
            ]
        )

        matches = catalog.lookup(disc)

        body = self.transport.bodies[0]
        self.assertIn("{ size: { eq: $s0 } }", body["query"])
        self.assertEqual(body["variables"], {"s0": 70_000_000, "s1": 60_000_000})
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE_SIZES)
        self.assertEqual(matches[0].exact_size_hits, 2)

    def test_size_hit_with_one_pairing_on_a_multi_title_disc_is_dropped(self):
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[_title_node(index=0, size=60_000_000), _title_node(index=1, size=70_000_000)]
                        )
                    ]
                )
            ]
        )
        catalog = self._catalog([_response([node])])
        disc = _disc([_our_title("scan-1:0", size_bytes=60_000_000), _our_title("scan-1:1", size_bytes=999)])

        self.assertEqual(catalog.lookup(disc), ())

    def test_size_hit_with_one_pairing_on_a_single_title_disc_is_trusted(self):
        node = _item_node(releases=[_release_node(discs=[_disc_node(titles=[_title_node(size=60_000_000)])])])
        catalog = self._catalog([_response([node])])
        disc = _disc([_our_title("scan-1:0", size_bytes=60_000_000)])

        matches = catalog.lookup(disc)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].exact_size_hits, 1)

    def test_size_hits_pairing_only_the_clutter_are_gated_out(self):
        # The shape that fooled a real lookup: the probe sizes are clutter sizes shared with an
        # unrelated disc, so the hit's pairings are the disc's extras alone. The exact hits clear
        # the floor, but their bytes are a rounding error against the feature — the share gate
        # drops the hit, and the title search that follows finds nothing either.
        node = _item_node(
            title="Other Film",
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(index=0, size=178_000_000, duration="0:02:00"),
                                _title_node(index=1, size=179_000_000, duration="0:01:59"),
                            ]
                        )
                    ]
                )
            ],
        )
        catalog = self._catalog([_response([node]), _response([])])
        disc = _disc(
            [
                _our_title("scan-1:0", name="Example Film", size_bytes=27_000_000_000, duration_seconds=7200),
                _our_title("scan-1:1", size_bytes=178_000_000, duration_seconds=120),
                _our_title("scan-1:2", size_bytes=179_000_000, duration_seconds=119),
            ]
        )

        self.assertEqual(catalog.lookup(disc), ())

    def test_a_size_hit_carrying_the_feature_is_trusted_and_weighted(self):
        # The same disc with the feature's size recorded too: the pairings carry every byte, the
        # share gate passes, and the match reports the bytes it carries.
        node = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(index=0, size=27_000_000_000),
                                _title_node(index=1, size=178_000_000, duration="0:02:00"),
                                _title_node(index=2, size=179_000_000, duration="0:01:59"),
                            ]
                        )
                    ]
                )
            ],
        )
        catalog = self._catalog([_response([node])])
        disc = _disc(
            [
                _our_title("scan-1:0", name="Example Film", size_bytes=27_000_000_000, duration_seconds=7200),
                _our_title("scan-1:1", size_bytes=178_000_000, duration_seconds=120),
                _our_title("scan-1:2", size_bytes=179_000_000, duration_seconds=119),
            ]
        )

        matches = catalog.lookup(disc)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE_SIZES)
        self.assertEqual(matches[0].exact_size_hits, 3)
        self.assertEqual(matches[0].paired_bytes, 27_357_000_000)

    def test_an_untrusted_size_hit_falls_through_to_the_title_search(self):
        # The clutter share gates the size hit out, and the lookup continues rather than ending
        # there: the title search finds the disc by name, and duration+playlist pairings carry it.
        clutter_hit = _item_node(
            title="Other Film",
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(index=0, size=178_000_000, duration="0:02:00"),
                                _title_node(index=1, size=179_000_000, duration="0:01:59"),
                            ]
                        )
                    ]
                )
            ],
        )
        named_hit = _item_node(
            releases=[
                _release_node(
                    discs=[
                        _disc_node(
                            titles=[
                                _title_node(index=0, source_file="00800.m2ts", size=26_500_000_000),
                                _title_node(index=1, source_file="00801.m2ts", size=177_000_000, duration="0:02:00"),
                            ]
                        )
                    ]
                )
            ],
        )
        catalog = self._catalog([_response([clutter_hit]), _response([named_hit])])
        disc = _disc(
            [
                _our_title(
                    "scan-1:0",
                    name="Example Film",
                    size_bytes=27_000_000_000,
                    duration_seconds=7200,
                    source_file="00800.m2ts",
                ),
                _our_title("scan-1:1", size_bytes=178_000_000, duration_seconds=120, source_file="00801.m2ts"),
                _our_title("scan-1:2", size_bytes=179_000_000, duration_seconds=119),
            ]
        )

        matches = catalog.lookup(disc)

        # The size hit paired the two clutter titles — past the floor, but 1.3% of the disc's
        # bytes — while the title hit paired the feature and a clutter title on playlist evidence.
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].found_by, FOUND_BY_TITLE)
        self.assertEqual(len(matches[0].pairings), 2)
        self.assertEqual(matches[0].paired_bytes, 27_178_000_000)
        bodies = self.transport.bodies
        self.assertIn("{ size: { eq: $s0 } }", bodies[0]["query"])
        self.assertEqual(bodies[1]["variables"], {"t": "Example Film"})

    def test_no_fingerprint_and_no_probe_sends_nothing(self):
        catalog = self._catalog([_response([])])
        # Under the 50 MB floor, and no label or title name left to search by.
        disc = _disc([_our_title(size_bytes=10_000_000, name="")])

        self.assertEqual(catalog.lookup(disc), ())
        self.assertEqual(self.transport.requests, [])

    def test_ranking_prefers_more_exact_size_hits(self):
        disc = _disc(
            [
                _our_title("scan-1:0", size_bytes=60_000_000, duration_seconds=7200, source_file="00800.m2ts"),
                _our_title("scan-1:1", size_bytes=55_000_000, duration_seconds=3600, source_file="00801.m2ts"),
                _our_title("scan-1:2", size_bytes=51_000_000, duration_seconds=1800, source_file="00802.m2ts"),
            ]
        )
        node = _item_node(
            releases=[
                _release_node(
                    title="A",
                    discs=[
                        _disc_node(
                            name="A",
                            titles=[
                                _title_node(index=0, size=60_000_000),
                                _title_node(index=1, size=55_000_000),
                                _title_node(index=2, size=51_000_000),
                            ],
                        )
                    ],
                ),
                _release_node(
                    title="B",
                    discs=[
                        _disc_node(
                            name="B",
                            titles=[
                                _title_node(index=0, size=60_000_000),
                                _title_node(index=1, size=55_000_000),
                                _title_node(index=2, size=99_000_000, duration="0:30:00", source_file="00802.m2ts"),
                            ],
                        )
                    ],
                ),
            ]
        )
        catalog = self._catalog([_response([node])])

        matches = catalog.lookup(disc)

        # Disc A pairs all three titles on exact size; disc B pairs two on size and one on
        # duration+playlist, so A carries more exact evidence and ranks first.
        self.assertEqual([match.disc.name for match in matches], ["A", "B"])
        self.assertEqual([match.exact_size_hits for match in matches], [3, 2])

    def test_unavailable_propagates_from_lookup(self):
        def handler(request):
            return httpx.Response(503, request=request)

        catalog = self._catalog_with_handler(handler)
        disc = _disc([_our_title(size_bytes=60_000_000)])
        with self.assertRaises(CatalogUnavailable):
            catalog.lookup(disc)