"""Matching: place a scanned disc against a catalog and pair its titles to the release's features.

The matcher is a funnel (docs/auto-naming-plan.md, Approach 3): search the disc's title for candidate
film pages, rank them by how well their titles match the query — the disc's format and, when the
precision layer hit, the work's year narrow them further — pair the scan against the best few pages and
keep the pairing that placed the most, then choose a release and a disc and pair each scanned title to
a catalog feature by runtime. It produces proposals, never selections — the review UI and the user
decide which match carries (docs/naming-integration.md).

DVDCompare is comprehensive but imprecise: it lists features with runtimes but not the per-title source
file or segment map a disc actually carries, so pairing here is runtime-based and says so. The
TheDiscDB fingerprint/size layer ranks above it with exact per-title identity: when the caller hands the
matcher trusted TheDiscDB candidates (TheDiscDbCatalog.lookup, best-first), a pairing that hits replaces
the runtime guess for that title and lifts the disc's confidence, while a DVDCompare match with no
precision layer stays evidence, not certainty.

Sibling cross-fill: DVDCompare pages record runtimes unevenly — a feature has a runtime on one disc or
regional release of the page and not on a sibling, or is listed only inside a grouped entry
(docs/auto-naming-plan.md, Approach 3). This applies to any page; a combo pack is one case, not the
rule. A missing runtime fills from the closest sibling that lists the same feature with one; a grouped
entry whose title names several features a sibling lists separately splits into those pieces so the
titles the disc really carries can pair; and a title the release's own listing leaves unresolved —
nothing close to it, or everything close held by another title — is matched from a sibling feature the
listing does not already cover by name. The targeted page stays authoritative, a runtime is never
overwritten, and siblings that disagree leave the feature unfilled and flagged rather than silently
merged.

Sibling combining reaches only as far as the user's navigation: a pinned disc isolates to its own
listing — no cross-fill, split, or rescue — a pinned release confines to that release's discs, and
the combined match spans the page's releases. In every case a scan combines only with siblings of its
own disc type: a 4K scan's runtimes fill from the page's 4K discs alone.

Parts expansion: a "+"-joined runtime — "(2:43 + 18:15)" — names one entry whose parts the disc
carries as separate titles. Such an entry expands into one feature per part on the listing itself,
ahead of any sibling fill or split; each part keeps the entry's full title (per-title naming is the
precision layer's and the review's to settle) and pairs like any other feature.

The matcher codes against catalog.base.CatalogSource and imports neither classification nor naming, so
the dependency graph stays acyclic — classification and naming both consume what matching produces.
"""

import re
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .catalog.base import (
    CatalogMiss,
    CatalogSource,
    Disc,
    Feature,
    FilmComparison,
    Release,
    SearchResult,
)
from .catalog.thediscdb import PAIRED_BY_SIZE, DiscDbItem, TheDiscDbMatch, TitlePairing
from .discinfo import DiscFacts, TitleFacts, derive_query, search_attempts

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
# The bound is absolute, but a delta that large is only a rounding error on a long feature: on a
# two-minute extra, a minute of slack bridges two different things. A delta must sit within this
# fraction of the feature's own runtime as well as within the absolute bound (docs/auto-naming-plan.md).
RUNTIME_RATIO_TOLERANCE = 0.10
# When the two closest features still available to a title sit within this many seconds of each other,
# runtime cannot tell them apart, so the title is left unresolved rather than guessed
# (docs/naming-integration.md); a feature another title already holds at a closer runtime is not an
# alternative, and an exact match with the runner-up strictly further is the one case runtime does
# separate.
AMBIGUITY_MARGIN_SECONDS = 5

# Chapter pairing places titles the runtime could not on image-only listings: a feature with no
# runtime but a stated image count pairs to a title whose chapter count is within tolerance, exact
# counts first and a few off still counting. Two candidates within one chapter of each other cannot
# be told apart — except an exact match with a strictly worse runner-up, which counts separates.
CHAPTER_TOLERANCE = 2
CHAPTER_AMBIGUITY_MARGIN = 1

# Name pairing places titles on listings the runtime and chapter passes cannot touch: a feature with
# neither runtime nor image count pairs on its label's content words alone. Two content words shared
# with the title's own names (and the precision layer's row description when there is one) place it;
# one shared word is too loose — "cut" alone fits every cut of a film.
NAME_PAIR_MIN_OVERLAP = 2
_NAME_STOPWORDS = frozenset({"the", "a", "an", "of", "and"})

# The words a page uses for an alternate version of a film — "cut", "version" and "edition", the
# three most common, the same thing under different names; none alone says which one.
CUT_WORDS = frozenset({"cut", "version", "edition"})

# Cut-order inference places the disc's cuts when the page lists them without runtimes: the
# theatrical cut runs shorter than the film's other cuts, and cuts of one film run within half an
# hour of the disc's longest title — unassigned titles in that window clustering to the page's cut
# count place them, the shortest standing as the theatrical. The window stays tight: a featurette
# within an hour of the film would otherwise cluster to the cut count and be labelled a cut.
# classify's version window (VERSION_WINDOW_SECONDS) keeps the wider hour for membership: a title
# below that floor is demoted to an extra, while one outside this window only stands the guess down.
CUT_ORDER_WINDOW_SECONDS = 1800

# A candidate page that 404s is skipped, not fatal; try this many before giving up on the search.
MAX_PAGE_FETCHES = 3

# How far a candidate page's year may sit from the work's when the precision layer names it. Pages
# date a film by its copyright or release year, so the same film lands a year or two off; a page
# further out is another film however well its title matches, and is not worth a fetch.
_WORK_YEAR_WINDOW = 2

# How many close features a single title lists as candidates, so an extras-heavy disc stays readable.
MAX_CANDIDATES = 4

# Release preference: an "America" regional release is the sensible default (docs/auto-naming-plan.md).
_PREFERRED_RELEASE_WORD = "america"

# A grouped feature's title names a sibling's feature when one title contains the other or shares most
# of the shorter title's words: "Photo Gallery" and "Optional introduction ..." are the pieces of a
# grouped "Photo Gallery with Audio Introduction ..." entry, and the overlap bar keeps loose word
# sharing ("Trailers" vs "Teaser Trailer") from counting as one.
GROUP_LINK_MIN_OVERLAP = 0.75

# What a TheDiscDB pairing is worth: exact byte size is per-title identity, and duration within ±1s
# plus a matching playlist/segment map is all but identity. Both outrank every runtime band.
PRECISION_SIZE_CONFIDENCE = 0.99
PRECISION_PLAYLIST_CONFIDENCE = 0.9

# Disc confidence, weakest to strongest — a precision hit may lift a DVDCompare result but never lower it.
_CONFIDENCE_RANK = {CONF_NONE: 0, CONF_LOW: 1, CONF_MEDIUM: 2, CONF_HIGH: 3}


# -- the match types -------------------------------------------------------------------------


@dataclass(frozen=True)
class MatchCandidate:
    """One match of a title against a catalog or fingerprint.

    `source` is one of the SOURCE_* constants above and `label` names what was matched (a film page,
    a release, a catalog feature). `confidence` is 0.0-1.0 when the match is quantified and None
    when it is not. `named` says the label is a real catalog title: a TheDiscDB pairing whose row
    names no title carries the row's index instead, and is not named. `runtime_seconds` is the
    matched feature's runtime when the catalog recorded one — the review UI shows it beside the
    label so candidates under one name are told apart. `parent_title` names the heading a catalog
    feature is listed under, carried for the naming layer to group under; Classification carries
    these into TitleAssessment and the review UI shows which evidence carried a match.
    """

    source: str
    label: str
    confidence: Optional[float] = None
    named: bool = True
    runtime_seconds: Optional[int] = None
    parent_title: Optional[str] = None


@dataclass(frozen=True)
class TitleMatch:
    """One scanned title's pairing against the chosen release's features.

    `candidates` holds every catalog feature the runtime is close enough to, best first; `selected`
    is the best one when runtime points at it clearly and None when several features are close enough
    that guessing would be dishonest. `feature` is the catalog feature `selected` names, and
    `runtime_delta` the seconds between the two runtimes. `precision` is the TheDiscDB title row this
    title paired to exactly, when the precision layer hit — it outranks the runtime pairing, so
    `selected` carries it when present.
    """

    scan_local_key: str
    candidates: Tuple[MatchCandidate, ...]
    selected: Optional[MatchCandidate]
    feature: Optional[Feature]
    runtime_delta: Optional[int]
    evidence: Tuple[str, ...]
    precision: Optional[TitlePairing] = None


@dataclass(frozen=True)
class DiscMatch:
    """The disc-level result: which page, release and disc, and a match per title.

    `candidates` are the format-ranked film pages the search returned; `film`/`release`/`disc` are
    the ones chosen to pair against (None when nothing could be fetched). `precision` is the trusted
    TheDiscDB candidate that carried, when the precision layer hit — it identifies the work and pairs
    titles exactly, independently of the DVDCompare page. `confidence` summarizes how much the whole
    pairing is worth, and `evidence` is the human-readable trail for the review UI.
    """

    query: str
    candidates: Tuple[SearchResult, ...]
    film: Optional[FilmComparison]
    release: Optional[Release]
    disc: Optional[Disc]
    title_matches: Tuple[TitleMatch, ...]
    confidence: str
    evidence: Tuple[str, ...]
    precision: Optional[TheDiscDbMatch] = None


# -- the funnel ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class MatchSelection:
    """A user's manual pick of what the disc matches: the combined match, a film page, or TheDiscDB alone.

    The bare selection is the combined match itself — the funnel plus the precision layer, the
    default matching. `page_id` pins a DVDCompare film page, skipping the search and the ranking,
    and the precision layer does not ride on top: the page's own pairing stands alone so the raw
    source result can be compared against the combined match. `release` is a release name — on a
    pinned page it skips the American-first preference; with no page it biases the combined
    match's release choice instead, the ranking still deciding per title. `release_year` tells two
    pressings sharing a release name apart, the year narrowing the name to one pressing.
    `disc` is a disc number within the chosen release — it stands only on a pinned page whose
    release the page lists, and isolates the match to that disc's own listing: no sibling cross-fill,
    group split, or rescue, so a disc's titles answer only for that disc. `thediscdb` matches on
    the TheDiscDB pairing alone — no film page at all — for discs TheDiscDB knows exactly and the
    pages do not serve. All exist so the review UI can correct a wrong automatic choice
    """

    page_id: Optional[int] = None
    release: Optional[str] = None
    release_year: Optional[int] = None
    disc: Optional[int] = None
    thediscdb: bool = False


def match_disc(
    disc: DiscFacts,
    catalog: CatalogSource,
    *,
    query: Optional[str] = None,
    format_hint: Optional[str] = None,
    precision: Optional[Sequence[TheDiscDbMatch]] = None,
    selection: Optional[MatchSelection] = None,
    candidates: Sequence[SearchResult] = (),
    group_features: bool = True,
    report: Optional[Callable[[str], None]] = None,
) -> DiscMatch:
    """Place one scanned disc against a catalog and pair its titles to the best release's features.

    `query` is the film title to search; it is derived from the disc's label when not given.
    `format_hint` overrides the disc format inferred from the scan's video resolution. `precision`
    carries trusted TheDiscDB candidates, best-first exactly as TheDiscDbCatalog.lookup returns
    them; the caller computes them because fingerprinting needs the source's file layout, which
    DiscFacts does not carry. The best candidate wins when present: its pairings outrank the
    runtime pairing wherever they hit, and its item's title and year hint the candidate ranking
    before any page is fetched. Two titles selecting the same named feature dispute it, and the
    stronger claim keeps it; a title the dispute releases falls back to its chapter count when an
    image-only feature no other title holds fits it (see `_release_contested`). Raises
    CatalogUnavailable when a source could not be reached — a miss (no results, no page) is a
    no-match result, not an error.

    `selection` pins the match to what the user chose — a film page (and optionally a release on
    it), or the TheDiscDB pairing alone: the search and the ranking are skipped, with `candidates`
    — the search results the choice came from — carried into the result so the UI keeps its lists.
    A pinned page's result stands alone: the precision layer does not ride on top, so the raw
    DVDCompare result can be compared against the combined match. A release-only selection biases
    the combined match instead — the funnel runs with that release preferred. `group_features`
    says the naming layer groups pieces under their page headings: with it on, a TheDiscDB pairing
    whose name a page also lists under a heading selects the grouped candidate over the row's bare
    label. `report` receives one-line stage messages ("Searching DVDCompare…", a page fetch) for
    the UI's status line while the funnel runs.
    """
    result = _match_via_catalog(
        disc,
        catalog,
        query=query,
        format_hint=format_hint,
        precision=precision,
        selection=selection,
        candidates=candidates,
        report=report,
    )
    if selection is not None and selection.page_id is not None and not selection.thediscdb:
        return result
    matched = _apply_precision(result, precision, group_features)
    features = _flatten_features(matched.disc.features) if matched.disc is not None else ()
    return replace(matched, title_matches=_release_contested(disc, matched.title_matches, features))


