"""Classification: what each title on a disc is, and what DiscPilot should recommend for it.

Each title gets one category (main feature or extra) and a selection recommendation (keep or review),
with human-readable evidence for the review UI. The current scope is main-feature identification:
duplicate, clutter and play-all detection arrive with the playlist-to-video matching work.
"""

from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Tuple

from .discinfo import DiscFacts, TitleFacts

# -- categories and selection recommendations ---------------------------------------

MAIN_FEATURE = "main feature"
EXTRA = "extra"

KEEP = "keep"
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


# -- assessment results ----------------------------------------------------------------


@dataclass(frozen=True)
class MatchCandidate:
    """One match of a title against a catalogue or fingerprint.

    Produced by the matching layer (docs/auto-naming-plan.md item 5), not by classification:
    `source` is one of "thediscdb", "fingerprint", "dvdcompare", "runtime", and `label` names
    what was matched. Classification leaves the match fields empty for now.
    """

    source: str
    label: str
    confidence: Optional[float] = None


@dataclass(frozen=True)
class TitleAssessment:
    """What one title is, what to recommend for it, and why.

    `classification` is one of the category constants above; `selection_recommendation` is keep or
    review; `evidence` is human-readable strings for the review UI. `confidence` is "medium" when
    the duration heuristic chose the main feature, None otherwise.
    """

    scan_local_key: str
    classification: str
    selection_recommendation: str
    evidence: Tuple[str, ...] = ()
    confidence: Optional[str] = None
    match_candidates: Tuple[MatchCandidate, ...] = ()
    selected_match: Optional[MatchCandidate] = None


# -- the classifier ---------------------------------------------------------------------


def _minutes(seconds: int) -> int:
    return seconds // 60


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
                "episode detection arrives with the catalogue work"
            )
    return TitleAssessment(
        scan_local_key=title.scan_local_key,
        classification=classification,
        selection_recommendation=recommendation,
        evidence=tuple(evidence),
        confidence=confidence,
    )


def classify_disc(disc: DiscFacts) -> Tuple[TitleAssessment, ...]:
    """Classify every title of one scan, in title order.

    The single feature-length candidate is the main feature and is kept; several candidates are
    feature-length versions the classifier will not choose between, so they all go to review;
    everything else is an extra.
    """
    titles = disc.titles
    features: Dict[int, int] = {}
    for index, title in enumerate(titles):
        if title.video is not None and title.duration_seconds is not None:
            features[index] = title.duration_seconds
    main_index, candidates, episode_like = _version_split(features)
    ctx = _Context(features=features, main_index=main_index, candidates=candidates, episode_like=episode_like)
    return tuple(_assess(index, title, ctx) for index, title in enumerate(titles))