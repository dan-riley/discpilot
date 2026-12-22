"""Decision log tests: the rip-time record that holds the pipeline's proposals against the user's
final selects, and the wiring that writes it beside the settings file on every rip.

The record is the coverage measurement's data: one JSON line per rip, joining the analysis's
verdicts — classification, recommendation, match, proposed names — with what the user did:
kept or dropped, the name's decision, the re-match pick and any Movie-field override.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from builders import make_disc, make_title
from discpilot.analysis import DiscAnalysis
from discpilot.catalog.base import Disc, FilmComparison, Release
from discpilot.catalog.thediscdb import (
    FOUND_BY_FINGERPRINT,
    DiscDbDisc,
    DiscDbItem,
    DiscDbRelease,
    TheDiscDbMatch,
)
from discpilot.classify import KEEP, MAIN_FEATURE, REVIEW, TRAILERS, TitleAssessment
from discpilot.decision_log import (
    LOG_FILENAME,
    RECORD,
    SCHEMA,
    RipRow,
    append_record,
    build_rip_record,
    log_path_for,
)
from discpilot.engine.adapter import ScannedTitle
from discpilot.matcher import DiscMatch, MatchCandidate, MatchSelection, TitleMatch
from discpilot.naming import JELLYFIN, WorkInfo, propose_names
from discpilot.review import EDITED, ORIGINAL, ReviewSession
from discpilot.settings import AppSettings
from discpilot.ui.main_window import MainWindow

_WORK = WorkInfo(title="The Example Movie", year=1999, external_id="123", external_source="tmdb")
_FOLDER = "The Example Movie (1999) [tmdbid-123]"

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
_TRAILER = ScannedTitle(
    number=1,
    name="Raw trailer title",
    duration="0:02:00",
    size="300 MB",
    chapters="2",
    source="00501.mpls",
    output_name="Raw trailer title.mkv",
    selected=True,
    tracks=[],
    tree_info="Title 1: Raw trailer title",
)


def _analysis(with_match=False):
    """A real pipeline run: a 1999 example film plus a trailer extra, optionally with a match the
    assessments carry onto their titles, as classify_disc does."""
    facts = make_disc(
        [make_title(0, "Raw movie title", duration=5400), make_title(1, "Raw trailer title", duration=120)],
        label="The Example Movie",
    )
    assessments = (
        TitleAssessment(scan_local_key="scan-1:0", classification=MAIN_FEATURE, selection_recommendation=KEEP, confidence="high"),
        TitleAssessment(scan_local_key="scan-1:1", classification=TRAILERS, selection_recommendation=REVIEW),
    )
    match = None
    if with_match:
        main_match = MatchCandidate(source="runtime", label="The Film", runtime_seconds=5402)
        trailer_match = MatchCandidate(source="thediscdb", label="TheDiscDB title 78", named=False)
        assessments = (
            TitleAssessment(
                scan_local_key="scan-1:0", classification=MAIN_FEATURE, selection_recommendation=KEEP,
                confidence="high", selected_match=main_match,
            ),
            TitleAssessment(
                scan_local_key="scan-1:1", classification=TRAILERS, selection_recommendation=REVIEW,
                selected_match=trailer_match,
            ),
        )
        match = DiscMatch(
            query="The Example Movie",
            candidates=(),
            film=FilmComparison(title="The Example Movie (1999)", year=1999, film_id=123),
            release=Release(name="Blu-ray ALL America - Example Studio"),
            disc=Disc(number=1, format="Blu-ray"),
            title_matches=(
                TitleMatch(
                    scan_local_key="scan-1:0", candidates=(), selected=main_match,
                    feature=None, runtime_delta=2, evidence=(),
                ),
                TitleMatch(
                    scan_local_key="scan-1:1", candidates=(), selected=trailer_match,
                    feature=None, runtime_delta=None, evidence=(),
                ),
            ),
            confidence="medium",
            evidence=("page 'The Example Movie (1994)'",),
        )
    naming = propose_names(facts, assessments, JELLYFIN, work=_WORK)
    return DiscAnalysis(facts=facts, match=match, assessments=assessments, naming=naming, work=_WORK)


def _precision():
    """A TheDiscDB hit: the disc paired exactly to a 1999 film item by fingerprint."""
    item = DiscDbItem(
        title="The Example Movie", year=1999, item_type="movie",
        tmdb_id="123", imdb_id="", tvdb_id="", releases=(),
    )
    return TheDiscDbMatch(
        item=item,
        release=DiscDbRelease(title="The Example Movie", slug="the-example-movie", year=1999, discs=()),
        disc=DiscDbDisc(name="Disc 1", format="4K", content_hash="abc", titles=()),
        found_by=FOUND_BY_FINGERPRINT,
        pairings=(),
        exact_size_hits=30,
    )


def _rows(overrides=None):
    """Two rip rows: title 0 kept and wired, title 1 kept and wired, with `overrides` replacing
    any row by title number."""
    base = {
        0: RipRow(number=0, scan_local_key="scan-1:0", final_name="The Example Movie", kept=True,
                  filename="The Example Movie (1999) [tmdbid-123].mkv", folder=_FOLDER),
        1: RipRow(number=1, scan_local_key="scan-1:1", final_name="The Example Movie", kept=True,
                  filename="The Example Movie.mkv", folder=os.path.join(_FOLDER, TRAILERS)),
    }
    if overrides:
        base.update(overrides)
    return tuple(base[n] for n in sorted(base))


class RecordBuildingTests(unittest.TestCase):
    def test_a_record_carries_each_titles_proposal_against_its_final_state(self):
        analysis = _analysis()
        review = ReviewSession(analysis)
        review.edit("scan-1:0", "My Own Cut")
        # The row's final name is what the tree shows: the edited text, not the proposal.
        edited = RipRow(number=0, scan_local_key="scan-1:0", final_name="My Own Cut", kept=True,
                        filename="My Own Cut (1999) [tmdbid-123].mkv", folder=_FOLDER)
        record = build_rip_record(
            _rows({0: edited}), analysis=analysis, naming=analysis.naming, review=review,
            output_folder="/out", settings=AppSettings(naming_style="jellyfin"),
        )
        self.assertEqual(record["record"], RECORD)
        self.assertEqual(record["schema"], SCHEMA)
        self.assertEqual(record["scan_id"], "scan-1")
        self.assertEqual(record["disc_label"], "The Example Movie")
        self.assertEqual(record["library_folder"], _FOLDER)
        self.assertEqual(
            record["naming_settings"], {"style": "jellyfin", "group_features": True, "group_trailers": True}
        )
        self.assertEqual(record["output_folder"], "/out")
        main, trailer = record["titles"]
        self.assertEqual(main["classification"], MAIN_FEATURE)
        self.assertEqual(main["recommendation"], KEEP)
        self.assertEqual(main["proposed_name"], "The Example Movie")
        self.assertEqual(main["name_status"], EDITED)
        self.assertEqual(main["final_name"], "My Own Cut")
        self.assertTrue(main["kept"])
        self.assertEqual(main["filename"], "My Own Cut (1999) [tmdbid-123].mkv")
        self.assertEqual(trailer["classification"], TRAILERS)
        self.assertEqual(trailer["name_status"], "proposed")
        self.assertEqual(trailer["folder"], os.path.join(_FOLDER, TRAILERS))

    def test_the_naming_settings_carry_the_style_and_only_the_pinned_knobs(self):
        analysis = _analysis()
        settings = AppSettings(naming_style="kodi", year_in_file=False, tag_separator=".")
        record = build_rip_record(_rows(), analysis=analysis, naming=analysis.naming, settings=settings)
        self.assertEqual(record["naming_settings"]["style"], "kodi")
        self.assertFalse(record["naming_settings"]["year_in_file"])
        self.assertEqual(record["naming_settings"]["tag_separator"], ".")
        # A knob left at None follows the preset and stays out of the record.
        self.assertNotIn("include_id", record["naming_settings"])
        # The grouping knobs are app behaviour, not preset values: they always stand in the record.
        self.assertTrue(record["naming_settings"]["group_features"])
        self.assertTrue(record["naming_settings"]["group_trailers"])

    def test_a_reviewed_name_and_a_kept_original_stand_as_their_statuses(self):
        analysis = _analysis()
        review = ReviewSession(analysis)
        review.keep_original("scan-1:1")
        record = build_rip_record(
            _rows({1: RipRow(number=1, scan_local_key="scan-1:1", final_name="Raw trailer title", kept=False)}),
            analysis=analysis, naming=analysis.naming, review=review,
        )
        self.assertEqual(record["titles"][1]["name_status"], ORIGINAL)
        self.assertFalse(record["titles"][1]["kept"])
        self.assertIsNone(record["titles"][1]["filename"])

    def test_the_match_section_names_the_page_and_counts_named_and_paired(self):
        analysis = _analysis(with_match=True)
        record = build_rip_record(_rows(), analysis=analysis, naming=analysis.naming, precision=_precision())
        match = record["match"]
        self.assertEqual(match["confidence"], "medium")
        self.assertEqual(match["page"], {"film_id": 123, "title": "The Example Movie (1999)", "year": 1999})
        self.assertEqual(match["release"], "Blu-ray ALL America - Example Studio")
        self.assertEqual(match["disc"], 1)
        # The unnamed TheDiscDB pairing pairs but names nothing.
        self.assertEqual(match["named"], 1)
        self.assertEqual(match["paired"], 2)
        self.assertEqual(match["titles"], 2)
        self.assertEqual(match["precision"]["found_by"], FOUND_BY_FINGERPRINT)
        self.assertEqual(match["precision"]["item_title"], "The Example Movie")
        self.assertEqual(match["precision"]["exact_size_hits"], 30)
        self.assertEqual(record["titles"][0]["match"]["label"], "The Film")
        self.assertEqual(record["titles"][1]["match"]["named"], False)

    def test_a_pick_and_a_movie_override_ride_the_record(self):
        analysis = _analysis()
        record = build_rip_record(
            _rows(), analysis=analysis, naming=analysis.naming,
            pick=MatchSelection(page_id=14806, release="Blu-ray ALL America - Example Studio"),
            movie_override="The Example Movie II",
        )
        self.assertEqual(record["pick"], {"page_id": 14806, "release": "Blu-ray ALL America - Example Studio", "thediscdb": False})
        self.assertEqual(record["movie_override"], "The Example Movie II")

    def test_without_a_pick_the_record_carries_none(self):
        record = build_rip_record(_rows(), pick=None)
        self.assertIsNone(record["pick"])

    def test_a_record_without_an_analysis_still_carries_the_selects(self):
        record = build_rip_record(
            (
                RipRow(number=0, scan_local_key=None, final_name="Raw movie title", kept=True, filename="Raw movie title.mkv"),
                RipRow(number=1, scan_local_key=None, final_name="Raw trailer title", kept=False),
            ),
            output_folder="/out",
        )
        self.assertIsNone(record["scan_id"])
        self.assertIsNone(record["match"])
        self.assertIsNone(record["naming_settings"])
        self.assertEqual(record["library_folder"], "")
        first, second = record["titles"]
        self.assertEqual(first["final_name"], "Raw movie title")
        self.assertTrue(first["kept"])
        self.assertEqual(first["filename"], "Raw movie title.mkv")
        self.assertFalse(second["kept"])
        self.assertIsNone(second["classification"])
        self.assertIsNone(second["name_status"])

    def test_a_record_is_plain_json(self):
        analysis = _analysis(with_match=True)
        record = build_rip_record(_rows(), analysis=analysis, naming=analysis.naming, review=ReviewSession(analysis))
        self.assertEqual(json.loads(json.dumps(record)), record)


class WriterTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_records_append_as_json_lines(self):
        path = self.root / "data" / LOG_FILENAME
        self.assertTrue(append_record(path, {"record": RECORD, "n": 1}))
        self.assertTrue(append_record(path, {"record": RECORD, "n": 2}))
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["n"] for line in lines], [1, 2])

    def test_an_unwritable_file_returns_false_without_raising(self):
        blocker = self.root / "blocker"
        blocker.write_text("", encoding="utf-8")
        self.assertFalse(append_record(blocker / LOG_FILENAME, {"record": RECORD}))

    def test_the_log_lives_beside_the_settings_file(self):
        self.assertEqual(log_path_for(self.root / "data" / "settings.json"), self.root / "data" / LOG_FILENAME)


class DecisionLogRipTests(unittest.TestCase):
    """The window's rip gate writes the record — and never lets a logging failure sink the rip."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_path = Path(self._tmp.name) / "settings.json"
        self.out_dir = Path(self._tmp.name) / "output"
        self.out_dir.mkdir()

    def _open(self, analysis=None):
        window = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, window)
        window.show()
        window._show_titles([_MOVIE, _TRAILER])
        if analysis is not None:
            window._show_analysis(analysis)
        window.output_edit.setText(str(self.out_dir))
        window.rip_requested.disconnect()
        self.rips = []
        window.rip_requested.connect(self.rips.append)
        self.app.processEvents()
        return window

    @staticmethod
    def _close(window):
        window._thread.quit()
        window._thread.wait(2000)
        window._allow_close = True
        window.close()

    def _record(self):
        path = log_path_for(self.settings_path)
        self.assertTrue(path.exists(), "the rip wrote no decision record")
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        return json.loads(lines[0])

    def test_a_rip_appends_the_proposals_and_the_final_selects(self):
        window = self._open(_analysis())
        # The unnamed trailer arrives unchecked; the record follows what the user checked.
        window.title_tree.topLevelItem(1).setCheckState(0, Qt.CheckState.Checked)
        window._rip()
        record = self._record()
        self.assertEqual(record["scan_id"], "scan-1")
        self.assertEqual(len(self.rips), 1)
        main, trailer = record["titles"]
        self.assertEqual(main["proposed_name"], "The Example Movie")
        self.assertEqual(main["final_name"], "The Example Movie")
        self.assertEqual(main["name_status"], "proposed")
        self.assertTrue(main["kept"])
        self.assertEqual(main["filename"], "The Example Movie (1999) [tmdbid-123].mkv")
        self.assertEqual(trailer["folder"], os.path.join(_FOLDER, TRAILERS))

    def test_an_edit_and_a_dropped_title_stand_in_the_record(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Cut")
        window.title_tree.topLevelItem(1).setCheckState(0, Qt.CheckState.Unchecked)
        window._rip()
        record = self._record()
        main, trailer = record["titles"]
        self.assertEqual(main["name_status"], EDITED)
        self.assertEqual(main["final_name"], "My Own Cut")
        self.assertTrue(main["kept"])
        self.assertFalse(trailer["kept"])
        self.assertIsNone(trailer["filename"])

    def test_a_movie_field_rename_is_logged_as_an_override(self):
        window = self._open(_analysis())
        window.movie_edit.setText("The Example Movie II")
        window._rip()
        self.assertEqual(self._record()["movie_override"], "The Example Movie II")

    def test_the_movie_field_at_its_seeded_title_is_not_an_override(self):
        window = self._open(_analysis())
        window._rip()
        self.assertIsNone(self._record()["movie_override"])

    def test_a_rip_without_an_analysis_still_logs_the_selects(self):
        window = self._open()
        window._rip()
        record = self._record()
        self.assertIsNone(record["scan_id"])
        self.assertIsNone(record["match"])
        self.assertTrue(record["titles"][0]["kept"])

    def test_a_log_failure_never_sinks_the_rip(self):
        window = self._open(_analysis())
        with mock.patch("discpilot.ui.main_window.append_record", return_value=False) as append:
            window._rip()
        self.assertEqual(append.call_count, 1)
        self.assertEqual(len(self.rips), 1)

    def test_a_second_rip_appends_another_record(self):
        window = self._open(_analysis())
        window._rip()
        window._rip()
        path = log_path_for(self.settings_path)
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)


if __name__ == "__main__":
    unittest.main()