def _search_pages(
    catalog: CatalogSource, query: str, report: Optional[Callable[[str], None]]
) -> Tuple[str, Tuple[SearchResult, ...]]:
    """The catalog's answer to the query, retried with the title's tail dropped when it finds
    nothing (see `search_attempts`): the query that answered, and its results.

    Disc labels carry edition words that no DVDCompare page title contains, and a search carrying
    them finds nothing at all, leaving the disc with no pages to compare against the precision
    layer. The drop keeps an edition-laden disc on its film's pages. Only a dropped-tail retry is
    reported — the first attempt, cleaned or not, is the query as searched."""
    attempts = search_attempts(query)
    for index, attempt in enumerate(attempts):
        if index > 0 and report is not None:
            report('No DVDCompare page for "{:s}" — searching "{:s}" instead…'.format(query, attempt))
        results = catalog.search(attempt)
        if results:
            return attempt, results
    return query, ()


def _match_via_catalog(
    disc: DiscFacts,
    catalog: CatalogSource,
    *,
    query: Optional[str] = None,
    format_hint: Optional[str] = None,
    precision: Optional[Sequence[TheDiscDbMatch]] = None,
    selection: Optional[MatchSelection] = None,
    candidates: Sequence[SearchResult] = (),
    report: Optional[Callable[[str], None]] = None,
) -> DiscMatch:
    """The DVDCompare funnel alone: search, rank, pair the best of a few pages by runtime.

    A page or TheDiscDB `selection` skips the search and the ranking: the pinned page is fetched
    directly and paired on its own (see `_match_pinned`). A release-only selection biases the
    combined match instead — the funnel runs with that release preferred on every page it pairs.
    A re-match carries the scan's search results in `candidates`: the funnel ranks those instead
    of searching again, so switching versions reads what the scan already holds and never puts
    the search on the wire a second time.
    """
    if selection is not None and (selection.thediscdb or selection.page_id is not None):
        return _match_pinned(disc, catalog, selection, candidates, report)

    work = precision[0].item if precision else None
    search_query = (query or derive_query(disc)).strip()
    if not search_query and work is not None and work.title.strip():
        # Nothing derives from the disc — no label, no title names — but TheDiscDB named the work
        # by exact size: its title is the query to search with, the same retry a disc query that
        # finds no page gets below.
        search_query = work.title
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

    reusing = selection is not None and candidates
    if reusing:
        # A re-match reuses the results the scan's search already returned: ranking and pairing
        # run on them, and the search never goes to the wire twice for one disc.
        searched, results = search_query, tuple(candidates)
    else:
        if report is not None:
            report('Searching DVDCompare for "{:s}"…'.format(search_query))
        searched, results = _search_pages(catalog, search_query, report)
        if (
            not results
            and work is not None
            and work.title.strip()
            and work.title.casefold() != search_query.casefold()
        ):
            # The disc's own query found no page — a label-less disc's longest title can be an internal
            # authoring name — and TheDiscDB named the work: search the work's title instead.
            if report is not None:
                report('No DVDCompare page for "{:s}" — searching "{:s}" instead…'.format(search_query, work.title))
            searched, results = _search_pages(catalog, work.title, report)
    if not results:
        return _none_match(disc, searched, (), ("the catalog has no film page for {!r}".format(searched),))

    disc_format = resolve_disc_format(disc, format_hint)
    ranked = _rank_candidates(results, disc_format, search_query, work=work)

    preferred = selection.release if selection is not None else None
    preferred_year = selection.release_year if selection is not None else None
    outcome, failure = _pair_best_page(
        disc, catalog, ranked, work, preferred_release=preferred,
        preferred_year=preferred_year, disc_format=disc_format, report=report,
        names_by_key=_precision_names(precision)
    )
    if (
        not reusing
        and (outcome is None or not outcome.placed_main)
        and work is not None
        and work.title.strip()
        and work.title.casefold() != searched.casefold()
    ):
        # The disc's own query placed nothing on the pages it found — an internal authoring name
        # can match pages carrying no title of this disc — and TheDiscDB named the work: search
        # the work's title and pair again before settling for pages that placed nothing.
        if report is not None:
            report('No page paired the disc for "{:s}" — searching "{:s}" instead…'.format(searched, work.title))
        work_searched, work_results = _search_pages(catalog, work.title, report)
        if work_results:
            work_ranked = _rank_candidates(work_results, disc_format, work.title, work=work)
            work_outcome, work_failure = _pair_best_page(
                disc, catalog, work_ranked, work, preferred_release=preferred,
                preferred_year=preferred_year, disc_format=disc_format, report=report,
                names_by_key=_precision_names(precision)
            )
            if work_outcome is not None:
                searched, ranked, outcome, failure = work_searched, work_ranked, work_outcome, work_failure
    if outcome is None:
        return _none_match(disc, searched, ranked, failure)

    confidence = _disc_confidence(disc_format, outcome.film, outcome.title_matches)
    return DiscMatch(
        query=searched,
        candidates=ranked,
        film=outcome.film,
        release=outcome.release,
        disc=outcome.disc,
        title_matches=outcome.title_matches,
        confidence=confidence,
        evidence=outcome.evidence,
    )


# -- the precision layer --------------------------------------------------------------------------------


def _precision_names(precision: Optional[Sequence[TheDiscDbMatch]]) -> Dict[str, Set[str]]:
    """{scan_local_key: content words} from the precision layer's row descriptions — the names a
    runtime-less page feature can overlap with when the runtime pairing has nothing to pair on."""
    if not precision:
        return {}
    return {
        pairing.scan_local_key: name_tokens(pairing.discdb_title.description)
        for pairing in precision[0].pairings
        if pairing.discdb_title.description
    }


def _apply_precision(
    result: DiscMatch, precision: Optional[Sequence[TheDiscDbMatch]], group_features: bool = True
) -> DiscMatch:
    """Prefer the TheDiscDB pairings where they hit, on every outcome of the DVDCompare funnel.

    The best candidate wins (TheDiscDbCatalog.lookup ranks best-first). A pairing that hits replaces
    the runtime guess for its title — `selected` carries it — unless the row names nothing and a
    named candidate is there to keep, and then the title keeps the name DVDCompare gave it; a
    candidate that pairs every title lifts the disc to high confidence even when the film page
    paired nothing, which is the point of the layer: exact per-title identity where DVDCompare's
    pages list no runtimes.
    """
    if not precision:
        return result
    winner = precision[0]
    pairings: Dict[str, TitlePairing] = {pairing.scan_local_key: pairing for pairing in winner.pairings}
    title_matches = tuple(
        _with_pairing(match, pairings.get(match.scan_local_key), group_features)
        for match in result.title_matches
    )
    paired = sum(1 for match in title_matches if match.precision is not None)
    evidence = result.evidence + (_precision_evidence(winner, paired, len(title_matches)),)
    confidence = _strongest_confidence(_precision_confidence(title_matches), result.confidence)
    return replace(
        result,
        precision=winner,
        title_matches=title_matches,
        confidence=confidence,
        evidence=evidence,
    )


def _with_pairing(
    match: TitleMatch, pairing: Optional[TitlePairing], group_features: bool = True
) -> TitleMatch:
    """One title's match with a TheDiscDB pairing applied: a named row becomes the selected evidence,
    ahead of the runtime candidates, which stay visible for the review UI. A row that names nothing
    identifies the title but carries no name: it stands as the selection only when no named
    candidate is there to keep, and never displaces one — the pairing stays as evidence and the
    title keeps the name DVDCompare gave it. With grouping on, a page candidate carrying the same
    name under a heading names the same piece with its group, and wins over the row's bare label."""
    if pairing is None:
        return match
    candidate = MatchCandidate(
        source=SOURCE_THEDISCDB,
        label=_precision_label(pairing),
        confidence=_pairing_confidence(pairing),
        named=bool(pairing.discdb_title.description),
        runtime_seconds=pairing.discdb_title.duration_seconds,
    )
    selected = candidate if candidate.named or match.selected is None else match.selected
    if group_features and candidate.named:
        grouped = next(
            (
                other
                for other in match.candidates
                if other.named and other.parent_title and other.label.casefold() == candidate.label.casefold()
            ),
            None,
        )
        if grouped is not None:
            selected = grouped
    return replace(
        match,
        precision=pairing,
        candidates=(candidate,) + match.candidates,
        selected=selected,
        evidence=match.evidence + (_pairing_evidence(pairing),),
    )


def _release_contested(
    disc: DiscFacts, title_matches: Sequence[TitleMatch], features: Sequence[Feature] = ()
) -> Tuple[TitleMatch, ...]:
    """Give each named feature to one title: two titles selecting the same named feature is a
    dispute, and the stronger claim keeps it — TheDiscDB's exact pairing first, then the closer
    runtime, then the earlier title number. The loser drops its selection, not its candidates:
    the review UI keeps offering them so the user resolves the disputed title by hand. The
    per-page pairing already refuses to hand one feature to two titles of one page; this closes
    the same gap across sources and pairings, where a disc carrying two titles of one runtime
    once had both claim the same feature. The pieces a "+"-joined runtime expands into share the
    entry's title, and titles that each hold a distinct feature of that name are separate pieces
    rather than claimants on one feature, so they never dispute.

    A released title whose runtime claim the dispute voided falls back to its chapter count: an
    image-only feature of the chosen disc no other title holds takes the title when the counts
    separate cleanly (see `_place_released`) — the stronger claim settled the feature the runtime
    had paired, so the chapter match is uncontested and selects rather than waits for review."""
    durations = {title.scan_local_key: title.duration_seconds for title in disc.titles}
    claims: Dict[str, List[TitleMatch]] = {}
    for match in title_matches:
        selected = match.selected
        if selected is not None and selected.named and selected.label:
            claims.setdefault(selected.label.casefold(), []).append(match)
    releases: Dict[str, str] = {}
    for claimants in claims.values():
        if len(claimants) < 2:
            continue
        # Separate pieces, not a dispute: every claimant holds its own distinct feature and none is
        # a TheDiscDB selection, which names the piece without holding a disc feature of its own.
        held = [match.feature for match in claimants]
        if (
            all(feature is not None for feature in held)
            and len(set(held)) == len(held)
            and all(match.precision is None for match in claimants)
        ):
            continue
        winner = min(claimants, key=lambda match: _claim_rank(match, durations))
        winner_label = winner.selected.label if winner.selected is not None else ""
        for loser in claimants:
            if loser.scan_local_key == winner.scan_local_key:
                continue
            releases[loser.scan_local_key] = (
                'the named feature "{:s}" is claimed by title {:d} {:s} — '
                "this title's selection is released".format(
                    winner_label, _title_number(winner), _contest_reason(winner, loser, durations)
                )
            )
    released = tuple(
        replace(
            match,
            selected=None,
            feature=None,
            runtime_delta=None,
            evidence=match.evidence + (releases[match.scan_local_key],),
        )
        if match.scan_local_key in releases
        else match
        for match in title_matches
    )
    return _place_released(disc, released, releases, features)


