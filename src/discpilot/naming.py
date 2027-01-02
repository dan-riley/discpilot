"""Naming: turn a classified scan into the names DiscPilot proposes for each title.

One layout preset (Jellyfin, Kodi, Plex) decides the folder, the filename, and where extras land,
with per-style knobs customizing which attributes each name carries (year, edition, external id,
resolution, audio codec, extras placement); the disc-level identification (WorkInfo) supplies the
film title, year, edition and external id. Matching fills WorkInfo in once it can place the disc;
until then naming falls back to the disc's own label and title names, and every proposal stays a
proposal — nothing reaches the rip plan until the user accepts it (docs/naming-integration.md).
"""

import os
import re
from dataclasses import dataclass, field, replace
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from .classify import DELETED_SCENES, KEEP, MAIN_FEATURE, TRAILERS, TitleAssessment, extras_category
from .matcher import MatchCandidate
from .discinfo import DiscFacts, TitleFacts, TrackFacts, VideoFacts
from .engine.adapter import filename_from_title_name

# -- extras styles and episode code styles --------------------------------------

# "folders": extras go in category folders inside the movie folder (Kodi: one Extras folder).
# "suffix": extras sit next to the film as "<name>-<suffix>.mkv".
# "both": extras file in a folder AND carry the suffix on their name — everything in one place,
# each file still telling its category.
FOLDERS = "folders"
SUFFIX = "suffix"
BOTH = "both"

EPISODE_LOWER = "lower"
EPISODE_UPPER = "upper"

# How a label (edition, resolution, audio) separates from the name before it. Jellyfin's
# multiple-versions rule documents hyphen, dot, underscore and square brackets; Kodi's media-flag
# style is dots and its version labels hyphens; the brace style is Plex's tag shape. The default
# is the hyphen all three servers' own examples use.
SEPARATOR_HYPHEN = "hyphen"      # " - 2160p"
SEPARATOR_DOT = "dot"            # ".2160p"
SEPARATOR_BRACKETS = "brackets"  # " [2160p]"
SEPARATOR_BRACES = "braces"      # " {2160p}"
TAG_SEPARATORS = (SEPARATOR_HYPHEN, SEPARATOR_DOT, SEPARATOR_BRACKETS, SEPARATOR_BRACES)

