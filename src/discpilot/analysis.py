"""The pipeline wiring: one scan through discinfo → catalog → match → classify → name.

analyze_disc runs the whole chain in one call and returns a DiscAnalysis, the stable result the UI
consumes (docs/auto-naming-plan.md item 10a). Catalog failures degrade the analysis rather than
sink it: a disc still gets classified and named from the scan alone, and every failure is reported
through on_message, never presented as a confident match (docs/naming-integration.md).
"""

import uuid
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Sequence, Tuple

from .catalog.base import CatalogError, CatalogSource, SearchResult
from .catalog.cache import FileCache, default_cache_dir
from .catalog.dvdcompare import DvdCompareCatalog
from .catalog.thediscdb import TheDiscDbCatalog, TheDiscDbMatch
from .classify import MAIN_FEATURE, SelectionPreferences, TitleAssessment, classify_disc
from .commentary import identify_commentaries
from .discinfo import DiscFacts, TitleFacts, disc_facts
from .fingerprint import fingerprint_disc
from .matcher import DiscMatch, MatchSelection, first_title, match_disc
from .naming import JELLYFIN, DiscNaming, NamingStyle, WorkInfo, propose_names
from .sheet import ForcedSheet, SheetError, note_for

if TYPE_CHECKING:
    from .engine.adapter import ScannedTitle
    from .sheet import SheetRow

# The style the pipeline proposes names for until the settings dialog picks one
DEFAULT_STYLE = JELLYFIN


@dataclass(frozen=True)
class DiscAnalysis:
    """One scan run through the whole pipeline: the result type the UI consumes.

    `match` is None when the catalog could not be reached — classification and naming then ran on
    the scan alone. `assessments` and `naming.proposals` align with `facts.titles` one per title,
    keyed by scan_local_key; each assessment carries the commentary identifications the rules
    landed on its title. `naming.style` is the preset the proposals were built for.
    """

    facts: DiscFacts
    match: Optional[DiscMatch]
    assessments: Tuple[TitleAssessment, ...]
    naming: DiscNaming
    work: Optional[WorkInfo] = None


def analyze_disc(
    source: str,
    titles: Sequence["ScannedTitle"],
    *,
    cache: Optional[FileCache] = None,
    catalog: Optional[CatalogSource] = None,
    thediscdb: Optional[TheDiscDbCatalog] = None,
    style: Optional[NamingStyle] = None,
    preferences: Optional[SelectionPreferences] = None,
    rename_commentary: bool = True,
    query: Optional[str] = None,
    disc_label: str = "",
    on_message: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[str], None]] = None,
    selection: Optional[MatchSelection] = None,
    candidates: Sequence[SearchResult] = (),
    precision: Optional[Sequence[TheDiscDbMatch]] = None,
    sheet: Optional[ForcedSheet] = None,
    scan_id: Optional[str] = None,
) -> DiscAnalysis:
    """Run one scanned source through the full naming pipeline and report the trail.

    `source` is the MakeMKV source string the scan came from ("disc:0", "file:/path", ...); a
    "file:" source carries its own folder and is fingerprinted for the TheDiscDB precision layer,
    any other source looks TheDiscDB up by title sizes (the pipeline cannot know a disc's mount
    point). `catalog`/`thediscdb`/`cache` exist for tests, which inject fakes; production leaves
    them None and real clients are built per call. `query` overrides the film title derived from
    the disc's label — for the DVDCompare search and, when the fingerprint and size paths find
    nothing, for TheDiscDB's title search. `disc_label` is the volume label the drive reported
    for a disc source ("" for a file source, or when the engine reported none): the facts carry
    it, and the derived query stands back by it when no title is named — a volume label is
    often an abbreviation of the title, so the longest title's name leads. `on_message` receives
    the one-line summary and any lookup failure — the worker's message log is where the
    checkpoint reads them.

    `on_progress` receives one-line stage messages while the catalog lookups run ("Checking
    TheDiscDB…", a search, a page fetch) — the UI's status line, so a multi-second lookup never
    looks like a frozen app. `selection` pins the match to what the user chose — a film page (and
    optionally a release on it), or the TheDiscDB pairing alone — skipping the search;
    `candidates` carries the search results the pick came from into the result. `precision` skips
    the TheDiscDB lookup entirely and uses the given candidates as-is — an empty tuple means "no
    precision layer, do not look one up", which is how a re-match reuses the scan's earlier hit
    without another round trip. `preferences` carries the selection preferences — which cut is
    preferred when a disc carries several, and how a play-all and its parts are selected — that
    classification's defaults follow. `rename_commentary` off skips the commentary identification
    entirely — no track is labelled a commentary, so none carries a catalog label or a selection keep.
    `sheet` carries the forced-subtitles sheet: None skips the pass entirely, and a
    sheet that cannot be fetched is reported and degrades the analysis like any other source.
    `scan_id` keeps the scan's identity across a re-match: a reused precision
    candidate's pairings are keyed by scan_local_key ("scan_id:title number"), so a
    re-match under a fresh id would drop every pairing.
    """
    report = on_message if on_message is not None else lambda message: None
    progress = on_progress if on_progress is not None else lambda message: None
    facts = disc_facts(scan_id or str(uuid.uuid4()), _source_kind(source), titles, disc_label=disc_label)
    if precision is None:
        progress("Checking TheDiscDB for this disc…")
        precision = _precision_lookup(source, facts, cache, thediscdb, report, title_query=query)
    naming_style = style or DEFAULT_STYLE
    match = _run_match(
        facts,
        cache,
        catalog,
        query,
        precision,
        report,
        selection=selection,
        candidates=candidates,
        group_features=naming_style.group_features,
        progress=progress,
    )
    assessments = _attach_commentaries(
        facts, match, classify_disc(facts, match, preferences=preferences), rename_commentary
    )
    work = _work_info(match)
    assessments = _attach_sheet_hints(facts, assessments, sheet, work, report)
    naming = propose_names(facts, assessments, naming_style, work=work)
    report(_summary(match, assessments, naming))
    return DiscAnalysis(facts=facts, match=match, assessments=assessments, naming=naming, work=work)


