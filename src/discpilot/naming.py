"""Naming: turn a classified scan into the names DiscPilot proposes for each title.

One layout preset (Jellyfin, Kodi, Plex) decides the folder, the filename, and where extras land;
the disc-level identification (WorkInfo) supplies the film title, year, edition and external id.
Matching fills WorkInfo in once it can place the disc; until then naming falls back to the disc's
own label and title names, and every proposal stays a proposal — nothing reaches the rip plan
until the user accepts it (docs/naming-integration.md).
"""

import os
import re
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .classify import MAIN_FEATURE, TitleAssessment
from .matcher import MatchCandidate
from .discinfo import DiscFacts, TitleFacts
from .engine.adapter import filename_from_title_name

# -- extras styles and episode code styles --------------------------------------

# "folders": extras go in category folders inside the movie folder (Kodi: one Extras folder).
# "suffix": extras sit next to the film as "<name>-<suffix>.mkv".
FOLDERS = "folders"
SUFFIX = "suffix"

EPISODE_LOWER = "lower"
EPISODE_UPPER = "upper"

# Canonical Jellyfin/Plex extras folder names. Kodi reads every extra from a single folder
# instead, and an extras category we cannot name yet files under "Other".
EXTRAS_FOLDERS = (
    "Behind the Scenes",
    "Deleted Scenes",
    "Featurettes",
    "Interviews",
    "Scenes",
    "Shorts",
    "Trailers",
    "Other",
)
KODI_EXTRAS_FOLDER = "Extras"
UNKNOWN_CATEGORY_FOLDER = "Other"

# Category -> suffix for the "suffix" extras style, keyed case-insensitively.
EXTRA_SUFFIXES = {
    "behind the scenes": "behindthescenes",
    "deleted scenes": "deleted",
    "featurettes": "featurette",
    "interviews": "interview",
    "scenes": "scene",
    "shorts": "short",
    "trailers": "trailer",
    "other": "other",
}
UNKNOWN_CATEGORY_SUFFIX = "other"

# Windows refuses these as file or folder names regardless of extension.
RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {"COM{}".format(number) for number in range(1, 10)}
    | {"LPT{}".format(number) for number in range(1, 10)}
)


# -- styles ---------------------------------------------------------------------


@dataclass(frozen=True)
class NamingStyle:
    """One layout preset: which server the output is filed for, and how names are built.

    `folder_template` and `file_template` are format strings over {title}, {year}, {edition}
    and {id}; {edition} and {id} are pre-rendered per server (format_edition/format_id_tag),
    so a preset only says where its pieces sit. `episode_code_style` is carried for the TV
    work that has not landed yet.
    """

    key: str
    server: str
    folder_template: str
    file_template: str
    extras_style: str = FOLDERS
    episode_code_style: str = EPISODE_LOWER


JELLYFIN = NamingStyle("jellyfin", "Jellyfin", "{title} ({year}){id}", "{title} ({year}){edition}")
KODI = NamingStyle("kodi", "Kodi", "{title} ({year})", "{title} ({year}){edition}")
PLEX = NamingStyle("plex", "Plex", "{title} ({year}){id}", "{title} ({year}){edition}")

STYLES: Dict[str, NamingStyle] = {style.key: style for style in (JELLYFIN, KODI, PLEX)}


def get_style(key: str) -> NamingStyle:
    """The preset registered under `key`; raises ValueError for an unknown key."""
    try:
        return STYLES[key]
    except KeyError:
        raise ValueError("unknown naming style: {!r}".format(key)) from None


def format_id_tag(style: NamingStyle, source: str, value: Optional[str]) -> str:
    """The server's external-id tag with its leading space, or "" when there is no tag.

    Plex files the id in braces ({tmdb-603}), Jellyfin brackets it ([tmdbid-603]), Kodi has
    no tag; an unknown id tags nothing.
    """
    if not value:
        return ""
    if style.key == "plex":
        return " {{{}-{:s}}}".format(source, value)
    if style.key == "jellyfin":
        return " [{:s}id-{:s}]".format(source, value)
    return ""


def format_edition(style: NamingStyle, edition: Optional[str]) -> str:
    """The edition marker with its leading space, or "" when the film has no edition.

    Plex tags the edition in the filename ({edition-Extended}); Jellyfin and Kodi write it
    as a plain suffix (" - Extended").
    """
    if not edition:
        return ""
    if style.key == "plex":
        return " {{edition-{:s}}}".format(edition)
    return " - {:s}".format(edition)


# -- proposals --------------------------------------------------------------------