def _place_released(
    disc: DiscFacts,
    title_matches: Sequence[TitleMatch],
    releases: Dict[str, str],
    features: Sequence[Feature],
) -> Tuple[TitleMatch, ...]:
    """Place the titles a dispute released by chapter count, one feature per title in title order.

    The release voids the runtime claim that lost, so the chapter count is the title's remaining
    evidence: an image-only feature of the chosen disc that no other title holds, within the
    chapter tolerance, takes the title when the counts separate cleanly — the chapter pass's own
    ambiguity rule, an exact count against a strictly worse runner-up placing where two counts
    within the margin leave the title for review. The chosen disc's own listing is what the
    chapter pass paired against; features only a sibling disc carries are not placed here."""
    if not releases or not features:
        return tuple(title_matches)
    titles = {title.scan_local_key: title for title in disc.titles}
    held = {match.feature for match in title_matches if match.feature is not None}
    placed: Dict[str, Tuple[Feature, int]] = {}
    for match in title_matches:
        key = match.scan_local_key
        if key not in releases:
            continue
        title = titles.get(key)
        if title is None:
            continue
        free = [
            (delta, features[index])
            for delta, index in _chapter_candidates(title, features)
            if features[index] not in held
        ]
        if not free:
            continue
        delta, feature = free[0]
        if len(free) > 1:
            runner_up = free[1][0]
            if runner_up - delta <= CHAPTER_AMBIGUITY_MARGIN and not (delta == 0 and runner_up > 0):
                continue
        placed[key] = (feature, delta)
        held.add(feature)
    if not placed:
        return tuple(title_matches)
    return tuple(
        replace(
            match,
            selected=MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=feature.title,
                confidence=_chapter_confidence(delta),
                parent_title=feature.parent_title,
            ),
            feature=feature,
            evidence=match.evidence + (_chapter_placement_note(delta, feature, titles[key].chapter_count),),
        )
        if (key := match.scan_local_key) in placed
        else match
        for match in title_matches
    )


def _claim_rank(match: TitleMatch, durations: Dict[str, Optional[int]]) -> Tuple[int, int, int]:
    """What a claim to a named feature is worth, smaller is stronger: TheDiscDB's exact pairing
    outranks a runtime guess, a closer runtime outranks a further one, an unknown runtime is the
    weakest of all, and the earlier title number breaks a true tie."""
    identity = 0 if _named_pairing(match) else 1
    delta = _claim_delta(match, durations)
    return (identity, delta if delta is not None else _UNKNOWN_DELTA, _title_number(match))


def _contest_reason(winner: TitleMatch, loser: TitleMatch, durations: Dict[str, Optional[int]]) -> str:
    """Why the winner of a dispute keeps the feature, for the evidence note on the loser."""
    if _named_pairing(winner) and not _named_pairing(loser):
        return "through its TheDiscDB pairing"
    winner_delta = _claim_delta(winner, durations)
    if winner_delta is None:
        return "as the earlier title"
    if _claim_delta(loser, durations) == winner_delta:
        return "at the same runtime"
    return "at a closer runtime"


def _named_pairing(match: TitleMatch) -> bool:
    """Whether the title's TheDiscDB pairing names the piece: a row that says nothing identifies
    the title but claims no name, so it cannot win a dispute over one."""
    return match.precision is not None and bool(match.precision.discdb_title.description)


def _claim_delta(match: TitleMatch, durations: Dict[str, Optional[int]]) -> Optional[int]:
    """Seconds between the title's runtime and the runtime of the feature it claims, when both
    are known: the dispute's measure of how sure a runtime claim is."""
    runtime = match.selected.runtime_seconds if match.selected is not None else None
    duration = durations.get(match.scan_local_key)
    if runtime is None or duration is None:
        return None
    return abs(duration - runtime)


def _title_number(match: TitleMatch) -> int:
    """The MakeMKV title number behind a match, for evidence that names the disputing title."""
    tail = match.scan_local_key.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else 0


# A runtime the scan or the catalog never reported cannot be compared, so it ranks worst.
_UNKNOWN_DELTA = 1 << 30


def _precision_confidence(title_matches: Sequence[TitleMatch]) -> Optional[str]:
    """The confidence a precision hit earns: high when every title paired exactly, low when some did."""
    if not title_matches:
        return None
    paired = sum(1 for match in title_matches if match.precision is not None)
    if paired == len(title_matches):
        return CONF_HIGH
    if paired:
        return CONF_LOW
    return None


def _strongest_confidence(candidate: Optional[str], current: str) -> str:
    """The stronger of two confidence strings; a precision hit may lift, never lower."""
    if candidate is None:
        return current
    return candidate if _CONFIDENCE_RANK[candidate] > _CONFIDENCE_RANK[current] else current


def _pairing_confidence(pairing: TitlePairing) -> float:
    """Exact byte size is identity; duration plus a matching playlist is all but identity."""
    if pairing.matched_by == PAIRED_BY_SIZE:
        return PRECISION_SIZE_CONFIDENCE
    return PRECISION_PLAYLIST_CONFIDENCE


def _precision_label(pairing: TitlePairing) -> str:
    """What a TheDiscDB row is called, for the candidate label: its description, else its item type."""
    row = pairing.discdb_title
    if row.description:
        return row.description
    if row.item_type:
        return row.item_type
    return "TheDiscDB title {:d}".format(row.index)


def _pairing_evidence(pairing: TitlePairing) -> str:
    how = "exact size" if pairing.matched_by == PAIRED_BY_SIZE else "duration and playlist"
    return "TheDiscDB pairs this title to {:s} by {:s}".format(_precision_label(pairing), how)


def _precision_evidence(winner: TheDiscDbMatch, paired: int, total: int) -> str:
    how = winner.found_by
    year = str(winner.item.year) if winner.item.year is not None else "????"
    return "TheDiscDB {:s} hit: {:s} ({:s}) — {:d}/{:d} title(s) paired exactly".format(
        how, winner.item.title, year, paired, total
    )


# -- format narrowing ---------------------------------------------------------------------------


def resolve_disc_format(disc: DiscFacts, format_hint: Optional[str]) -> Optional[str]:
    """The disc's format as "4k" / "blu-ray" / "dvd", or None when it cannot be told.

    An explicit hint wins; otherwise the drive's reported type if it is populated; otherwise the
    resolution of the longest title, which the scan always carries.
    """
    if format_hint:
        return normalize_format(format_hint)
    if disc.disc_type:
        reported = normalize_format(disc.disc_type)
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


def normalize_format(text: str) -> Optional[str]:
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
    return normalize_format(page_format) == disc_format


# -- candidate ranking ----------------------------------------------------------------------------

# DVDCompare page titles carry "AKA" alias chains and parentheticals; the page's own title is the
# part before any alias, and that is what the query is compared against.
_AKA_RE = re.compile(r"\baka\b", re.IGNORECASE)
_PARENTHETICAL_RE = re.compile(r"\([^)]*\)")

# A candidate whose year is unknown (or no work year to compare against) sits this far from the
# work's year: behind every dated candidate at the same relevance, and never reordering a search
# that carries no precision hint.
_YEAR_DISTANCE_UNKNOWN = 10 ** 6


def _normalize_name(name: str) -> str:
    """One title as compared: casefolded, parentheticals gone, a leading article dropped."""
    normalized = _PARENTHETICAL_RE.sub(" ", name)
    normalized = re.sub(r"\s+", " ", normalized).strip(" .-").casefold()
    if normalized.startswith("the "):
        normalized = normalized[len("the "):]
    return normalized


def _title_parts(title: str) -> Tuple[str, ...]:
    """A page title as its own name and its aliases, each normalized, empties dropped:
    "Gekitotsu! (The) AKA Night of the Fang" becomes ("gekitotsu!", "night of the fang")."""
    return tuple(part for part in (_normalize_name(one) for one in _AKA_RE.split(title)) if part)


def first_title(title: str) -> str:
    """A page title as its own name: the part before any "AKA" alias chain, trimmed.

    DVDCompare page titles carry the whole chain ("Name AKA Alias AKA Alias"); the combos show it
    in full, but the work name, the proposed names and the status line default to the first name —
    the user picks another alias from the combos or types it into the Movie field when they want
    one. A title with no alias comes back unchanged; one that is nothing but aliases keeps its
    text rather than yielding an empty name."""
    head = _AKA_RE.split(title, maxsplit=1)[0].strip()
    return head or title.strip()


def _query_relevance(page_title: str, query: str) -> int:
    """How strongly a candidate's title matches the query: 3 its own name exactly, 2 its own name
    leading or an alias matching it, 1 its own name containing it, 0 for nothing.

    The whole alias chain is scored, not cut at the first "AKA": the title a disc carries is often
    the page's second or third name, and dropping the chain throws that match away. An alias counts
    one tier weaker than the page's own name, which is the stronger evidence that this page is the
    work. An alias that merely contains the query carries nothing — chains collect franchise and
    series names, and ranking a page up by one is how a search for a film lands on another.
    """
    wanted = _normalize_name(query)
    if not wanted:
        return 0
    pattern = r"\b" + re.escape(wanted) + r"\b"
    best = 0
    for position, name in enumerate(_title_parts(page_title)):
        if name == wanted:
            best = max(best, 3 if position == 0 else 2)
        elif position == 0:
            best = max(best, 2 if re.match(pattern, name) else (1 if re.search(pattern, name) else 0))
        elif re.match(pattern, name):
            best = max(best, 1)
    return best


def _year_distance(page_year: Optional[int], work: Optional[DiscDbItem]) -> int:
    """How far a candidate's year is from the work's, when the precision layer knows it.

    The DiscDB record names the work exactly, so a same-titled page of another era ("Street
    Fighter" 1974 vs 1994) loses to the page of the right year. Without a work year the distance
    is constant for every candidate, and year never reorders the search.
    """
    if work is None or work.year is None or page_year is None:
        return _YEAR_DISTANCE_UNKNOWN
    return abs(page_year - work.year)


def _is_the_work(page_title: str, work: Optional[DiscDbItem]) -> bool:
    """Whether a candidate page names the precision work: any name in the page's alias chain,
    normalized, equals the work's title exactly.

    The year filter cannot see a same-year sequel, and a sequel's listings can place the disc's
    main feature by runtime coincidence on a bonus listing — an isolated score within seconds of
    the film's runtime. A page that does not name the work is another film however well it pairs.
    Without a work, or without a work title, every page stands as the work: the guard demotes, and
    demoting nothing leaves the ranking as it was.
    """
    if work is None or not work.title.strip():
        return True
    wanted = _normalize_name(work.title)
    if not wanted:
        return True
    return any(part == wanted for part in _title_parts(page_title))


def _rank_candidates(
    results: Sequence[SearchResult],
    disc_format: Optional[str],
    query: str = "",
    work: Optional[DiscDbItem] = None,
) -> Tuple[SearchResult, ...]:
    """Candidate pages best-first: relevance to the query, then format, then year.

    Relevance outranks format because a page whose title merely contains the query ("Test Movie
    Reloaded") is not the work even in the right format; format outranks year because a
    mismatching format is a different film page on DVDCompare — the same 1994 film on a page that
    lists no format does not outrank the Blu-ray page of a Blu-ray disc. Search order is the last
    tiebreak, so equal candidates keep the catalog's own ranking.
    """

    def key(item: Tuple[int, SearchResult]) -> Tuple[int, int, int, int]:
        index, result = item
        return (
            -_query_relevance(result.title, query),
            0 if _format_matches(disc_format, result.disc_format) else 1,
            _year_distance(result.year, work),
            index,
        )

    return tuple(result for _, result in sorted(enumerate(results), key=key))


# -- page and release selection ------------------------------------------------------------------


