"""Name-field review tests: the tree's Name field is the review surface.

After an analysis the field holds the proposal — what you see is what rips — edits
record decisions in the review session, a title with several ranked match candidates gets
them as its editor's dropdown, and the row's check state follows the recommendation.
"""

import os
import unittest
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QCompleter, QLineEdit, QStyleOptionViewItem

from discpilot.analysis import DEFAULT_STYLE, DiscAnalysis
from discpilot.classify import DELETED_SCENES, TRAILERS, classify_disc
from discpilot.engine.adapter import ScannedTitle
from discpilot.matcher import MatchCandidate
from discpilot.naming import propose_names
from discpilot.review import EDITED, MATCH_RESOLVED, ORIGINAL, PROPOSED
from discpilot.ui.main_window import (
    MainWindow,
    _DETAIL_EDITOR_OBJECT,
    _MATCH_LABELS_ROLE,
    _REVIEW_KEY_ROLE,
    _candidate_display,
    _candidate_labels,
    _format_runtime,
)
from builders import details_pairs, make_disc, make_title

_CANDIDATE_A = MatchCandidate(source="runtime", label="Trailer", confidence=0.8, runtime_seconds=56)
_CANDIDATE_B = MatchCandidate(source="runtime", label="Teaser Trailer", confidence=0.7, runtime_seconds=90)

_MOVIE = ScannedTitle(
    number=0,
    name="Raw movie title",
    duration="1:30:00",
    size="20 GB",
    chapters="8",
    source="00502.mpls",
    output_name="Raw movie title.mkv",
    selected=True,
    tracks=[],
    tree_info="Title 0: Raw movie title",
)
_SPECIAL = ScannedTitle(
    number=1,
    name="Raw special title",
    duration="0:00:30",
    size="120 MB",
    chapters="1",
    source="00501.mpls",
    output_name="Raw special title.mkv",
    selected=True,
    tracks=[],
    tree_info="Title 1: Raw special title",
)


def _analysis(ambiguous=False):
    """A real pipeline run over the two fake titles; `ambiguous` gives the movie two ranked
    candidates and no selection. The disc's label names the proposals after the example film, so
    the proposed name visibly differs from the engine's raw title names."""
    facts = make_disc(
        [make_title(0, "Raw movie title", duration=5400), make_title(1, "Raw special title", duration=30)],
        label="The Example Movie",
    )
    assessments = classify_disc(facts, None)
    if ambiguous:
        assessments = tuple(
            replace(assessment, match_candidates=(_CANDIDATE_A, _CANDIDATE_B), selected_match=None)
            if position == 0
            else assessment
            for position, assessment in enumerate(assessments)
        )
    naming = propose_names(facts, assessments, DEFAULT_STYLE)
    return DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming)


