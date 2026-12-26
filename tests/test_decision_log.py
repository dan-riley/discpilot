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
from dataclasses import replace
from typing import List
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
    RipTrackRow,
    append_record,
    build_rip_record,
    find_rip_record,
    log_path_for,
    read_records,
)
from discpilot.engine.adapter import ScannedTitle, ScannedTrack
from discpilot.matcher import DiscMatch, MatchCandidate, MatchSelection, TitleMatch
from discpilot.naming import JELLYFIN, WorkInfo, propose_names
from discpilot.review import EDITED, MATCH_RESOLVED, ORIGINAL, ReviewSession
from discpilot.settings import AppSettings
from discpilot.ui.main_window import MainWindow, _REVIEW_KEY_ROLE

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


def _track(number, kind, name, selected):
    return ScannedTrack(
        number=number,
        kind=kind,
        name=name,
        selected=selected,
        tree_info="Title 0: {} {}".format(kind, name),
        label="",
        type="",
        stream_flags=0,
    )


# A movie title with the three track kinds the track-row tests toggle: the mandatory video track,
# an audio track whose name gets edited, and an unchecked subtitle track.
_MOVIE_TRACKS = [
    _track(0, "Video", "Main Video", True),
    _track(1, "Audio", "English DTS-HD", True),
    _track(2, "Subtitle", "English SDH", False),
]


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
        paired_bytes=0,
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
            pick=MatchSelection(page_id=14806, release="Blu-ray ALL America - Example Studio", disc=2),
            movie_override="The Example Movie II",
        )
        self.assertEqual(record["pick"], {"page_id": 14806, "release": "Blu-ray ALL America - Example Studio", "release_year": None, "disc": 2, "thediscdb": False})
        self.assertEqual(record["movie_override"], "The Example Movie II")

    def test_the_users_side_of_every_choice_stands_beside_the_engines(self):
        # The record's point: the engine's choice against the user's — the classifier's verdict
        # beside the user's correction, and the candidate the user resolved an ambiguity to in full.
        candidates = (
            MatchCandidate(source="runtime", label="The Film", named=True, runtime_seconds=5402),
            MatchCandidate(source="dvdcompare", label="Other Cut", named=False, runtime_seconds=5390),
        )
        analysis = replace(
            _analysis(),
            assessments=(
                TitleAssessment(
                    scan_local_key="scan-1:0", classification=MAIN_FEATURE,
                    selection_recommendation=REVIEW, match_candidates=candidates,
                ),
                _analysis().assessments[1],
            ),
        )
        review = ReviewSession(analysis)
        review.resolve_match("scan-1:0", candidates[1])
        record = build_rip_record(
            _rows(), analysis=analysis, naming=analysis.naming, review=review,
            classification_overrides={"scan-1:0": TRAILERS},
        )
        main, trailer = record["titles"]
        self.assertEqual(main["classification"], MAIN_FEATURE)
        self.assertEqual(main["final_classification"], TRAILERS)
        self.assertIsNone(main["match"])
        self.assertEqual(
            main["resolved_match"],
            {"source": "dvdcompare", "label": "Other Cut", "named": False, "runtime_seconds": 5390},
        )
        self.assertEqual(main["match_status"], MATCH_RESOLVED)
        # Without a correction the user's side stands at the engine's.
        self.assertEqual(trailer["classification"], TRAILERS)
        self.assertEqual(trailer["final_classification"], TRAILERS)

    def test_the_track_rows_stand_the_engine_name_against_the_users(self):
        # The record's point at track level: the engine's track name and check against the user's.
        analysis = _analysis()
        tracks = (
            RipTrackRow(number=0, kind="Video", original_name="Main Video", final_name="Main Video", kept=True),
            RipTrackRow(
                number=1, kind="Audio", original_name="English DTS-HD", final_name="My Audio Track", kept=False
            ),
        )
        edited = RipRow(
            number=0, scan_local_key="scan-1:0", final_name="The Example Movie", kept=True, tracks=tracks
        )
        record = build_rip_record(_rows({0: edited}), analysis=analysis, naming=analysis.naming)
        self.assertEqual(
            record["titles"][0]["tracks"],
            [
                {"number": 0, "kind": "Video", "original_name": "Main Video", "final_name": "Main Video", "kept": True},
                {
                    "number": 1,
                    "kind": "Audio",
                    "original_name": "English DTS-HD",
                    "final_name": "My Audio Track",
                    "kept": False,
                },
            ],
        )
        # A title whose row carries no tracks stands an empty list.
        self.assertEqual(record["titles"][1]["tracks"], [])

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

    def _open(self, analysis=None, titles=None):
        window = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, window)
        window.show()
        window._show_titles(titles if titles is not None else [_MOVIE, _TRAILER])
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