# Kodi reads every extra from a single folder instead of Jellyfin/Plex category folders, and an
# extras category we cannot name yet files under "Other".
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

    `folder_template` and `file_template` are format strings over {title}, {year}, {edition},
    {resolution}, {audio} and {id}; the tag placeholders are pre-rendered per server
    (format_edition/format_id_tag) and gated by the knobs below, so a preset only says where its
    pieces sit. Folder templates use {title}, {year} and {id} only — the servers' docs name
    nothing else in a library folder. `episode_code_style` is carried for the TV work that has
    not landed yet.

    The knobs customize which attributes names carry; their defaults preserve each preset's stock
    output, and the settings dialog overrides them per install. `extras_folder_name` set means
    every extra files in that one folder instead of category folders — Kodi's preset carries
    "Extras". `edition_in_file` gates the version-label tag: the work's edition, or the cut the
    main feature's own matched label names. `tag_separator` picks how file-name labels separate
    from the name before them (TAG_SEPARATORS). `group_features` names a feature listed under a
    catalog heading after it ("Heading - feature"); `group_trailers`, beneath it, prefixes every trailer with
    "Trailers - " instead of its heading, the trailing "Trailer" the prefix already says dropping.
    """

    key: str
    server: str
    folder_template: str
    file_template: str
    extras_style: str = FOLDERS
    episode_code_style: str = EPISODE_LOWER
    year_in_folder: bool = True
    year_in_file: bool = True
    edition_in_file: bool = True
    include_id: bool = True
    include_resolution: bool = False
    include_audio: bool = False
    extras_folder_name: Optional[str] = None
    tag_separator: str = SEPARATOR_HYPHEN
    group_features: bool = True
    group_trailers: bool = True


# Folder templates carry only the year and the id: the servers' docs name nothing else in a
# library folder ("Movie Name (year) [metadata provider id]"), and version labels belong to the
# file. File templates carry the tags after the year — Jellyfin's docs show the id right after
# the year and version labels separated ("Movie (2021) [imdbid-…] - Directors Cut.mkv") — with
# the edition before resolution/audio so the disc's cuts come before its technical tags. Jellyfin
# and Kodi file the id on folder and file (Jellyfin's multiple-versions rule requires it on both,
# Kodi reads either); Plex's docs file it on the folder alone.
JELLYFIN = NamingStyle(
    "jellyfin", "Jellyfin",
    "{title} ({year}){id}",
    "{title} ({year}){id}{edition}{resolution}{audio}",
)
KODI = NamingStyle(
    "kodi", "Kodi",
    "{title} ({year}){id}",
    "{title} ({year}){id}{edition}{resolution}{audio}",
    # Kodi's scrapers read bracketed id tags since v21, but they are optional there and rare in
    # practice — the knob exists, the default stays off, and the bracket tag serves it when on.
    include_id=False,
    extras_folder_name=KODI_EXTRAS_FOLDER,
)
PLEX = NamingStyle(
    "plex", "Plex",
    "{title} ({year}){id}",
    "{title} ({year}){edition}{resolution}{audio}",
)

STYLES: Dict[str, NamingStyle] = {style.key: style for style in (JELLYFIN, KODI, PLEX)}


def get_style(key: str) -> NamingStyle:
    """The preset registered under `key`; raises ValueError for an unknown key."""
    try:
        return STYLES[key]
    except KeyError:
        raise ValueError("unknown naming style: {!r}".format(key)) from None


def format_id_tag(style: NamingStyle, source: str, value: Optional[str]) -> str:
    """The server's external-id tag with its leading space, or "" when there is no tag.

    Plex files the id in braces ({tmdb-603}); Jellyfin and Kodi bracket it ([tmdbid-603]) —
    Kodi's scrapers read that shape since v21 Omega, though it is optional there and off by
    default; an unknown id tags nothing.
    """
    if not value:
        return ""
    if style.key == "plex":
        return " {{{}-{:s}}}".format(source, value)
    if style.key in ("jellyfin", "kodi"):
        return " [{:s}id-{:s}]".format(source, value)
    return ""


def separate_label(separator: str, label: str) -> str:
    """One label as it separates from the name before it, under the chosen separator style."""
    if separator == SEPARATOR_DOT:
        return ".{:s}".format(label)
    if separator == SEPARATOR_BRACKETS:
        return " [{:s}]".format(label)
    if separator == SEPARATOR_BRACES:
        return " {{{:s}}}".format(label)
    return " - {:s}".format(label)


# The opener that introduces a version label under each separator style — an edited name carrying
# one splits into title and label, so the year and id land right after the title, the label after
# them, and the file still begins with the folder's name.
_LABEL_OPENERS = {
    SEPARATOR_HYPHEN: " - ",
    SEPARATOR_DOT: ".",
    SEPARATOR_BRACKETS: "[",
    SEPARATOR_BRACES: "{",
}


def split_version_label(separator: str, text: str) -> Tuple[str, str]:
    """An edited name as (title, version label), split at the style's separator.

    "Movie - Theatrical Cut" under the hyphen style is a title plus a version label: the servers'
    convention puts the year and id between them, not after the label. Text without the opener —
    or with nothing before or after it — is all title; a wrapped label's closing bracket drops.
    """
    opener = _LABEL_OPENERS.get(separator)
    if opener is None:
        return text, ""
    index = text.find(opener)
    if index <= 0:
        return text, ""
    title, label = text[:index].strip(), text[index + len(opener):].strip()
    if separator == SEPARATOR_BRACKETS and label.endswith("]"):
        label = label[:-1].strip()
    elif separator == SEPARATOR_BRACES and label.endswith("}"):
        label = label[:-1].strip()
    if not label:
        return text, ""
    return title, label


# A catalog label's trailing bracketed group: "Movie (Theatrical Cut)" is a title and a version
# label in the servers' own brackets, where the style separates them with its opener instead.
_TRAILING_LABEL = re.compile(r"^(?P<base>.+?)\s*\((?P<label>[^()]*)\)\s*$")


def _trailing_version(label: str) -> Optional[Tuple[str, str]]:
    """A catalog label's trailing bracket as (the title before it, the cut it names), or None when
    the label carries no trailing bracket holding a word — a bracket with no word in it, a year
    alone, is part of the title, not a label."""
    match = _TRAILING_LABEL.match(label)
    if match is None:
        return None
    variant = match.group("label").strip()
    if not variant or not any(char.isalpha() for char in variant):
        return None
    return match.group("base").strip(), variant


# A catalog label can name its cut after a dash instead of in brackets — the compare sites' disc
# entries write "The Film - Director's Cut". The segment after the last dash-separator stands as
# the version label when it names a cut; a title's own words after a dash never do.
_DASH_SEPARATORS = (" - ", " – ", " — ")
_VERSION_WORD = re.compile(
    r"\b(cut|uncut|version|edition|extended|uncensored|unrated|remaster(?:ed)?|restored|redux|"
    r"final|theatrical|director|special|definitive|anniversary|complete|collectors?)\b",
    re.I,
)


def _dash_version(label: str) -> Optional[str]:
    """The cut a bracket-less label names after its last dash-separator, or None when the label
    carries no dash or the segment after it names no cut."""
    placed = (-1, "")
    for separator in _DASH_SEPARATORS:
        index = label.rfind(separator)
        if index > placed[0]:
            placed = (index, separator)
    index, separator = placed
    if index <= 0:
        return None
    variant = label[index + len(separator):].strip()
    if not variant or _VERSION_WORD.search(variant) is None:
        return None
    return variant


def reformat_version_suffix(separator: str, label: str) -> str:
    """A catalog label's trailing "(Variant)" in the style's version-label form.

    The servers bracket the cut a title carries; DiscPilot separates a version label from the
    title with the style's opener, so a proposed name reads the way the style files it. A label
    without a trailing bracket stands as it is; a bracket holding no word — a year alone — is
    part of the title, not a label.
    """
    split = _trailing_version(label)
    if split is None:
        return label
    base, variant = split
    return "{}{:s}".format(base, separate_label(separator, variant))


def format_edition(style: NamingStyle, edition: Optional[str]) -> str:
    """The edition label, or "" when the film has no edition.

    Plex tags the edition in the filename ({edition-Extended}); Jellyfin and Kodi write it as a
    plain label under the style's separator (" - Extended", ".Extended", " [Extended]").
    """
    if not edition:
        return ""
    if style.key == "plex":
        return " {{edition-{:s}}}".format(edition)
    return separate_label(style.tag_separator, edition)


# Height bands for the resolution tag, highest first; anything below 480p tags nothing.
_RESOLUTION_BANDS = ((2100, "2160p"), (1000, "1080p"), (700, "720p"), (570, "576p"), (470, "480p"))


def _pixel_height(resolution: str) -> Optional[int]:
    """The height from an engine resolution string like "3840x2160"; None when it holds no pair."""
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
    return numbers[1]


def resolution_tag(resolution: str, separator: str = SEPARATOR_HYPHEN) -> str:
    """The resolution label (" - 2160p" by default), or "" when no pixel pair is found.

    The label names the pixel height, so 3840x2160 and 4096x2160 are both "2160p".
    """
    height = _pixel_height(resolution)
    if height is None:
        return ""
    for minimum, label in _RESOLUTION_BANDS:
        if height >= minimum:
            return separate_label(separator, label)
    return ""


def audio_tag(title: TitleFacts, separator: str = SEPARATOR_HYPHEN) -> str:
    """The audio label from the first non-commentary track's codec (" - DTS-HD MA" by default).

    The label is the engine's codec short as reported; Atmos is not a codec short, so a track
    carrying it tags as its base codec until a real-disc dump shows where Atmos lives. Commentary
    tracks describe themselves, not the feature's audio, and never tag it.
    """
    for track in title.audio_tracks:
        if track.commentary or not track.codec.strip():
            continue
        try:
            return separate_label(separator, sanitize_stem(track.codec))
        except ValueError:
            continue
    return ""


# The default name of the disc's audio-description track; the Audio tab's setting renames it.
DESCRIPTIVE_NAME = "Descriptive Audio"


@dataclass(frozen=True)
class AudioNameOptions:
    """How an audio track's derived name is built, as the settings' Audio tab reads it. Each part —
    codec, channels, language — turns on or off; `codec_names` renames the codec the way the engine
    reports it (the engine's value to the display name), and `descriptive_name` renames the
    audio-description track's label. The language part is a trailing tag, and
    `language_only_for_non_preferred` drops the tag on a track already in the preferred language."""

    codec_names: Dict[str, str] = field(default_factory=dict)
    include_codec: bool = True
    include_channels: bool = True
    include_language: bool = False
    language_only_for_non_preferred: bool = True
    preferred_language: str = ""
    descriptive_name: str = DESCRIPTIVE_NAME


def audio_track_name(
    track: TrackFacts, formats: FrozenSet[str] = frozenset(), options: Optional[AudioNameOptions] = None,
    descriptive: bool = False,
) -> str:
    """The descriptive default name for one audio track, built from the parts `options` admits: the
    codec ("DTS-HD MA"), the channel layout the engine reports ("5.1" — the layout word's
    parenthetical modifiers stripped, "5.1(side)" naming "5.1"), and the track's language as a
    trailing tag ("(English)"). Atmos and DTS:X name themselves — each implies the layout, so the
    codec part reads "TrueHD Atmos" or "DTS:X", standing in for the channels part. `descriptive`
    marks the disc's audio-description track: its identity is the label `descriptive_name` gives
    ("Descriptive Audio" by default), standing in for the codec and channels parts; the language
    tag still rides per the options. A part turned off or empty contributes nothing; nothing left
    means no name."""
    opts = options if options is not None else AudioNameOptions()
    codec = track.codec.strip()
    has_format = "atmos" in formats or "dts_x" in formats
    parts: List[str] = []
    if descriptive:
        parts.append(opts.descriptive_name.strip() or DESCRIPTIVE_NAME)
    elif opts.include_codec and codec:
        if "dts_x" in formats:
            parts.append("DTS:X")
        elif "atmos" in formats:
            parts.append(_renamed_codec(opts.codec_names, codec) + " Atmos")
        else:
            parts.append(_renamed_codec(opts.codec_names, codec))
    # The engine's own layout word, parenthetical modifiers left off ("5.1(side)" names "5.1"); a
    # format word that implies the layout stands in for it. The engine's word arrives lower-case
    # ("stereo"); the name capitalises it.
    if not descriptive and opts.include_channels and not has_format:
        layout = re.sub(r"\s*\([^)]*\)", "", track.channel_layout).strip()
        if layout:
            parts.append(layout[:1].upper() + layout[1:])
    if opts.include_language:
        language = track.language.strip()
        preferred = opts.preferred_language.strip()
        same_as_preferred = language.casefold() == preferred.casefold()
        if language and not (opts.language_only_for_non_preferred and preferred and same_as_preferred):
            parts.append("({:s})".format(language))
    return " ".join(parts)


def _renamed_codec(codec_names: Optional[Dict[str, str]], codec: str) -> str:
    """The display name the mapping gives the codec, case-insensitively; the codec itself when no
    row names it."""
    for key, name in (codec_names or {}).items():
        if key.strip().casefold() == codec.casefold():
            return name.strip() or codec
    return codec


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
    """Where an extra lands: the style's single folder when it names one (Kodi's "Extras"),
    otherwise category folders, and an unnamed category files under "Other"."""
    if style.extras_folder_name:
        return style.extras_folder_name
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


# A name's trailing "Trailer"/"Trailers" with the separators leading into it — the "Trailers - "
# prefix already says the word, so it drops when the prefix applies. Underscores count: the disc's
# own playlist-style names ("SF_12_Trailer") reach the grouping too.
_TRAILER_WORD = re.compile(r"[\s\-–—:_]*trailers?\s*$", re.IGNORECASE)


def apply_grouping(
    display: str,
    parent_title: Optional[str],
    classification: str,
    style: NamingStyle,
) -> Tuple[str, Optional[str]]:
    """The grouped form of a name: a trailer-classified title takes the "Trailers - " prefix —
    the trailing "Trailer" the prefix already says drops, and a name that is nothing but the word
    stands as the prefix alone — while any other title listed under a heading takes the heading's.
    The prefix stands in for a trailers heading only: under another group the heading names the
    piece, and a trailers prefix there would misplace it. Returns the grouped display and, when
    grouping applied, the evidence line for it."""
    if not style.group_features:
        return display, None
    trailers_heading = parent_title is None or extras_category(parent_title) == TRAILERS
    if style.group_trailers and classification == TRAILERS and trailers_heading:
        remainder = _TRAILER_WORD.sub("", display)
        return ("Trailers - {:s}".format(remainder) if remainder else "Trailers"), (
            'grouped under the "Trailers - " prefix'
        )
    if parent_title:
        return "{:s} - {:s}".format(parent_title, display), "grouped under its parent feature"
    return display, None


def propose_names(
    disc: DiscFacts,
    assessments: Sequence[TitleAssessment],
    style: NamingStyle,
    work: Optional[WorkInfo] = None,
) -> DiscNaming:
    """One name proposal per title, in title order.

    The main feature takes the work's title, year, id, and the disc's resolution and audio tags
    when the style carries them, plus the version-label slot: the work's edition when it has one,
    else the cut the title's own matched label names ("Movie (Theatrical Cut)" fills the slot as
    "Theatrical Cut"). An extra takes the catalog's name for it when its match named one and the
    disc's authored title otherwise, filing under the style's extras rules — a known category's
    folder or suffix. Nothing here selects or applies — these are proposals for the review UI
    (docs/naming-integration.md).
    """
    if len(assessments) != len(disc.titles):
        raise ValueError("one assessment per title is required")
    titles = disc.titles
    base_title, base_evidence = _base_title(disc, titles, assessments, work)

    # Resolution and audio describe the disc through its main feature; on a disc the classifier
    # placed no main feature, the first title carrying video stands in.
    source_title = next(
        (
            titles[index]
            for index, assessment in enumerate(assessments)
            if assessment.classification == MAIN_FEATURE
        ),
        next((title for title in titles if title.video is not None), None),
    )
    resolution = (
        resolution_tag(source_title.video.resolution, style.tag_separator)
        if style.include_resolution and source_title is not None and source_title.video is not None
        else ""
    )
    audio = audio_tag(source_title, style.tag_separator) if style.include_audio and source_title is not None else ""

    year = str(work.year) if work is not None and work.year else ""
    edition = format_edition(style, work.edition if work is not None else None) if style.edition_in_file else ""
    external_id = (
        format_id_tag(
            style,
            work.external_source if work is not None else "tmdb",
            work.external_id if work is not None else None,
        )
        if style.include_id
        else ""
    )
    title_value = sanitize_stem(base_title) if base_title else ""
    # The folder template carries only the year and the id (the servers' docs name nothing else
    # there); the file template sees every tag, emptied by the knobs this style omits, and each
    # location asks for the year on its own terms.
    folder_values = {
        "title": title_value,
        "year": year if style.year_in_folder else "",
        "id": external_id,
    }
    file_values = {
        "title": title_value,
        "year": year if style.year_in_file else "",
        "edition": edition,
        "resolution": resolution,
        "audio": audio,
        "id": external_id,
    }
    folder = sanitize_stem(_render(style.folder_template, folder_values)) if title_value else ""
    base_evidence_tuple = (base_evidence,) if base_evidence else ()

    raw: List[Tuple[NameProposal, int]] = []
    for title, assessment in zip(titles, assessments):
        evidence = list(base_evidence_tuple)
        if assessment.classification == MAIN_FEATURE:
            # The version-label slot: the work's edition when it carries one, else the cut the
            # title's own matched label names — in the servers' brackets ("Movie (Theatrical
            # Cut)") or after a dash ("The Film - Director's Cut"). The match's cut rides the
            # slot an edition would, so a typed label replaces it rather than doubling it, and the
            # name says which cut this is in the Name field and the file's tag alike.
            version = work.edition if work is not None and work.edition else ""
            cut_evidence: Optional[str] = None
            if not version and style.edition_in_file:
                named = _named_match(assessment)
                if named is not None:
                    split = _trailing_version(named.label)
                    variant = split[1] if split is not None else _dash_version(named.label)
                    if variant is not None and variant.casefold() not in base_title.casefold():
                        version = variant
                        cut_evidence = "the {:s} match names the cut: {:s}".format(named.source, version)
            main_file_values = file_values
            if version and style.edition_in_file:
                main_file_values = dict(file_values, edition=format_edition(style, version))
            stem = sanitize_stem(_render(style.file_template, main_file_values)) if title_value else ""
            display = base_title
            if version and style.edition_in_file:
                display = "{}{:s}".format(display, separate_label(style.tag_separator, version))
            if cut_evidence is not None:
                evidence.append(cut_evidence)
            subfolder: Optional[str] = None
        else:
            named = _named_match(assessment)
            if named is not None:
                display = reformat_version_suffix(style.tag_separator, named.label)
                evidence.append("named from the {:s} match: {:s}".format(named.source, named.label))
            else:
                # An extra the catalog left unnamed keeps the name the disc authored for it — the
                # comment-derived working name — when the disc named it at all. Only an extra the
                # disc left unnamed too takes the work's title or the volume label, the name the
                # main feature stands under, so a rename of the work carries through.
                authored_working = (
                    title.original_name if title.original_name and title.original_name != disc.disc_label else ""
                )
                authored = (work.title if work is not None and work.title else "") or disc.disc_label
                display = authored_working or authored or title.original_name
            display, grouped_evidence = apply_grouping(
                display,
                parent_title=named.parent_title if named is not None else None,
                classification=assessment.classification,
                style=style,
            )
            if grouped_evidence is not None:
                evidence.append(grouped_evidence)
            stem = sanitize_stem(display) if display else ""
            category = assessment.classification if assessment.classification in EXTRA_SUFFIXES else None
            if style.extras_style in (SUFFIX, BOTH):
                stem = "{}-{:s}".format(stem, extras_suffix(category)) if stem else ""
            subfolder = None if style.extras_style == SUFFIX else extras_folder(style, category)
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


def rename_proposal(
    disc: DiscFacts,
    assessments: Sequence[TitleAssessment],
    style: NamingStyle,
    work: Optional[WorkInfo],
    scan_local_key: str,
    new_title: str,
) -> NameProposal:
    """One title's proposal as it would name itself under an edited main-feature title.

    The edit becomes the work title, so the file template re-renders around it with the disc's own
    year, edition, id and tag values intact — an edit refines the name, it does not replace the
    whole filename. An edit carrying the style's separator ("Movie - Theatrical Cut") splits into
    title and version label: the label fills the edition slot, so the year and id land right after
    the title and a typed label replaces the work's own edition instead of doubling it. Raises
    ValueError when the edited text cannot produce a filename.
    """
    title, label = split_version_label(style.tag_separator, new_title)
    if work is None:
        work = WorkInfo()
    renamed = replace(work, title=title, edition=label or work.edition)
    naming = propose_names(disc, assessments, style, work=renamed)
    for proposal in naming.proposals:
        if proposal.scan_local_key == scan_local_key:
            return proposal
    raise KeyError(scan_local_key)


def preview(style: NamingStyle, work: Optional[WorkInfo] = None) -> Tuple[str, str, str]:
    """One example for the settings dialog's preview: (library folder, main file, extras path).

    The example disc carries a 4K video track, a DTS-HD MA audio track and one deleted-scene
    extra, so the resolution and audio tags appear when their knobs are on and the extras line
    shows where an extra really files — its category folder, the style's single folder, or the
    inline suffix next to the film. The default work carries a year, an edition and an id so
    every tag placeholder has something to show. The extras path is relative to the library folder.
    """
    work = work or WorkInfo(
        title="Example Movie", year=1999, edition="Director's Cut", external_id="603"
    )
    movie = TitleFacts(
        scan_local_key="preview:0",
        make_mkv_number=0,
        original_name=work.title or "Example Movie",
        duration_seconds=7200,
        size_bytes=None,
        chapter_count=None,
        source_file="",
        segment_map="",
        video=VideoFacts(resolution="3840x2160"),
        audio_tracks=(TrackFacts(number=0, kind="Audio", codec="DTS-HD MA"),),
        subtitle_tracks=(),
    )
    extra = TitleFacts(
        scan_local_key="preview:1",
        make_mkv_number=1,
        original_name="Deleted Scene",
        duration_seconds=600,
        size_bytes=None,
        chapter_count=None,
        source_file="",
        segment_map="",
        video=None,
        audio_tracks=(),
        subtitle_tracks=(),
    )
    assessments = (
        TitleAssessment(
            scan_local_key=movie.scan_local_key,
            classification=MAIN_FEATURE,
            selection_recommendation=KEEP,
        ),
        TitleAssessment(
            scan_local_key=extra.scan_local_key,
            classification=DELETED_SCENES,
            selection_recommendation=KEEP,
            # The sample extra is one the catalog named, so the preview shows a named extra's
            # path; an unnamed one would stand under the work's title instead.
            selected_match=MatchCandidate(source="preview", label="Deleted Scene"),
        ),
    )
    naming = propose_names(DiscFacts(
        scan_id="preview", source_kind="file", disc_label="", disc_type="",
        titles=(movie, extra),
    ), assessments, style, work)
    main = naming.proposals[0]
    extras = naming.proposals[1]
    if style.extras_style == SUFFIX:
        extras_path = "{}.mkv".format(extras.filename_stem)
    else:
        prefix = "{:s}{:s}".format(extras.output_subfolder, os.sep) if extras.output_subfolder else ""
        extras_path = "{:s}{:s}.mkv".format(prefix, extras.filename_stem)
    return naming.folder, "{:s}.mkv".format(main.filename_stem), extras_path


def dedupe_output_names(entries: Sequence[Tuple[str, int]]) -> Tuple[str, ...]:
    """Dedupe final output filenames for one folder, in the given order.

    The first title proposing a filename keeps it; later ones append their zero-padded MakeMKV
    title number ("_t07").
    """
    seen: Set[str] = set()
    resolved: List[str] = []
    for name, make_mkv_number in entries:
        folded = name.casefold()
        if folded not in seen:
            seen.add(folded)
            resolved.append(name)
            continue
        stem = name[: -len(".mkv")] if name.lower().endswith(".mkv") else name
        number = make_mkv_number
        while "{}_t{:02d}.mkv".format(stem, number).casefold() in seen:
            number += 1
        renamed = "{}_t{:02d}.mkv".format(stem, number)
        seen.add(renamed.casefold())
        resolved.append(renamed)
    return tuple(resolved)