# -- the pipeline's stages ------------------------------------------------------------------------


def _source_kind(source: str) -> str:
    """The kind of a MakeMKV source string ("disc" when it carries no prefix), as discinfo expects."""
    return source.split(":", 1)[0] if ":" in source else "disc"


def _precision_lookup(
    source: str,
    facts: DiscFacts,
    cache: Optional[FileCache],
    thediscdb: Optional[TheDiscDbCatalog],
    report: Callable[[str], None],
    title_query: Optional[str] = None,
) -> Tuple[TheDiscDbMatch, ...]:
    """Trusted TheDiscDB candidates for the disc, best-first; () on a miss or a failure.

    A "file:" source fingerprints its own folder; every other source has no folder the pipeline
    can walk (a "disc:0" string does not say where the disc's files live), so the title-size
    probe carries the lookup, and when both content paths find nothing a title search —
    `title_query` when the caller has a typed film title, else the disc's derived one — is
    the last resort. A failure is reported and never sinks the analysis.
    """
    owned = thediscdb is None
    if thediscdb is None:
        thediscdb = TheDiscDbCatalog(cache=cache if cache is not None else FileCache(default_cache_dir()))
    try:
        root = _fingerprint_root(source)
        fingerprint = fingerprint_disc(root) if root else None
        if root and fingerprint is None:
            report("TheDiscDB: no fingerprintable layout under {}; looking up by title sizes".format(root))
        return thediscdb.lookup(facts, fingerprint=fingerprint, title_query=title_query)
    except CatalogError as error:
        report("TheDiscDB lookup failed: {:s} — continuing without the precision layer".format(str(error)))
        return ()
    finally:
        if owned:
            thediscdb.close()


def _fingerprint_root(source: str) -> Optional[str]:
    """The folder a source's files live under, or None when the pipeline cannot see them."""
    kind, _, remainder = source.partition(":")
    return remainder or None if kind == "file" else None


def _run_match(
    facts: DiscFacts,
    cache: Optional[FileCache],
    catalog: Optional[CatalogSource],
    query: Optional[str],
    precision: Sequence[TheDiscDbMatch],
    report: Callable[[str], None],
    *,
    selection: Optional[MatchSelection] = None,
    candidates: Sequence[SearchResult] = (),
    group_features: bool = True,
    progress: Callable[[str], None],
) -> Optional[DiscMatch]:
    """The DVDCompare funnel plus the precision layer, or None when the catalog could not be reached."""
    if catalog is None:
        catalog = DvdCompareCatalog(cache=cache if cache is not None else FileCache(default_cache_dir()))
    try:
        return match_disc(
            facts, catalog, query=query, precision=precision, selection=selection,
            candidates=candidates, group_features=group_features, report=progress,
        )
    except CatalogError as error:
        report("catalog match failed: {:s} — classifying without the match".format(str(error)))
        return None


def _attach_commentaries(
    facts: DiscFacts, match: Optional[DiscMatch], assessments: Sequence[TitleAssessment],
    rename_commentary: bool = True,
) -> Tuple[TitleAssessment, ...]:
    """The assessments with each title's commentary identifications attached: which audio track is
    the commentary, and with what label. The rules rest on the scan alone when the catalog is
    absent, so this runs whatever the match brought. `rename_commentary` off skips the
    identification entirely, leaving every assessment's commentary tracks empty."""
    if not rename_commentary:
        return tuple(assessments)
    identifications = identify_commentaries(facts, match, assessments)
    if not identifications:
        return tuple(assessments)
    return tuple(
        replace(assessment, commentary_tracks=identifications[assessment.scan_local_key])
        if assessment.scan_local_key in identifications
        else assessment
        for assessment in assessments
    )


