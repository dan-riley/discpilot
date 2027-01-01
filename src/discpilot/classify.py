"""Classification: what each title on a disc is, and what DiscPilot should recommend for it.

Each title gets one category (main feature, a named extras category, extra, duplicate or clutter),
a selection recommendation (keep, skip or review) and human-readable evidence for the review UI.
The structural rules run first, from the scan alone: identical copies (duplicate), titles whose
runtimes are the sum of other titles (play-all — never skipped, its verdict shaped by the
selection preferences) and clutter (very short titles and authored clutter names, among the
titles the catalog named no title for). A catalog match then names what it can: a named match
keeps its extra and gives it the category the page or the pairing names; an unnamed pairing names
nothing and leaves the extra for review; competing cuts cite what they matched; every assessment
carries its pairing. The catalog's placement also decides the main feature: a disc placed on a
non-film disc carries none, and the duration heuristic stands only for discs the catalog could
not place. The selection preferences — which cut is preferred when a disc carries several, and
how a play-all and its parts are selected together — run last over the assessments.
"""

import re
from dataclasses import dataclass, replace
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple, TYPE_CHECKING

from .discinfo import DiscFacts, TitleFacts
from .matcher import DiscMatch, MatchCandidate, TitleMatch

if TYPE_CHECKING:
    from .commentary import CommentaryIdentification
    from .sheet import SheetRow

# -- categories and selection recommendations ---------------------------------------

MAIN_FEATURE = "main feature"
EXTRA = "extra"
DUPLICATE = "duplicate"
CLUTTER = "clutter"

# Extras categories a catalog feature_type maps to; naming.py keys its extras folder and suffix
# maps on these strings.
BEHIND_THE_SCENES = "behind the scenes"
DELETED_SCENES = "deleted scenes"
FEATURETTES = "featurettes"
INTERVIEWS = "interviews"
SCENES = "scenes"
SHORTS = "shorts"
TRAILERS = "trailers"

KEEP = "keep"
SKIP = "skip"
REVIEW = "review"

# The cut preferences a matched label can be read against: the words each stands for. A preference
# other than "all" moves the crowned cuts whose label names another cut to review — never skip, so
# no cut the user wants is silently dropped.
CUT_PREFERENCES = ("all", "theatrical", "extended", "directors")
_CUT_PREFERENCE_WORDS = {
    "theatrical": ("theatrical",),
    "extended": ("extended",),
    "directors": ("director",),
}
# The preference as it reads in an evidence line.
_CUT_PREFERENCE_LABELS = {"theatrical": "theatrical", "extended": "extended", "directors": "director's"}
# The cut descriptors a matched label can carry: a label carrying one the preferred cut does not
# name reads as a cut of its own, while a label naming no cut stands — the preference has nothing
# to read on it.
_CUT_DESCRIPTORS = (
    "theatrical", "extended", "director", "uncut", "unrated", "uncensored",
    "remaster", "restored", "redux", "special edition", "final cut",
)

# The play-all modes: how a playlist and the parts it plays are selected together. "auto" weighs
# the playlist's length against `play_all_minutes`; the others select what they name outright.
PLAY_ALL_MODES = ("auto", "both", "play_all", "parts")


@dataclass(frozen=True)
class SelectionPreferences:
    """The selection preferences the review's defaults follow: which cut stands when a disc
    carries several, and how a play-all and its parts are selected together."""

    cut_preference: str = "all"
    play_all_mode: str = "auto"
    play_all_minutes: int = 12


# -- thresholds ------------------------------------------------------------------------

# A title counts as a version of the movie when its runtime is within an hour of the longest and at
# least 70 minutes, which also keeps TV episodes out of version logic. Below the floor, one standing
# title is still the main feature, but a run of same-length titles reads as episodes and gets no main
# feature until episode detection exists.
VERSION_WINDOW_SECONDS = 3600
FEATURE_FLOOR_SECONDS = 70 * 60
EPISODE_CLUSTER_MIN_TITLES = 3
EPISODE_CLUSTER_TOLERANCE = 0.05

