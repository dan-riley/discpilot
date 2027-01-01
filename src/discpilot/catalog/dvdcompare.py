"""DVDCompare through dvdcompare-scraper, behind DiscPilot's own interface.

The library is async; DiscPilot's worker is a synchronous QThread, so each lookup runs its own
asyncio.run() in the calling thread — no event loop lives in the Qt app. Requests are paced at
least MIN_INTERVAL_SECONDS apart process-wide (dvdcompare.net asks for 3+ seconds between requests,
see THIRD_PARTY_NOTICES.md), and fetched film pages are cached for FILM_CACHE_TTL_DAYS.

The library is a runtime dependency, not vendored source: its parser owns dvdcompare.net's HTML
quirks and its box-set pointer resolution owns the placeholder-disc logic. Selection stays on
DiscPilot's side — the library's find_film ranking is deliberately not used, because choosing
between candidate film pages is a decision the review UI gets to see (docs/naming-integration.md).
"""

import asyncio
import dataclasses
import logging
import re
import threading
import time
from importlib.metadata import PackageNotFoundError, version as _package_version
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

import httpx

from dvdcompare import models as _library_models
from dvdcompare import scraper as _library

from .base import (
    CatalogMiss,
    CatalogUnavailable,
    Disc,
    Feature,
    FilmComparison,
    Release,
    SearchResult,
)
from .cache import FileCache

log = logging.getLogger(__name__)

# DVDCompare film pages are stable content; 30 days matches the plan's TTL for this source.
FILM_CACHE_NAMESPACE = "dvdcompare"
FILM_CACHE_TTL_DAYS = 30.0
# THIRD_PARTY_NOTICES.md asks for 3+ seconds between requests to dvdcompare.net.
MIN_INTERVAL_SECONDS = 3.0

_request_lock = threading.Lock()
_last_request_at: Optional[float] = None

T = TypeVar("T")


