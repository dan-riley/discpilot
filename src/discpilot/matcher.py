"""Matching: place a scanned disc against a catalog and pair its titles to the release's features.

The matcher is a funnel (docs/auto-naming-plan.md, Approach 3): search the disc's title for candidate
film pages, narrow them by the disc's format, choose a release and a disc, then pair each scanned title
to a catalog feature by runtime. It produces proposals, never selections — the review UI and the user
decide which match carries (docs/naming-integration.md).

DVDCompare is comprehensive but imprecise: it lists features with runtimes but not the per-title source
file or segment map a disc actually carries, so pairing here is runtime-based and says so. The
TheDiscDB fingerprint/size layer (a later step) ranks above this with exact per-title identity; until
then a DVDCompare match is evidence, not certainty, and its confidence reflects that.

The matcher codes against catalog.base.CatalogSource and imports neither classification nor naming, so
the dependency graph stays acyclic — classification and naming both consume what matching produces.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .catalog.base import (
    CatalogMiss,
    CatalogSource,
    Disc,
    Feature,
    FilmComparison,
    Release,
    SearchResult,
)
from .discinfo import DiscFacts, TitleFacts, label_key

# -- evidence sources, per docs/naming-integration.md's hierarchy -------------------------

SOURCE_DVDIGNORE = "dvdcompare"
SOURCE_THEDISCDB = "thediscdb"
SOURCE_FINGERPRINT = "fingerprint"
SOURCE_RUNTIME = "runtime"

# Disc-level confidence, for the review UI to triage what needs attention.
CONF_HIGH = "high"
CONF_MEDIUM = "medium"
CONF_LOW = "low"
CONF_NONE = "none"

# Runtime pairing thresholds. A title pairs to a feature when their runtimes are within tolerance;
# the bands set how much that pairing is worth. DVDCompare lists runtimes but not exact identity, so
# even a tight band is a runtime-only match and never rates above medium confidence.
RUNTIME_TIGHT_SECONDS = 5        # near-exact: the same encode
RUNTIME_CLOSE_SECONDS = 30       # close: the same feature, a different encode
RUNTIME_TOLERANCE_SECONDS = 120  # the outer bound of "probably the same feature"
# When the two closest features sit within this many seconds of each other, runtime cannot tell them
# apart, so the title is left unresolved rather than guessed (docs/naming-integration.md); an exact
# match with the runner-up strictly further is the one case runtime does separate.
AMBIGUITY_MARGIN_SECONDS = 5

# A candidate page that 404s is skipped, not fatal; try this many before giving up on the search.
MAX_PAGE_FETCHES = 3

# How many close features a single title lists as candidates, so an extras-heavy disc stays readable.
MAX_CANDIDATES = 4

# Release preference: an "America" regional release is the sensible default (docs/auto-naming-plan.md).
_PREFERRED_RELEASE_WORD = "america"


# -- the match types -------------------------------------------------------------------------


@dataclass(frozen=True)
class MatchCandidate:
    """One match of a title against a catalog or fingerprint.

    `source` is one of the SOURCE_* constants above and `label` names what was matched (a film page,
    a release, a catalog feature). `confidence` is 0.0-1.0 when the match is quantified and None
    when it is not. Classification carries these into TitleAssessment and the review UI shows which
    evidence carried a match.
    """

    source: str
    label: str
    confidence: Optional[float] = None


@dataclass(frozen=True)
class TitleMatch:
    """One scanned title's pairing against the chosen release's features.

    `candidates` holds every catalog feature the runtime is close enough to, best first; `selected`
    is the best one when runtime points at it clearly and None when several features are close enough
    that guessing would be dishonest. `feature` is the catalog feature `selected` names, and
    `runtime_delta` the seconds between the two runtimes.
    """

    scan_local_key: str
    candidates: Tuple[MatchCandidate, ...]
    selected: Optional[MatchCandidate]
    feature: Optional[Feature]
    runtime_delta: Optional[int]
    evidence: Tuple[str, ...]


@dataclass(frozen=True)
class DiscMatch:
    """The disc-level result: which page, release and disc, and a match per title.

    `candidates` are the format-ranked film pages the search returned; `film`/`release`/`disc` are
    the ones chosen to pair against (None when nothing could be fetched). `confidence` summarizes
    how much the whole pairing is worth, and `evidence` is the human-readable trail for the review UI.
    """

    query: str
    candidates: Tuple[SearchResult, ...]
    film: Optional[FilmComparison]
    release: Optional[Release]
    disc: Optional[Disc]
    title_matches: Tuple[TitleMatch, ...]
    confidence: str
    evidence: Tuple[str, ...]


# -- the funnel ---------------------------------------------------------------------------------


def match_disc(
    disc: DiscFacts,
    catalog: CatalogSource,
    *,
    query: Optional[str] = None,
    format_hint: Optional[str] = None,
) -> DiscMatch:
    """Place one scanned disc against a catalog and pair its titles to the best release's features.

    `query` is the film title to search; it is derived from the disc's label when not given.
    `format_hint` overrides the disc format inferred from the scan's video resolution. Raises
    CatalogUnavailable when a source could not be reached — a miss (no results, no page) is a
    no-match result, not an error.
    """
    search_query = (query or _derive_query(disc)).strip()
    if not search_query:
        return DiscMatch(
            query="",
            candidates=(),
            film=None,
            release=None,
            disc=None,
            title_matches=(),
            confidence=CONF_NONE,
            evidence=("no search query could be derived from the disc",),
        )

    results = catalog.search(search_query)
    if not results:
        return DiscMatch(
            query=search_query,
            candidates=(),
            film=None,
            release=None,
            disc=None,
            title_matches=tuple(_unmatched(title) for title in disc.titles),
            confidence=CONF_NONE,
            evidence=("the catalog has no film page for {!r}".format(search_query),),
        )

    disc_format = _resolve_disc_format(disc, format_hint)
    ranked = _rank_candidates(results, disc_format)

    film, fetch_evidence = _fetch_film(catalog, ranked)
    if film is None:
        return DiscMatch(
            query=search_query,
            candidates=ranked,
            film=None,
            release=None,
            disc=None,
            title_matches=tuple(_unmatched(title) for title in disc.titles),
            confidence=CONF_NONE,
            evidence=fetch_evidence,
        )

    release, release_evidence = _select_release(film)
    matched_disc, title_matches, match_evidence = _match_against_release(disc, release)

    confidence = _disc_confidence(disc_format, film, title_matches)
    return DiscMatch(
        query=search_query,
        candidates=ranked,
        film=film,
        release=release,
        disc=matched_disc,
        title_matches=title_matches,
        confidence=confidence,
        evidence=tuple(fetch_evidence + release_evidence + match_evidence),
    )


def _derive_query(disc: DiscFacts) -> str:
    """The film title to search: the disc's label when it carries one, else the longest title's name.

    The label is normalized so discs of one set search alike; a trailing disc marker drops but a
    sequel number is kept, because "THE_SANTA_CLAUSE_2" is the film, not disc 2 of another.
    """
    if disc.disc_label:
        key = label_key(disc.disc_label, keep_number=True)
        if key:
            return key
    longest = max(disc.titles, key=lambda title: title.duration_seconds or 0, default=None)
    if longest is not None and longest.original_name:
        return longest.original_name
    return ""


# -- format narrowing ---------------------------------------------------------------------------


def _resolve_disc_format(disc: DiscFacts, format_hint: Optional[str]) -> Optional[str]:
    """The disc's format as "4k" / "blu-ray" / "dvd", or None when it cannot be told.

    An explicit hint wins; otherwise the drive's reported type if it is populated; otherwise the
    resolution of the longest title, which the scan always carries.
    """
    if format_hint:
        return _normalize_format(format_hint)
    if disc.disc_type:
        reported = _normalize_format(disc.disc_type)
        if reported is not None:
            return reported
    return _infer_format_from_scan(disc)


def _infer_format_from_scan(disc: DiscFacts) -> Optional[str]:
    """The format implied by the longest title's video resolution, or None when there is none."""
    longest = max(disc.titles, key=lambda title: title.duration_seconds or 0, default=None)
    if longest is None or longest.video is None:
        return None
    size = _parse_resolution(longest.video.resolution)
    if size is None:
        return None
    width, height = size
    if width >= 3800 or height >= 2100:
        return "4k"
    if width >= 1900 or height >= 1000:
        return "blu-ray"
    return "dvd"