# Duplicate: same video resolution, identical byte size and runtimes within this slack.
DUPLICATE_DURATION_SLACK_SECONDS = 5
# Play-all: the candidate plays at least this many clips, at least this many parts play only clips
# of it, and the parts' runtimes add up to the candidate's within max(10s, 2%). The percentage
# slack covers play-alls holding a clip that has no title of its own, which exact coverage misses.
PLAY_ALL_MIN_CLIPS = 2
PLAY_ALL_MIN_PARTS = 2
PLAY_ALL_SLACK_SECONDS = 10
PLAY_ALL_SLACK_RATIO = 0.02
# Only Blu-ray playlists and raw clips have segment maps comparable across titles; DVD segment
# numbers are per-title.
_PLAY_ALL_SOURCE_SUFFIXES = (".mpls", ".m2ts")
# A raw clip, as opposed to an authored playlist: a feature-length title assembled from raw clips
# is the film reassembled from the disc's own segments, not a compilation of extras.
_RAW_CLIP_SUFFIX = ".m2ts"

# Clutter: below this many seconds a title reads as logo or warning-screen material, and an
# authored name matching the pattern is clutter at any length.
VERY_SHORT_SECONDS = 45
CLUTTER_NAME = re.compile(
    r"\b(menu|copyright|fbi|piracy|warning|credits|digital copy|sneak peeks?|previews?|promos?|logo|screen ?saver)\b",
    re.IGNORECASE,
)

# DVDCompare's feature_type is free text; map to a known category by keyword, first hit winning.
_EXTRAS_CATEGORY_KEYWORDS: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("behind the scenes", "making of", "documentary"), BEHIND_THE_SCENES),
    (("delet", "outtake"), DELETED_SCENES),
    (("interview",), INTERVIEWS),
    (("featurette",), FEATURETTES),
    (("trailer", "teaser", "preview", "sneak peek", "promo"), TRAILERS),
    (("short",), SHORTS),
    (("scene",), SCENES),
)

# TheDiscDB's raw item_type label, as the fallback when the page's feature_type names no category;
# "Extra" and the main-movie types name no extras category.
_ITEM_TYPE_CATEGORIES = {"trailer": TRAILERS, "deletedscene": DELETED_SCENES}

# TheDiscDB item_types that name the main movie: a precision pairing to one identifies the title
# as the movie itself, and the structural rules yield to an identification.
_MAIN_MOVIE_ITEM_TYPES = frozenset({"mainmovie"})


# -- assessment results ----------------------------------------------------------------


@dataclass(frozen=True)
class TitleAssessment:
    """What one title is, what to recommend for it, and why.

    `classification` is one of the category constants above or a known extras category;
    `selection_recommendation` is keep, skip or review; `evidence` is human-readable strings for
    the review UI; `match_candidates`/`selected_match` carry the catalog's pairing for the title.
    `confidence` is "high" when a TheDiscDB pairing identifies the main feature, "medium" when the
    duration heuristic chose it, None otherwise. `commentary` is the matched feature's audio
    commentary note when the page names one — an audio fact about the title, never part of its
    name; a play-all's note inherits down to its parts, which play the same commentary track.
    `commentary_tracks` are the identifications the commentary rules landed on this title
    (commentary.py): which track is the commentary and with what label — empty when the rules
    identified none. `sheet_rows` are the forced-subtitles sheet's rows matching this
    title exactly (sheet.py) — the alert the title row surfaces; empty when the sheet matched
    none.
    """

    scan_local_key: str
    classification: str
    selection_recommendation: str
    evidence: Tuple[str, ...] = ()
    confidence: Optional[str] = None
    match_candidates: Tuple[MatchCandidate, ...] = ()
    selected_match: Optional[MatchCandidate] = None
    commentary: Optional[str] = None
    commentary_tracks: Tuple["CommentaryIdentification", ...] = ()
    sheet_rows: Tuple["SheetRow", ...] = ()


# -- the structural rules -------------------------------------------------------------------


def _minutes(seconds: int) -> int:
    return seconds // 60


def _clips(title: TitleFacts) -> Tuple[str, ...]:
    """The Blu-ray clips a title plays, from its segment map; empty when the source is not a
    Blu-ray playlist or raw clip, where segment numbers are per-title and not comparable."""
    source = title.source_file.split("(")[0].strip().lower()
    if not source.endswith(_PLAY_ALL_SOURCE_SUFFIXES):
        return ()
    return tuple(part.strip() for part in title.segment_map.split(",") if part.strip())


def _is_raw_clip(title: TitleFacts) -> bool:
    """Whether the title is a raw clip rather than an authored playlist."""
    return title.source_file.split("(")[0].strip().lower().endswith(_RAW_CLIP_SUFFIX)


def _track_count(title: TitleFacts) -> int:
    return len(title.audio_tracks) + len(title.subtitle_tracks)


def _is_named(title: TitleFacts, disc_label: str) -> bool:
    """Whether the disc authors a name for this title: its working name is not empty and not just
    the disc's label repeated, which is what an unnamed title carries on disc sources."""
    return bool(title.original_name) and title.original_name != disc_label