@dataclass(frozen=True)
class _PageOutcome:
    """One candidate page paired against the scan, and how well that pairing went."""

    film: FilmComparison
    release: Optional[Release]
    disc: Optional[Disc]
    title_matches: Tuple[TitleMatch, ...]
    evidence: Tuple[str, ...]
    placed_main: bool
    paired: int
    delta: int


def _pair_best_page(
    disc: DiscFacts,
    catalog: CatalogSource,
    ranked: Sequence[SearchResult],
    work: Optional[DiscDbItem],
    preferred_release: Optional[str] = None,
    preferred_year: Optional[int] = None,
    disc_format: Optional[str] = None,
    report: Optional[Callable[[str], None]] = None,
    names_by_key: Optional[Dict[str, Set[str]]] = None,
) -> Tuple[Optional[_PageOutcome], Tuple[str, ...]]:
    """Pair the scan against the best of the ranked pages rather than the first one that fetches.

    A page that lists the extras without the film's runtime pairs nothing that matters, and the
    funnel used to commit to it before looking anywhere else. So pages are fetched and paired in
    rank order and the best outcome carries — the page carrying the disc's own format first, then
    the one placing the disc's main feature, then the one pairing more titles at closer runtimes.
    The scan's format is the disc's truth: a page stating another format can place the main
    feature only by runtime coincidence — the same film runs the same length on every format — so
    a format-matched page carries over a contradicting one whatever it pairs, and a page listing
    no format carries between the two. A format match outranks a higher pair count too: a 4K
    disc's extras are not the DVD's, however many of them a DVD page happens to list runtimes for.
    Fetching stops at the first page that places the main feature without contradicting the
    disc's format, since that is the disc placed, and at MAX_PAGE_FETCHES.

    Candidates the precision work's year rules out are not fetched at all: the DiscDB record names
    the work, so a page dated decades away is another film however well its title matches. When
    that would leave nothing to try, the ranking stands unfiltered.

    The work's name guards what its year cannot: a same-year sequel is another film, and one of
    its listings can place the disc's main feature by runtime coincidence on a bonus listing. A
    page that does not name the work carries below every page that does, however well it pairs,
    and does not stop the search.

    `preferred_release` — a release-only selection's bias — wins the release choice on each page
    it lists; the pages and titles still rank on the runtime evidence, so the combined match can
    settle on the same result whatever the bias.

    CatalogUnavailable is deliberately not caught — a source that could not be reached is a failure
    the pipeline must report, never a silent fall-through to the next candidate.
    """
    longest_key = _longest_key(disc)
    evidence: List[str] = []
    verdicts: List[str] = []
    best: Optional[_PageOutcome] = None
    best_key: Optional[Tuple[int, int, int, int, int, int]] = None
    tried = 0
    for index, result in enumerate(_fetchable(ranked, work)):
        if result.film_id is None or tried >= MAX_PAGE_FETCHES:
            continue
        tried += 1
        if report is not None:
            report("Fetching film page {:d} ({:s})…".format(result.film_id, result.title))
        try:
            film = catalog.get_film(result.film_id)
        except CatalogMiss:
            evidence.append("candidate page {} no longer exists; trying the next".format(result.film_id))
            continue
        pool, basis, user_picked = _release_candidates(film, preferred_release, preferred_year)
        outcome = _pair_best_release(
            disc, film, pool, basis, longest_key, names_by_key or {}, disc_format, confine_to_release=user_picked
        )
        outcome = replace(
            outcome,
            evidence=tuple(
                evidence
                + ["matched film page {} ({})".format(film.film_id, film.title)]
                + list(outcome.evidence)
            ),
        )
        is_work = _is_the_work(film.title, work)
        format_ok = _format_matches(disc_format, result.disc_format)
        # 1 the page carries the disc's format, 0 either side unknown, -1 the page contradicts it.
        if format_ok:
            format_state = 1
        elif disc_format is not None and result.disc_format is not None:
            format_state = -1
        else:
            format_state = 0
        unplaced = "" if outcome.placed_main else ", main feature unplaced"
        verdicts.append(
            "page {}{:s} placed {:d}/{:d} title(s){:s}{:s}".format(
                film.film_id, "" if is_work else " (not the work)",
                outcome.paired, len(outcome.title_matches), unplaced,
                " (format match)" if format_ok else (" (format conflict)" if format_state < 0 else ""),
            )
        )
        key = (
            1 if is_work else 0, format_state, 1 if outcome.placed_main else 0,
            outcome.paired, -outcome.delta, -index,
        )
        if best_key is None or key > best_key:
            best, best_key = outcome, key
        if outcome.placed_main and is_work and format_state >= 0:
            break
    if best is None:
        if tried == 0:
            return None, ("no candidate page carried a film id to fetch",)
        return None, ("none of the candidate film pages could be fetched",)
    if len(verdicts) > 1:
        compared = "compared {:d} page(s): {:s} — chose page {}".format(len(verdicts), "; ".join(verdicts), best.film.film_id)
        best = replace(best, evidence=best.evidence + (compared,))
    return best, ()


def _match_pinned(
    disc: DiscFacts,
    catalog: CatalogSource,
    selection: MatchSelection,
    candidates: Sequence[SearchResult],
    report: Optional[Callable[[str], None]],
) -> DiscMatch:
    """Pair the scan against the film page the user chose, with no search and no ranking.

    The pinned page is fetched directly — a miss is a no-match result, like every other miss — and
    the release is the user's pick when the page still lists it, else the automatic preference. A
    release pick confines sibling combining to that release's discs; a disc pick isolates the match
    to that disc's own listing. CatalogUnavailable is not caught: an unreachable source is a failure
    the pipeline reports.
    """
    query = derive_query(disc)
    if selection.thediscdb:
        # No page: the TheDiscDB pairing carries the match on its own. This bare result is what
        # _apply_precision lifts — the pairings become the selected evidence and a full hit raises
        # the confidence; with no precision candidates there is nothing to pair, and the none-match
        # result says so rather than guessing at a page.
        return _none_match(disc, query, candidates, ("user chose the TheDiscDB match",))
    page_id = selection.page_id
    if page_id is None:
        # A selection that pinned neither a page nor the TheDiscDB match has nothing to pair
        # against: a none-match, not a guess at a page.
        return _none_match(disc, query, candidates, ("the selection named no film page",))
    if report is not None:
        report("Fetching film page {:d}…".format(page_id))
    try:
        film = catalog.get_film(page_id)
    except CatalogMiss:
        return _none_match(disc, query, candidates, ("the chosen film page {:d} no longer exists".format(page_id),))
    pool, basis, user_picked = _release_candidates(
        film, preferred=selection.release, preferred_year=selection.release_year
    )
    outcome = _pair_best_release(
        disc, film, pool, basis, _longest_key(disc), {}, resolve_disc_format(disc, None),
        pinned_disc=selection.disc if user_picked else None,
        confine_to_release=user_picked,
    )
    confidence = _disc_confidence(resolve_disc_format(disc, None), film, outcome.title_matches)
    chosen = "user chose film page {:d} ({:s})".format(film.film_id or page_id, film.title)
    return DiscMatch(
        query=query,
        candidates=tuple(candidates),
        film=film,
        release=outcome.release,
        disc=outcome.disc,
        title_matches=outcome.title_matches,
        confidence=confidence,
        evidence=(chosen,) + outcome.evidence,
    )


def _fetchable(ranked: Sequence[SearchResult], work: Optional[DiscDbItem]) -> Tuple[SearchResult, ...]:
    """The candidates worth fetching, best first: those the precision work's year does not rule out.

    A page with no year is kept — an unknown year rules nothing out — and when every candidate is
    ruled out the ranking stands, because a page we cannot place is still better than no page.
    """
    if work is None or work.year is None:
        return tuple(ranked)
    close = tuple(
        result for result in ranked if result.year is None or abs(result.year - work.year) <= _WORK_YEAR_WINDOW
    )
    return close or tuple(ranked)


def _page_fit(longest_key: Optional[str], title_matches: Sequence[TitleMatch]) -> Tuple[bool, int, int]:
    """How well a page's pairing did: whether it placed the disc's longest title, how many titles it
    placed at all, and the seconds those runtimes were off by."""
    placed = [match for match in title_matches if match.feature is not None]
    main = any(match.scan_local_key == longest_key for match in placed)
    return main, len(placed), sum(match.runtime_delta or 0 for match in placed)


def _longest_key(disc: DiscFacts) -> Optional[str]:
    """The scan's longest title — the main feature the pairing is judged on placing."""
    longest = max(disc.titles, key=lambda title: title.duration_seconds or 0, default=None)
    return longest.scan_local_key if longest is not None else None


def _release_candidates(
    film: FilmComparison, preferred: Optional[str] = None, preferred_year: Optional[int] = None
) -> Tuple[Tuple[Optional[Release], ...], Tuple[str, ...], bool]:
    """The releases the pairing is tried against, in page order: the user's pick when the page lists
    it, else the page's American releases, else every release. A single candidate is cited here;
    several are ranked by the pairing they place. A preferred name the page no longer lists falls
    back to that pool, cited in the evidence rather than silently dropped. Two pressings can share
    a name — the year narrows the pick to the one pressing when it is given. The flag says whether
    the pool's pick is the user's own — the release a pin isolates combining to — or the app's
    automatic preference."""
    releases = film.releases
    if not releases:
        return (None,), ("the film page lists no releases",), False
    if preferred:
        named = [release for release in releases if release.name.casefold() == preferred.casefold()]
        if named:
            exact = [release for release in named if preferred_year is not None and release.year == preferred_year]
            chosen = (exact or named)[0]
            cited = chosen.name + (" ({:d})".format(chosen.year) if chosen.year else "")
            return (chosen,), ("user chose the release: {:s}".format(cited),), True
        american = [release for release in releases if _PREFERRED_RELEASE_WORD in release.name.casefold()]
        pool = tuple(american or releases)
        return pool, (
            "the release '{:s}' is no longer on the page; ranked the {:d} {:s}".format(
                preferred, len(pool), "American release(s)" if american else "release(s)"
            ),
        ), False
    american = [release for release in releases if _PREFERRED_RELEASE_WORD in release.name.casefold()]
    if len(american) == 1:
        return tuple(american), ("chose the American release: {:s}".format(american[0].name),), False
    if not american and len(releases) == 1:
        return releases, ("no American release listed; chose the first: {:s}".format(releases[0].name),), False
    return tuple(american or releases), (), False


def _pair_best_release(
    disc: DiscFacts,
    film: FilmComparison,
    candidates: Tuple[Optional[Release], ...],
    basis: Tuple[str, ...],
    longest_key: Optional[str],
    names_by_key: Dict[str, Set[str]],
    disc_format: Optional[str],
    pinned_disc: Optional[int] = None,
    confine_to_release: bool = False,
) -> _PageOutcome:
    """Pair the scan against each candidate release and keep the one placing the most titles at the
    closest runtimes — the fit the pages rank on — ties to the earlier release on the page. A page
    listing one release pairs against it as it always did; several cite the comparison the way the
    pages do, so the record says why one edition beat another. `pinned_disc` and `confine_to_release`
    carry the user's navigation into the pairing: how far sibling combining reaches (see
    `_match_against_release`)."""
    best: Optional[_PageOutcome] = None
    best_key: Optional[Tuple[int, int, int, int]] = None
    verdicts: List[str] = []
    for position, release in enumerate(candidates):
        matched_disc, title_matches, match_evidence = _match_against_release(
            disc, release, film, names_by_key, disc_format,
            pinned_disc=pinned_disc, confine_to_release=confine_to_release,
        )
        placed, paired, delta = _page_fit(longest_key, title_matches)
        verdicts.append(
            "release {:s} placed {:d}/{:d} title(s){:s}".format(
                release.name if release is not None else "none",
                paired,
                len(title_matches),
                "" if placed else ", main feature unplaced",
            )
        )
        key = (1 if placed else 0, paired, -delta, -position)
        if best_key is None or key > best_key:
            best = _PageOutcome(
                film=film,
                release=release,
                disc=matched_disc,
                title_matches=title_matches,
                evidence=basis + match_evidence,
                placed_main=placed,
                paired=paired,
                delta=delta,
            )
            best_key = key
    if best is None:  # the candidate pool is never empty; the type checker cannot see that
        raise AssertionError("a film page always carries a release candidate")
    if len(candidates) > 1:
        best = replace(
            best,
            evidence=best.evidence
            + (
                "compared {:d} release(s): {:s} — chose {:s}".format(
                    len(candidates),
                    "; ".join(verdicts),
                    best.release.name if best.release is not None else "none",
                ),
            ),
        )
    return best