@dataclass(frozen=True)
class WorkInfo:
    """The disc-level identification naming builds names from.

    Matching fills this in once it can place the disc (docs/auto-naming-plan.md item 3); every
    field may be None until then, and naming falls back to the disc's own label and title names.
    """

    title: Optional[str] = None
    year: Optional[int] = None
    edition: Optional[str] = None
    external_id: Optional[str] = None
    external_source: str = "tmdb"


@dataclass(frozen=True)
class NameProposal:
    """The name DiscPilot proposes for one title (docs/naming-integration.md).

    `display_name` is the proposed MakeMKV title Name; `filename_stem` is the proposed output
    filename without its extension; `output_subfolder` is relative to the disc's library folder
    and None when the file sits in it. `category` is the title's classification.
    """

    scan_local_key: str
    display_name: str
    filename_stem: str
    category: str
    output_subfolder: Optional[str] = None
    evidence: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DiscNaming:
    """One scan's naming result: the disc's library folder plus a proposal per title."""

    folder: str
    style: NamingStyle
    proposals: Tuple[NameProposal, ...]


# -- filename safety ----------------------------------------------------------------


def sanitize_stem(name: str) -> str:
    """A filesystem-safe name component, built on the engine's filename sanitizer.

    Invalid and control characters become "-", trailing spaces and dots drop, and a Windows
    reserved device name (CON, NUL, COM1...) gains a trailing underscore. Raises ValueError
    when nothing usable remains, the same contract as the engine's sanitizer.
    """
    stem = filename_from_title_name(name)
    if stem.lower().endswith(".mkv"):
        stem = stem[: -len(".mkv")]
    if stem.upper() in RESERVED_NAMES:
        stem += "_"
    return stem


def _render(template: str, values: Dict[str, str]) -> str:
    """Substitute a template's placeholders, drop an empty year's "()", and tidy spacing."""
    name = template.format(**values)
    name = re.sub(r"\(\s*\)", "", name)
    name = re.sub(r" {2,}", " ", name)
    return name.strip(" .")


def _base_title(
    disc: DiscFacts,
    titles: Sequence[TitleFacts],
    assessments: Sequence[TitleAssessment],
    work: Optional[WorkInfo],
) -> Tuple[str, Optional[str]]:
    """The film title to name the disc after, and the evidence for where it came from.

    Matching's WorkInfo wins; without it the disc's volume label is the next best authored
    name, then the main feature's own working name.
    """
    if work is not None and work.title:
        return work.title, None
    if disc.disc_label:
        return disc.disc_label, "no identification: named from the disc label"
    main_index = next(
        (index for index, assessment in enumerate(assessments) if assessment.classification == MAIN_FEATURE),
        None,
    )
    if main_index is not None:
        return titles[main_index].original_name, "no identification: named from the main feature's name"
    if titles:
        return titles[0].original_name, "no identification: named from the first title"
    return "", "no titles to name"


def extras_folder(style: NamingStyle, category: Optional[str]) -> str:
    """Where an extra of a known category lands: one Extras folder for Kodi, category folders
    elsewhere, and an unnamed category files under "Other"."""
    if style.key == "kodi":
        return KODI_EXTRAS_FOLDER
    return category or UNKNOWN_CATEGORY_FOLDER


def extras_suffix(category: Optional[str]) -> str:
    """The "suffix" extras style's filename suffix for a category, or "other" when unknown."""
    return EXTRA_SUFFIXES.get((category or "").casefold(), UNKNOWN_CATEGORY_SUFFIX)


def _resolve_collisions(entries: Sequence[Tuple[NameProposal, int]]) -> Tuple[NameProposal, ...]:
    """Deduplicate stems case-insensitively within each subfolder.

    The first title proposing a stem keeps it; later titles append their MakeMKV title number
    ("_t07", zero-padded like the engine's own generated names), so the filename still says
    which title produced it. The rename is recorded in the evidence so the review UI can show
    why a proposal differs from its assessment.
    """
    seen: Set[Tuple[str, str]] = set()
    resolved: List[NameProposal] = []
    for proposal, make_mkv_number in entries:
        subfolder = proposal.output_subfolder or ""
        key = (subfolder, proposal.filename_stem.casefold())
        if key not in seen:
            seen.add(key)
            resolved.append(proposal)
            continue
        stem = proposal.filename_stem
        number = make_mkv_number
        while (subfolder, "{}_t{:02d}".format(stem, number).casefold()) in seen:
            number += 1
        renamed = "{}_t{:02d}".format(stem, number)
        seen.add((subfolder, renamed.casefold()))
        resolved.append(
            replace(
                proposal,
                filename_stem=renamed,
                evidence=proposal.evidence + ("renamed with its MakeMKV title number to avoid a collision",),
            )
        )
    return tuple(resolved)


