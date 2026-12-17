"""Review state: what the user decided about one scan's proposals.

A ReviewSession wraps one DiscAnalysis and records, per title, whether the user accepted the proposed
name, typed their own, kept the engine's original, or has decided nothing yet — and whether an
ambiguous match was resolved to one of its candidates or left unknown (docs/architecture.md's naming
review). Decisions attach to the current scan only: a rescan gets a fresh session and nothing
persists, because a MakeMKV title number is not a durable identity (docs/naming-integration.md).

The window writes decisions derived from what the Name field holds — the proposal stands there
by default and what is visible is what rips — and reads them back for the status the rip plan reports.
"""

from dataclasses import dataclass, replace
from typing import Dict, Optional, Tuple

from .analysis import DiscAnalysis
from .discinfo import TitleFacts
from .matcher import MatchCandidate
from .naming import NameProposal

# What the user decided about a title's name. PROPOSED means no decision yet: the pipeline's
# proposal stands and the engine's name is still what the rip would carry.
PROPOSED = "proposed"
ACCEPTED = "accepted"
EDITED = "edited"
ORIGINAL = "original"

# What the user decided about a title's ambiguous match (several catalog features close enough to
# pair that the pipeline refused to choose). MATCH_UNDECIDED covers both "no decision" and "the
# match was never ambiguous".
MATCH_UNDECIDED = "undecided"
MATCH_RESOLVED = "resolved"
MATCH_UNKNOWN = "unknown"


@dataclass(frozen=True)
class TitleDecision:
    """One title's review outcome: its name decision and its match decision.

    `name` is the name the user settled on (the proposal's, their own, or the engine's) and None
    while undecided; `resolved_match` is the candidate the user chose when the match was ambiguous.
    """

    scan_local_key: str
    name_status: str = PROPOSED
    name: Optional[str] = None
    match_status: str = MATCH_UNDECIDED
    resolved_match: Optional[MatchCandidate] = None


class ReviewSession:
    """Per-title decisions over one analysis; the state the review panel drives and the rip gate reads.

    Every method keys by `scan_local_key`, the analysis's own title key. Writes to a key the
    analysis does not carry are errors — a decision for a title this scan never saw would be
    exactly the stale-override problem the per-scan lifetime exists to prevent.
    """

    def __init__(self, analysis: DiscAnalysis) -> None:
        self._titles = {title.scan_local_key: title for title in analysis.facts.titles}
        self._assessments = {assessment.scan_local_key: assessment for assessment in analysis.assessments}
        self._proposals = {proposal.scan_local_key: proposal for proposal in analysis.naming.proposals}
        self._decisions: Dict[str, TitleDecision] = {}

    # -- reads -----------------------------------------------------------------------------------

    def decision(self, scan_local_key: str) -> TitleDecision:
        """The title's decision, or the undecided default when the user has said nothing yet."""
        return self._decisions.get(scan_local_key, TitleDecision(scan_local_key))

    def effective_name(self, scan_local_key: str) -> Optional[str]:
        """The name the user settled on, or None when undecided — the engine's name still stands."""
        decision = self._decisions.get(scan_local_key)
        if decision is None or decision.name_status == PROPOSED:
            return None
        return decision.name

    def proposal(self, scan_local_key: str) -> NameProposal:
        """The pipeline's name proposal for the title — what accept applies."""
        return self._proposal(scan_local_key)

    def is_ambiguous(self, scan_local_key: str) -> bool:
        """True when the catalog offered several features close enough to pair but chose none."""
        assessment = self._assessments.get(scan_local_key)
        return assessment is not None and assessment.selected_match is None and bool(assessment.match_candidates)

    def match_candidates(self, scan_local_key: str) -> Tuple[MatchCandidate, ...]:
        """The catalog features an ambiguous title could still resolve to."""
        assessment = self._assessments.get(scan_local_key)
        return assessment.match_candidates if assessment is not None else ()

    # -- name decisions --------------------------------------------------------------------------

    def accept(self, scan_local_key: str) -> None:
        """Accept the proposal: its display name becomes the title's name."""
        proposal = self._proposal(scan_local_key)
        decision = replace(self.decision(scan_local_key), name=proposal.display_name, name_status=ACCEPTED)
        self._decisions[scan_local_key] = decision

    def edit(self, scan_local_key: str, name: str) -> None:
        """Record a name the user typed; an empty one would name the rip nothing."""
        self._require(scan_local_key)
        if not name.strip():
            raise ValueError("a review edit needs a non-empty name")
        decision = replace(self.decision(scan_local_key), name=name, name_status=EDITED)
        self._decisions[scan_local_key] = decision

    def keep_original(self, scan_local_key: str) -> None:
        """Keep the engine's name over the proposal."""
        title = self._require(scan_local_key)
        decision = replace(self.decision(scan_local_key), name=title.original_name, name_status=ORIGINAL)
        self._decisions[scan_local_key] = decision

    def reset(self, scan_local_key: str) -> None:
        """Drop every decision for the title: the proposal and the engine's name stand again."""
        self._require(scan_local_key)
        self._decisions.pop(scan_local_key, None)

    def reset_name(self, scan_local_key: str) -> None:
        """Drop only the name decision, keeping any match resolution — reverting a name edit is
        not un-resolving a match."""
        self._require(scan_local_key)
        decision = self._decisions.get(scan_local_key)
        if decision is None or decision.name_status == PROPOSED:
            return
        self._decisions[scan_local_key] = replace(decision, name_status=PROPOSED, name=None)

    # -- match decisions -------------------------------------------------------------------------

    def resolve_match(self, scan_local_key: str, candidate: MatchCandidate) -> None:
        """Resolve an ambiguous match to the candidate the user picked."""
        self._require(scan_local_key)
        if candidate not in self.match_candidates(scan_local_key):
            raise ValueError("the candidate is not one of this title's matches")
        decision = replace(
            self.decision(scan_local_key), match_status=MATCH_RESOLVED, resolved_match=candidate
        )
        self._decisions[scan_local_key] = decision

    def leave_match_unknown(self, scan_local_key: str) -> None:
        """Leave an ambiguous match unresolved on purpose: nothing identifies the title."""
        self._require(scan_local_key)
        decision = replace(self.decision(scan_local_key), match_status=MATCH_UNKNOWN, resolved_match=None)
        self._decisions[scan_local_key] = decision

    # -- internals -------------------------------------------------------------------------------

    def _require(self, scan_local_key: str) -> TitleFacts:
        """The analysis's title row for the key, or an error: decisions never outrun their scan."""
        title = self._titles.get(scan_local_key)
        if title is None:
            raise KeyError("the analysis carries no title {:s}".format(scan_local_key))
        return title

    def _proposal(self, scan_local_key: str) -> NameProposal:
        proposal = self._proposals.get(scan_local_key)
        if proposal is None:
            raise KeyError("the analysis proposes no name for {:s}".format(scan_local_key))
        return proposal