# -- title pairing --------------------------------------------------------------------------------


def _match_against_release(
    disc: DiscFacts, release: Optional[Release], film: FilmComparison, names_by_key: Dict[str, Set[str]],
    disc_format: Optional[str], pinned_disc: Optional[int] = None, confine_to_release: bool = False,
) -> Tuple[Optional[Disc], Tuple[TitleMatch, ...], Tuple[str, ...]]:
    """Pair the scan's titles against the release, on the disc that fits them best.

    A release can hold several discs; the scan is one physical disc, so each candidate disc is scored
    by whether it places the scan's longest title — the page-level philosophy at disc scale: a disc
    carrying the film beats a busier one that is not — then by carrying the disc's own format (a 4K
    scan wants the 4K disc's listing even where the page files the extras under a sibling), then by
    how many titles it pairs, then by how close, and film-ness breaks the last ties. The score is on
    the disc's own listing, before any rescue. Each candidate's missing feature runtimes are cross-filled from its sibling discs
    first, so a disc whose page lists a feature without a runtime — or only as a group — can still
    pair (Approach 3); after the winner is chosen, the titles its listing left unresolved are
    matched from the sibling features it does not cover. Titles the listing left unresolved also pair
    against the page's timed commentary entries: the exact runtime is what tells an entry from the
    track it rides, so only an exact match places (`_commentary_entry_placements`).

    The user's navigation sets how far that sibling combining reaches. `pinned_disc` — a disc pick —
    narrows the candidates to that disc and isolates it: no siblings at all, so its titles answer
    only for its own listing. `confine_to_release` — a release pick without a disc — confines the
    siblings to that release's own discs. Neither set (the combined match, a page pick) spans the
    page's releases. A disc number the release no longer lists falls back to the release's discs,
    confined, cited in the evidence. Siblings of another disc type never combine in: see
    `_collect_siblings`.
    """
    if release is None:
        return None, tuple(_unmatched(title) for title in disc.titles), ("no release to match against",)
    if not release.discs:
        return None, tuple(_unmatched(title) for title in disc.titles), ("the release lists no discs",)

    longest_key = _longest_key(disc)
    candidates = release.discs
    scope_notes: List[str] = []
    isolated = False
    if pinned_disc is not None:
        chosen = tuple(candidate for candidate in release.discs if candidate.number == pinned_disc)
        if chosen:
            candidates = chosen
            isolated = True
            scope_notes.append("isolated to disc {:d} — paired against its own listing only".format(pinned_disc))
        else:
            scope_notes.append(
                "the release lists no disc {:d} — the release's own discs stand".format(pinned_disc)
            )
            confine_to_release = True
    best_score: Optional[Tuple[int, bool, int, int, bool]] = None
    best = _Pairing(candidates[0], tuple(_unmatched(t) for t in disc.titles), (), (), {}, {}, ())
    for candidate in candidates:
        siblings = (
            ()
            if isolated
            else _collect_siblings(
                film, release, candidate.number,
                disc_format=disc_format, same_release_only=confine_to_release,
            )
        )
        features, notes, crossfill_evidence = _cross_fill(_flatten_features(candidate.features), siblings)
        assigned, deltas, chapter_assigned, name_assigned, cut_assigned, swap_notes = _assign_titles(
            disc.titles, features, names_by_key
        )
        entries = _timed_commentary_entries(candidate, release)
        entry_assigned = _commentary_entry_placements(disc.titles, assigned, entries)
        title_matches = _build_title_matches(
            disc.titles, features, names_by_key, assigned, deltas, notes, chapter_assigned, name_assigned,
            cut_assigned, swap_notes, entries, entry_assigned,
        )
        matched = sum(1 for match in title_matches if match.selected is not None or match.candidates)
        total_delta = sum(match.runtime_delta for match in title_matches if match.runtime_delta is not None)
        main_placed = any(
            match.scan_local_key == longest_key and match.feature is not None for match in title_matches
        )
        format_ok = _format_matches(disc_format, candidate.format)
        score = (main_placed, format_ok, matched, -total_delta, candidate.is_film)
        if best_score is None or score > best_score:
            best_score = score
            best = _Pairing(candidate, title_matches, crossfill_evidence, features, deltas, assigned, siblings)

    rescued_matches, rescue_evidence = _rescue_unmatched(
        disc.titles, best.features, best.matches, best.deltas, best.assigned, best.siblings
    )
    evidence = ["paired against disc {:d} of the release".format(best.disc.number)]
    evidence.extend(scope_notes)
    evidence.extend(best.crossfill_evidence)
    evidence.extend(rescue_evidence)
    return best.disc, rescued_matches, tuple(evidence)


def _flatten_features(features: Sequence[Feature]) -> Tuple[Feature, ...]:
    """A disc's features with grouped children folded in, so a play-all and its pieces can both pair."""
    flat: List[Feature] = []
    for feature in features:
        flat.append(feature)
        flat.extend(_flatten_features(feature.children))
    return tuple(flat)


# -- sibling cross-fill ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Sibling:
    """One feature of a sibling disc of the page, available to cross-fill a missing runtime from."""

    release_name: str
    disc_number: int
    feature: Feature


def _feature_identity(title: str) -> str:
    """The identity a feature is cross-filled under: its title casefolded, parentheticals dropped and
    whitespace collapsed, so "Mask Test (with optional commentary)" and "Mask Test" are one feature."""
    text = re.sub(r"\([^)]*\)", " ", title)
    return re.sub(r"\s+", " ", text.casefold()).strip()


def _collect_siblings(
    film: FilmComparison,
    release: Release,
    exclude_disc_number: int,
    disc_format: Optional[str] = None,
    same_release_only: bool = False,
) -> Tuple[_Sibling, ...]:
    """The features closest-first that combining may draw on: the chosen release's other discs, then
    — when combining reaches past the release — the page's other releases.

    The page was fetched already, so siblings cost no extra requests. The disc being cross-filled is
    excluded — a feature never fills itself. `same_release_only` confines the pool to the paired
    release's own discs — the reach a release pick isolates to. A scan of a known disc type combines
    only with siblings of that type: a 4K scan's runtimes fill from the page's 4K discs alone, and a
    sibling of another type — or of no stated type — stands out. A scan of unknown type has no basis
    to filter on and keeps every sibling.
    """
    same_release: List[_Sibling] = []
    other_releases: List[_Sibling] = []
    for candidate_release in film.releases:
        if same_release_only and candidate_release is not release:
            continue
        for candidate in candidate_release.discs:
            if candidate_release is release and candidate.number == exclude_disc_number:
                continue
            if disc_format is not None and normalize_format(candidate.format) != disc_format:
                continue
            bucket = same_release if candidate_release is release else other_releases
            for feature in _flatten_features(candidate.features):
                bucket.append(_Sibling(candidate_release.name, candidate.number, feature))
    return tuple(same_release + other_releases)


def _group_parts(feature: Feature, siblings: Sequence[_Sibling]) -> Tuple[Tuple[_Sibling, Feature], ...]:
    """The pieces of a grouped feature, from the closest sibling disc that names any of them.

    A feature with no runtime can still be a group: its title names several features the sibling
    release lists separately ("Photo Gallery with Audio Introduction ..." over a sibling's "Photo
    Gallery" and "Optional introduction ..."). Only siblings with a runtime count — another copy of
    the group without one fills nothing. The closest sibling that names a piece carries the split;
    pieces from farther siblings are not mixed in.
    """
    linked = [
        (sibling, sibling.feature)
        for sibling in siblings
        if sibling.feature.runtime_seconds is not None and _titles_name_the_same(sibling.feature.title, feature.title)
    ]
    if not linked:
        return ()
    # Closest means the closest disc, not the closest feature: every piece of the group comes from
    # the one sibling disc that names any of them.
    closest = (linked[0][0].release_name, linked[0][0].disc_number)
    return tuple((sibling, part) for sibling, part in linked if (sibling.release_name, sibling.disc_number) == closest)


def _titles_name_the_same(one: str, two: str) -> bool:
    """Whether two feature titles name the same content, loosely: one contains the other, or most of
    the shorter one's words appear in the longer. Exact identity is checked before this is called."""
    a = _feature_identity(one)
    b = _feature_identity(two)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    words_a = a.split()
    words_b = b.split()
    shorter, longer = (words_a, words_b) if len(words_a) <= len(words_b) else (words_b, words_a)
    shared = sum(1 for word in shorter if word in longer)
    return shared / len(shorter) >= GROUP_LINK_MIN_OVERLAP


def _cross_fill(
    features: Sequence[Feature], siblings: Sequence[_Sibling]
) -> Tuple[Tuple[Feature, ...], Dict[int, str], Tuple[str, ...]]:
    """Give a disc's missing feature runtimes from the listing itself and the siblings that have them.

    Three shapes, in order. A "+"-joined runtime entry expands into one feature per part — the disc
    carries them as separate titles — each keeping the entry's title, ahead of any sibling shape. A
    feature a sibling lists under the same name takes that sibling's runtime, filled only when every
    sibling naming it agrees on one value — siblings that disagree leave it unfilled and are flagged,
    never averaged or guessed. A feature no sibling names but whose title groups several of theirs
    ("Photo Gallery with Audio Introduction ..." over a sibling's "Photo Gallery" and "Optional
    introduction ...") is replaced by those pieces, so the titles the disc really carries can pair.
    A runtime the page lists itself is never overwritten.

    Returns the enriched features, {feature index: note} for the features whose runtime came from
    elsewhere — a sibling fill or split piece, or one part of a combined-runtime entry — and the
    disc-level evidence lines.
    """
    by_identity: Dict[str, List[Tuple[_Sibling, int]]] = {}
    for sibling in siblings:
        runtime = sibling.feature.runtime_seconds
        if runtime is None:
            continue
        by_identity.setdefault(_feature_identity(sibling.feature.title), []).append((sibling, runtime))

    enriched: List[Feature] = []
    notes: Dict[int, str] = {}
    evidence: List[str] = []
    filled = 0
    for feature in features:
        if feature.runtime_seconds is not None:
            enriched.append(feature)
            continue
        if feature.runtime_parts_seconds:
            part_runtimes = feature.runtime_parts_seconds
            for number, part_runtime in enumerate(part_runtimes, 1):
                enriched.append(replace(feature, runtime_seconds=part_runtime))
                note = "part {:d} of {:d} of a combined-runtime feature".format(number, len(part_runtimes))
                notes[len(enriched) - 1] = note
            evidence.append(
                "combined-runtime feature '{:s}' expanded into {:d} part(s)".format(feature.title, len(part_runtimes))
            )
            continue
        naming = by_identity.get(_feature_identity(feature.title), [])
        runtimes = {runtime for _, runtime in naming}
        if len(runtimes) == 1:
            sibling, runtime = naming[0]
            enriched.append(replace(feature, runtime_seconds=runtime))
            notes[len(enriched) - 1] = "runtime cross-filled from disc {:d} of '{:s}'".format(
                sibling.disc_number, sibling.release_name
            )
            filled += 1
        elif len(runtimes) > 1:
            evidence.append(
                "siblings disagree on '{:s}': {:s}; left unfilled".format(
                    feature.title, ", ".join("{:d}s".format(value) for value in sorted(runtimes))
                )
            )
            enriched.append(feature)
        else:
            parts = _group_parts(feature, siblings)
            if parts:
                for sibling, part in parts:
                    enriched.append(part)
                    notes[len(enriched) - 1] = "feature split in from disc {:d} of '{:s}'".format(
                        sibling.disc_number, sibling.release_name
                    )
                evidence.append(
                    "grouped feature '{:s}' split into {:d} piece(s) from disc {:d} of '{:s}'".format(
                        feature.title, len(parts), parts[0][0].disc_number, parts[0][0].release_name
                    )
                )
            else:
                enriched.append(feature)
    if filled:
        evidence.insert(0, "{:d} feature runtime(s) cross-filled from sibling discs".format(filled))
    return tuple(enriched), notes, tuple(evidence)