def _named_match(assessment: TitleAssessment) -> Optional[MatchCandidate]:
    """The catalog candidate that names the title, when its match carried a real name.

    A disc's authored name is often a filename fragment where the catalog's feature title is the
    content's own, so a named match is the better name for an extra. A TheDiscDB row that names no
    title is not a name at all — its placeholder identifies a row, not content — so unnamed matches
    are skipped and the title keeps its working name.
    """
    matched = assessment.selected_match
    if matched is None or not matched.named or not matched.label.strip():
        return None
    return matched


def propose_names(
    disc: DiscFacts,
    assessments: Sequence[TitleAssessment],
    style: NamingStyle,
    work: Optional[WorkInfo] = None,
) -> DiscNaming:
    """One name proposal per title, in title order.

    The main feature takes the work's title, year, edition and id; an extra takes the catalog's name
    for it when its match named one and keeps its working name otherwise, filing under the style's
    extras rules — a known category's folder or suffix when a catalog match named one. Nothing here
    selects or applies — these are proposals for the review UI (docs/naming-integration.md).
    """
    if len(assessments) != len(disc.titles):
        raise ValueError("one assessment per title is required")
    titles = disc.titles
    base_title, base_evidence = _base_title(disc, titles, assessments, work)
    values = {
        "title": sanitize_stem(base_title) if base_title else "",
        "year": str(work.year) if work is not None and work.year else "",
        "edition": format_edition(style, work.edition if work is not None else None),
        "id": format_id_tag(
            style,
            work.external_source if work is not None else "tmdb",
            work.external_id if work is not None else None,
        ),
    }
    folder = sanitize_stem(_render(style.folder_template, values)) if values["title"] else ""
    base_evidence_tuple = (base_evidence,) if base_evidence else ()

    raw: List[Tuple[NameProposal, int]] = []
    for title, assessment in zip(titles, assessments):
        evidence = list(base_evidence_tuple)
        if assessment.classification == MAIN_FEATURE:
            stem = sanitize_stem(_render(style.file_template, values)) if values["title"] else ""
            display = base_title
            subfolder: Optional[str] = None
        else:
            named = _named_match(assessment)
            display = (named.label if named is not None else "") or title.original_name
            stem = sanitize_stem(display) if display else ""
            if named is not None:
                evidence.append("named from the {:s} match: {:s}".format(named.source, named.label))
            category = assessment.classification if assessment.classification in EXTRA_SUFFIXES else None
            if style.extras_style == SUFFIX:
                stem = "{}-{:s}".format(stem, extras_suffix(category)) if stem else ""
                subfolder = None
            else:
                subfolder = extras_folder(style, category)
        if not stem:
            # A title with no nameable content keeps its scan identity for the review UI.
            stem = "Title {:d}".format(title.make_mkv_number)
            evidence.append("no name available; keeping the title number")
        raw.append(
            (
                NameProposal(
                    scan_local_key=title.scan_local_key,
                    display_name=display or title.original_name,
                    filename_stem=stem,
                    category=assessment.classification,
                    output_subfolder=subfolder,
                    evidence=tuple(evidence),
                ),
                title.make_mkv_number,
            )
        )
    return DiscNaming(folder=folder, style=style, proposals=_resolve_collisions(raw))


def detect_existing(output_root: str, naming: DiscNaming) -> Tuple[NameProposal, ...]:
    """The proposals whose output file already exists under `output_root`.

    The check is case-insensitive, because Windows treats "Film.mkv" and "film.mkv" as the same
    file. Existing outputs are never overwritten or renamed around automatically — they are
    reported so the user can decide (docs/naming-integration.md).
    """
    listings: Dict[str, Set[str]] = {}
    existing: List[NameProposal] = []
    for proposal in naming.proposals:
        directory = output_root
        if naming.folder:
            directory = os.path.join(directory, naming.folder)
        if proposal.output_subfolder:
            directory = os.path.join(directory, proposal.output_subfolder)
        if directory not in listings:
            try:
                listings[directory] = {entry.name.casefold() for entry in os.scandir(directory)}
            except OSError:
                listings[directory] = set()
        if (proposal.filename_stem + ".mkv").casefold() in listings[directory]:
            existing.append(proposal)
    return tuple(existing)