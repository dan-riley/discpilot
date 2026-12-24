"""TheDiscDB through its GraphQL API, behind DiscPilot's own interface.

TheDiscDB is the opportunistic precision layer (docs/auto-naming-plan.md): when it knows the disc,
a fingerprint match replaces runtime guessing with exact per-title identity — sourceFile, segmentMap,
itemType, season, episode — which is the difference between knowing what a title is and guessing by
duration. The first two lookup paths mirror ShelfRip's discdb.py (MIT — see THIRD_PARTY_NOTICES.md):
a contentHash query, confirmed by comparing each returned disc's hash back to ours, then a
title-size fallback from the scan's biggest titles — trusted only when the pairings carry a real
share of the disc's bytes, so a size shared with unrelated discs' clutter cannot carry a match;
when neither content path finds a trusted hit, a title search on the disc's derived title —
or a typed one — is DiscPilot's own last resort. Our titles pair to the disc's recorded titles by
exact byte size first, then duration within ±1s plus a matching sourceFile or segmentMap.

Nothing here picks the final match: lookup returns candidates ranked by evidence strength, and the
matching layer decides which one carries. Queries are synchronous httpx POSTs (the worker is a
synchronous QThread); answers are cached for CACHE_TTL_DAYS so a known disc is fetched once.
TheDiscDB publishes no minimum request interval, and the cache keeps repeat lookups off the wire.
"""

import dataclasses
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import httpx

from ..discinfo import DiscFacts, TitleFacts, derive_query, parse_duration_seconds, search_attempts
from ..fingerprint import DiscFingerprint
from .base import CatalogUnavailable
from .cache import FileCache

log = logging.getLogger(__name__)

_GRAPHQL_URL = "https://thediscdb.com/graphql"
_USER_AGENT = "DiscPilot/0.1"
_REQUEST_TIMEOUT_SECONDS = 30.0

# TheDiscDB disc records are stable; 7 days matches the TTL ShelfRip uses for its TheDiscDB queries.
CACHE_NAMESPACE = "thediscdb"
CACHE_TTL_DAYS = 7.0

# How a candidate disc was found, and how a title pair matched — evidence for the review UI.
FOUND_BY_FINGERPRINT = "fingerprint"
FOUND_BY_TITLE_SIZES = "title sizes"
FOUND_BY_TITLE = "title"
PAIRED_BY_SIZE = "size"
PAIRED_BY_DURATION_PLAYLIST = "duration+playlist"

# The size probe: the top titles over 50 MB identify a disc; smaller ones are not worth querying.
MIN_PROBE_BYTES = 50_000_000
MAX_PROBE_TITLES = 2
DURATION_TOLERANCE_SECONDS = 1

# The share of the disc's bytes a size- or title-found hit's pairings must carry to be trusted:
# sizes shared with unrelated discs pair the disc's clutter alone — a studio's warning screens
# especially — and clutter is a rounding error against the feature.
MIN_PAIRED_BYTE_SHARE = 0.25

# TheDiscDB's mediaItems fields, verbatim from the queries ShelfRip verified against the live API.
_ITEM_FIELDS = """
      title year type
      externalids { tmdb imdb tvdb }
      releases { title slug year
        discs { name format contentHash
          titles { index sourceFile segmentMap duration size itemType description season episode }
        }
      }"""

_HASH_QUERY = (
    "query($h: String!) { mediaItems(where: { releases: { some: { discs: { some: "
    "{ contentHash: { eq: $h } } } } } }, first: 5) { nodes {" + _ITEM_FIELDS + " } } }"
)


def _size_query(count: int) -> str:
    """The title-size query for `count` probe sizes.

    Title filters only work through ReleaseDisc.disc on the live API (the shape ShelfRip verified
    against thediscdb.com on 2026-11-05), so the probe sizes filter `disc.titles`, not `discs`.
    """
    args = ", ".join("$s{:d}: Long!".format(i) for i in range(count))
    ors = ", ".join("{{ size: {{ eq: $s{:d} }} }}".format(i) for i in range(count))
    return (
        "query(" + args + ") { mediaItems(where: { releases: { some: { discs: { some: "
        "{ disc: { titles: { some: { or: [" + ors + "] } } } } } } } }, first: 10) { nodes {"
        + _ITEM_FIELDS + " } } }"
    )