def _copy_rank(title: TitleFacts, disc_label: str) -> Tuple[bool, int, bool, int]:
    """Which of two identical copies to keep: chapters first (the playlist twin of a raw clip has
    them and the raw clip does not), then more tracks, then an authored name, then the lower
    MakeMKV number."""
    return (bool(title.chapter_count), _track_count(title), _is_named(title, disc_label), -title.make_mkv_number)


def _better_copy(index: int, other: int, titles: Sequence[TitleFacts], disc_label: str) -> bool:
    return _copy_rank(titles[index], disc_label) > _copy_rank(titles[other], disc_label)


def _keep_reason(keeper: TitleFacts, other: TitleFacts, disc_label: str) -> str:
    """Why the kept copy of an identical pair wins, for the skipped title's evidence."""
    if bool(keeper.chapter_count) and not bool(other.chapter_count):
        return "it has chapters"
    if _track_count(keeper) > _track_count(other):
        return "it carries more audio and subtitle tracks"
    if _is_named(keeper, disc_label) and not _is_named(other, disc_label):
        return "the disc authors a name for it"
    return "its title number comes first"


def _duplicate_groups(titles: Sequence[TitleFacts]) -> List[List[int]]:
    """Groups of identical copies: same video resolution, identical byte size, runtimes within
    DUPLICATE_DURATION_SLACK_SECONDS of the group's first. Titles missing any fact the rule needs
    take no part — unknown size or duration is not evidence of a copy."""
    buckets: Dict[Tuple[str, int], List[Tuple[int, int]]] = {}
    for index, title in enumerate(titles):
        if title.video is None or title.duration_seconds is None or title.size_bytes is None:
            continue
        key = (title.video.resolution, title.size_bytes)
        buckets.setdefault(key, []).append((index, title.duration_seconds))
    groups: List[List[int]] = []
    for entries in buckets.values():
        entries.sort(key=lambda entry: entry[1])
        cluster = [entries[0]]
        for entry in entries[1:]:
            if entry[1] - cluster[0][1] <= DUPLICATE_DURATION_SLACK_SECONDS:
                cluster.append(entry)
            else:
                if len(cluster) > 1:
                    groups.append([index for index, _ in cluster])
                cluster = [entry]
        if len(cluster) > 1:
            groups.append([index for index, _ in cluster])
    return groups


def _find_duplicates(titles: Sequence[TitleFacts], disc_label: str) -> Dict[int, Tuple[int, str]]:
    """{title index to skip: (kept index, reason)} for every copy beyond the one to keep."""
    found: Dict[int, Tuple[int, str]] = {}
    for group in _duplicate_groups(titles):
        keeper = group[0]
        for index in group[1:]:
            if _better_copy(index, keeper, titles, disc_label):
                keeper = index
        for index in group:
            if index != keeper:
                found[index] = (keeper, _keep_reason(titles[keeper], titles[index], disc_label))
    return found


def _play_all_parts(
    titles: Sequence[TitleFacts],
    candidate: int,
    excluded: FrozenSet[int],
    disc_label: str,
) -> Optional[List[int]]:
    """The part titles of a play-all candidate, or None when it is not one.

    A part plays only clips of the candidate, is shorter than it, and is not a copy already
    marked duplicate (which would double-count). Parts sharing one clip set count once, keeping
    the better copy.
    """
    candidate_title = titles[candidate]
    duration = candidate_title.duration_seconds
    clips = frozenset(_clips(candidate_title))
    if candidate_title.video is None or duration is None or len(clips) < PLAY_ALL_MIN_CLIPS:
        return None
    best_by_clips: Dict[frozenset, Tuple[int, int]] = {}
    for index, title in enumerate(titles):
        if index == candidate or index in excluded:
            continue
        if title.video is None or title.duration_seconds is None or title.duration_seconds >= duration:
            continue
        part_clips = frozenset(_clips(title))
        if not part_clips or not part_clips <= clips:
            continue
        if part_clips not in best_by_clips or _better_copy(index, best_by_clips[part_clips][0], titles, disc_label):
            best_by_clips[part_clips] = (index, title.duration_seconds)
    parts = [index for index, _ in best_by_clips.values()]
    if len(parts) < PLAY_ALL_MIN_PARTS:
        return None
    total = sum(part_duration for _, part_duration in best_by_clips.values())
    slack = max(PLAY_ALL_SLACK_SECONDS, PLAY_ALL_SLACK_RATIO * duration)
    if abs(total - duration) > slack:
        return None
    return parts