class ReaderTests(unittest.TestCase):
    """Reading the log back: every parseable record, and the most recent one describing a disc."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / LOG_FILENAME

    def _write(self, *records):
        with open(self.path, "w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record) + "\n")

    @staticmethod
    def _record(**overrides):
        record = {
            "record": RECORD,
            "schema": SCHEMA,
            "timestamp": "2026-12-23T00:00:00+00:00",
            "source_kind": "disc",
            "disc_label": "EXAMPLE_DISC",
            "titles": [
                {"number": 0, "original_name": "Raw movie title", "duration_seconds": 5400, "size_bytes": 20000},
                {"number": 1, "original_name": "Raw trailer title", "duration_seconds": 120, "size_bytes": 300},
            ],
        }
        record.update(overrides)
        return record

    def _titles(self):
        return [
            (0, "Raw movie title", 5400, 20000),
            (1, "Raw trailer title", 120, 300),
        ]

    def test_read_records_keeps_the_parseable_ones_oldest_first(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(self._record()) + "\n")
            handle.write("not json at all\n")
            handle.write(json.dumps(self._record(disc_label="OTHER")) + "\n")
        records = read_records(self.path)
        self.assertEqual([record["disc_label"] for record in records], ["EXAMPLE_DISC", "OTHER"])

    def test_a_missing_log_reads_as_no_records(self):
        self.assertEqual(read_records(self.path), [])

    def test_find_rip_record_prefers_the_latest_match(self):
        self._write(self._record(timestamp="older"), self._record(timestamp="newest"))
        found = find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        self.assertEqual(found["timestamp"], "newest")

    def test_a_record_of_another_disc_is_not_a_match(self):
        self._write(self._record(disc_label="OTHER_DISC"), self._record(source_kind="file"))
        found = find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        self.assertIsNone(found)

    def test_a_missing_label_on_either_side_does_not_block_a_match(self):
        # Records written before the engine's label was wired into the facts carry none, and a
        # disc whose engine reported no label scans as none: the shared titles alone identify the
        # disc, so the label only separates when both sides name one.
        self._write(self._record(disc_label=""))
        self.assertIsNotNone(
            find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        )
        self._write(self._record(disc_label="EXAMPLE_DISC"))
        self.assertIsNotNone(
            find_rip_record(self.path, source_kind="disc", disc_label="", titles=self._titles())
        )

    def test_a_combo_discs_other_layer_does_not_match(self):
        # A combo's two layers report the same playlists under the same names and runtimes; only
        # the size tells them apart, so a name-only overlap must never match one layer's record
        # to the other — the 4K rip's record stays away from the Blu-ray scan.
        self._write(self._record(titles=[
            {"number": 0, "original_name": "Raw movie title", "duration_seconds": 5400, "size_bytes": 60000},
            {"number": 1, "original_name": "Raw trailer title", "duration_seconds": 120, "size_bytes": 4000},
        ]))
        found = find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        self.assertIsNone(found)

    def test_drifted_durations_do_not_match(self):
        # The same playlist reported with different numbers is not a match: a false negative
        # (a greyed button) is the safe direction, a wrong disc's state is not.
        self._write(self._record(titles=[
            {"number": 0, "original_name": "Raw movie title", "duration_seconds": 9999, "size_bytes": 20000},
            {"number": 1, "original_name": "Raw trailer title", "duration_seconds": 8888, "size_bytes": 300},
        ]))
        found = find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        self.assertIsNone(found)

    def test_a_different_title_count_still_matches_on_the_shared_titles(self):
        # The min-length setting changed between scans: the record's scan reported a title the
        # rescan drops, and the rescan one the record never had.
        self._write(self._record(titles=[
            {"number": 0, "original_name": "Raw movie title", "duration_seconds": 5400, "size_bytes": 20000},
            {"number": 1, "original_name": "Raw trailer title", "duration_seconds": 120, "size_bytes": 300},
            {"number": 2, "original_name": "Raw commentary title", "duration_seconds": 60, "size_bytes": 100},
        ]))
        self.assertIsNotNone(
            find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        )
        self._write(self._record(titles=[
            {"number": 0, "original_name": "Raw movie title", "duration_seconds": 5400, "size_bytes": 20000},
        ]))
        self.assertIsNotNone(
            find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        )

    def test_renumbered_titles_still_match_on_content(self):
        # MakeMKV numbers are not a durable identity: the same titles under different numbers.
        self._write(self._record(titles=[
            {"number": 7, "original_name": "Raw movie title", "duration_seconds": 5400, "size_bytes": 20000},
            {"number": 8, "original_name": "Raw trailer title", "duration_seconds": 120, "size_bytes": 300},
        ]))
        self.assertIsNotNone(
            find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        )

    def test_a_title_list_of_another_disc_does_not_match(self):
        self._write(self._record(titles=[
            {"number": 0, "original_name": "A Completely Other Film", "duration_seconds": 5400, "size_bytes": 20000},
        ]))
        found = find_rip_record(self.path, source_kind="disc", disc_label="EXAMPLE_DISC", titles=self._titles())
        self.assertIsNone(found)


class RipStateReloadTests(unittest.TestCase):
    """The Reload rip state button: the decisions of this disc's most recent rip come back off the
    log — after navigating away within a session, and on a fresh scan of a re-inserted disc."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_path = Path(self._tmp.name) / "settings.json"
        self.out_dir = Path(self._tmp.name) / "output"
        self.out_dir.mkdir()

    def _open(self, analysis=None, titles=None):
        window = MainWindow(auto_scan_drives=False, settings_path=self.settings_path)
        self.addCleanup(self._close, window)
        window.show()
        window._show_titles(titles if titles is not None else [_MOVIE, _TRAILER])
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

    def _rip_and_settle(self, window):
        """Rip, then end the engine side the way a finished rip does — the harness never runs the
        worker, so nothing would otherwise stand the window down."""
        window._rip()
        window._engine_finished()

    def test_a_reload_restores_the_rips_decisions(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Cut")
        window.title_tree.topLevelItem(1).setCheckState(0, Qt.CheckState.Checked)
        self._rip_and_settle(window)
        window.output_edit.setText(str(self.out_dir / "wrong"))
        # Navigating away: any re-render resets the review session, dropping the decisions.
        window._render_analysis(window._analysis)
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "The Example Movie")
        window._reload_rip_state()
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "My Own Cut")
        self.assertEqual(window.title_tree.topLevelItem(0).checkState(0), Qt.CheckState.Checked)
        self.assertEqual(window.title_tree.topLevelItem(1).checkState(0), Qt.CheckState.Checked)
        self.assertEqual(window.output_edit.text(), str(self.out_dir))
        self.assertIn("restored 2 title(s)", window.log_view.toPlainText())

    def test_a_reload_restores_the_movie_override(self):
        window = self._open(_analysis())
        window.movie_edit.setText("The Example Movie II")
        self._rip_and_settle(window)
        window._render_analysis(window._analysis)
        self.assertEqual(window.movie_edit.text(), "The Example Movie")
        window._reload_rip_state()
        self.assertEqual(window.movie_edit.text(), "The Example Movie II")

    def test_a_reload_lives_through_a_running_rip(self):
        window = self._open(_analysis())
        window.title_tree.topLevelItem(0).setText(0, "My Own Cut")
        window._rip()  # the harness never settles the engine side: the rip is still running
        self.assertTrue(window.reload_button.isEnabled())
        window.output_edit.setText(str(self.out_dir / "wrong"))
        window._reload_rip_state()
        self.assertEqual(window.title_tree.topLevelItem(0).text(0), "My Own Cut")
        self.assertEqual(window.output_edit.text(), str(self.out_dir))

    def test_a_classification_correction_rides_the_record(self):
        window = self._open(_analysis())
        key = window.title_tree.topLevelItem(0).data(0, _REVIEW_KEY_ROLE)
        window._classification_chosen(key, TRAILERS)
        self._rip_and_settle(window)
        path = log_path_for(self.settings_path)
        record = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
        main = record["titles"][0]
        self.assertEqual(main["classification"], MAIN_FEATURE)
        self.assertEqual(main["final_classification"], TRAILERS)

    def test_a_reload_restores_classification_corrections(self):
        window = self._open(_analysis())
        key = window.title_tree.topLevelItem(0).data(0, _REVIEW_KEY_ROLE)
        window._classification_chosen(key, TRAILERS)
        self._rip_and_settle(window)
        window._render_analysis(window._analysis)
        self.assertEqual(window._classification_overrides, {})
        window._reload_rip_state()
        self.assertEqual(window._classification_overrides.get(key), TRAILERS)

    def test_a_reload_with_no_matching_record_says_so(self):
        window = self._open(_analysis())
        window._reload_rip_state()
        self.assertIn("no rip in the decision log matches this disc", window.log_view.toPlainText())

    def test_a_fresh_scan_of_a_ripped_disc_offers_the_reload(self):
        first = self._open(_analysis())
        self._rip_and_settle(first)
        second = self._open(_analysis())
        self.assertIn("previous rip matches this disc", second.log_view.toPlainText())
        self.assertTrue(second.reload_button.isEnabled())

    def test_the_reload_button_stands_down_until_an_analysis_lands(self):
        window = self._open()
        self.assertFalse(window.reload_button.isEnabled())

    def test_the_reload_button_stands_greyed_while_the_log_holds_no_rip_for_the_disc(self):
        # The button promises state only when the log holds it: an analysis with no matching record
        # leaves it greyed rather than telling the user after the click that there is nothing.
        window = self._open(_analysis())
        self.assertFalse(window.reload_button.isEnabled())
        self._rip_and_settle(window)
        self.assertTrue(window.reload_button.isEnabled())

    def test_a_reload_restores_track_name_edits_and_checks(self):
        titles = [replace(_MOVIE, tracks=list(_MOVIE_TRACKS)), _TRAILER]
        first = self._open(_analysis(), titles=titles)
        title = first.title_tree.topLevelItem(0)
        title.child(1).setText(1, "My Audio Track")
        title.child(2).setCheckState(0, Qt.CheckState.Checked)
        self._rip_and_settle(first)
        # A fresh window stands the tracks at the engine's defaults; the reload brings the edits back.
        second = self._open(_analysis(), titles=titles)
        second._reload_rip_state()
        row = second.title_tree.topLevelItem(0)
        self.assertEqual(row.child(1).text(1), "My Audio Track")
        self.assertEqual(row.child(2).checkState(0), Qt.CheckState.Checked)
        # The mandatory video track's fixed check stands untouched.
        self.assertEqual(row.child(0).checkState(0), Qt.CheckState.Checked)

    def test_a_reload_across_a_different_title_count_notes_the_unmatched(self):
        # The min-length setting changed between the rip and the rescan: the scan reports fewer
        # titles, and the restore lands what pairs while the message notes the rest.
        first = self._open(_analysis())
        first.title_tree.topLevelItem(0).setText(0, "My Own Cut")
        self._rip_and_settle(first)
        second = self._open(_analysis(), titles=[_MOVIE])
        second._reload_rip_state()
        self.assertEqual(second.title_tree.topLevelItem(0).text(0), "My Own Cut")
        self.assertIn("restored 1 of the rip's 2 title(s)", second.log_view.toPlainText())

    def test_a_reload_of_an_unmemoized_version_re_matches_before_applying(self):
        first = self._open(_analysis())
        first._pick = MatchSelection(page_id=8)
        self._rip_and_settle(first)
        second = self._open(_analysis())
        second.rematch_requested.disconnect()
        picks: List[MatchSelection] = []
        second.rematch_requested.connect(picks.append)
        second._reload_rip_state()
        self.assertEqual(picks, [MatchSelection(page_id=8)])
        # The decisions wait for the re-match: the rows still stand at the proposals.
        self.assertIsNotNone(second._restore_record)
        self.assertEqual(second.title_tree.topLevelItem(0).text(0), "The Example Movie")

    def test_a_switch_to_another_version_drops_a_queued_restore(self):
        window = self._open(_analysis())
        window._restore_record = {"record": RECORD}
        window._restore_selection = MatchSelection(page_id=8)
        window._select_version(MatchSelection())
        self.assertIsNone(window._restore_record)


if __name__ == "__main__":
    unittest.main()