# The last-resort path: TheDiscDB's item title contains the searched text, case-insensitively
# (verified against the live API 2026-12-20). A common word matches many items, so the cap keeps
# the answer small and the trust gate decides which of the hits, if any, is ours.
_TITLE_QUERY = (
    "query($t: String!) { mediaItems(where: { title: { contains: $t } }, first: 10) { nodes {"
    + _ITEM_FIELDS + " } } }"
)


# -- the data shapes, mirroring the GraphQL response --------------------------------------


@dataclass(frozen=True)
class DiscDbTitle:
    """One title row on one TheDiscDB disc — the per-title identity TheDiscDB is valued for.

    `duration_seconds` is parsed from the API's clock string at mapping time, so pairing compares
    numbers; `size_bytes` is the exact ripped size the catalog recorded. `item_type` is the API's
    raw label ("movie", "episode", "deletedscene", ...); interpreting it is the classifier's job.
    """

    index: int
    source_file: str
    segment_map: str
    duration_seconds: Optional[int]
    size_bytes: Optional[int]
    item_type: str
    description: str
    season: Optional[int]
    episode: Optional[int]


@dataclass(frozen=True)
class DiscDbDisc:
    """One disc of a TheDiscDB release, with the title rows recorded on it."""

    name: str
    format: str
    content_hash: str
    titles: Tuple[DiscDbTitle, ...]


@dataclass(frozen=True)
class DiscDbRelease:
    """One release of a TheDiscDB item (a regional edition, a box set, ...)."""

    title: str
    slug: str
    year: Optional[int]
    discs: Tuple[DiscDbDisc, ...]


@dataclass(frozen=True)
class DiscDbItem:
    """One TheDiscDB media item: a film or a series, with its releases and external ids."""

    title: str
    year: Optional[int]
    item_type: str
    tmdb_id: str
    imdb_id: str
    tvdb_id: str
    releases: Tuple[DiscDbRelease, ...]


@dataclass(frozen=True)
class DiscDbHit:
    """One TheDiscDB disc that could be ours, from one lookup path."""

    item: DiscDbItem
    release: DiscDbRelease
    disc: DiscDbDisc
    found_by: str


@dataclass(frozen=True)
class TitlePairing:
    """One of our titles paired to a TheDiscDB title row, and the evidence that paired it."""

    scan_local_key: str
    discdb_title: DiscDbTitle
    matched_by: str


@dataclass(frozen=True)
class TheDiscDbMatch:
    """One trusted candidate: a TheDiscDB disc with our titles paired to its title rows.

    `found_by` is FOUND_BY_FINGERPRINT, FOUND_BY_TITLE_SIZES or FOUND_BY_TITLE; `exact_size_hits`
    counts the titles that paired on exact byte size; `paired_bytes` is the bytes of our titles the
    pairings carry — the weight the size-hit gate and the ranking compare. Candidates are ranked
    by evidence strength, not selected here.
    """

    item: DiscDbItem
    release: DiscDbRelease
    disc: DiscDbDisc
    found_by: str
    pairings: Tuple[TitlePairing, ...]
    exact_size_hits: int
    paired_bytes: int


# -- the client ------------------------------------------------------------------------------