@dataclass(frozen=True)
class _Pairing:
    """One candidate disc's pairing result, kept whole so the winner's artifacts can feed the
    sibling-rescue pass after the disc is chosen."""

    disc: Disc
    matches: Tuple[TitleMatch, ...]
    crossfill_evidence: Tuple[str, ...]
    features: Tuple[Feature, ...]
    deltas: Dict[int, List[Tuple[int, int]]]
    assigned: Dict[int, Tuple[int, int]]
    siblings: Tuple[_Sibling, ...]


def _rescue_unmatched(
    titles: Sequence[TitleFacts],
    features: Sequence[Feature],
    matches: Sequence[TitleMatch],
    deltas: Dict[int, List[Tuple[int, int]]],
    assigned: Dict[int, Tuple[int, int]],
    siblings: Sequence[_Sibling],
) -> Tuple[Tuple[TitleMatch, ...], Tuple[str, ...]]:
    """Match the titles the release's own listing left unresolved to sibling features of the page.

    A title is rescued when no feature of the chosen disc is free for it — the listing has nothing
    within tolerance, or everything close is held by another title, or the commentary-entry pass
    placed it — and a sibling disc lists a feature within tolerance whose name the listing does not
    already cover. Candidates are assigned
    closest-first and one-to-one, so a feature a better-fitting title claims is not offered to a
    worse one; the same ambiguity margin and runtime bands apply, and every pairing cites the disc
    and release the feature came from. The page lists one feature per pressing, so the sibling pool
    holds duplicates of a single feature across the page's releases; candidates collapse to one per
    feature identity before the ambiguity check — two listings of one feature are not two features
    to choose between, and counting them would leave every rescue ambiguous. Returns the enriched
    matches and the disc-level evidence.
    """
    taken = {feature_index for feature_index, _ in assigned.values()}
    targets = [
        title_index
        for title_index in range(len(titles))
        if title_index not in assigned
        and matches[title_index].feature is None
        and all(feature_index in taken for _, feature_index in deltas.get(title_index, []))
    ]
    if not targets:
        return tuple(matches), ()

    pool_ids = {_feature_identity(feature.title) for feature in features}
    available: List[_Sibling] = [
        sibling
        for sibling in siblings
        if sibling.feature.runtime_seconds is not None
        and _feature_identity(sibling.feature.title) not in pool_ids
    ]
    candidates_by_title: Dict[int, List[Tuple[int, int]]] = {}
    pairs: List[Tuple[int, int, int]] = []
    for title_index in targets:
        duration = titles[title_index].duration_seconds
        if duration is None:
            continue
        candidates: List[Tuple[int, int]] = []
        for sibling_index, sibling in enumerate(available):
            runtime = sibling.feature.runtime_seconds
            if runtime is None:
                continue
            delta = abs(duration - runtime)
            if _within_runtime_tolerance(delta, runtime):
                candidates.append((delta, sibling_index))
        candidates.sort()
        distinct: List[Tuple[int, int]] = []
        seen: Set[str] = set()
        for delta, sibling_index in candidates:
            identity = _feature_identity(available[sibling_index].feature.title)
            if identity in seen:
                continue
            seen.add(identity)
            distinct.append((delta, sibling_index))
        candidates = distinct
        candidates_by_title[title_index] = candidates
        for delta, sibling_index in candidates:
            pairs.append((delta, title_index, sibling_index))
    pairs.sort()

    rescued: Dict[int, int] = {}
    used: Set[int] = set()
    for delta, title_index, sibling_index in pairs:
        if title_index in rescued or sibling_index in used:
            continue
        rescued[title_index] = sibling_index
        used.add(sibling_index)

    enriched = list(matches)
    paired = 0
    for title_index, sibling_index in rescued.items():
        sibling = available[sibling_index]
        feature = sibling.feature
        duration = titles[title_index].duration_seconds
        runtime = feature.runtime_seconds
        if duration is None or runtime is None:  # candidates require both; the guard is for the type
            continue
        title_candidates = candidates_by_title[title_index]
        delta = abs(duration - runtime)
        options = tuple(
            MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=available[other].feature.title,
                confidence=_runtime_confidence(candidate_delta),
                runtime_seconds=available[other].feature.runtime_seconds,
                parent_title=available[other].feature.parent_title,
            )
            for candidate_delta, other in title_candidates[:MAX_CANDIDATES]
        )
        # The same honesty rule as the main pass: runtime cannot separate sibling features that sit
        # within the margin of each other, so the title is left for review rather than guessed.
        ambiguous = (
            len(title_candidates) >= 2
            and (title_candidates[1][0] - title_candidates[0][0]) <= AMBIGUITY_MARGIN_SECONDS
            and not (delta == 0 and title_candidates[1][0] > 0)
        )
        if ambiguous:
            enriched[title_index] = replace(
                matches[title_index],
                candidates=options,
                selected=None,
                feature=None,
                runtime_delta=delta,
                evidence=(
                    "runtime within {:d}s of {:d} sibling feature(s); ambiguous, left for review".format(
                        RUNTIME_CLOSE_SECONDS, len(title_candidates)
                    ),
                ),
            )
            continue
        paired += 1
        enriched[title_index] = replace(
            matches[title_index],
            candidates=options,
            selected=MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=feature.title,
                confidence=_runtime_confidence(delta),
                runtime_seconds=feature.runtime_seconds,
                parent_title=feature.parent_title,
            ),
            feature=feature,
            runtime_delta=delta,
            evidence=(
                "runtime within {:d}s of {:s}".format(delta, _describe_feature(feature)),
                "feature not on the chosen disc — from disc {:d} of '{:s}'".format(
                    sibling.disc_number, sibling.release_name
                ),
            ),
        )
    evidence: Tuple[str, ...] = ()
    if paired:
        evidence = (
            "{:d} title(s) matched from sibling discs — features the chosen disc does not list".format(paired),
        )
    return tuple(enriched), evidence


def _assign_titles(
    titles: Sequence[TitleFacts], features: Sequence[Feature], names_by_key: Dict[str, Set[str]]
) -> Tuple[
    Dict[int, Tuple[int, int]], Dict[int, List[Tuple[int, int]]], Dict[int, Tuple[int, int]],
    Dict[int, Tuple[int, int]], Dict[int, Tuple[int, int]], Dict[int, str]
]:
    """Greedily pair titles to features, closest runtime first, each feature used at most once.

    Returns the assignment {title index: (feature index, delta)} — the delta is runtime seconds for
    a runtime pairing, the chapter count for a chapter pairing — and, per title, every (delta,
    feature index) within tolerance sorted best-first; that second list is what the ambiguity check
    reads to decide whether runtime points at one feature clearly or several. The third value names
    the titles the chapter pass placed: titles the runtime left unassigned pair to image-only
    features by chapter count, exact counts first, each feature used at most once. The fourth names
    the titles the name pass placed: what the runtime and chapter passes cannot touch pair on their
    label's words (see `_name_pair_candidates`), the delta slot carrying the overlap count. The
    fifth names the titles the cut-order pass placed: runtime-less cuts on the page mirroring the
    disc's leftover feature-length titles, the shortest standing as the theatrical one (see
    `_cut_order_placements`). The sixth maps a title to its evidence note when two of those
    placements tied at the same chapter fit and the neighboring titles' groups exchanged them (see
    `_swap_tied_chapter_placements`).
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

    chapter_pairs: List[Tuple[int, int, int]] = []
    for title_index, title in enumerate(titles):
        if title_index in assigned:
            continue
        for delta, feature_index in _chapter_candidates(title, features):
            chapter_pairs.append((delta, title_index, feature_index))
    chapter_pairs.sort()
    chapter_assigned: Dict[int, Tuple[int, int]] = {}
    for delta, title_index, feature_index in chapter_pairs:
        if title_index in assigned or feature_index in used_features:
            continue
        assigned[title_index] = (feature_index, delta)
        used_features.add(feature_index)
        chapter_assigned[title_index] = (feature_index, delta)
    name_assigned: Dict[int, Tuple[int, int]] = {}
    for overlap, title_index, feature_index in _name_pair_candidates(titles, features, names_by_key):
        if title_index in assigned or feature_index in used_features:
            continue
        assigned[title_index] = (feature_index, overlap)
        used_features.add(feature_index)
        name_assigned[title_index] = (feature_index, overlap)
    cut_assigned: Dict[int, Tuple[int, int]] = {}
    for title_index, feature_index in _cut_order_placements(titles, features, assigned, used_features):
        if title_index in assigned or feature_index in used_features:
            continue
        assigned[title_index] = (feature_index, 0)
        used_features.add(feature_index)
        cut_assigned[title_index] = (feature_index, 0)
    swap_notes = _swap_tied_chapter_placements(titles, features, assigned, chapter_assigned)
    return assigned, deltas_by_title, chapter_assigned, name_assigned, cut_assigned, swap_notes


def _swap_tied_chapter_placements(
    titles: Sequence[TitleFacts],
    features: Sequence[Feature],
    assigned: Dict[int, Tuple[int, int]],
    chapter_assigned: Dict[int, Tuple[int, int]],
) -> Dict[int, str]:
    """Exchange two chapter placements that fit each other's feature just as well when the titles
    around them flow the other way.

    The chapter greedy settles a perfect tie in page order, which is arbitrary: two titles whose
    chapter counts equal two image-only features' counts fit either way at the same cost. Disc
    titles flow through the page's groups in order, so the immediate neighbors' matched headings
    vote on the exchange: it happens when one side's neighbors sit under the heading the swap would
    give that title and neither side's neighbors argue for keeping. Each title takes part in at
    most one exchange; without neighbor evidence the page order stands. Returns the evidence note
    per exchanged title."""
    notes: Dict[int, str] = {}
    exchanged: Set[int] = set()
    for i, j in combinations(sorted(chapter_assigned), 2):
        if i in exchanged or j in exchanged:
            continue
        count_i, count_j = titles[i].chapter_count, titles[j].chapter_count
        held_i, held_j = assigned[i][0], assigned[j][0]
        images_i, images_j = features[held_i].image_count, features[held_j].image_count
        if count_i is None or count_j is None or images_i is None or images_j is None:
            continue
        # The exchange must fit both titles' counts and cost no chapter fit overall.
        trade_i, trade_j = abs(count_i - images_j), abs(count_j - images_i)
        if trade_i > CHAPTER_TOLERANCE or trade_j > CHAPTER_TOLERANCE:
            continue
        if trade_i + trade_j != abs(count_i - images_i) + abs(count_j - images_j):
            continue
        heading_i = (features[held_i].parent_title or "").casefold()
        heading_j = (features[held_j].parent_title or "").casefold()
        if not heading_i or not heading_j or heading_i == heading_j:
            continue
        pro_i, against_i = _group_votes(features, assigned, i, j, heading_j, heading_i)
        pro_j, against_j = _group_votes(features, assigned, j, i, heading_i, heading_j)
        if (pro_i > against_i and pro_j >= against_j) or (pro_j > against_j and pro_i >= against_i):
            assigned[i], assigned[j] = (held_j, trade_i), (held_i, trade_j)
            chapter_assigned[i], chapter_assigned[j] = assigned[i], assigned[j]
            note = "neighboring titles group with this feature's heading, not the equally-fitting alternative"
            notes[i] = note
            notes[j] = note
            exchanged.update((i, j))
    return notes


def _group_votes(
    features: Sequence[Feature],
    assigned: Dict[int, Tuple[int, int]],
    title_index: int,
    other: int,
    wanted: str,
    held: str,
) -> Tuple[int, int]:
    """(flowing with, flowing against) among the immediate neighbors of one tied title: each
    neighbor whose matched feature sits under the heading the swap would give it (`wanted`) votes
    with the exchange, under the heading it holds (`held`) against."""
    pro = against = 0
    for neighbor in (title_index - 1, title_index + 1):
        if neighbor == other or neighbor not in assigned:
            continue
        heading = (features[assigned[neighbor][0]].parent_title or "").casefold()
        if heading == wanted:
            pro += 1
        elif heading == held:
            against += 1
    return pro, against


def _within_runtime_tolerance(delta: int, feature_runtime: int) -> bool:
    """Whether a runtime delta is close enough to pair: within the absolute bound and within a
    fraction of the feature's own length, so the bound never bridges a short stub to a longer extra."""
    return delta <= RUNTIME_TOLERANCE_SECONDS and delta <= RUNTIME_RATIO_TOLERANCE * feature_runtime