def _find_play_alls(
    titles: Sequence[TitleFacts], duplicates: Dict[int, Tuple[int, str]], disc_label: str
) -> Dict[int, List[int]]:
    """{title index: part indices} for every title whose runtime is the sum of other titles'.

    The rule reads such a title as a compilation — a play-all left as an extra for review. One
    shape is no compilation: a feature-length title whose parts are all raw clips (.m2ts). There
    the disc keeps the film's segments as titles of their own and the playlist reassembles them,
    so the playlist is the film itself; the version split and the identification decide what it
    is, and the structural rule — which exists for compilations — stands down. A compilation of
    authored segment playlists keeps its claim at any length, and so does any play-all below the
    feature floor.
    """
    found: Dict[int, List[int]] = {}
    excluded = frozenset(duplicates)
    durations = [
        title.duration_seconds for title in titles
        if title.video is not None and title.duration_seconds is not None
    ]
    feature_floor = FEATURE_FLOOR_SECONDS
    if durations:
        feature_floor = max(max(durations) - VERSION_WINDOW_SECONDS, FEATURE_FLOOR_SECONDS)
    for candidate in range(len(titles)):
        if candidate in excluded:
            continue
        parts = _play_all_parts(titles, candidate, excluded, disc_label)
        if parts is None:
            continue
        duration = titles[candidate].duration_seconds
        if duration is not None and duration >= feature_floor and all(
            _is_raw_clip(titles[part]) for part in parts
        ):
            continue
        found[candidate] = parts
    return found


def _named_selected(match: Optional[TitleMatch]) -> bool:
    """Whether a title's match selected a candidate carrying a real catalog title name; a pairing
    to a TheDiscDB row that names no title is real but not identification."""
    return match is not None and match.selected is not None and match.selected.named


def extras_category(feature_type: Optional[str]) -> Optional[str]:
    """The known extras category a catalog feature_type names, or None when it names none."""
    lowered = (feature_type or "").lower()
    for keywords, category in _EXTRAS_CATEGORY_KEYWORDS:
        if any(keyword in lowered for keyword in keywords):
            return category
    return None


def _item_type_category(item_type: str) -> Optional[str]:
    """The known extras category a TheDiscDB item_type names, or None when it names none."""
    return _ITEM_TYPE_CATEGORIES.get(item_type.strip().casefold())


def _main_movie_paired(match: Optional[TitleMatch]) -> bool:
    """Whether the precision layer's TheDiscDB row names this title the main movie."""
    return (
        match is not None
        and match.precision is not None
        and match.precision.discdb_title.item_type.strip().casefold() in _MAIN_MOVIE_ITEM_TYPES
    )


def _find_clutter(titles: Sequence[TitleFacts], claimed: FrozenSet[int],
                  matches: Dict[str, TitleMatch], disc_label: str) -> Dict[int, Tuple[str, ...]]:
    """{title index: evidence} for the clutter among the titles the structural rules left and the
    catalog named no title for: very short titles and authored clutter names."""
    found: Dict[int, Tuple[str, ...]] = {}
    for index, title in enumerate(titles):
        if index in claimed:
            continue
        if _named_selected(matches.get(title.scan_local_key)):
            continue
        reasons: List[str] = []
        if title.duration_seconds is not None and title.duration_seconds < VERY_SHORT_SECONDS:
            reasons.append("a very short title ({}s): logo or warning-screen material".format(title.duration_seconds))
        if _is_named(title, disc_label) and CLUTTER_NAME.search(title.original_name):
            reasons.append('the authored name "{}" reads as clutter'.format(title.original_name))
        if reasons:
            found[index] = tuple(reasons)
    return found


# -- the classifier ---------------------------------------------------------------------


@dataclass(frozen=True)
class _Context:
    """Everything the per-title assessment needs that the disc-wide pass computed."""

    features: Dict[int, int]
    main_indexes: FrozenSet[int]
    candidates: FrozenSet[int]
    episode_like: bool
    identified: FrozenSet[int]
    catalog_main: FrozenSet[int]
    matches: Dict[str, TitleMatch]