def _parse_resolution(resolution: str) -> Optional[Tuple[int, int]]:
    """(width, height) from a resolution string like "1920x1080"; None when it holds no pair."""
    digits = ""
    numbers: List[int] = []
    for char in resolution:
        if char.isdigit():
            digits += char
        elif digits:
            numbers.append(int(digits))
            digits = ""
            if len(numbers) == 2:
                break
    if digits and len(numbers) < 2:
        numbers.append(int(digits))
    if len(numbers) < 2:
        return None
    return numbers[0], numbers[1]


def _normalize_format(text: str) -> Optional[str]:
    """Map a format string — ours, the drive's, or DVDCompare's — to "4k" / "blu-ray" / "dvd"."""
    lowered = text.casefold()
    if "4k" in lowered or "uhd" in lowered or "2160" in lowered:
        return "4k"
    if "blu-ray" in lowered or "bluray" in lowered or "bd" in lowered:
        return "blu-ray"
    if "dvd" in lowered:
        return "dvd"
    return None


def _format_matches(disc_format: Optional[str], page_format: Optional[str]) -> bool:
    """Whether a candidate page's format is the one this disc carries.

    A 4K disc wants a 4K page and a 1080p disc wants a plain Blu-ray page — the two are separate film
    pages on DVDCompare, so mismatching them would pair titles against the wrong release's features.
    An unknown format on either side never matches, so it neither ranks up nor down.
    """
    if disc_format is None or page_format is None:
        return False
    return _normalize_format(page_format) == disc_format