def _candidate_deltas(title: TitleFacts, features: Sequence[Feature]) -> List[Tuple[int, int]]:
    """(delta seconds, feature index) for every feature within tolerance, best first."""
    if title.duration_seconds is None:
        return []
    candidates: List[Tuple[int, int]] = []
    for feature_index, feature in enumerate(features):
        if feature.runtime_seconds is None:
            continue
        delta = abs(title.duration_seconds - feature.runtime_seconds)
        if _within_runtime_tolerance(delta, feature.runtime_seconds):
            candidates.append((delta, feature_index))
    candidates.sort()
    return candidates


def _chapter_candidates(title: TitleFacts, features: Sequence[Feature]) -> List[Tuple[int, int]]:
    """(chapter delta, feature index) for every image-only feature within tolerance, best first."""
    if title.chapter_count is None:
        return []
    candidates: List[Tuple[int, int]] = []
    for feature_index, feature in enumerate(features):
        if feature.runtime_seconds is not None or feature.image_count is None:
            continue
        delta = abs(title.chapter_count - feature.image_count)
        if delta <= CHAPTER_TOLERANCE:
            candidates.append((delta, feature_index))
    candidates.sort()
    return candidates


def name_tokens(text: str) -> Set[str]:
    """The content words of a name or label: casefolded, punctuation and apostrophes stripped,
    articles and conjunctions dropped — the vocabulary the name-overlap pairing compares."""
    words = re.split(r"[^a-z0-9]+", text.casefold().replace("'", ""))
    return {word for word in words if word and word not in _NAME_STOPWORDS}


def _name_pair_candidates(
    titles: Sequence[TitleFacts],
    features: Sequence[Feature],
    names_by_key: Dict[str, Set[str]],
) -> List[Tuple[int, int, int]]:
    """(overlap count, title index, feature index) for every unambiguous name pairing, best first.

    A feature with neither runtime nor image count pairs on nothing else, and its label's content
    words are the pairing: "The Film - Director's Cut" against a title the precision layer named
    "(Director's Cut)". The title's own names join the precision row's description. A title whose
    names fit several features equally, or a feature whose best title ties with another, stands
    down — the overlap is as loose as runtime at telling those apart.
    """
    overlaps: List[Tuple[int, int, int]] = []
    for title_index, title in enumerate(titles):
        names = name_tokens(title.original_name) | names_by_key.get(title.scan_local_key, frozenset())
        if not names:
            continue
        for feature_index, feature in enumerate(features):
            if (
                feature.runtime_seconds is not None
                or feature.runtime_parts_seconds
                or feature.image_count is not None
            ):
                continue
            overlap = len(names & name_tokens(feature.title))
            if overlap >= NAME_PAIR_MIN_OVERLAP:
                overlaps.append((overlap, title_index, feature_index))
    by_title: Dict[int, List[Tuple[int, int]]] = {}
    by_feature: Dict[int, List[Tuple[int, int]]] = {}
    for overlap, title_index, feature_index in overlaps:
        by_title.setdefault(title_index, []).append((overlap, feature_index))
        by_feature.setdefault(feature_index, []).append((overlap, title_index))
    pairs: List[Tuple[int, int, int]] = []
    for title_index, options in by_title.items():
        options.sort(key=lambda option: (-option[0], option[1]))
        top = options[0][0]
        if sum(1 for overlap, _ in options if overlap == top) != 1:
            continue
        feature_index = options[0][1]
        feature_options = by_feature[feature_index]
        feature_options.sort(key=lambda option: (-option[0], option[1]))
        if feature_options[0][0] != top or sum(1 for overlap, _ in feature_options if overlap == top) != 1:
            continue
        pairs.append((top, title_index, feature_index))
    pairs.sort(key=lambda pair: (-pair[0], pair[1]))
    return pairs


def _name_corroborated(
    title: TitleFacts,
    free: List[Tuple[int, int]],
    features: Sequence[Feature],
    names_by_key: Dict[str, Set[str]],
    corroborated: Set[int],
) -> Optional[Tuple[int, int]]:
    """(delta, feature index) of the one free candidate the title's names single out when runtime
    cannot separate them, or None when the overlap does not single one out. The name pass's own
    vocabulary and bar: content words shared with the label, at least NAME_PAIR_MIN_OVERLAP of
    them, no other candidate tying the best, and no feature an earlier title's corroboration
    already claimed."""
    names = name_tokens(title.original_name) | names_by_key.get(title.scan_local_key, frozenset())
    if not names:
        return None
    overlaps = [
        (len(names & name_tokens(features[other].title)), delta, other)
        for delta, other in free
        if other not in corroborated
    ]
    if not overlaps:
        return None
    overlaps.sort(key=lambda item: (-item[0], item[1]))
    top = overlaps[0]
    if top[0] < NAME_PAIR_MIN_OVERLAP:
        return None
    if sum(1 for overlap, _, _ in overlaps if overlap == top[0]) != 1:
        return None
    return top[1], top[2]


def _cut_order_placements(
    titles: Sequence[TitleFacts],
    features: Sequence[Feature],
    assigned: Dict[int, Tuple[int, int]],
    used_features: Set[int],
) -> List[Tuple[int, int]]:
    """(title index, feature index) pairs for the disc's cuts when the page names them without
    runtimes: the theatrical cut runs shorter than the film's other cuts, so the shortest of the
    disc's feature-length titles stands as the theatrical one.

    The guess rests on the page's words and the disc's shape: two or more cut features the runtime
    and chapter passes could not touch, exactly one of them theatrical, and the disc's unassigned
    titles clustering to the same count within the window of the disc's longest — cuts of one film
    run within half an hour of it. The shortest-is-theatrical assumption carries the theatrical
    placement at any cut count; the page's other cut pairs only when it names exactly two, since
    beyond that nothing says which cut runs longer. No theatrical anchor, a shape the disc does
    not mirror, or titles tying at the shortest: the guess stands down and the cuts wait
    unresolved.
    """
    cut_features = [
        index
        for index, feature in enumerate(features)
        if index not in used_features
        and feature.runtime_seconds is None
        and not feature.runtime_parts_seconds
        and feature.image_count is None
        and not CUT_WORDS.isdisjoint(name_tokens(feature.title))
    ]
    if len(cut_features) < 2:
        return []
    theatrical = [index for index in cut_features if "theatrical" in name_tokens(features[index].title)]
    if len(theatrical) != 1:
        return []
    known = [title.duration_seconds for title in titles if title.duration_seconds is not None]
    if not known:
        return []
    floor = max(known) - CUT_ORDER_WINDOW_SECONDS
    clustered: List[Tuple[int, int]] = []
    for index, title in enumerate(titles):
        duration = title.duration_seconds
        if index in assigned or duration is None or duration < floor:
            continue
        clustered.append((duration, index))
    clustered.sort()
    if len(clustered) != len(cut_features) or clustered[0][0] == clustered[1][0]:
        return []
    placements = [(clustered[0][1], theatrical[0])]
    if len(cut_features) == 2:
        other = next(index for index in cut_features if index != theatrical[0])
        placements.append((clustered[1][1], other))
    return placements


def _timed_commentary_entries(candidate: Disc, release: Release) -> Tuple[Feature, ...]:
    """The candidate disc's and the release's commentary entries that carry a runtime, the disc's
    first: a timed entry describes a title of the disc — the exact runtime is what tells it from
    the track the entry rides — while an untimed one names a track of a title already placed.
    The page repeats entries across its discs and releases; one title and runtime counts once."""
    entries: List[Feature] = []
    seen: Set[Tuple[str, int]] = set()
    for feature in tuple(candidate.commentaries) + tuple(release.commentaries):
        runtime = feature.runtime_seconds
        if runtime is None:
            continue
        key = (feature.title.casefold(), runtime)
        if key in seen:
            continue
        seen.add(key)
        entries.append(feature)
    return tuple(entries)


def _commentary_entry_placements(
    titles: Sequence[TitleFacts], assigned: Dict[int, Tuple[int, int]], entries: Sequence[Feature]
) -> Dict[int, int]:
    """{title index: entry index} for the titles the placement passes left unresolved whose runtime
    exactly matches a timed commentary entry: the page lists those under the commentaries because
    they carry optional commentary, and the exact runtime says which title the entry describes.
    Each entry is used at most once, in title order."""
    placements: Dict[int, int] = {}
    used: Set[int] = set()
    for title_index, title in enumerate(titles):
        if title_index in assigned or title.duration_seconds is None:
            continue
        for entry_index, entry in enumerate(entries):
            if entry_index in used or entry.runtime_seconds is None:
                continue
            if title.duration_seconds == entry.runtime_seconds:
                placements[title_index] = entry_index
                used.add(entry_index)
                break
    return placements