def _version_split(features: Dict[int, int], allow_shortest: bool = True) -> Tuple[Optional[int], FrozenSet[int], bool]:
    """Pick the main feature among the feature-length titles.

    Returns (main index or None, candidate indices, episode-like flag). Candidates are
    feature-length: within VERSION_WINDOW of the longest title and at least FEATURE_FLOOR. A single
    candidate is the main feature; several candidates are left unresolved — choosing between cuts
    is a guess until identification says which should be on the disc. Below the floor, one standing
    title is still the main feature unless `allow_shortest` is off, but a run of same-length titles
    reads as episodes and gets no main feature until episode detection exists.
    """
    if not features:
        return None, frozenset(), False
    longest = max(features.values())
    floor = max(longest - VERSION_WINDOW_SECONDS, FEATURE_FLOOR_SECONDS)
    candidates = [index for index, duration in features.items() if duration >= floor]
    episode_like = False
    if not candidates:
        cluster = [
            duration for duration in features.values()
            if abs(duration - longest) <= EPISODE_CLUSTER_TOLERANCE * longest
        ]
        if len(cluster) >= EPISODE_CLUSTER_MIN_TITLES:
            episode_like = True
        elif allow_shortest:
            # One feature-length-ish title on a disc of short extras: it is the main feature.
            candidates = [max(features, key=lambda index: features[index])]
    main = candidates[0] if len(candidates) == 1 else None
    return main, frozenset(candidates), episode_like


def _feature_note(match: Optional[TitleMatch]) -> Optional[str]:
    """The matched feature's commentary note, when the pairing landed on the piece the selected
    evidence names: a runtime pairing can swap same-named pieces, and then the note describes
    the other one — the category rule's own caveat, applied to the note the same way. The note is
    an audio fact about the pairing whatever classification the title lands on, so every
    assessment path carries it."""
    if match is None or match.feature is None:
        return None
    if match.selected is not None and match.feature.title.casefold() != match.selected.label.casefold():
        return None
    return match.feature.commentary


def _assess(index: int, title: TitleFacts, ctx: _Context) -> TitleAssessment:
    match = ctx.matches.get(title.scan_local_key)
    selected = match.selected if match is not None else None
    commentary = _feature_note(match)
    evidence: List[str] = []
    if selected is not None:
        evidence.append('the catalog matched it to "{:s}"'.format(selected.label))
    if index in ctx.main_indexes:
        classification, recommendation = MAIN_FEATURE, KEEP
        confidence = "high" if match is not None and match.precision is not None else "medium"
        if index in ctx.catalog_main:
            if len(ctx.catalog_main) == 1:
                evidence.append("the catalog identifies it as the disc's main movie")
            else:
                at_runtime = sum(
                    1 for other in ctx.catalog_main if ctx.features.get(other) == ctx.features.get(index)
                )
                if at_runtime > 1:
                    evidence.append(
                        "the first of {:d} pairings at one runtime stands; the rest wait in review".format(at_runtime)
                    )
                else:
                    evidence.append("the catalog pairs it as the main movie; no other pairing shares its runtime")
        elif index in ctx.identified:
            evidence.append("the catalog names it one of the disc's cuts; each cut at its own runtime stands")
        else:
            duration = ctx.features[index]
            if duration < FEATURE_FLOOR_SECONDS:
                evidence.append("longest title on the disc ({:d} min)".format(_minutes(duration)))
            else:
                evidence.append("the only feature-length title on the disc")
    elif index in ctx.candidates:
        classification, recommendation, confidence = MAIN_FEATURE, REVIEW, None
        if ctx.catalog_main:
            evidence.append("another pairing at the same runtime stands as the keep; which to keep is a preference")
        elif len(ctx.identified) == len(ctx.candidates):
            evidence.append(
                "one of {:d} identified feature-length cuts; which to keep is a preference".format(len(ctx.candidates))
            )
        else:
            evidence.append(
                "one of {:d} feature-length titles; which cut is the main feature awaits identification".format(
                    len(ctx.candidates)
                )
            )
    else:
        classification, confidence = EXTRA, None
        named = _named_selected(match)
        recommendation = KEEP if named else REVIEW
        if match is not None and named:
            # A named match's category: the page's feature_type is the finer grain ("featurette"
            # over TheDiscDB's "Extra"), the heading above the feature and the precision row's
            # item_type filling in where the page names none. On an unnamed pairing the feature
            # assignment is a runtime guess, so it names no category. A runtime pairing can also
            # land on a different piece than the selected evidence names — two titles of one
            # runtime swap page features — and then the page's words describe a piece this title
            # is not: only a feature carrying the selected name types the title.
            same_piece = (
                match.feature is None
                or match.selected is None
                or match.feature.title.casefold() == match.selected.label.casefold()
            )
            category = None
            if same_piece:
                category = extras_category(match.feature.feature_type) if match.feature is not None else None
                if category is None and match.feature is not None:
                    # The pieces of a "Bonus trailers for" group are trailers even when the piece
                    # itself says nothing: a feature listed under a heading inherits the heading's kind.
                    category = extras_category(match.feature.parent_title)
            if category is None and match.precision is not None and match.selected is not None:
                # The catalog's own words for the piece outrank TheDiscDB's coarse item_type,
                # which mis-tags pieces like outtakes as trailers.
                category = extras_category(match.selected.label)
            if category is None and match.precision is not None:
                category = _item_type_category(match.precision.discdb_title.item_type)
            if category is not None:
                classification = category
        if title.duration_seconds is None:
            evidence.append("duration unknown")
        if title.video is None:
            evidence.append("no video track")
        if ctx.episode_like:
            evidence.append(
                "episode-like disc: a run of same-length titles; "
                "episode detection arrives with the catalog work"
            )
    return TitleAssessment(
        scan_local_key=title.scan_local_key,
        classification=classification,
        selection_recommendation=recommendation,
        evidence=tuple(evidence),
        confidence=confidence,
        match_candidates=match.candidates if match is not None else (),
        selected_match=selected,
        commentary=commentary,
    )