def _rank_candidates(results: Sequence[SearchResult], disc_format: Optional[str]) -> Tuple[SearchResult, ...]:
    """Candidate pages with format-matching ones first, preserving search order otherwise."""
    if disc_format is None:
        return tuple(results)
    matching = [result for result in results if _format_matches(disc_format, result.disc_format)]
    rest = [result for result in results if not _format_matches(disc_format, result.disc_format)]
    return tuple(matching + rest)


# -- page and release selection ------------------------------------------------------------------


def _fetch_film(
    catalog: CatalogSource, ranked: Sequence[SearchResult]
) -> Tuple[Optional[FilmComparison], Tuple[str, ...]]:
    """Fetch the first candidate page that exists; a page that 404s is skipped, not fatal.

    CatalogUnavailable is deliberately not caught here — a source that could not be reached is a
    failure the pipeline must report, never a silent fall-through to the next candidate.
    """
    evidence: List[str] = []
    tried = 0
    for result in ranked:
        if result.film_id is None or tried >= MAX_PAGE_FETCHES:
            continue
        tried += 1
        try:
            film = catalog.get_film(result.film_id)
        except CatalogMiss:
            evidence.append("candidate page {} no longer exists; trying the next".format(result.film_id))
            continue
        return film, tuple(evidence + ["matched film page {} ({})".format(film.film_id, film.title)])
    if tried == 0:
        return None, ("no candidate page carried a film id to fetch",)
    return None, ("none of the candidate film pages could be fetched",)


def _select_release(film: FilmComparison) -> Tuple[Optional[Release], Tuple[str, ...]]:
    """The release to pair against: the first American one when the page lists one, else the first."""
    releases = film.releases
    if not releases:
        return None, ("the film page lists no releases",)
    american = [release for release in releases if _PREFERRED_RELEASE_WORD in release.name.casefold()]
    selected = american[0] if american else releases[0]
    if american:
        return selected, ("chose the American release: {:s}".format(selected.name),)
    return selected, ("no American release listed; chose the first: {:s}".format(selected.name),)