class DvdCompareCatalog:
    """DVDCompare film pages: search for candidates, fetch one comparison by film id."""

    def __init__(
        self,
        cache: Optional[FileCache] = None,
        *,
        client_factory: Optional[Callable[[], httpx.AsyncClient]] = None,
        min_interval_seconds: float = MIN_INTERVAL_SECONDS,
    ) -> None:
        """`cache` stores fetched film pages; `client_factory` exists for tests, which inject an
        httpx client with a mock transport. Production leaves it None and the library manages its
        own client per call."""
        self._cache = cache
        self._client_factory = client_factory
        self._min_interval = min_interval_seconds
        if cache is not None:
            cache.ensure_version(FILM_CACHE_NAMESPACE, _cache_version())

    def search(self, query: str) -> Tuple[SearchResult, ...]:
        """Candidate film pages for a title; empty when DVDCompare has nothing.

        Raises CatalogUnavailable when the site could not be reached or answered with an error.
        """

        def _fetch() -> Tuple[SearchResult, ...]:
            try:
                results = self._run_async(_library.search, query)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code if exc.response is not None else "?"
                raise CatalogUnavailable(
                    "dvdcompare returned HTTP {} for search {!r}".format(status, query)
                ) from exc
            except httpx.RequestError as exc:
                raise CatalogUnavailable(
                    "dvdcompare search failed for {!r}: {}: {}".format(query, type(exc).__name__, exc)
                ) from exc
            return tuple(_map_search_result(result) for result in results)

        return _run_paced(_fetch, self._min_interval)

    def get_film(self, film_id: int, *, resolve_pointers: bool = True) -> FilmComparison:
        """One film's full comparison, from cache when possible.

        `resolve_pointers` follows box-set placeholder discs ("DISCS ONE - FOUR: Season 1") to the
        film page that actually holds the discs; those follow-up fetches happen inside this one
        paced call and are not individually spaced. Raises CatalogMiss when DVDCompare has no
        page for the id, CatalogUnavailable when it could not be reached.
        """
        cached = self._cached_film(film_id)
        if cached is not None:
            log.debug("dvdcompare cache hit for film %d", film_id)
            return cached

        def _fetch() -> FilmComparison:
            try:
                film = self._run_async(_library.get_film, film_id, resolve_pointers=resolve_pointers)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status == 404:
                    raise CatalogMiss("dvdcompare has no film page {}".format(film_id)) from exc
                raise CatalogUnavailable(
                    "dvdcompare returned HTTP {} fetching film {}".format(status, film_id)
                ) from exc
            except httpx.RequestError as exc:
                raise CatalogUnavailable(
                    "dvdcompare fetch failed for film {}: {}: {}".format(film_id, type(exc).__name__, exc)
                ) from exc
            return _map_film(film)

        film = _run_paced(_fetch, self._min_interval)
        self._store_film(film_id, film)
        return film

    def cached_film(self, film_id: int) -> Optional[FilmComparison]:
        """The cached page for this id, or None when the cache does not hold it — a pure local
        peek that never touches the network. Callers decide from it whether working against the
        page would be wire-free before committing to it."""
        return self._cached_film(film_id)

    def _run_async(self, library_call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run one async library call in its own event loop.

        With a client factory (tests), the client is created inside the loop and closed after;
        without one, the library creates and owns its client per call.
        """

        async def _call() -> Any:
            if self._client_factory is None:
                return await library_call(*args, **kwargs)
            client = self._client_factory()
            try:
                return await library_call(*args, client=client, **kwargs)
            finally:
                await client.aclose()

        return asyncio.run(_call())

    def _film_key(self, film_id: int) -> str:
        return FileCache.hash_key("film|{:d}".format(film_id))

    def _cached_film(self, film_id: int) -> Optional[FilmComparison]:
        if self._cache is None:
            return None
        data = self._cache.get(FILM_CACHE_NAMESPACE, self._film_key(film_id), FILM_CACHE_TTL_DAYS)
        if data is None:
            return None
        try:
            return _film_from_dict(data)
        except (KeyError, TypeError, ValueError):
            log.debug("dvdcompare cache entry for film %d is corrupt", film_id)
            return None

    def _store_film(self, film_id: int, film: FilmComparison) -> None:
        if self._cache is not None:
            self._cache.set(FILM_CACHE_NAMESPACE, self._film_key(film_id), dataclasses.asdict(film))


def _run_paced(operation: Callable[[], T], min_interval: float) -> T:
    """Run one network operation, at least `min_interval` after the previous one finished.

    The lock is held for the whole operation, so concurrent callers serialize instead of bursting
    dvdcompare.net.
    """
    global _last_request_at
    with _request_lock:
        if _last_request_at is not None:
            wait = min_interval - (time.monotonic() - _last_request_at)
            if wait > 0:
                log.debug("dvdcompare pacing: waiting %.1fs", wait)
                time.sleep(wait)
        try:
            return operation()
        finally:
            _last_request_at = time.monotonic()


def _cache_version() -> str:
    """Library version plus DiscPilot's mapping, so either changing invalidates: a cached entry
    is what the mapper produced, and a mapping change makes older entries stale."""
    try:
        library_version = _package_version("dvdcompare-scraper")
    except PackageNotFoundError:
        library_version = "unknown"
    return "dvdcompare-scraper {}|shape-v5".format(library_version)


# -- library models to DiscPilot's frozen copies ---------------------------------------------

# dvdcompare.net's HTML leaves irregular runs of spaces and tabs in the titles and names the
# parser extracts, and its pages send replacement-character bytes where punctuation belonged;
# every text field is repaired and collapsed through here on the way in, and again when a
# cached page is read back, so old cache entries clean up without a namespace bump.
_WHITESPACE_RE = re.compile(r"\s+")

# The pages declare iso-8859-1 but carry EF BF BD — the UTF-8 encoding of U+FFFD — wherever an
# apostrophe, dash or quote belonged; decoded as latin-1 the run reads "ï¿½" and the original
# character is unrecoverable. A bare U+FFFD is matched too, for a page decoded as UTF-8.
_MOJIBAKE_RUN_RE = re.compile("(?:%s|%s)+" % (chr(0xEF) + chr(0xBF) + chr(0xBD), chr(0xFFFD)))


def _repair_mojibake(text: str) -> str:
    """Replace each run by what its surroundings suggest it was: an ASCII apostrophe between
    two letters (a possessive), a hyphen between two words, a space at a word edge, and
    nothing when the run sits flush against punctuation or the ends of the string."""

    def _replacement(match: re.Match) -> str:
        before = text[match.start() - 1] if match.start() else ""
        after = text[match.end()] if match.end() < len(text) else ""
        if before.isalpha() and after.isalpha():
            return "'"
        if before.isspace() and after.isspace():
            return "-"
        if before.isspace() or after.isspace():
            return " "
        return ""

    return _MOJIBAKE_RUN_RE.sub(_replacement, text)


def _clean(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    return _WHITESPACE_RE.sub(" ", _repair_mojibake(text)).strip()


def _map_search_result(result: _library_models.SearchResult) -> SearchResult:
    return SearchResult(
        title=_clean(result.title) or "",
        url=result.url,
        film_id=result.film_id,
        year=result.year,
        disc_format=_clean(result.disc_format),
    )


# A feature_type like "(16 images)" is the only place an image-only listing carries its count;
# the number stands in for the chapters the disc's own title will carry.
_IMAGE_COUNT_RE = re.compile(r"\((\d+)\s+images?\)", re.IGNORECASE)


def _image_count(feature_type: Optional[str]) -> Optional[int]:
    match = _IMAGE_COUNT_RE.search(feature_type or "")
    return int(match.group(1)) if match else None


# A parenthetical naming an audio commentary — "(with optional commentary by …)", "(with optional
# Crowe commentary)", "(with commentary by director … on 10 scenes)" — is an audio fact about the
# feature, not part of its name: the pages run the note in the title or append it to the feature_type
# text, naming wants the bare name, and the commentary↔track matching reads the note. The word must
# sit inside the parentheses, so a parenthetical about something else — "(on both Theatrical and
# Alternate Ending Versions)" — stays where it is.
_COMMENTARY_NOTE_RE = re.compile(r"\s*\(([^()]*\bcommentary\b[^()]*)\)", re.IGNORECASE)

# The statement also runs free, with no parentheses to cage it: the name comes first, then the
# statement it carries — "storyboards with optional audio commentary by director …", "Deleted
# scenes with director's optional audio commentary". The statement starts at its "with" lead-in
# and runs to the text's end. A title that IS the statement — "Commentary by …", or a "with" that
# follows the word, "Commentary with director … and cast" — carries no free statement and stands
# whole, its name and all.
_FREE_COMMENTARY_RE = re.compile(r"(.+?)\s+(with\b.*\bcommentary\b.*)$", re.IGNORECASE)


def _strip_commentary_note(text: str) -> Tuple[str, Optional[str]]:
    """The text without its commentary note — a parenthetical, or the free statement the text
    carries after its name — and the first note's text."""
    note_match = _COMMENTARY_NOTE_RE.search(text)
    if note_match is not None:
        return _COMMENTARY_NOTE_RE.sub("", text).strip(), _clean(note_match.group(1))
    free_match = _FREE_COMMENTARY_RE.search(text)
    if free_match is not None:
        return free_match.group(1).strip(), _clean(free_match.group(2))
    return text, None


# The phrasing a commentary stands in as DiscPilot states it: the leading fillers — "Audio",
# "with optional" — say nothing the word "commentary" does not, so they go and the phrase starts
# "Commentary …". A run that does not lead straight into the word ("with optional Mercer
# commentary") loses its fillers and stands as the rest reads; a disc feature's own title is never
# restated — only commentary text is.
_COMMENTARY_FILLER_RE = re.compile(r"^(?:(?:audio|with|optional)\s+)+", re.IGNORECASE)
_COMMENTARY_LEAD_RE = re.compile(r"^commentary\b", re.IGNORECASE)


def _normalize_commentary(text: Optional[str]) -> Optional[str]:
    """The commentary phrasing with its leading fillers gone: "Audio commentary by X" and
    "with optional commentary by X" both state as "Commentary by X". Idempotent."""
    if text is None:
        return None
    stripped = _COMMENTARY_FILLER_RE.sub("", text).strip()
    return _COMMENTARY_LEAD_RE.sub("Commentary", stripped, count=1)


def _stated_commentary_entry(feature: Feature) -> Feature:
    """A standalone commentary entry with its title in DiscPilot's phrasing."""
    title = _normalize_commentary(feature.title)
    if not title or title == feature.title:
        return feature
    return dataclasses.replace(feature, title=title)


def _map_feature(feature: _library_models.Feature, parent_title: Optional[str] = None) -> Feature:
    title, title_note = _strip_commentary_note(_clean(feature.title) or "")
    feature_type, type_note = _strip_commentary_note(_clean(feature.feature_type) or "")
    note = _normalize_commentary(title_note or type_note)
    return Feature(
        title=title,
        runtime_seconds=feature.runtime_seconds,
        runtime_parts_seconds=tuple(feature.runtime_parts_seconds),
        feature_type=feature_type or None,
        image_count=_image_count(feature_type),
        year=feature.year,
        technical_notes=_clean(feature.technical_notes),
        is_play_all=feature.is_play_all,
        # A child carries the heading it is listed under, timed or not: the heading is the only
        # thing telling a bare piece ("Deleted scene #1") which group it belongs to.
        parent_title=parent_title,
        commentary=note,
        children=tuple(_map_feature(child, title) for child in feature.children),
        pointer_fid=feature.pointer_fid,
        pointer_url=feature.pointer_url,
    )


def _map_disc(disc: _library_models.Disc) -> Disc:
    return Disc(
        number=disc.number,
        format=_clean(disc.format) or "",
        is_film=disc.is_film,
        title=_clean(disc.title) or "",
        features=tuple(_map_feature(feature) for feature in disc.features),
        commentaries=tuple(_stated_commentary_entry(_map_feature(feature)) for feature in disc.commentaries),
        pointer_fid=disc.pointer_fid,
        pointer_url=disc.pointer_url,
    )


def _clean_multiline(text: str) -> str:
    """`_clean` per line: a section's text is line-structured (a soundtrack list can carry cut
    headings), so the collapse repairs mojibake without flattening the line breaks away."""
    return "\n".join(_repair_mojibake(line) for line in text.split("\n"))


# The page's CUTS section states each cut's runtime where the disc's own entry names the cut and
# lists no runtime — "The Film - Director's Cut" against "the director's cut (113:21)". The join
# reads a cut's name and a feature's title down to their content words — articles, the cut family
# (the section says "cut" where the disc entry says "version"), resolution notes, and joining
# words gone — and fills a runtime only when exactly one cut and one feature name each other. A
# release stating the same cut twice (a 4K and an HD transfer of one cut), or a cut the disc
# carries as parts however the discs spread them, leaves the runtime where the page left it:
# unstated — a part entry is a portion of the cut, and the section's runtime is the whole.
_CUT_JOIN_STOPWORDS = frozenset({
    "the", "a", "an", "of", "and", "cut", "cuts", "version", "versions", "edition", "editions",
    "in", "4k", "hd", "uhd", "2160p", "1080p", "720p",
})

# A title saying "part" names one portion of a cut, never the whole: "The Film - Extended Version
# Part 1" against the section's "extended cut (228:17)" must not take the sum.
_PART_INDICATOR_RE = re.compile(r"\bpart\b", re.IGNORECASE)


def _cut_content_tokens(text: str) -> frozenset:
    """The content words of a cut name or a feature title: cleaned, case folded, apostrophes
    unified (the page's two sections can spell one differently), punctuation split, the join's
    stopwords gone."""
    cleaned = (_clean(text) or "").casefold().replace("\u2019", "'")
    return frozenset(
        token for token in re.findall(r"[a-z0-9']+", cleaned) if token not in _CUT_JOIN_STOPWORDS
    )


def _stated_cut_runtimes(cuts: Sequence[_library_models.Cut]) -> Dict[frozenset, int]:
    """{content tokens: stated runtime} for the cuts that state one uniquely: a cut name that
    reduces to nothing, or two cuts reducing to the same tokens, state no usable runtime."""
    tokens_by_cut = [_cut_content_tokens(cut.name) for cut in cuts]
    counts: Dict[frozenset, int] = {}
    for tokens in tokens_by_cut:
        if tokens:
            counts[tokens] = counts.get(tokens, 0) + 1
    return {
        tokens: cut.runtime_seconds
        for tokens, cut in zip(tokens_by_cut, cuts)
        if tokens and counts[tokens] == 1
    }


def _stated_cut_matches(features: Tuple[Feature, ...], runtimes: Dict[frozenset, int]) -> Dict[int, int]:
    """{feature index: stated runtime} for the disc entries exactly one cut and one feature name
    each other. An entry carrying a runtime, or carrying its runtime as parts, is not a candidate;
    a cut matching several entries — or an entry matching several cuts — fills nothing."""
    cuts_by_feature: Dict[int, List[frozenset]] = {}
    features_by_cut: Dict[frozenset, List[int]] = {}
    for index, feature in enumerate(features):
        if feature.runtime_seconds is not None or feature.runtime_parts_seconds:
            continue
        if _PART_INDICATOR_RE.search(feature.title):
            continue
        tokens = _cut_content_tokens(feature.title)
        for cut_tokens in runtimes:
            if cut_tokens <= tokens:
                cuts_by_feature.setdefault(index, []).append(cut_tokens)
                features_by_cut.setdefault(cut_tokens, []).append(index)
    filled: Dict[int, int] = {}
    for cut_tokens, indexes in features_by_cut.items():
        if len(indexes) != 1:
            continue
        index = indexes[0]
        if len(cuts_by_feature[index]) != 1:
            continue
        filled[index] = runtimes[cut_tokens]
    return filled


def _fill_stated_cut_runtimes(discs: Tuple[Disc, ...], cuts: Sequence[_library_models.Cut]) -> Tuple[Disc, ...]:
    """The discs with each uniquely stated cut runtime filled into the disc entry feature it
    names — the join the comment above the stopwords states."""
    runtimes = _stated_cut_runtimes(cuts)
    if not runtimes:
        return discs
    filled_discs: List[Disc] = []
    for disc in discs:
        filled = _stated_cut_matches(disc.features, runtimes)
        if not filled:
            filled_discs.append(disc)
            continue
        filled_discs.append(
            dataclasses.replace(
                disc,
                features=tuple(
                    dataclasses.replace(feature, runtime_seconds=filled[index])
                    if index in filled
                    else feature
                    for index, feature in enumerate(disc.features)
                ),
            )
        )
    return tuple(filled_discs)


def _map_release(release: _library_models.Release) -> Release:
    # The library delivers each disc's commentaries on it, and the section entries of a release
    # with several or no discs — which state no disc — on the release; the mapping restates the
    # phrasing on both. The release's stated cuts fill the runtimes their disc entries name but
    # do not state.
    stated = tuple(_stated_commentary_entry(_map_feature(feature)) for feature in release.commentaries)
    discs = _fill_stated_cut_runtimes(tuple(_map_disc(disc) for disc in release.discs), release.cuts)
    return Release(
        name=_clean(release.name) or "",
        year=release.year,
        discs=discs,
        commentaries=stated,
        sections=tuple((_clean(label) or "", _clean_multiline(text)) for label, text in release.sections.items()),
    )


def _map_film(film: _library_models.FilmComparison) -> FilmComparison:
    return FilmComparison(
        title=_clean(film.title) or "",
        year=film.year,
        format=_clean(film.format),
        director=_clean(film.director),
        imdb_url=film.imdb_url,
        imdb_id=film.imdb_id,
        film_id=film.film_id,
        releases=tuple(_map_release(release) for release in film.releases),
    )


# -- cache serialization ------------------------------------------------------------------------


def _film_from_dict(data: Dict[str, Any]) -> FilmComparison:
    return FilmComparison(
        title=_clean(data["title"]) or "",
        year=data.get("year"),
        format=_clean(data.get("format")),
        director=_clean(data.get("director")),
        imdb_url=data.get("imdb_url"),
        imdb_id=data.get("imdb_id"),
        film_id=data.get("film_id"),
        releases=tuple(_release_from_dict(item) for item in data.get("releases", ())),
    )


def _release_from_dict(data: Dict[str, Any]) -> Release:
    return Release(
        name=_clean(data["name"]) or "",
        year=data.get("year"),
        discs=tuple(_disc_from_dict(item) for item in data.get("discs", ())),
        commentaries=tuple(
            _stated_commentary_entry(_feature_from_dict(item)) for item in data.get("commentaries", ())
        ),
        sections=tuple((str(label), str(text)) for label, text in data.get("sections", ())),
    )


def _disc_from_dict(data: Dict[str, Any]) -> Disc:
    return Disc(
        number=data["number"],
        format=_clean(data.get("format")) or "",
        is_film=bool(data.get("is_film", False)),
        title=_clean(data.get("title")) or "",
        features=tuple(_feature_from_dict(item) for item in data.get("features", ())),
        commentaries=tuple(
            _stated_commentary_entry(_feature_from_dict(item)) for item in data.get("commentaries", ())
        ),
        pointer_fid=data.get("pointer_fid"),
        pointer_url=data.get("pointer_url"),
    )


def _feature_from_dict(data: Dict[str, Any], parent: Optional[Dict[str, Any]] = None) -> Feature:
    # image_count and parent_title are re-derived from the cached text and tree rather than read
    # back, so a cache entry written before the fields existed still carries them; a commentary
    # note is re-derived the same way when an entry predates the stored field, and a stored note is
    # restated in DiscPilot's phrasing on read — normalization is idempotent, so a note written
    # after it never changes a second time.
    parent_title = _clean(parent.get("title")) if parent is not None else None
    title, title_note = _strip_commentary_note(_clean(data["title"]) or "")
    feature_type, type_note = _strip_commentary_note(_clean(data.get("feature_type")) or "")
    return Feature(
        title=title,
        runtime_seconds=data.get("runtime_seconds"),
        runtime_parts_seconds=tuple(data.get("runtime_parts_seconds", ())),
        feature_type=feature_type or None,
        image_count=_image_count(feature_type),
        year=data.get("year"),
        technical_notes=_clean(data.get("technical_notes")),
        is_play_all=bool(data.get("is_play_all", False)),
        parent_title=parent_title,
        commentary=_normalize_commentary(data.get("commentary") or title_note or type_note),
        children=tuple(_feature_from_dict(item, data) for item in data.get("children", ())),
        pointer_fid=data.get("pointer_fid"),
        pointer_url=data.get("pointer_url"),
    )