def _assess_structural(index: int, title: TitleFacts, duplicates: Dict[int, Tuple[int, str]],
                       play_alls: Dict[int, List[int]], clutter: Dict[int, Tuple[str, ...]],
                       disc: DiscFacts, match: Optional[TitleMatch]) -> Optional[TitleAssessment]:
    """The assessment of a title a structural rule claimed, or None when they left it alone."""
    candidates = match.candidates if match is not None else ()
    selected = match.selected if match is not None else None
    if index in duplicates:
        keeper, reason = duplicates[index]
        evidence = "duplicate of title {:d} (same resolution, duration and byte size), which is kept: {:s}".format(
            disc.titles[keeper].make_mkv_number, reason
        )
        return TitleAssessment(
            scan_local_key=title.scan_local_key,
            classification=DUPLICATE,
            selection_recommendation=SKIP,
            evidence=(evidence,),
            match_candidates=candidates,
            selected_match=selected,
            commentary=_feature_note(match),
        )
    if index in play_alls:
        parts = ", ".join(str(disc.titles[part].make_mkv_number) for part in play_alls[index])
        evidence = ("a Play All of titles {:s}; their runtimes add up to this title's, so keep the "
                    "play-all or its parts".format(parts))
        return TitleAssessment(
            scan_local_key=title.scan_local_key,
            classification=EXTRA,
            selection_recommendation=REVIEW,
            evidence=(evidence,),
            match_candidates=candidates,
            selected_match=selected,
            commentary=_feature_note(match),
        )
    if index in clutter:
        return TitleAssessment(
            scan_local_key=title.scan_local_key,
            classification=CLUTTER,
            selection_recommendation=SKIP,
            evidence=clutter[index],
            match_candidates=candidates,
            selected_match=selected,
            commentary=_feature_note(match),
        )
    return None


def _apply_play_all_preferences(
    assessments: Sequence[TitleAssessment], titles: Sequence[TitleFacts], play_alls: Dict[int, List[int]],
    matches: Dict[str, TitleMatch], disc_label: str, preferences: SelectionPreferences,
) -> Tuple[TitleAssessment, ...]:
    """The play-all verdicts under the selection preferences.

    The mode says what is selected: "both" selects the play-all and its parts together, "play_all"
    selects the play-all and leaves its parts unselected, "parts" leaves the play-all unselected
    and lets the parts keep their own verdicts. "auto" — the default — weighs the play-all's
    length: one at or below `play_all_minutes` is selected as a single file and its named parts
    left unselected, one above leaves its named parts selected and waits in review itself. A
    play-all whose parts are all unnamed is selected on its own in auto, both and play_all — there
    is nothing to choose between.
    """
    mode = preferences.play_all_mode if preferences.play_all_mode in PLAY_ALL_MODES else "auto"
    if not play_alls or mode == "parts":
        return tuple(assessments)
    updated = list(assessments)
    demoted: Dict[int, str] = {}
    for index, parts in play_alls.items():
        named_parts = [
            part for part in parts
            if _is_named(titles[part], disc_label) or _named_selected(matches.get(titles[part].scan_local_key))
        ]
        duration = titles[index].duration_seconds
        if mode == "both":
            selected_line = "selected together with its parts"
            demote = False
        elif mode == "play_all":
            selected_line = "selected on its own, its parts left unselected"
            demote = True
        elif not named_parts:
            selected_line = "its parts are unnamed, so the play-all is selected"
            demote = False
        elif duration is not None and duration <= preferences.play_all_minutes * 60:
            selected_line = ("at {:d} min it is short enough to select as one file, so its parts "
                             "are left unselected").format(_minutes(duration))
            demote = True
        else:
            # The named parts make the choice real: the play-all waits in review and its parts keep
            # their own verdicts.
            continue
        updated[index] = replace(
            updated[index], selection_recommendation=KEEP,
            evidence=updated[index].evidence + (selected_line,),
        )
        if demote:
            for part in named_parts:
                if updated[part].selection_recommendation == KEEP and updated[part].classification != MAIN_FEATURE:
                    demoted[part] = "the play-all is selected; title {:d} is one of its parts".format(
                        titles[index].make_mkv_number)
    for part, reason in demoted.items():
        updated[part] = replace(
            updated[part], selection_recommendation=REVIEW, evidence=updated[part].evidence + (reason,),
        )
    return tuple(updated)