class TheDiscDbCatalog:
    """TheDiscDB disc records: look a disc up by fingerprint, title sizes or title, pair titles to it.

    `cache` stores fetched items (CACHE_TTL_DAYS); `client` exists for tests, which inject an
    httpx.Client with a mock transport. Production leaves it None and a plain client is built.
    """

    def __init__(
        self,
        cache: Optional[FileCache] = None,
        *,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self._cache = cache
        self._owns_client = client is None
        self._client = client if client is not None else httpx.Client(
            timeout=_REQUEST_TIMEOUT_SECONDS,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
        )
        if cache is not None:
            cache.ensure_version(CACHE_NAMESPACE, _cache_version())

    def close(self) -> None:
        """Close the HTTP client when this instance created it; an injected client stays open."""
        if self._owns_client:
            self._client.close()

    def lookup(
        self,
        disc: DiscFacts,
        *,
        fingerprint: Optional[DiscFingerprint] = None,
        title_query: Optional[str] = None,
    ) -> Tuple[TheDiscDbMatch, ...]:
        """Trusted candidates for this disc, ranked best-first; empty when TheDiscDB has nothing.

        The fingerprint path runs first (new hash, then the DVD legacy hash only if the new one
        found nothing); the title-size probe is the fallback when the disc cannot be read or is
        unknown; a title search — `title_query` when the caller has a typed film title, else the
        disc's derived one — is the last resort: its raw form goes first when it carries
        punctuation, then the cleaned attempts with the tail dropped word by word. Each path runs
        only while the one before it produced no trusted match, so a size hit that fails its gate
        falls through to the title search rather than ending the lookup. A size hit is trusted only
        with the pairing floor — ≥2 exact byte-size pairings, or exactly 1 on a single-title disc —
        and a title hit only with ≥2 pairings on any evidence, or 1 on a single-title disc; either
        hit's pairings must carry at least MIN_PAIRED_BYTE_SHARE of the disc's bytes, so the
        clutter a studio's discs share cannot carry a match (docs/auto-naming-plan.md). Raises
        CatalogUnavailable when the service could not be reached — never reported as a miss.
        """
        matches = self._fingerprint_matches(disc, fingerprint)
        if not matches:
            probe = title_size_probe(disc.titles)
            if probe:
                matches = self._ranked_matches(disc, self.find_by_title_sizes(probe))
        if not matches:
            for attempt in _title_attempts(title_query or derive_query(disc)):
                matches = self._ranked_matches(disc, self.find_by_title(attempt))
                if matches:
                    break
        return tuple(matches)

    def _fingerprint_matches(
        self, disc: DiscFacts, fingerprint: Optional[DiscFingerprint]
    ) -> List[TheDiscDbMatch]:
        """The fingerprint path's ranked matches: the new hash first, the DVD legacy hash only if
        the new one found nothing. Fingerprint hits need no gate — the hash is the evidence."""
        if fingerprint is None:
            return []
        for content_hash in (fingerprint.content_hash, fingerprint.legacy_hash):
            if not content_hash:
                continue
            hits = self.find_by_fingerprint(content_hash)
            if hits:
                return self._ranked_matches(disc, hits)
        return []

    def _ranked_matches(self, disc: DiscFacts, hits: Sequence[DiscDbHit]) -> List[TheDiscDbMatch]:
        """One path's hits as gated, ranked matches: pair the titles, drop the untrusted, best-first.

        Each pairing's weight is our title's recorded size; the sum is the share the trust gates
        measure the hit against.
        """
        sizes = {title.scan_local_key: title.size_bytes or 0 for title in disc.titles}
        total_bytes = sum(sizes.values())
        title_count = len(disc.titles)
        matches: List[TheDiscDbMatch] = []
        for hit in hits:
            pairings = pair_titles(disc.titles, hit.disc.titles)
            exact = sum(1 for pairing in pairings if pairing.matched_by == PAIRED_BY_SIZE)
            paired_bytes = sum(sizes.get(pairing.scan_local_key, 0) for pairing in pairings)
            trusted = True
            if hit.found_by == FOUND_BY_TITLE_SIZES:
                trusted = _trusted_size_hit(exact, paired_bytes, total_bytes, title_count)
            elif hit.found_by == FOUND_BY_TITLE:
                trusted = _trusted_title_hit(len(pairings), paired_bytes, total_bytes, title_count)
            if not trusted:
                continue
            matches.append(
                TheDiscDbMatch(
                    item=hit.item,
                    release=hit.release,
                    disc=hit.disc,
                    found_by=hit.found_by,
                    pairings=pairings,
                    exact_size_hits=exact,
                    paired_bytes=paired_bytes,
                )
            )
        matches.sort(key=_match_rank, reverse=True)
        return matches

    def find_by_fingerprint(self, content_hash: str) -> Tuple[DiscDbHit, ...]:
        """Discs whose recorded contentHash equals `content_hash`, confirmed per disc.

        The query filters server-side, but each returned disc's hash is compared back to ours
        (case-insensitively) before the disc is offered, because an item may carry discs we did
        not ask about. Empty when nothing matches.
        """
        wanted = content_hash.strip().upper()
        items = self._cached_items(
            "hash|" + wanted,
            lambda: tuple(_item_from_node(node) for node in self._post(_HASH_QUERY, {"h": wanted})),
        )
        hits: List[DiscDbHit] = []
        for item in items:
            for release in item.releases:
                for disc in release.discs:
                    if disc.content_hash.strip().upper() == wanted:
                        hits.append(DiscDbHit(item=item, release=release, disc=disc, found_by=FOUND_BY_FINGERPRINT))
        return tuple(hits)

    def find_by_title_sizes(self, sizes: Sequence[int]) -> Tuple[DiscDbHit, ...]:
        """Every disc of every item carrying a title of one of these byte sizes.

        The probe matches an item, not a disc: which disc of the item is ours is decided later by
        pairing and the trust gate, so all of the item's discs are offered. Empty when nothing
        matches; `sizes` must be non-empty.
        """
        if not sizes:
            return ()
        joined = ",".join(str(size) for size in sizes)
        items = self._cached_items(
            "sizes|" + joined,
            lambda: tuple(
                _item_from_node(node)
                for node in self._post(_size_query(len(sizes)), _size_variables(sizes))
            ),
        )
        hits: List[DiscDbHit] = []
        for item in items:
            for release in item.releases:
                for disc in release.discs:
                    hits.append(DiscDbHit(item=item, release=release, disc=disc, found_by=FOUND_BY_TITLE_SIZES))
        return tuple(hits)

    def find_by_title(self, title: str) -> Tuple[DiscDbHit, ...]:
        """Every disc of every item whose title contains `title`, case-insensitively.

        The last-resort path: it finds by name alone, so pairing and the trust gate decide which
        of the hits, if any, is ours. Like the size probe it matches an item, not a disc — all of
        the item's discs are offered. Empty when nothing matches; a blank `title` queries nothing.
        """
        wanted = title.strip()
        if not wanted:
            return ()
        items = self._cached_items(
            "title|" + wanted.casefold(),
            lambda: tuple(_item_from_node(node) for node in self._post(_TITLE_QUERY, {"t": wanted})),
        )
        hits: List[DiscDbHit] = []
        for item in items:
            for release in item.releases:
                for disc in release.discs:
                    hits.append(DiscDbHit(item=item, release=release, disc=disc, found_by=FOUND_BY_TITLE))
        return tuple(hits)

    def _post(self, query: str, variables: Dict[str, Any]) -> List[Dict[str, Any]]:
        """POST one GraphQL query and return its mediaItems nodes.

        Raises CatalogUnavailable when the service could not be reached or answered with an error;
        an empty list means the query succeeded and matched nothing — a miss is data, not failure.
        """
        try:
            response = self._client.post(_GRAPHQL_URL, json={"query": query, "variables": variables})
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else "?"
            raise CatalogUnavailable("TheDiscDB returned HTTP {} for a catalog query".format(status)) from exc
        except httpx.RequestError as exc:
            raise CatalogUnavailable(
                "TheDiscDB query failed: {}: {}".format(type(exc).__name__, exc)
            ) from exc
        except ValueError as exc:
            raise CatalogUnavailable("TheDiscDB answered with something that is not JSON") from exc
        if not isinstance(payload, dict):
            raise CatalogUnavailable("TheDiscDB answered with an unexpected payload")
        errors = payload.get("errors")
        if errors:
            first = errors[0]
            message = first.get("message", "unknown error") if isinstance(first, dict) else str(first)
            raise CatalogUnavailable("TheDiscDB query error: {}".format(message))
        data = payload.get("data")
        if not isinstance(data, dict):
            return []
        items = data.get("mediaItems")
        if isinstance(items, dict):
            nodes = items.get("nodes")
        else:
            nodes = items
        if not isinstance(nodes, list):
            return []
        return [node for node in nodes if isinstance(node, dict)]

    def _cached_items(
        self, key: str, fetch: Callable[[], Tuple[DiscDbItem, ...]]
    ) -> Tuple[DiscDbItem, ...]:
        """Mapped items for one query key, from cache when possible."""
        if self._cache is None:
            return fetch()
        cache_key = self._cache.hash_key(key)
        stored = self._cache.get(CACHE_NAMESPACE, cache_key, CACHE_TTL_DAYS)
        if stored is not None:
            try:
                return tuple(_item_from_dict(entry) for entry in stored["items"])
            except (KeyError, TypeError, ValueError):
                log.debug("TheDiscDB cache entry for %s is corrupt", key)
        items = fetch()
        self._cache.set(
            CACHE_NAMESPACE,
            cache_key,
            {"items": [dataclasses.asdict(item) for item in items]},
        )
        return items


def _cache_version() -> str:
    """DiscPilot's serialization shape for TheDiscDB items; a change invalidates the cache."""
    return "discpilot-thediscdb-shape-v1"


def _size_variables(sizes: Sequence[int]) -> Dict[str, int]:
    return {"s{:d}".format(i): size for i, size in enumerate(sizes)}


def _match_rank(match: TheDiscDbMatch) -> Tuple[bool, int, int, int]:
    """Evidence strength for ranking: fingerprint beats size- or title-found, then the pairings'
    share of the disc's bytes, then more exact hits, then more pairings."""
    return (
        match.found_by == FOUND_BY_FINGERPRINT,
        match.paired_bytes,
        match.exact_size_hits,
        len(match.pairings),
    )


def _title_attempts(query: str) -> Tuple[str, ...]:
    """The title-search queries for `query`: its raw form first when it carries punctuation,
    then the cleaned attempts with the tail dropped word by word.

    TheDiscDB's contains filter matches an item's title as one contiguous, case-insensitive
    substring, so a query carrying a title's own punctuation finds that item — an item titled
    "Test Movie: Special Edition" answers to the raw query whose words run together past the
    item's colon that the cleaned form cannot. The cleaned attempts follow for items whose titles
    stop short of the punctuation or spell it differently. A query already clean — or one that is
    nothing but punctuation, which yields no attempts at all — is unchanged.
    """
    cleaned = search_attempts(query)
    raw = query.strip()
    if cleaned and raw and raw != cleaned[0]:
        return (raw,) + cleaned
    return cleaned


def _trusted_size_hit(exact_hits: int, paired_bytes: int, total_bytes: int, title_count: int) -> bool:
    """A size-only hit needs the pairing floor — ≥2 exact byte-size pairings, or 1 on a
    single-title disc — and the pairings must carry a real share of the disc's bytes.

    The share is what a clutter-sized hit fails: a probe size shared with unrelated discs pairs
    only the disc's small extras, whose bytes are a rounding error against the feature.
    """
    if not (exact_hits >= 2 or (exact_hits == 1 and title_count == 1)):
        return False
    return _carries_a_real_share(paired_bytes, total_bytes)


def _trusted_title_hit(pairing_count: int, paired_bytes: int, total_bytes: int, title_count: int) -> bool:
    """A title-found hit needs ≥2 pairings — on any evidence — or 1 on a single-title disc, and
    the pairings must carry a real share of the disc's bytes.

    Exact byte size cannot be required: a re-rip's titles differ in size from the disc TheDiscDB
    recorded, and duration+playlist pairing is what carries it. But the title search matches on the
    work's name alone, and a studio's warning screens are byte-identical across its discs — pairings
    of nothing but that clutter pass the counting floor and crown the wrong disc.
    """
    if not (pairing_count >= 2 or (pairing_count == 1 and title_count == 1)):
        return False
    return _carries_a_real_share(paired_bytes, total_bytes)


def _carries_a_real_share(paired_bytes: int, total_bytes: int) -> bool:
    """Whether the pairings carry at least MIN_PAIRED_BYTE_SHARE of the disc's bytes; with no
    recorded sizes at all there is no share to measure, and the pairing floor alone decides."""
    if total_bytes <= 0:
        return True
    return paired_bytes >= MIN_PAIRED_BYTE_SHARE * total_bytes


def title_size_probe(titles: Sequence[TitleFacts]) -> Tuple[int, ...]:
    """The biggest title sizes over MIN_PROBE_BYTES, largest first, up to MAX_PROBE_TITLES.

    These come from the scan, so the size path works even when the disc cannot be read as a
    filesystem and no fingerprint exists.
    """
    sizes = sorted((title.size_bytes for title in titles if title.size_bytes), reverse=True)
    return tuple(size for size in sizes if size > MIN_PROBE_BYTES)[:MAX_PROBE_TITLES]


def pair_titles(
    titles: Sequence[TitleFacts], discdb_titles: Sequence[DiscDbTitle]
) -> Tuple[TitlePairing, ...]:
    """Pair our scanned titles to one disc's TheDiscDB title rows.

    Exact byte size first, strongest evidence; then duration within ±1s plus a matching sourceFile
    or segmentMap. Each TheDiscDB row pairs to at most one of our titles (first unused wins, in
    scan order), so duplicate sizes cannot double-book. Titles that pair on nothing are absent
    from the result — unknown, not forced.
    """
    pairings: List[TitlePairing] = []
    paired_keys: Set[str] = set()
    used_rows: Set[int] = set()
    by_size: Dict[int, List[int]] = {}
    for index, row in enumerate(discdb_titles):
        if row.size_bytes is not None:
            by_size.setdefault(row.size_bytes, []).append(index)

    for title in titles:
        if title.size_bytes is None:
            continue
        for index in by_size.get(title.size_bytes, ()):
            if index not in used_rows:
                used_rows.add(index)
                paired_keys.add(title.scan_local_key)
                pairings.append(
                    TitlePairing(
                        scan_local_key=title.scan_local_key,
                        discdb_title=discdb_titles[index],
                        matched_by=PAIRED_BY_SIZE,
                    )
                )
                break

    for title in titles:
        if title.scan_local_key in paired_keys:
            continue
        for index, row in enumerate(discdb_titles):
            if index in used_rows:
                continue
            if not _durations_compatible(title.duration_seconds, row.duration_seconds):
                continue
            if _playlists_match(title, row):
                used_rows.add(index)
                paired_keys.add(title.scan_local_key)
                pairings.append(
                    TitlePairing(
                        scan_local_key=title.scan_local_key,
                        discdb_title=row,
                        matched_by=PAIRED_BY_DURATION_PLAYLIST,
                    )
                )
                break

    return tuple(pairings)


def _durations_compatible(ours: Optional[int], theirs: Optional[int]) -> bool:
    """Within ±1s when both are known; both unknown still allows the playlist evidence to carry."""
    if ours is None or theirs is None:
        return ours is None and theirs is None
    return abs(ours - theirs) <= DURATION_TOLERANCE_SECONDS


def _playlists_match(title: TitleFacts, row: DiscDbTitle) -> bool:
    """sourceFile or segmentMap equality; empty values never match, or everything would pair.

    The source file is compared after dropping any parenthetical annotation MakeMKV or the scan
    may carry ("00800.m2ts (main feature)" -> "00800.m2ts"); the segment map ignores spaces.
    """
    source = (title.source_file or "").split("(")[0].strip().casefold()
    if source and source == (row.source_file or "").strip().casefold():
        return True
    segment = (title.segment_map or "").replace(" ", "")
    return bool(segment) and segment == (row.segment_map or "").replace(" ", "")


# -- GraphQL nodes to DiscPilot's frozen models ------------------------------------------------


def _item_from_node(node: Dict[str, Any]) -> DiscDbItem:
    external = node.get("externalids")
    external = external if isinstance(external, dict) else {}
    return DiscDbItem(
        title=str(node.get("title") or ""),
        year=_optional_int(node.get("year")),
        item_type=str(node.get("type") or ""),
        tmdb_id=str(external.get("tmdb") or ""),
        imdb_id=str(external.get("imdb") or ""),
        tvdb_id=str(external.get("tvdb") or ""),
        releases=tuple(_release_from_node(release) for release in _node_list(node.get("releases"))),
    )


def _release_from_node(node: Dict[str, Any]) -> DiscDbRelease:
    return DiscDbRelease(
        title=str(node.get("title") or ""),
        slug=str(node.get("slug") or ""),
        year=_optional_int(node.get("year")),
        discs=tuple(_disc_from_node(disc) for disc in _node_list(node.get("discs"))),
    )


def _disc_from_node(node: Dict[str, Any]) -> DiscDbDisc:
    return DiscDbDisc(
        name=str(node.get("name") or ""),
        format=str(node.get("format") or ""),
        content_hash=str(node.get("contentHash") or ""),
        titles=tuple(_title_from_node(title) for title in _node_list(node.get("titles"))),
    )


def _title_from_node(node: Dict[str, Any]) -> DiscDbTitle:
    return DiscDbTitle(
        index=_optional_int(node.get("index")) or 0,
        source_file=str(node.get("sourceFile") or ""),
        segment_map=str(node.get("segmentMap") or ""),
        # TheDiscDB reports durations as clock strings; parse once here so pairing compares numbers.
        duration_seconds=parse_duration_seconds(node.get("duration")),
        size_bytes=_optional_int(node.get("size")),
        item_type=str(node.get("itemType") or ""),
        description=str(node.get("description") or ""),
        season=_optional_int(node.get("season")),
        episode=_optional_int(node.get("episode")),
    )


def _node_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _optional_int(value: Any) -> Optional[int]:
    """Int from the API's numbers, numeric strings, or None; anything else is unknown."""
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


# -- cache serialization ------------------------------------------------------------------------


def _item_from_dict(data: Dict[str, Any]) -> DiscDbItem:
    return DiscDbItem(
        title=data["title"],
        year=data.get("year"),
        item_type=data["item_type"],
        tmdb_id=data["tmdb_id"],
        imdb_id=data["imdb_id"],
        tvdb_id=data["tvdb_id"],
        releases=tuple(_release_from_dict(item) for item in data.get("releases", ())),
    )


def _release_from_dict(data: Dict[str, Any]) -> DiscDbRelease:
    return DiscDbRelease(
        title=data["title"],
        slug=data["slug"],
        year=data.get("year"),
        discs=tuple(_disc_from_dict(item) for item in data.get("discs", ())),
    )


def _disc_from_dict(data: Dict[str, Any]) -> DiscDbDisc:
    return DiscDbDisc(
        name=data["name"],
        format=data["format"],
        content_hash=data["content_hash"],
        titles=tuple(_title_from_dict(item) for item in data.get("titles", ())),
    )


def _title_from_dict(data: Dict[str, Any]) -> DiscDbTitle:
    return DiscDbTitle(
        index=data["index"],
        source_file=data["source_file"],
        segment_map=data["segment_map"],
        duration_seconds=data.get("duration_seconds"),
        size_bytes=data.get("size_bytes"),
        item_type=data["item_type"],
        description=data["description"],
        season=data.get("season"),
        episode=data.get("episode"),
    )