class CandidateLabelTests(unittest.TestCase):
    def test_a_single_or_duplicate_candidate_is_no_choice(self):
        assessment = _analysis().assessments[0]
        self.assertEqual(_candidate_labels(assessment, DEFAULT_STYLE), ())
        self.assertEqual(
            _candidate_labels(replace(assessment, match_candidates=(_CANDIDATE_A,)), DEFAULT_STYLE), ()
        )
        duplicate = replace(_CANDIDATE_A, confidence=0.5)
        self.assertEqual(
            _candidate_labels(
                replace(assessment, match_candidates=(_CANDIDATE_A, duplicate)), DEFAULT_STYLE
            ),
            (),
        )

    def test_two_distinct_candidates_rank_best_first(self):
        assessment = _analysis().assessments[0]
        ranked = replace(assessment, match_candidates=(_CANDIDATE_B, _CANDIDATE_A))
        self.assertEqual(
            _candidate_labels(ranked, DEFAULT_STYLE), ("Teaser Trailer (1:30)", "Trailer (0:56)")
        )

    def test_the_runtime_tells_two_candidates_under_one_name_apart(self):
        assessment = _analysis().assessments[0]
        longer = replace(_CANDIDATE_A, runtime_seconds=120)
        self.assertEqual(
            _candidate_labels(
                replace(assessment, match_candidates=(_CANDIDATE_A, longer)), DEFAULT_STYLE
            ),
            ("Trailer (0:56)", "Trailer (2:00)"),
        )

    def test_a_bracketed_cut_shows_as_the_styles_label(self):
        # The dropdown offers the names naming would propose: a catalog label's trailing bracket
        # in the style's version-label form, so a pick does not undo the proposal's reformat.
        assessment = _analysis().assessments[0]
        cut = replace(_CANDIDATE_A, label="The Example Movie (Theatrical Cut)")
        extended = replace(_CANDIDATE_B, label="The Example Movie (Extended Cut)")
        self.assertEqual(
            _candidate_labels(
                replace(assessment, match_candidates=(cut, extended)), DEFAULT_STYLE
            ),
            ("The Example Movie - Theatrical Cut (0:56)", "The Example Movie - Extended Cut (1:30)"),
        )

    def test_a_candidate_without_a_runtime_shows_its_label_alone(self):
        assessment = _analysis().assessments[0]
        plain = replace(_CANDIDATE_A, runtime_seconds=None)
        self.assertEqual(_candidate_display(plain, DEFAULT_STYLE, assessment.classification), "Trailer")
        self.assertEqual(_format_runtime(56), "0:56")
        self.assertEqual(_format_runtime(3725), "1:02:05")

    def test_unnamed_pairings_are_not_offered_as_choices(self):
        # A TheDiscDB row identified by index alone names no content; the details pane already
        # shows what the pairing is, so it never takes a dropdown slot.
        assessment = _analysis().assessments[0]
        unnamed = replace(_CANDIDATE_A, named=False, label="TheDiscDB title 3")
        self.assertEqual(
            _candidate_labels(
                replace(assessment, match_candidates=(_CANDIDATE_A, unnamed)), DEFAULT_STYLE
            ),
            (),
        )
        ranked = replace(assessment, match_candidates=(unnamed, _CANDIDATE_B, _CANDIDATE_A))
        self.assertEqual(
            _candidate_labels(ranked, DEFAULT_STYLE), ("Teaser Trailer (1:30)", "Trailer (0:56)")
        )

    def test_a_trailers_dropdown_shows_the_grouped_name(self):
        # The dropdown carries the grouping naming would propose: the trailers prefix, the
        # redundant trailing "Trailer" stripped — and a name that is nothing but the word stands
        # as the prefix alone.
        assessment = _analysis().assessments[0]
        trailers = replace(assessment, classification=TRAILERS, match_candidates=(_CANDIDATE_B, _CANDIDATE_A))
        self.assertEqual(
            _candidate_labels(trailers, DEFAULT_STYLE), ("Trailers - Teaser (1:30)", "Trailers (0:56)")
        )

    def test_a_heading_groups_the_dropdown_too(self):
        assessment = _analysis().assessments[0]
        under_heading = replace(
            assessment,
            classification=DELETED_SCENES,
            match_candidates=(
                replace(_CANDIDATE_A, label="Credits", parent_title="Bonus features"),
                replace(_CANDIDATE_B, label="Interviews", parent_title="Bonus features"),
            ),
        )
        self.assertEqual(
            _candidate_labels(under_heading, DEFAULT_STYLE),
            ("Bonus features - Credits (0:56)", "Bonus features - Interviews (1:30)"),
        )

    def test_grouping_off_leaves_the_dropdown_plain(self):
        assessment = _analysis().assessments[0]
        trailers = replace(assessment, classification=TRAILERS, match_candidates=(_CANDIDATE_B, _CANDIDATE_A))
        style = replace(DEFAULT_STYLE, group_features=False)
        self.assertEqual(
            _candidate_labels(trailers, style), ("Teaser Trailer (1:30)", "Trailer (0:56)")
        )


class ReviewFieldTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def _open(self, analysis=None):
        window = MainWindow(auto_scan_drives=False)
        self.addCleanup(self._close, window)
        window.show()
        window._show_titles([_MOVIE, _SPECIAL])
        if analysis is not None:
            window._show_analysis(analysis)
        self.app.processEvents()
        return window

    @staticmethod
    def _close(window):
        window._thread.quit()
        window._thread.wait(2000)
        window._allow_close = True
        window.close()

    @staticmethod
    def _details(window):
        return dict(details_pairs(window))

    def test_the_proposal_stands_in_the_field(self):
        window = self._open(_analysis())
        row = window.title_tree.topLevelItem(0)
        self.assertEqual(row.text(0), "The Example Movie")
        details = self._details(window)
        self.assertEqual(details["Name"], "The Example Movie")
        # The keep recommendation leaves the title checked.
        self.assertEqual(row.checkState(0).name, "Checked")

    def test_the_recommendation_sets_the_check_state(self):
        window = self._open(_analysis())
        # Title 0 classifies as the main feature (keep): checked; title 1 as clutter (skip):
        # unchecked, even though the engine had it selected.
        self.assertEqual(window.title_tree.topLevelItem(0).checkState(0).name, "Checked")
        self.assertEqual(window.title_tree.topLevelItem(1).checkState(0).name, "Unchecked")

    def test_what_is_visible_is_what_rips(self):
        window = self._open(_analysis())
        _, title_names, _, output_names, title_folders, _ = window._rip_edits([0])
        self.assertEqual(title_names, {0: "The Example Movie"})
        self.assertEqual(output_names[0], "The Example Movie.mkv")
        # The proposal's stem rips under the analysis's library folder.
        self.assertEqual(title_folders[0], "The Example Movie")

    def test_typing_a_name_records_an_edit(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Name")
        decision = window._review.decision("scan-1:0")
        self.assertEqual(decision.name_status, EDITED)
        self.assertEqual(decision.name, "My Own Name")

    def test_typing_the_engine_name_back_records_keeping_the_original(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "Raw movie title")
        decision = window._review.decision("scan-1:0")
        self.assertEqual(decision.name_status, ORIGINAL)
        self.assertEqual(decision.name, "Raw movie title")

    def test_renaming_an_unselected_title_checks_it(self):
        window = self._open(_analysis())
        row = window.title_tree.topLevelItem(1)
        self.assertEqual(row.checkState(0).name, "Unchecked")
        row.setText(0, "My Own Cut")
        self.assertEqual(row.checkState(0).name, "Checked")

    def test_unchecking_a_renamed_title_stays_unchecked(self):
        window = self._open(_analysis())
        row = window.title_tree.topLevelItem(1)
        row.setText(0, "My Own Cut")
        row.setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(row.checkState(0).name, "Unchecked")

    def test_reverting_to_the_proposal_or_clearing_the_field_is_undecided_again(self):
        window = self._open(_analysis())
        row = window.title_tree.topLevelItem(0)
        row.setText(0, "My Own Name")
        row.setText(0, "The Example Movie")
        self.assertEqual(window._review.decision("scan-1:0").name_status, PROPOSED)
        row.setText(0, "")
        self.assertEqual(window._review.decision("scan-1:0").name_status, PROPOSED)

    def test_picking_a_candidate_sets_the_name_and_resolves_the_match(self):
        window = self._open(_analysis(ambiguous=True))
        row = window.title_tree.topLevelItem(0)
        self.assertEqual(row.data(0, _MATCH_LABELS_ROLE), ("Trailer (0:56)", "Teaser Trailer (1:30)"))

        index = window.title_tree.indexFromItem(row, 0)
        editor = window._title_delegate.createEditor(window.title_tree.viewport(), QStyleOptionViewItem(), index)
        self.assertIsInstance(editor, QComboBox)
        self.assertEqual(
            [editor.itemText(i) for i in range(editor.count())], ["Trailer (0:56)", "Teaser Trailer (1:30)"]
        )
        editor.setCurrentIndex(1)
        window._title_delegate.setModelData(editor, window.title_tree.model(), index)

        # The dropdown shows the runtime to tell candidates apart; the saved name is the label
        # alone — the "(1:30)" suffix must not travel into the rip.
        self.assertEqual(row.text(0), "Teaser Trailer")
        decision = window._review.decision("scan-1:0")
        self.assertEqual(decision.match_status, MATCH_RESOLVED)
        self.assertEqual(decision.resolved_match, _CANDIDATE_B)
        self.assertEqual(decision.name_status, EDITED)
        self.assertEqual(decision.name, "Teaser Trailer")

        # Reverting the name to the proposal keeps the match resolution: a name edit is not an
        # un-resolving of the match.
        row.setText(0, "The Example Movie")
        decision = window._review.decision("scan-1:0")
        self.assertEqual(decision.name_status, PROPOSED)
        self.assertEqual(decision.match_status, MATCH_RESOLVED)

    def test_typing_in_the_dropdown_field_keeps_what_you_type(self):
        # The field stays freely editable even when the typed text prefix-matches a candidate:
        # the candidates filter a popup below it instead of completing inline, which would
        # rewrite the field to the candidate.
        window = self._open(_analysis(ambiguous=True))
        row = window.title_tree.topLevelItem(0)
        index = window.title_tree.indexFromItem(row, 0)
        editor = window._title_delegate.createEditor(window.title_tree.viewport(), QStyleOptionViewItem(), index)
        self.assertIsInstance(editor, QComboBox)
        completer = editor.completer()
        self.assertEqual(completer.completionMode(), QCompleter.CompletionMode.PopupCompletion)
        self.assertIs(completer.model(), editor.model())

        # Completion only fires while the editor is up and focused, as it is in a real edit.
        editor.show()
        line = editor.lineEdit()
        line.setFocus()
        self.app.processEvents()
        line.selectAll()
        QTest.keyClicks(line, "Teaser")
        self.app.processEvents()
        self.assertEqual(line.text(), "Teaser")
        popup_model = completer.popup().model()
        self.assertEqual([popup_model.data(popup_model.index(i, 0)) for i in range(popup_model.rowCount())],
                         ["Teaser Trailer (1:30)"])

        window._title_delegate.setModelData(editor, window.title_tree.model(), index)
        self.assertEqual(row.text(0), "Teaser")
        decision = window._review.decision("scan-1:0")
        self.assertEqual(decision.name_status, EDITED)
        self.assertEqual(decision.name, "Teaser")

    def test_picking_a_grouped_candidate_saves_the_grouped_name(self):
        # With grouping on, the dropdown shows the grouped names and a pick saves one as-is —
        # the runtime suffix and the prefix's own strip travel with it.
        facts = make_disc(
            [make_title(0, "Raw movie title", duration=5400), make_title(1, "Raw special title", duration=30)],
            label="The Example Movie",
        )
        assessments = tuple(
            replace(
                assessment,
                classification=TRAILERS,
                match_candidates=(_CANDIDATE_A, _CANDIDATE_B),
                selected_match=_CANDIDATE_A,
            )
            if position == 0
            else assessment
            for position, assessment in enumerate(classify_disc(facts, None))
        )
        naming = propose_names(facts, assessments, DEFAULT_STYLE)
        analysis = DiscAnalysis(facts=facts, match=None, assessments=assessments, naming=naming)
        window = self._open(analysis)
        row = window.title_tree.topLevelItem(0)
        # The proposal groups too: a candidate named "Trailer" stands as the prefix alone.
        self.assertEqual(row.text(0), "Trailers")
        self.assertEqual(
            row.data(0, _MATCH_LABELS_ROLE), ("Trailers (0:56)", "Trailers - Teaser (1:30)")
        )

        index = window.title_tree.indexFromItem(row, 0)
        editor = window._title_delegate.createEditor(window.title_tree.viewport(), QStyleOptionViewItem(), index)
        self.assertIsInstance(editor, QComboBox)
        editor.setCurrentIndex(1)
        window._title_delegate.setModelData(editor, window.title_tree.model(), index)

        self.assertEqual(row.text(0), "Trailers - Teaser")
        decision = window._review.decision("scan-1:0")
        self.assertEqual(decision.match_status, MATCH_RESOLVED)
        self.assertEqual(decision.resolved_match, _CANDIDATE_B)
        self.assertEqual(decision.name_status, EDITED)
        self.assertEqual(decision.name, "Trailers - Teaser")

    def test_a_title_without_several_candidates_keeps_the_plain_editor(self):
        window = self._open(_analysis())
        row = window.title_tree.topLevelItem(1)
        self.assertEqual(row.data(0, _MATCH_LABELS_ROLE), ())
        index = window.title_tree.indexFromItem(row, 0)
        editor = window._title_delegate.createEditor(window.title_tree.viewport(), QStyleOptionViewItem(), index)
        self.assertIsInstance(editor, QLineEdit)

    def test_a_new_analysis_starts_a_fresh_session(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Name")
        self.assertEqual(window._review.decision("scan-1:0").name_status, EDITED)

        window._show_titles([_MOVIE, _SPECIAL])
        window._show_analysis(_analysis())
        self.app.processEvents()
        self.assertEqual(window._review.decision("scan-1:0").name_status, PROPOSED)
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "The Example Movie")

    def test_the_editable_rows_carry_their_editors(self):
        # Classification offers the known categories as a combo and the proposed filename a field
        # the user can rewrite — both inline in the pane; every other row is plain text.
        window = self._open(_analysis())

        def editors_in(layout):
            found = []
            for index in range(layout.count()):
                item = layout.itemAt(index)
                widget = item.widget()
                if widget is None:
                    nested = item.layout()
                    if nested is not None:
                        found.extend(editors_in(nested))
                elif widget.objectName() == _DETAIL_EDITOR_OBJECT:
                    found.append(widget)
            return found

        editors = editors_in(window.details_view.widget().layout())
        self.assertEqual(len(editors), 2)
        self.assertIsInstance(editors[0], QComboBox)
        self.assertIsInstance(editors[1], QLineEdit)
        combo = editors[0]
        self.assertIn(TRAILERS, [combo.itemText(position) for position in range(combo.count())])

    def test_editing_the_classification_rerenders_the_naming(self):
        # A classification correction stands over the classifier's verdict and the naming re-renders
        # under it — the folder follows the corrected category — and re-picking the classifier's own
        # category drops the override.
        window = self._open(_analysis())
        item = window.title_tree.topLevelItem(1)
        window.title_tree.setCurrentItem(item)
        self.app.processEvents()
        key = item.data(0, _REVIEW_KEY_ROLE)
        original = window._assessment_for(key).classification
        window._classification_chosen(key, TRAILERS)
        self.assertEqual(window._classification_overrides[key], TRAILERS)
        _, _, _, output_names, title_folders, _ = window._rip_edits([1])
        self.assertTrue(title_folders[1].endswith(TRAILERS))
        self.assertEqual(self._details(window)["Classification"], TRAILERS)
        window._classification_chosen(key, original)
        self.assertNotIn(key, window._classification_overrides)

    def test_editing_the_filename_overrides_the_proposal(self):
        # The pane's filename field stands over whatever the Name derives: the rip writes the file
        # exactly as typed and the pane's output path follows. An empty or unusable name leaves the
        # previous filename standing; typing the proposal back drops the override.
        window = self._open(_analysis())
        item = window.title_tree.topLevelItem(0)
        key = item.data(0, _REVIEW_KEY_ROLE)
        editor = QLineEdit("My Own File.mkv")
        window._filename_chosen(key, editor)
        self.assertEqual(window._filename_overrides[key], "My Own File.mkv")
        _, _, _, output_names, title_folders, _ = window._rip_edits([0])
        self.assertEqual(output_names[0], "My Own File.mkv")
        details = self._details(window)
        self.assertEqual(details["Filename"], "My Own File.mkv")
        self.assertTrue(details["Output path"].endswith("My Own File.mkv"))
        editor.setText("")
        window._filename_chosen(key, editor)
        self.assertEqual(editor.text(), "My Own File.mkv")
        editor.setText("...")
        window._filename_chosen(key, editor)
        self.assertEqual(editor.text(), "My Own File.mkv")
        proposal = window._naming_by_key[key]
        editor.setText(proposal.filename_stem + ".mkv")
        window._filename_chosen(key, editor)
        self.assertNotIn(key, window._filename_overrides)

    def test_renaming_the_title_moves_the_panes_filename_field(self):
        # The Filename editor stands at what the rip would write: the proposal's filename until the
        # Name is edited, then the filename the edit derives — an explicit edit stands over both.
        window = self._open(_analysis())
        item = window.title_tree.topLevelItem(0)
        window.title_tree.setCurrentItem(item)
        self.app.processEvents()
        proposal = window._naming_by_key[item.data(0, _REVIEW_KEY_ROLE)]
        self.assertEqual(self._details(window)["Filename"], proposal.filename_stem + ".mkv")
        item.setText(0, "My Own Name")
        details = self._details(window)
        self.assertNotEqual(details["Filename"], proposal.filename_stem + ".mkv")
        self.assertIn("My Own Name", details["Filename"])
        self.assertTrue(details["Output path"].endswith(details["Filename"]))


if __name__ == "__main__":
    unittest.main()