def _apply_cut_preference(
    assessments: Sequence[TitleAssessment], titles: Sequence[TitleFacts], matches: Dict[str, TitleMatch],
    main_indexes: FrozenSet[int], preferences: SelectionPreferences,
) -> Tuple[TitleAssessment, ...]:
    """Move crowned cuts the cut preference does not name out of the default selection.

    Only a label that names a cut can be moved: one carrying a descriptor other than the preferred
    one reads as a different cut, while a label naming no cut at all is left alone — the preference
    has nothing to read on it. A moved cut is left unchecked rather than skipped: the user can
    still select it.
    """
    words = _CUT_PREFERENCE_WORDS.get(preferences.cut_preference)
    if words is None or len(main_indexes) <= 1:
        return tuple(assessments)
    preferred = _CUT_PREFERENCE_LABELS.get(preferences.cut_preference, preferences.cut_preference)
    updated = list(assessments)
    for index in sorted(main_indexes):
        assessment = updated[index]
        if assessment.selection_recommendation != KEEP:
            continue
        match = matches.get(titles[index].scan_local_key)
        selected = match.selected if match is not None else None
        label = selected.label if selected is not None and selected.named else ""
        lowered = label.casefold()
        if not any(descriptor in lowered for descriptor in _CUT_DESCRIPTORS):
            continue
        if any(word in lowered for word in words):
            continue
        updated[index] = replace(
            assessment, selection_recommendation=REVIEW,
            evidence=assessment.evidence + (
                'you preferred the {:s} cut; the matched label "{:s}" is a different cut'.format(preferred, label),
            ),
        )
    return tuple(updated)


