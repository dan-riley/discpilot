"""Classification: what each title on a disc is, and what DiscPilot should recommend for it.

Each title gets one category (main feature, extra or duplicate), a selection recommendation
(keep, skip or review) and human-readable evidence for the review UI. The structural rules run
first, from the scan alone: identical copies (duplicate) and titles whose runtimes are the sum of
other titles (play-all, kept as an extra for review — never skipped). Clutter and the catalog-driven
categories arrive with the match-consuming work.
"""

from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

from .discinfo import DiscFacts, TitleFacts
from .matcher import MatchCandidate

# -- categories and selection recommendations ---------------------------------------

MAIN_FEATURE = "main feature"
EXTRA = "extra"
DUPLICATE = "duplicate"

KEEP = "keep"
SKIP = "skip"
REVIEW = "review"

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


# -- assessment results ----------------------------------------------------------------


@dataclass(frozen=True)
class TitleAssessment:
    """What one title is, what to recommend for it, and why.

    `classification` is one of the category constants above; `selection_recommendation` is keep,
    skip or review; `evidence` is human-readable strings for the review UI. `confidence` is
    "medium" when the duration heuristic chose the main feature, None otherwise.
    """

    scan_local_key: str
    classification: str
    selection_recommendation: str
    evidence: Tuple[str, ...] = ()
    confidence: Optional[str] = None
    match_candidates: Tuple[MatchCandidate, ...] = ()
    selected_match: Optional[MatchCandidate] = None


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
    """{title index: part indices} for every title whose runtime is the sum of other titles'."""
    found: Dict[int, List[int]] = {}
    excluded = frozenset(duplicates)
    for candidate in range(len(titles)):
        if candidate in excluded:
            continue
        parts = _play_all_parts(titles, candidate, excluded, disc_label)
        if parts is not None:
            found[candidate] = parts
    return found


# -- the classifier ---------------------------------------------------------------------


@dataclass(frozen=True)
class _Context:
    """Everything the per-title assessment needs that the disc-wide pass computed."""

    features: Dict[int, int]
    main_index: Optional[int]
    candidates: FrozenSet[int]
    episode_like: bool


def _version_split(features: Dict[int, int]) -> Tuple[Optional[int], FrozenSet[int], bool]:
    """Pick the main feature among the feature-length titles.

    Returns (main index or None, candidate indices, episode-like flag). Candidates are
    feature-length: within VERSION_WINDOW of the longest title and at least FEATURE_FLOOR. A single
    candidate is the main feature; several candidates are left unresolved — choosing between cuts
    is a guess until identification says which should be on the disc. Below the floor, one standing
    title is still the main feature, but a run of same-length titles reads as episodes and gets no
    main feature until episode detection exists.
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
        else:
            # One feature-length-ish title on a disc of short extras: it is the main feature.
            candidates = [max(features, key=lambda index: features[index])]
    main = candidates[0] if len(candidates) == 1 else None
    return main, frozenset(candidates), episode_like


def _assess(index: int, title: TitleFacts, ctx: _Context) -> TitleAssessment:
    evidence: List[str] = []
    if index == ctx.main_index:
        classification, recommendation, confidence = MAIN_FEATURE, KEEP, "medium"
        duration = ctx.features[index]
        if duration < FEATURE_FLOOR_SECONDS:
            evidence.append("longest title on the disc ({:d} min)".format(_minutes(duration)))
        else:
            evidence.append("the only feature-length title on the disc")
    elif index in ctx.candidates:
        classification, recommendation, confidence = MAIN_FEATURE, REVIEW, None
        evidence.append(
            "one of {:d} feature-length titles; which cut is the main feature awaits identification".format(
                len(ctx.candidates)
            )
        )
    else:
        classification, recommendation, confidence = EXTRA, REVIEW, None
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
    )


def _assess_structural(index: int, title: TitleFacts, duplicates: Dict[int, Tuple[int, str]],
                       play_alls: Dict[int, List[int]], disc: DiscFacts) -> Optional[TitleAssessment]:
    """The assessment of a title the structural rules claimed, or None when they left it alone."""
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
        )
    return None


def classify_disc(disc: DiscFacts) -> Tuple[TitleAssessment, ...]:
    """Classify every title of one scan, in title order.

    The structural rules run first: an identical copy is a duplicate to skip, and a title whose
    runtime is the sum of other titles is a play-all left as an extra for review. Of what remains,
    the single feature-length candidate is the main feature and is kept; several candidates are
    feature-length versions the classifier will not choose between, so they all go to review;
    everything else is an extra.
    """
    titles = disc.titles
    duplicates = _find_duplicates(titles, disc.disc_label)
    play_alls = _find_play_alls(titles, duplicates, disc.disc_label)
    structural = frozenset(duplicates) | frozenset(play_alls)
    features: Dict[int, int] = {}
    for index, title in enumerate(titles):
        if index in structural:
            continue
        if title.video is not None and title.duration_seconds is not None:
            features[index] = title.duration_seconds
    main_index, candidates, episode_like = _version_split(features)
    ctx = _Context(features=features, main_index=main_index, candidates=candidates, episode_like=episode_like)
    assessments: List[TitleAssessment] = []
    for index, title in enumerate(titles):
        structural_assessment = _assess_structural(index, title, duplicates, play_alls, disc)
        assessments.append(structural_assessment or _assess(index, title, ctx))
    return tuple(assessments)