# -- title pairing --------------------------------------------------------------------------------


def _match_against_release(
    disc: DiscFacts, release: Optional[Release]
) -> Tuple[Optional[Disc], Tuple[TitleMatch, ...], Tuple[str, ...]]:
    """Pair the scan's titles against the release, on the disc that fits them best.

    A release can hold several discs; the scan is one physical disc, so each candidate disc is scored
    by how many titles it pairs and the winner carries. Ties prefer the release's film disc.
    """
    if release is None:
        return None, tuple(_unmatched(title) for title in disc.titles), ("no release to match against",)
    if not release.discs:
        return None, tuple(_unmatched(title) for title in disc.titles), ("the release lists no discs",)

    best_score: Optional[Tuple[int, int, bool]] = None
    best: Tuple[Disc, Tuple[TitleMatch, ...]] = (release.discs[0], tuple(_unmatched(t) for t in disc.titles))
    for candidate in release.discs:
        features = _flatten_features(candidate.features)
        assigned, deltas = _assign_titles(disc.titles, features)
        title_matches = _build_title_matches(disc.titles, features, assigned, deltas)
        matched = sum(1 for match in title_matches if match.selected is not None or match.candidates)
        total_delta = sum(match.runtime_delta for match in title_matches if match.runtime_delta is not None)
        score = (matched, -total_delta, candidate.is_film)
        if best_score is None or score > best_score:
            best_score = score
            best = (candidate, title_matches)

    matched_disc, title_matches = best
    return matched_disc, title_matches, ("paired against disc {:d} of the release".format(matched_disc.number),)


def _flatten_features(features: Sequence[Feature]) -> Tuple[Feature, ...]:
    """A disc's features with grouped children folded in, so a play-all and its pieces can both pair."""
    flat: List[Feature] = []
    for feature in features:
        flat.append(feature)
        flat.extend(_flatten_features(feature.children))
    return tuple(flat)


def _assign_titles(
    titles: Sequence[TitleFacts], features: Sequence[Feature]
) -> Tuple[Dict[int, Tuple[int, int]], Dict[int, List[Tuple[int, int]]]]:
    """Greedily pair titles to features, closest runtime first, each feature used at most once.

    Returns the assignment {title index: (feature index, delta)} and, per title, every (delta,
    feature index) within tolerance sorted best-first — the second list is what the ambiguity check
    reads to decide whether runtime points at one feature clearly or several.
    """
    deltas_by_title: Dict[int, List[Tuple[int, int]]] = {}
    pairs: List[Tuple[int, int, int]] = []
    for title_index, title in enumerate(titles):
        candidates = _candidate_deltas(title, features)
        deltas_by_title[title_index] = candidates
        for delta, feature_index in candidates:
            pairs.append((delta, title_index, feature_index))
    pairs.sort()

    assigned: Dict[int, Tuple[int, int]] = {}
    used_features: Set[int] = set()
    for delta, title_index, feature_index in pairs:
        if title_index in assigned or feature_index in used_features:
            continue
        assigned[title_index] = (feature_index, delta)
        used_features.add(feature_index)
    return assigned, deltas_by_title


def _candidate_deltas(title: TitleFacts, features: Sequence[Feature]) -> List[Tuple[int, int]]:
    """(delta seconds, feature index) for every feature within tolerance, best first."""
    if title.duration_seconds is None:
        return []
    candidates: List[Tuple[int, int]] = []
    for feature_index, feature in enumerate(features):
        if feature.runtime_seconds is None:
            continue
        delta = abs(title.duration_seconds - feature.runtime_seconds)
        if delta <= RUNTIME_TOLERANCE_SECONDS:
            candidates.append((delta, feature_index))
    candidates.sort()
    return candidates