def classify_disc(
    disc: DiscFacts, match: Optional[DiscMatch] = None,
    preferences: Optional[SelectionPreferences] = None,
) -> Tuple[TitleAssessment, ...]:
    """Classify every title of one scan, in title order.

    A title the catalog's precision pairing names the main movie is the main feature itself: the
    structural rules and the duration heuristic — which exist to guess what the catalog left
    unnamed — both yield to the identification. Several MainMovie pairings are competing cuts at
    the same runtime: the first in title order stands as the keep and the rest go to review; pairings
    at different runtimes are different cuts and all stand as keeps. The structural rules run
    first: an identical copy is a duplicate to skip, a title whose runtime is the sum of other
    titles is a play-all extra — the selection preferences shape its verdict, and its page's
    commentary note inherits down to its parts — and clutter (very short titles, authored
    clutter names) is skipped among the
    titles duplicate and play-all left — parts included, the structural rule having already
    considered those content segments. A catalog match then names what it can: a named match keeps
    its extra and gives it the category the page or the pairing names, an unnamed pairing names
    nothing and leaves the extra for review, competing cuts cite what they matched, and clutter
    exempts titles the catalog named. Of what remains, the single feature-length candidate is the
    main feature and is kept; several candidates are feature-length versions the classifier will
    not choose between, so they all go to review; named cuts among the candidates are identified,
    and cuts at distinct runtimes are different cuts and each stands as a keep; everything else is
    an extra. The duration heuristic runs on every disc the catalog matched; a non-film placement
    stands down only its below-floor fallback, so a bonus disc's longest short stays an extra while
    a feature-length title crowns wherever it stands. The selection preferences run last: which
    cut is preferred among the crowned cuts, and how a play-all and its parts are selected
    together.
    """
    prefs = preferences if preferences is not None else SelectionPreferences()
    titles = disc.titles
    matches = {tm.scan_local_key: tm for tm in match.title_matches} if match is not None else {}
    duplicates = _find_duplicates(titles, disc.disc_label)
    # The catalog's identification is the classification itself: a title TheDiscDB pairs as the
    # main movie is the main feature, and both the structural rules and the duration heuristic —
    # which exist to guess what the catalog left unnamed — yield to it. A duplicate stays a
    # duplicate: the identification names the movie, not a second copy of it.
    catalog_main = frozenset(
        index for index in range(len(titles))
        if index not in duplicates and _main_movie_paired(matches.get(titles[index].scan_local_key))
    )
    play_alls = _find_play_alls(titles, duplicates, disc.disc_label)
    # The play-all rule yields to the identification: the playlist is the movie itself, not a
    # convenience play-all of its own segments.
    play_alls = {index: parts for index, parts in play_alls.items() if index not in catalog_main}
    # The play-all's parts join the claimed set: the structural rule has already considered them
    # content segments, so the duration heuristic does not second-guess them into clutter. The
    # identified main movie joins too: an identification is no clutter.
    parts = frozenset(index for part_indices in play_alls.values() for index in part_indices)
    claimed = frozenset(duplicates) | frozenset(play_alls) | parts | catalog_main
    clutter = _find_clutter(titles, claimed, matches, disc.disc_label)
    structural = frozenset(duplicates) | frozenset(play_alls) | frozenset(clutter)
    features: Dict[int, int] = {}
    for index, title in enumerate(titles):
        if index in structural:
            continue
        if title.video is not None and title.duration_seconds is not None:
            features[index] = title.duration_seconds
    # The placement gates only the below-floor fallback: a bonus disc's longest short stays an
    # extra, but a feature-length title crowns on any placement — a catalog page that lists the
    # film on no disc entry places every disc of that film on a non-film entry.
    placed_bonus = match is not None and match.disc is not None and not match.disc.is_film
    main_indexes: FrozenSet[int]
    if catalog_main:
        # The identification is the classification: the heuristic stands down, having nothing left
        # to guess. Pairings sharing a runtime are competing cuts of one film: the first in title
        # order stands as the keep — the duplicate rule's own tie-break — and the rest go to review.
        # Pairings at different runtimes are different cuts, and each stands as a keep.
        if len(catalog_main) == 1:
            main_indexes = catalog_main
        else:
            crowned = set()
            runtimes = set()
            for index in sorted(catalog_main):
                runtime = features.get(index)
                if runtime not in runtimes:
                    runtimes.add(runtime)
                    crowned.add(index)
            main_indexes = frozenset(crowned)
        candidates = catalog_main
        episode_like = False
    else:
        main, candidates, episode_like = _version_split(features, allow_shortest=not placed_bonus)
        main_indexes = frozenset([main]) if main is not None else frozenset()
    identified = frozenset(index for index in candidates if _named_selected(matches.get(titles[index].scan_local_key)))
    if not catalog_main and len(identified) > 1:
        # Identification names the cuts on the page's words: cuts at distinct runtimes are
        # different cuts and each stands as a keep — the catalog_main's own crowning, which the
        # duration heuristic alone could not reach. Pairings at one runtime are one cut twice:
        # which stands is a preference, and all wait in review.
        crowned = set()
        runtimes = set()
        for index in sorted(identified):
            runtime = features[index]
            if runtime not in runtimes:
                runtimes.add(runtime)
                crowned.add(index)
        if len(crowned) > 1:
            main_indexes = frozenset(crowned)
    ctx = _Context(features=features, main_indexes=main_indexes, candidates=candidates,
                   episode_like=episode_like, identified=identified, catalog_main=catalog_main,
                   matches=matches)
    assessments: List[TitleAssessment] = []
    for index, title in enumerate(titles):
        tm = matches.get(title.scan_local_key)
        structural_assessment = _assess_structural(index, title, duplicates, play_alls, clutter, disc, tm)
        assessments.append(structural_assessment or _assess(index, title, ctx))
    # The play-all's page note is an audio fact about the playlist and its parts alike — the page
    # carries no note of its own on the parts, which play the same commentary track — so the note
    # the play-all's match carries inherits down to every part that has none.
    for play_all_index, part_indices in play_alls.items():
        note = _feature_note(matches.get(titles[play_all_index].scan_local_key))
        if note is None:
            continue
        for part in part_indices:
            if assessments[part].commentary is None:
                assessments[part] = replace(assessments[part], commentary=note)
    preferred = _apply_play_all_preferences(assessments, titles, play_alls, matches, disc.disc_label, prefs)
    return _apply_cut_preference(preferred, titles, matches, main_indexes, prefs)