def _build_title_matches(
    titles: Sequence[TitleFacts],
    features: Sequence[Feature],
    names_by_key: Dict[str, Set[str]],
    assigned: Dict[int, Tuple[int, int]],
    deltas_by_title: Dict[int, List[Tuple[int, int]]],
    notes: Dict[int, str],
    chapter_assigned: Dict[int, Tuple[int, int]],
    name_assigned: Dict[int, Tuple[int, int]],
    cut_assigned: Dict[int, Tuple[int, int]],
    swap_notes: Dict[int, str],
    entries: Sequence[Feature],
    entry_assigned: Dict[int, int],
) -> Tuple[TitleMatch, ...]:
    """One TitleMatch per title, in title order, from the assignment and the per-title deltas.

    `notes` maps a feature index to the note that the feature's runtime came from elsewhere — a sibling
    disc (a cross-filled runtime or a split piece) or the entry's own "+"-joined parts; a title paired
    to such a feature carries the note, so the review UI sees the runtime was not the listing's own.
    `chapter_assigned` marks the titles the chapter pass placed on
    an image-only feature; those are built from the chapter counts instead of the runtime deltas.
    `name_assigned` marks the titles the name pass placed on a listing with neither runtime nor
    image count; those carry the label as their selected evidence and no runtime delta.
    `cut_assigned` marks the titles the cut-order pass placed on two runtime-less cuts; those carry
    the label as their selected evidence and no runtime delta, the evidence naming the guess.
    `swap_notes` marks the titles whose tied chapter placement the neighboring titles' groups
    exchanged; those carry the note in their evidence.
    `entry_assigned` marks the titles the commentary-entry pass placed on a timed commentary
    entry; those carry the entry as their match, the exact runtime their evidence.
    `names_by_key` carries the precision rows' names for the ambiguity tie-break: when runtime
    leaves an assigned title between free features, the one whose label words the title's names
    single out takes the selection instead of the review wait (see `_name_corroborated`).
    Titles the runtime placed also see the image-only features their chapter count fits among their
    candidates — an exact runtime pairing can be a coincidence the chapter count exposes.
    """
    taken = {feature_index for feature_index, _ in assigned.values()}
    corroborated: Set[int] = set()
    matches: List[TitleMatch] = []
    for title_index, title in enumerate(titles):
        deltas = deltas_by_title.get(title_index, [])
        if title_index in chapter_assigned:
            match = _chapter_match(title, features, taken, chapter_assigned[title_index], len(deltas))
            swap_note = swap_notes.get(title_index)
            if swap_note is not None:
                match = replace(match, evidence=match.evidence + (swap_note,))
            matches.append(match)
            continue
        if title_index in name_assigned:
            feature = features[name_assigned[title_index][0]]
            candidate = MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=feature.title,
                confidence=None,
                named=True,
                runtime_seconds=feature.runtime_seconds,
                parent_title=feature.parent_title,
            )
            matches.append(
                TitleMatch(
                    scan_local_key=title.scan_local_key,
                    candidates=(candidate,),
                    selected=candidate,
                    feature=feature,
                    runtime_delta=None,
                    evidence=(
                        'the page lists no runtime for "{:s}"; its label\'s words match the title\'s names'.format(
                            feature.title
                        ),
                    ),
                )
            )
            continue
        if title_index in cut_assigned:
            feature = features[cut_assigned[title_index][0]]
            candidate = MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=feature.title,
                confidence=None,
                named=True,
                runtime_seconds=feature.runtime_seconds,
                parent_title=feature.parent_title,
            )
            if "theatrical" in name_tokens(feature.title):
                guess = "the shorter title stands as the theatrical cut"
            else:
                guess = "the longer title stands as the other cut"
            matches.append(
                TitleMatch(
                    scan_local_key=title.scan_local_key,
                    candidates=(candidate,),
                    selected=candidate,
                    feature=feature,
                    runtime_delta=None,
                    evidence=("the page lists no runtime for the disc's cuts; {:s}".format(guess),),
                )
            )
            continue
        if title_index in entry_assigned:
            entry = entries[entry_assigned[title_index]]
            candidate = MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=entry.title,
                confidence=_runtime_confidence(0),
                named=True,
                runtime_seconds=entry.runtime_seconds,
                parent_title=entry.parent_title,
            )
            matches.append(
                TitleMatch(
                    scan_local_key=title.scan_local_key,
                    candidates=(candidate,),
                    selected=candidate,
                    feature=entry,
                    runtime_delta=0,
                    evidence=(
                        "the page's commentary listing carries {:s} at the title's exact runtime".format(entry.title),
                    ),
                )
            )
            continue
        if not deltas:
            matches.append(_unmatched(title))
            continue
        # Every feature the runtime is close to, best first — the options the review UI can see.
        candidates = tuple(
            MatchCandidate(
                source=SOURCE_DVDIGNORE,
                label=features[feature_index].title,
                confidence=_runtime_confidence(delta),
                runtime_seconds=features[feature_index].runtime_seconds,
                parent_title=features[feature_index].parent_title,
            )
            for delta, feature_index in deltas[:MAX_CANDIDATES]
        )
        # Image-only features the chapter count also fits ride along as alternatives: an exact
        # runtime pairing can be a coincidence the chapter count exposes, and the review UI can
        # only offer what it sees.
        chapter_deltas = _chapter_candidates(title, features)
        if chapter_deltas:
            candidates += tuple(
                MatchCandidate(
                    source=SOURCE_DVDIGNORE,
                    label=features[other].title,
                    confidence=_chapter_confidence(candidate_delta),
                    parent_title=features[other].parent_title,
                )
                for candidate_delta, other in chapter_deltas[:MAX_CANDIDATES]
            )
        chapter_note = _chapter_alternative_note(features, chapter_deltas)
        if title_index not in assigned:
            # The close features were all paired to other titles; there is nothing left for this one.
            evidence = ["every catalog feature within the runtime tolerance was paired to another title"]
            if chapter_note is not None:
                evidence.append(chapter_note)
            matches.append(
                TitleMatch(
                    scan_local_key=title.scan_local_key,
                    candidates=candidates,
                    selected=None,
                    feature=None,
                    runtime_delta=None,
                    evidence=tuple(evidence),
                )
            )
            continue
        feature_index, delta = assigned[title_index]
        feature = features[feature_index]
        # A feature another title already holds is not an alternative for this one, so runtime is
        # weighed only against the features still free — except an exact match with the runner-up
        # strictly further, which runtime separates cleanly (docs/naming-integration.md).
        free = [
            (candidate_delta, other)
            for candidate_delta, other in deltas
            if other == feature_index or other not in taken
        ]
        free_deltas = [candidate_delta for candidate_delta, _ in free]
        ambiguous = (
            len(free_deltas) >= 2
            and (free_deltas[1] - free_deltas[0]) <= AMBIGUITY_MARGIN_SECONDS
            and not (delta == 0 and free_deltas[1] > 0)
        )
        if ambiguous:
            singled = _name_corroborated(title, free, features, names_by_key, corroborated)
            if singled is not None:
                other_delta, other_index = singled
                other = features[other_index]
                corroborated.add(other_index)
                evidence = [
                    "runtime within {:d}s of {:d} features; ambiguous, but {:s}'s words match the "
                    "title's names".format(RUNTIME_CLOSE_SECONDS, len(free_deltas), other.title)
                ]
                if chapter_note is not None:
                    evidence.append(chapter_note)
                matches.append(
                    TitleMatch(
                        scan_local_key=title.scan_local_key,
                        candidates=candidates,
                        selected=MatchCandidate(
                            source=SOURCE_DVDIGNORE,
                            label=other.title,
                            confidence=_runtime_confidence(other_delta),
                            runtime_seconds=other.runtime_seconds,
                            parent_title=other.parent_title,
                        ),
                        feature=other,
                        runtime_delta=other_delta,
                        evidence=tuple(evidence),
                    )
                )
                continue
            evidence = [
                "runtime within {:d}s of {:d} features; ambiguous, left for review".format(
                    RUNTIME_CLOSE_SECONDS, len(free_deltas)
                )
            ]
            if chapter_note is not None:
                evidence.append(chapter_note)
            matches.append(
                TitleMatch(
                    scan_local_key=title.scan_local_key,
                    candidates=candidates,
                    selected=None,
                    feature=None,
                    runtime_delta=delta,
                    evidence=tuple(evidence),
                )
            )
            continue
        evidence = ["runtime within {:d}s of {:s}".format(delta, _describe_feature(feature))]
        note = notes.get(feature_index)
        if note is not None:
            evidence.append(note)
        if chapter_note is not None:
            evidence.append(chapter_note)
        matches.append(
            TitleMatch(
                scan_local_key=title.scan_local_key,
                candidates=candidates,
                selected=MatchCandidate(
                    source=SOURCE_DVDIGNORE,
                    label=feature.title,
                    confidence=_runtime_confidence(delta),
                    runtime_seconds=feature.runtime_seconds,
                    parent_title=feature.parent_title,
                ),
                feature=feature,
                runtime_delta=delta,
                evidence=tuple(evidence),
            )
        )
    return tuple(matches)


def _chapter_alternative_note(
    features: Sequence[Feature], chapter_deltas: Sequence[Tuple[int, int]]
) -> Optional[str]:
    """The evidence note for the image-only feature a title's chapter count fits best: a runtime
    pairing the chapter count also matches can be a coincidence, and the note says why the
    alternative sits among the candidates."""
    if not chapter_deltas:
        return None
    delta, feature_index = chapter_deltas[0]
    feature = features[feature_index]
    images = feature.image_count or 0
    if delta == 0:
        return "chapter count also matches {:s} ({:d} images)".format(feature.title, images)
    return "chapter count is also within {:d} of {:s} ({:d} images)".format(delta, feature.title, images)


def _chapter_placement_note(delta: int, feature: Feature, chapters: Optional[int]) -> str:
    """The evidence note for a title placed on an image-only feature by its chapter count."""
    # A chapter feature always carries an image count; the fallback only quiets the type checker.
    images = feature.image_count or 0
    if delta == 0 and chapters is not None:
        return "chapter count matches the feature's {:d} images".format(images)
    return "chapter count within {:d} of the feature's {:d} images".format(delta, images)


def _chapter_match(
    title: TitleFacts,
    features: Sequence[Feature],
    taken: Set[int],
    assignment: Tuple[int, int],
    runtime_candidate_count: int,
) -> TitleMatch:
    """One title's match through the chapter pass: an image-only feature placed by the title's
    chapter count, with the runtime pass's outcome noted when the runtime had seen the title too.

    The same honesty rule as the runtime pass applies: chapter counts that sit within the ambiguity
    margin of each other cannot be told apart, so the title is left for review rather than guessed —
    except an exact count with a strictly worse runner-up, which counts separates.
    """
    feature_index, delta = assignment
    feature = features[feature_index]
    chapter_candidates = _chapter_candidates(title, features)
    candidates = tuple(
        MatchCandidate(
            source=SOURCE_DVDIGNORE,
            label=features[other].title,
            confidence=_chapter_confidence(candidate_delta),
            parent_title=features[other].parent_title,
        )
        for candidate_delta, other in chapter_candidates[:MAX_CANDIDATES]
    )
    free = [
        candidate_delta
        for candidate_delta, other in chapter_candidates
        if other == feature_index or other not in taken
    ]
    ambiguous = (
        len(free) >= 2
        and (free[1] - free[0]) <= CHAPTER_AMBIGUITY_MARGIN
        and not (delta == 0 and free[1] > 0)
    )
    if ambiguous:
        return TitleMatch(
            scan_local_key=title.scan_local_key,
            candidates=candidates,
            selected=None,
            feature=None,
            runtime_delta=None,
            evidence=(
                "chapter count within {:d} of {:d} image-only features; ambiguous, left for review".format(
                    CHAPTER_TOLERANCE, len(free)
                ),
            ),
        )
    chapters = title.chapter_count
    evidence = [_chapter_placement_note(delta, feature, chapters)]
    if runtime_candidate_count:
        # The title's runtime saw features but placed none on it — they went to other titles or
        # were left ambiguous — so the chapter count is what placed it.
        evidence.append(
            "runtime saw {:d} feature(s) within tolerance but placed none on this title".format(runtime_candidate_count)
        )
    return TitleMatch(
        scan_local_key=title.scan_local_key,
        candidates=candidates,
        selected=MatchCandidate(
            source=SOURCE_DVDIGNORE,
            label=feature.title,
            confidence=_chapter_confidence(delta),
            parent_title=feature.parent_title,
        ),
        feature=feature,
        runtime_delta=None,
        evidence=tuple(evidence),
    )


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


def _chapter_confidence(delta: int) -> float:
    """How much a chapter-count pairing is worth: an exact count is close to a runtime match, an
    off count weaker — chapters are a coarse stand-in for a runtime the page does not list."""
    return 0.7 if delta == 0 else 0.4


def _disc_confidence(
    disc_format: Optional[str], film: Optional[FilmComparison], title_matches: Sequence[TitleMatch]
) -> str:
    """How much the DVDCompare pairing alone is worth, capped at medium — its pairing is runtime-only.

    A fully paired disc is medium, a partial one low, and an unfetched or unpaired one none. A page
    whose format differs from the disc's is a weaker signal still, so it caps at low. Exact
    per-title identity is what earns high, and that is the precision layer's job (_apply_precision
    lifts this result when a TheDiscDB candidate hits).
    """
    if film is None or not title_matches:
        return CONF_NONE
    matched = sum(1 for match in title_matches if match.selected is not None)
    if matched == 0:
        return CONF_NONE
    if disc_format is not None and normalize_format(film.format or "") != disc_format:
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


def _none_match(
    disc: DiscFacts, query: str, candidates: Sequence[SearchResult], evidence: Tuple[str, ...]
) -> DiscMatch:
    """A no-match result: no film or release placed, every title standing unmatched, the reason
    cited in the evidence — what every miss path returns, however the miss came about."""
    return DiscMatch(
        query=query,
        candidates=tuple(candidates),
        film=None,
        release=None,
        disc=None,
        title_matches=tuple(_unmatched(title) for title in disc.titles),
        confidence=CONF_NONE,
        evidence=evidence,
    )