def _attach_sheet_hints(
    facts: DiscFacts,
    assessments: Sequence[TitleAssessment],
    sheet: Optional[ForcedSheet],
    work: Optional[WorkInfo],
    report: Callable[[str], None],
) -> Tuple[TitleAssessment, ...]:
    """The assessments with each title's forced-subtitles sheet rows attached: the rows the sheet
    carries for the title's name, which the UI surfaces as the title-row alert and answers by
    selecting and flagging the tracks the rows resolve to. The pass itself touches no track. A
    sheet that cannot be fetched degrades it like any other source: the analysis stands, the
    hints do not."""
    if sheet is None:
        return tuple(assessments)
    try:
        sheet.rows()
    except SheetError as error:
        report("{:s} — continuing without sheet hints".format(str(error)))
        return tuple(assessments)
    year = work.year if work is not None else None
    movie_name = work.title if work is not None else ""
    attached: Dict[str, Tuple["SheetRow", ...]] = {}
    for assessment, title in zip(assessments, facts.titles):
        name = _sheet_query_name(assessment, title, movie_name)
        if not name:
            continue
        matched = sheet.lookup(name, year)
        if matched:
            attached[assessment.scan_local_key] = matched
            report("forced-subtitles sheet: '{:s}' — {:s}".format(name, note_for(matched)))
    if not attached:
        return tuple(assessments)
    return tuple(
        replace(assessment, sheet_rows=attached[assessment.scan_local_key])
        if assessment.scan_local_key in attached
        else assessment
        for assessment in assessments
    )


def _sheet_query_name(assessment: TitleAssessment, title: TitleFacts, movie_name: Optional[str]) -> str:
    """The name a title is looked up under. The sheet lists releases by their movie, and the main
    feature is the disc's movie: it is looked up under the work's title — the disc-level
    identification naming builds from — because a matcher label names the catalog's feature row
    (a page often lists no main-feature row at all) and the scanned name is the disc's own
    wording. Any other title answers under its label when the catalog named it, else its scanned
    name."""
    if assessment.classification == MAIN_FEATURE and movie_name:
        return movie_name
    match = assessment.selected_match
    if match is not None and match.named:
        return match.label
    return title.original_name


def _work_info(match: Optional[DiscMatch]) -> Optional[WorkInfo]:
    """The disc-level identification naming builds names from: the TheDiscDB item when the
    precision layer hit, else the matched film page.

    The precision layer paired the disc's own content exactly, so its record is the disc's
    identity; a film page is placed by a search string and can be the wrong work entirely (a
    disc can land on a same-titled page of another era). Both name the work and carry a year,
    and an external id where the source recorded one."""
    if match is None:
        return None
    item = match.precision.item if match.precision is not None else None
    if item is not None and item.title:
        external_id = item.tmdb_id or item.imdb_id or None
        return WorkInfo(
            title=item.title,
            year=item.year,
            external_id=external_id or None,
            external_source="imdb" if not item.tmdb_id and item.imdb_id else "tmdb",
        )
    film = match.film
    if film is not None and film.title:
        # The page's own name only: a DVDCompare title's AKA alias chain would otherwise fill the
        # names, the folder and the status line; the combos carry the full title for comparison.
        return WorkInfo(
            title=first_title(film.title),
            year=film.year,
            external_id=film.imdb_id or None,
            external_source="imdb" if film.imdb_id else "tmdb",
        )
    return None


# -- the summary line ------------------------------------------------------------------------------


def _summary(
    match: Optional[DiscMatch],
    assessments: Sequence[TitleAssessment],
    naming: DiscNaming,
) -> str:
    """The one-line match/classify summary the message log carries.

    It names the page and release chosen, because that is the part of a match a wrong ranking gets
    wrong: confidence and pairing counts are carried by the precision layer and look the same
    whichever page the funnel committed to.
    """
    parts: List[str] = []
    if match is not None:
        paired = sum(1 for tm in match.title_matches if tm.selected is not None or tm.precision is not None)
        named = sum(1 for tm in match.title_matches if tm.selected is not None and tm.selected.named)
        # Named leads: that is the number that answers "how many titles are named for us". The
        # paired count trails because a title can be paired title for title by TheDiscDB and still
        # be clutter as far as naming goes: a row that names nothing counts as paired but not named,
        # while a name the page gave it counts as named.
        parts.append(
            "confidence {}; {:d}/{:d} title(s) named, {:d}/{:d} paired".format(
                match.confidence, named, len(match.title_matches), paired, len(match.title_matches)
            )
        )
        if match.film is not None and match.film.title:
            page = "page '{:s}'".format(first_title(match.film.title))
            if match.film.year:
                page += " ({:d})".format(match.film.year)
            if match.release is not None:
                page += ", release '{:s}'".format(match.release.name)
            parts.append(page)
    else:
        parts.append("no match (catalog unreachable)")
    counts: Dict[str, int] = {}
    for assessment in assessments:
        counts[assessment.classification] = counts.get(assessment.classification, 0) + 1
    tally = ", ".join(
        "{:d} {:s}".format(number, category)
        for category, number in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    )
    parts.append("{:d} title(s): {:s}".format(len(assessments), tally or "none"))
    if naming.folder:
        parts.append("folder '{:s}'".format(naming.folder))
    return "analysis: " + "; ".join(parts)