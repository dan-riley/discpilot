"""Review state tests: the decisions a review session records over one analysis.

The sessions here stand in for the review panel's writes and the rip gate's reads; the
analyses are built from the shared fact builders and the real classify/name passes,
so no fake catalog or network is involved.
"""

import unittest
from dataclasses import replace

from builders import make_disc, make_title
from discpilot.analysis import DiscAnalysis
from discpilot.classify import classify_disc
from discpilot.matcher import MatchCandidate
from discpilot.naming import JELLYFIN, propose_names
from discpilot.review import (
    ACCEPTED,
    EDITED,
    MATCH_RESOLVED,
    MATCH_UNKNOWN,
    ORIGINAL,
    PROPOSED,
    ReviewSession,
    TitleDecision,
)

_CANDIDATE_A = MatchCandidate(source="runtime", label="Trailer", confidence=0.8)
_CANDIDATE_B = MatchCandidate(source="runtime", label="Teaser Trailer", confidence=0.7)


def _analysis(titles, label="The Example Movie"):
    """A real pipeline run over the given titles: facts → classify → name, no catalog."""
    disc = make_disc(titles, label=label)
    assessments = classify_disc(disc)
    naming = propose_names(disc, assessments, JELLYFIN)
    return DiscAnalysis(facts=disc, match=None, assessments=assessments, naming=naming)


def _ambiguous(analysis, index=0):
    """The analysis with one title's assessment made ambiguous: candidates, no selection."""
    assessments = tuple(
        replace(
            assessment,
            match_candidates=(_CANDIDATE_A, _CANDIDATE_B),
            selected_match=None,
        )
        if position == index
        else assessment
        for position, assessment in enumerate(analysis.assessments)
    )
    return replace(analysis, assessments=assessments)


class UndecidedTests(unittest.TestCase):
    def test_an_untouched_title_reports_the_undecided_default(self):
        session = ReviewSession(_analysis([make_title(number=0, name="The Example Movie")]))
        decision = session.decision("scan-1:0")
        self.assertEqual(decision, TitleDecision("scan-1:0"))
        self.assertEqual(decision.name_status, PROPOSED)
        self.assertIsNone(session.effective_name("scan-1:0"))

    def test_a_fresh_session_starts_empty_even_when_the_last_one_decided(self):
        """Decisions attach to one scan: a new analysis gets a new session, never the old verdicts."""
        analysis = _analysis([make_title(number=0, name="The Example Movie")])
        first = ReviewSession(analysis)
        first.accept("scan-1:0")
        second = ReviewSession(analysis)
        self.assertEqual(second.decision("scan-1:0").name_status, PROPOSED)


class NameDecisionTests(unittest.TestCase):
    def setUp(self):
        self.analysis = _analysis([make_title(number=0, name="The Example Movie")])
        self.session = ReviewSession(self.analysis)
        self.key = "scan-1:0"
        self.proposal = self.analysis.naming.proposals[0]

    def test_proposal_exposes_the_pipelines_name(self):
        self.assertEqual(self.session.proposal(self.key), self.proposal)

    def test_accept_records_the_proposals_name(self):
        self.session.accept(self.key)
        decision = self.session.decision(self.key)
        self.assertEqual(decision.name_status, ACCEPTED)
        self.assertEqual(decision.name, self.proposal.display_name)
        self.assertEqual(self.session.effective_name(self.key), self.proposal.display_name)

    def test_edit_records_the_typed_name(self):
        self.session.edit(self.key, "My Own Name")
        decision = self.session.decision(self.key)
        self.assertEqual(decision.name_status, EDITED)
        self.assertEqual(self.session.effective_name(self.key), "My Own Name")

    def test_edit_rejects_an_empty_name(self):
        for empty in ("", "   "):
            with self.assertRaises(ValueError):
                self.session.edit(self.key, empty)

    def test_keep_original_records_the_engine_name(self):
        self.session.keep_original(self.key)
        decision = self.session.decision(self.key)
        self.assertEqual(decision.name_status, ORIGINAL)
        self.assertEqual(decision.name, "The Example Movie")

    def test_reset_returns_the_title_to_undecided(self):
        self.session.accept(self.key)
        self.session.reset(self.key)
        self.assertEqual(self.session.decision(self.key).name_status, PROPOSED)
        self.assertIsNone(self.session.effective_name(self.key))


class MatchDecisionTests(unittest.TestCase):
    def setUp(self):
        self.analysis = _ambiguous(_analysis([make_title(number=0, name="The Example Movie")]))
        self.session = ReviewSession(self.analysis)
        self.key = "scan-1:0"

    def test_ambiguity_reads_from_the_assessment(self):
        self.assertTrue(self.session.is_ambiguous(self.key))
        self.assertEqual(self.session.match_candidates(self.key), (_CANDIDATE_A, _CANDIDATE_B))

    def test_a_title_with_a_selected_match_is_not_ambiguous(self):
        clear = _analysis([make_title(number=0, name="The Example Movie")])
        session = ReviewSession(clear)
        self.assertFalse(session.is_ambiguous("scan-1:0"))

    def test_resolve_records_the_picked_candidate(self):
        self.session.resolve_match(self.key, _CANDIDATE_B)
        decision = self.session.decision(self.key)
        self.assertEqual(decision.match_status, MATCH_RESOLVED)
        self.assertEqual(decision.resolved_match, _CANDIDATE_B)

    def test_resolve_rejects_a_candidate_outside_the_list(self):
        stranger = MatchCandidate(source="dvdcompare", label="Something Else")
        with self.assertRaises(ValueError):
            self.session.resolve_match(self.key, stranger)

    def test_leaving_unknown_records_the_decision(self):
        self.session.leave_match_unknown(self.key)
        decision = self.session.decision(self.key)
        self.assertEqual(decision.match_status, MATCH_UNKNOWN)
        self.assertIsNone(decision.resolved_match)

    def test_reset_name_keeps_the_match_resolution(self):
        """Reverting a name edit is not an un-resolving of the match."""
        self.session.edit(self.key, "My Own Name")
        self.session.resolve_match(self.key, _CANDIDATE_A)
        self.session.reset_name(self.key)
        decision = self.session.decision(self.key)
        self.assertEqual(decision.name_status, PROPOSED)
        self.assertIsNone(decision.name)
        self.assertEqual(decision.match_status, MATCH_RESOLVED)
        self.assertEqual(decision.resolved_match, _CANDIDATE_A)

    def test_name_and_match_decisions_are_independent(self):
        self.session.accept(self.key)
        self.session.resolve_match(self.key, _CANDIDATE_A)
        decision = self.session.decision(self.key)
        self.assertEqual(decision.name_status, ACCEPTED)
        self.assertEqual(decision.name, self.analysis.naming.proposals[0].display_name)
        self.assertEqual(decision.match_status, MATCH_RESOLVED)


class UnknownKeyTests(unittest.TestCase):
    def setUp(self):
        self.session = ReviewSession(_analysis([make_title(number=0, name="The Example Movie")]))

    def test_writes_to_a_key_the_analysis_does_not_carry_are_errors(self):
        for write in (
            lambda: self.session.accept("scan-1:99"),
            lambda: self.session.edit("scan-1:99", "x"),
            lambda: self.session.keep_original("scan-1:99"),
            lambda: self.session.reset("scan-1:99"),
            lambda: self.session.leave_match_unknown("scan-1:99"),
        ):
            with self.assertRaises(KeyError):
                write()


if __name__ == "__main__":
    unittest.main()