def _build_title_matches(
    titles: Sequence[TitleFacts],
    features: Sequence[Feature],
    assigned: Dict[int, Tuple[int, int]],
    deltas_by_title: Dict[int, List[Tuple[int, int]]],
) -> Tuple[TitleMatch, ...]:
    """One TitleMatch per title, in title order, from the assignment and the per-title deltas."""
    matches: List[TitleMatch] = []
    for title_index, title in enumerate(titles):
        deltas = deltas_by_title.get(title_index, [])
        if not deltas:
            matches.append(_unmatched(title))
            continue
        # Every feature the runtime is close to, best first — the options the review UI can see.
        candidates = tuple(
            MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=features[feature_index].title,
                confidence=_runtime_confidence(delta),
            )
            for delta, feature_index in deltas[:MAX_CANDIDATES]
        )
        if title_index not in assigned:
            # The close features were all paired to other titles; there is nothing left for this one.
            matches.append(
                TitleMatch(
                    scan_local_key=title.scan_local_key,
                    candidates=candidates,
                    selected=None,
                    feature=None,
                    runtime_delta=None,
                    evidence=("every catalog feature within the runtime tolerance was paired to another title",),
                )
            )
            continue
        feature_index, delta = assigned[title_index]
        feature = features[feature_index]
        # Runtime cannot separate features that sit within the margin of each other, so the title is
        # left unresolved rather than guessed (docs/naming-integration.md) — except an exact match
        # with the runner-up strictly further, which runtime separates cleanly.
        ambiguous = (
            len(deltas) >= 2
            and (deltas[1][0] - deltas[0][0]) <= AMBIGUITY_MARGIN_SECONDS
            and not (delta == 0 and deltas[1][0] > 0)
        )
        if ambiguous:
            matches.append(
                TitleMatch(
                    scan_local_key=title.scan_local_key,
                    candidates=candidates,
                    selected=None,
                    feature=None,
                    runtime_delta=delta,
                    evidence=(
                        "runtime within {:d}s of {:d} features; ambiguous, left for review".format(
                            RUNTIME_CLOSE_SECONDS, len(deltas)
                        ),
                    ),
                )
            )
            continue
        matches.append(
            TitleMatch(
                scan_local_key=title.scan_local_key,
                candidates=candidates,
                selected=MatchCandidate(
                    source=SOURCE_DVDIGNORE, label=feature.title, confidence=_runtime_confidence(delta)
                ),
                feature=feature,
                runtime_delta=delta,
                evidence=("runtime within {:d}s of {:s}".format(delta, _describe_feature(feature)),),
            )
        )
    return tuple(matches)


def _describe_feature(feature: Feature) -> str:
    """A feature's title with its type, for evidence strings."""
    if feature.feature_type:
        return "{:s} ({:s})".format(feature.title, feature.feature_type)
    return feature.title


def _runtime_confidence(delta: int) -> float:
    """How much a runtime pairing is worth: tight is strong, at the tolerance it is weak."""
    if delta <= RUNTIME_TIGHT_SECONDS:
        return 0.95
    if delta <= RUNTIME_CLOSE_SECONDS:
        return 0.7
    return 0.4


def _disc_confidence(
    disc_format: Optional[str], film: Optional[FilmComparison], title_matches: Sequence[TitleMatch]
) -> str:
    """How much the whole pairing is worth, capped at medium — DVDCompare pairing is runtime-only.

    Exact per-title identity (TheDiscDB) is what would earn high; until that layer lands, a fully
    paired disc is medium, a partial one low, and an unfetched or unpaired one none. A page whose
    format differs from the disc's is a weaker signal still, so it caps at low.
    """
    if film is None or not title_matches:
        return CONF_NONE
    matched = sum(1 for match in title_matches if match.selected is not None)
    if matched == 0:
        return CONF_NONE
    if disc_format is not None and _normalize_format(film.format or "") != disc_format:
        return CONF_LOW
    if matched == len(title_matches):
        return CONF_MEDIUM
    return CONF_LOW


def _unmatched(title: TitleFacts) -> TitleMatch:
    """A title the catalog could not pair to any feature."""
    return TitleMatch(
        scan_local_key=title.scan_local_key,
        candidates=(),
        selected=None,
        feature=None,
        runtime_delta=None,
        evidence=("no catalog feature within the runtime tolerance",),
    )