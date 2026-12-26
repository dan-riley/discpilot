import unittest
from dataclasses import replace

from discpilot.catalog.base import Disc, Feature
from discpilot.catalog.thediscdb import PAIRED_BY_SIZE, DiscDbTitle, TitlePairing
from discpilot.classify import (
    BEHIND_THE_SCENES,
    CLUTTER,
    DELETED_SCENES,
    DUPLICATE,
    EXTRA,
    FEATURETTES,
    INTERVIEWS,
    KEEP,
    MAIN_FEATURE,
    REVIEW,
    SCENES,
    SelectionPreferences,
    SHORTS,
    SKIP,
    TRAILERS,
    classify_disc,
)
from discpilot.discinfo import TrackFacts
from discpilot.matcher import CONF_NONE, SOURCE_DVDIGNORE, SOURCE_THEDISCDB, DiscMatch, MatchCandidate, TitleMatch
from builders import make_disc, make_title


def _assessments(titles, match=None, label="", preferences=None):
    """Classify one disc and index the assessments by scan-local key."""
    disc = make_disc(titles, label=label)
    return {assessment.scan_local_key: assessment for assessment in classify_disc(disc, match, preferences)}


def _title_match(key, label, feature_type=None, selected=True, parent_title=None):
    """A TitleMatch pairing one scan key to one catalog feature; `selected=False` leaves it ambiguous."""
    candidate = MatchCandidate(source=SOURCE_DVDIGNORE, label=label, confidence=0.9)
    return TitleMatch(
        scan_local_key=key,
        candidates=(candidate,),
        selected=candidate if selected else None,
        feature=Feature(title=label, feature_type=feature_type, parent_title=parent_title),
        runtime_delta=2,
        evidence=("paired by runtime",),
    )


def _unnamed_pairing_match(key, label):
    """A TitleMatch whose selected evidence is a size pairing to a TheDiscDB row that names no
    title: the label is the row's index and the candidate is not named."""
    candidate = MatchCandidate(source=SOURCE_THEDISCDB, label=label, confidence=0.9, named=False)
    return replace(
        _title_match(key, label),
        candidates=(candidate,), selected=candidate, feature=None,
        precision=_pairing(key, "", ""),
    )


def _disc_match(*title_matches, disc=None):
    return DiscMatch(
        query="Movie", candidates=(), film=None, release=None, disc=disc,
        title_matches=tuple(title_matches), confidence=CONF_NONE, evidence=(),
    )


def _pairing(key, description, item_type):
    row = DiscDbTitle(index=3, source_file="00700.mpls", segment_map="", duration_seconds=None,
                      size_bytes=None, item_type=item_type, description=description,
                      season=None, episode=None)
    return TitlePairing(scan_local_key=key, discdb_title=row, matched_by=PAIRED_BY_SIZE)


def _precision_match(key, description, item_type):
    """A TitleMatch whose selected evidence is a TheDiscDB row pairing; the page typed nothing."""
    return replace(_title_match(key, description), feature=None, precision=_pairing(key, description, item_type))


class SingleMovieTests(unittest.TestCase):
    def test_the_longest_title_is_the_main_feature(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, source="00800.mpls"),
            make_title(1, "Making Of", duration=3600, source="00812.mpls"),
        ])

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)
        self.assertEqual(main.confidence, "medium")
        self.assertIn("only feature-length title", " ".join(main.evidence))

        extra = by_key["scan-1:1"]
        self.assertEqual(extra.classification, EXTRA)
        # Unnamed by the catalog, the extra waits in review.
        self.assertEqual(extra.selection_recommendation, REVIEW)

    def test_a_single_short_movie_is_still_the_main_feature(self):
        # 65 min sits below the 70-minute feature floor, but nothing else on the disc is long.
        by_key = _assessments([make_title(0, "Movie", duration=3900, source="00800.mpls")])

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)
        self.assertIn("longest title on the disc", " ".join(main.evidence))


class VersionTests(unittest.TestCase):
    def test_a_featurette_below_the_version_window_is_an_extra(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=8100),        # 135 min
            make_title(1, "Making Of", duration=3600),    # 60 min, outside the 75-minute window
        ])

        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)
        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)

    def test_several_feature_length_versions_all_go_to_review(self):
        # The classifier will not choose between cuts before catalog identification says what
        # should be on the disc; both stay main-feature candidates for the user to decide.
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, source="00800.mpls"),
            make_title(1, "Movie", duration=8100, source="00801.mpls"),
        ])

        for key in ("scan-1:0", "scan-1:1"):
            assessment = by_key[key]
            self.assertEqual(assessment.classification, MAIN_FEATURE)
            self.assertEqual(assessment.selection_recommendation, REVIEW)
            self.assertIsNone(assessment.confidence)
            self.assertIn("awaits identification", " ".join(assessment.evidence))

    def test_episode_like_disc_gets_no_main_feature(self):
        # Eight same-length titles read as episodes; episode detection arrives with the catalog
        # work, so the honest fallback is extras for review rather than a bogus main feature.
        episodes = [
            make_title(i, "Episode {:d}".format(i + 1), duration=2640, source="{:05d}.mpls".format(400 + i))
            for i in range(8)
        ]
        by_key = _assessments(episodes)

        for assessment in by_key.values():
            self.assertEqual(assessment.classification, EXTRA)
            self.assertEqual(assessment.selection_recommendation, REVIEW)
        self.assertIn("episode-like", " ".join(by_key["scan-1:0"].evidence))


class NameHandlingTests(unittest.TestCase):
    def test_play_all_words_alone_do_not_make_a_play_all(self):
        # The play-all rule is structural — segment maps and summed runtimes. Names are consulted
        # only for clutter, where the disc's own authored comment says what the title is; a name
        # alone is never evidence of anything else.
        by_key = _assessments([
            make_title(0, "Play All", duration=7200, source="00800.mpls"),
        ])

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)


class EdgeCaseTests(unittest.TestCase):
    def test_unknown_duration_is_an_extra_for_review(self):
        by_key = _assessments([make_title(0, "Mystery", duration=None)])

        assessment = by_key["scan-1:0"]
        self.assertEqual(assessment.classification, EXTRA)
        self.assertEqual(assessment.selection_recommendation, REVIEW)
        self.assertIn("duration unknown", " ".join(assessment.evidence))

    def test_a_title_without_video_is_an_extra(self):
        by_key = _assessments([make_title(0, "Audio Only", duration=3600, video=None)])

        assessment = by_key["scan-1:0"]
        self.assertEqual(assessment.classification, EXTRA)
        self.assertIn("no video track", " ".join(assessment.evidence))

    def test_empty_disc(self):
        disc = make_disc(())

        self.assertEqual(classify_disc(disc), ())

    def test_assessments_carry_the_title_scan_local_keys(self):
        titles = (make_title(4), make_title(5))
        disc = make_disc(titles, scan_id="scan-9")

        assessments = classify_disc(disc)

        # The classifier passes identities through; it never invents its own.
        self.assertEqual([a.scan_local_key for a in assessments], [t.scan_local_key for t in titles])


class DuplicateTests(unittest.TestCase):
    """Identical copies: same resolution, runtime within the slack and identical byte size."""

    def test_the_copy_with_chapters_is_the_one_kept(self):
        # A playlist and its raw .m2ts twin are the same content; the playlist carries chapters
        # and the raw clip does not.
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls", chapters=28),
            make_title(1, "Movie", duration=7200, size=8_000_000_000, source="00800.m2ts", chapters=None),
        ])

        kept, copy = by_key["scan-1:0"], by_key["scan-1:1"]
        self.assertEqual(kept.classification, MAIN_FEATURE)
        self.assertEqual(kept.selection_recommendation, KEEP)
        self.assertEqual(copy.classification, DUPLICATE)
        self.assertEqual(copy.selection_recommendation, SKIP)
        self.assertIn("duplicate of title 0", " ".join(copy.evidence))
        self.assertIn("it has chapters", " ".join(copy.evidence))

    def test_more_tracks_break_a_tie_without_chapters(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, size=8_000_000_000, chapters=None),
            make_title(1, "Movie", duration=7200, size=8_000_000_000, chapters=None,
                       audio_tracks=(TrackFacts(1, "Audio"), TrackFacts(2, "Audio"))),
        ])

        self.assertEqual(by_key["scan-1:0"].classification, DUPLICATE)
        self.assertIn("more audio and subtitle tracks", " ".join(by_key["scan-1:0"].evidence))
        self.assertEqual(by_key["scan-1:1"].classification, MAIN_FEATURE)

    def test_three_copies_keep_one_and_skip_two(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, size=8_000_000_000, chapters=28),
            make_title(1, "Movie", duration=7200, size=8_000_000_000, chapters=28),
            make_title(2, "Movie", duration=7200, size=8_000_000_000, chapters=28),
        ])

        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)
        self.assertEqual(by_key["scan-1:1"].classification, DUPLICATE)
        self.assertEqual(by_key["scan-1:2"].classification, DUPLICATE)
        self.assertIn("title number comes first", " ".join(by_key["scan-1:1"].evidence))

    def test_different_sizes_are_not_duplicates(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, size=8_000_000_000),
            make_title(1, "Movie", duration=7200, size=7_500_000_000),
        ])

        # Two feature-length titles with no way to tell them apart: both stay for review.
        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)
        self.assertEqual(by_key["scan-1:0"].selection_recommendation, REVIEW)
        self.assertEqual(by_key["scan-1:1"].classification, MAIN_FEATURE)

    def test_different_resolutions_are_not_duplicates(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, size=8_000_000_000, video="1920x1080"),
            make_title(1, "Movie", duration=7200, size=8_000_000_000, video="3840x2160"),
        ])

        for key in ("scan-1:0", "scan-1:1"):
            self.assertEqual(by_key[key].classification, MAIN_FEATURE)

    def test_durations_beyond_the_slack_are_not_duplicates(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, size=8_000_000_000),
            make_title(1, "Movie", duration=7206, size=8_000_000_000),
        ])

        for key in ("scan-1:0", "scan-1:1"):
            self.assertEqual(by_key[key].classification, MAIN_FEATURE)

    def test_unknown_size_is_not_a_duplicate(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200, size=8_000_000_000),
            make_title(1, "Movie", duration=7200, size=None),
        ])

        self.assertEqual(by_key["scan-1:1"].classification, MAIN_FEATURE)


class PlayAllTests(unittest.TestCase):
    """A title whose runtime is the sum of other titles' is a play-all: an extra, never a
    structural skip. The selection preferences shape its verdict — bare parts leave it standing
    as the selection, named parts leave it in review — and a precision pairing naming the title
    the main movie lifts the claim: the catalog's identification outranks the structural inference."""

    @staticmethod
    def _disc(play_all_duration=1000, part_durations=(400, 350, 240), part_clips=("1", "2", "3"),
              candidate_clips="1,2,3", candidate_source="00731.mpls", part_source_prefix="007"):
        titles = [make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls",
                             segment_map="99")]
        titles.append(make_title(1, "Deleted Scenes Play All", duration=play_all_duration,
                                 size=9_000_000_000, source=candidate_source, segment_map=candidate_clips))
        for offset, (duration, clip) in enumerate(zip(part_durations, part_clips)):
            titles.append(make_title(2 + offset, "DS {:d}".format(offset + 1), duration=duration,
                                     size=1_000_000_000 + offset, source="{:s}0{:d}.mpls".format(part_source_prefix, offset),
                                     segment_map=clip))
        return titles

    def test_a_title_that_sums_its_parts_is_a_play_all(self):
        by_key = _assessments(self._disc())

        play_all = by_key["scan-1:1"]
        self.assertEqual(play_all.classification, EXTRA)
        self.assertEqual(play_all.selection_recommendation, REVIEW)
        evidence = " ".join(play_all.evidence)
        self.assertIn("Play All", evidence)
        self.assertIn("2, 3, 4", evidence)
        # The parts keep their own assessments: unnamed extras for review like the play-all.
        for key in ("scan-1:2", "scan-1:3", "scan-1:4"):
            self.assertEqual(by_key[key].classification, EXTRA)
            self.assertEqual(by_key[key].selection_recommendation, REVIEW)
        # The movie is untouched by the play-all.
        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)

    def test_a_short_part_of_a_play_all_is_not_clutter(self):
        # The play-all rule has already considered the parts: they are the disc's own content
        # grouping, so the duration heuristic does not call a 55-second piece junk.
        by_key = _assessments(self._disc(play_all_duration=105, part_durations=(55, 50)))

        play_all = by_key["scan-1:1"]
        self.assertIn("Play All", " ".join(play_all.evidence))
        for key in ("scan-1:2", "scan-1:3"):
            self.assertEqual(by_key[key].classification, EXTRA)
            self.assertEqual(by_key[key].selection_recommendation, REVIEW)

    def test_parts_that_do_not_add_up_are_not_a_play_all(self):
        by_key = _assessments(self._disc(part_durations=(400, 300)))

        play_all = by_key["scan-1:1"]
        self.assertEqual(play_all.classification, EXTRA)
        self.assertNotIn("Play All", " ".join(play_all.evidence))

    def test_parts_outside_the_candidate_clips_do_not_count(self):
        by_key = _assessments(self._disc(part_durations=(400, 350, 240), part_clips=("1", "2", "9")))

        play_all = by_key["scan-1:1"]
        self.assertNotIn("Play All", " ".join(play_all.evidence))

    def test_a_single_part_is_not_a_play_all(self):
        by_key = _assessments(self._disc(part_durations=(990,)))

        self.assertNotIn("Play All", " ".join(by_key["scan-1:1"].evidence))

    def test_a_feature_length_assembly_of_raw_clips_is_not_a_play_all(self):
        # The disc keeps the film's raw clips beside the playlist that reassembles them, and their
        # runtimes sum to the playlist's. A play-all is a compilation of extras: a feature-length
        # title assembled from raw clips is the film itself, and the version split — not the
        # play-all rule — decides what it is, so the assembly stands as the main feature instead
        # of being demoted to an extra.
        titles = [
            make_title(0, "Movie", duration=6800, size=8_000_000_000, source="00590.mpls",
                       segment_map="1,2,3"),
            make_title(1, "Movie clip one", duration=3400, size=1_000_000_000, source="00001.m2ts",
                       segment_map="1"),
            make_title(2, "Movie clip two", duration=3390, size=1_000_000_001, source="00002.m2ts",
                       segment_map="2"),
        ]
        by_key = _assessments(titles)

        self.assertNotIn("Play All", " ".join(by_key["scan-1:0"].evidence))
        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)
        self.assertEqual(by_key["scan-1:0"].selection_recommendation, KEEP)

    def test_dvd_sources_do_not_get_play_all_detection(self):
        # DVD segment numbers are per-title, so a map match across titles means nothing there.
        titles = [
            make_title(0, "Movie", duration=7200, size=8_000_000_000, source="VTS_00_0.IFO", segment_map="5"),
            make_title(1, "Play All", duration=1000, size=9_000_000_000, source="VTS_01_0.IFO", segment_map="1,2"),
            make_title(2, "Part 1", duration=500, size=1_000_000_000, source="VTS_01_1.VOB", segment_map="1"),
            make_title(3, "Part 2", duration=500, size=1_000_000_001, source="VTS_01_2.VOB", segment_map="2"),
        ]
        by_key = _assessments(titles)

        self.assertNotIn("Play All", " ".join(by_key["scan-1:1"].evidence))

    def test_a_bonus_disc_play_all_is_not_claimed_as_the_main_feature(self):
        # The misfire the plan records on real bonus discs: the longest title is a play-all of
        # the appendices, not the movie. With it recognized, no title is claimed as main feature.
        titles = [
            make_title(0, "Appendix Play All", duration=5400, size=9_000_000_000, source="00700.mpls",
                       segment_map="1,2,3"),
            make_title(1, "Appendix 1", duration=1800, size=1_000_000_000, source="00701.mpls", segment_map="1"),
            make_title(2, "Appendix 2", duration=1800, size=1_000_000_001, source="00702.mpls", segment_map="2"),
            make_title(3, "Appendix 3", duration=1800, size=1_000_000_002, source="00703.mpls", segment_map="3"),
        ]
        by_key = _assessments(titles)

        self.assertEqual(by_key["scan-1:0"].classification, EXTRA)
        self.assertIn("Play All", " ".join(by_key["scan-1:0"].evidence))
        for assessment in by_key.values():
            self.assertNotEqual(assessment.classification, MAIN_FEATURE)

    def test_a_main_movie_paired_play_all_is_crowned_instead(self):
        # The misfire the decision log recorded: a disc that authors the movie as its segments
        # has a playlist whose runtime is their sum, the structural rule claims it, and the disc
        # loses its main feature. TheDiscDB's pairing names the playlist the main movie, and the
        # identification is the classification: the playlist is the main feature itself.
        titles = [
            make_title(0, "Movie Play All", duration=7200, size=9_000_000_000,
                       source="00001.mpls", segment_map="1,2,3"),
            make_title(1, "Segment 1", duration=2500, size=3_000_000_000,
                       source="00487.m2ts", segment_map="1"),
            make_title(2, "Segment 2", duration=2500, size=3_000_000_001,
                       source="00488.m2ts", segment_map="2"),
            make_title(3, "Segment 3", duration=2200, size=2_000_000_002,
                       source="00489.m2ts", segment_map="3"),
        ]
        match = _disc_match(_precision_match("scan-1:0", "Movie (Main Cut)", "MainMovie"))
        by_key = _assessments(titles, match)

        playlist = by_key["scan-1:0"]
        self.assertEqual(playlist.classification, MAIN_FEATURE)
        self.assertEqual(playlist.selection_recommendation, KEEP)
        self.assertEqual(playlist.confidence, "high")
        self.assertIn("identifies it as the disc's main movie", " ".join(playlist.evidence))
        self.assertNotIn("Play All", " ".join(playlist.evidence))
        # The segments stay the unnamed extras for review the structural rule always left them.
        for key in ("scan-1:1", "scan-1:2", "scan-1:3"):
            self.assertEqual(by_key[key].classification, EXTRA)
            self.assertEqual(by_key[key].selection_recommendation, REVIEW)

    def test_a_play_all_the_catalog_calls_an_extra_stays_a_play_all(self):
        # The exemption is for the main movie alone: TheDiscDB's own Extra row does not lift the
        # structural claim, and the playlist stays a play-all extra for review.
        by_key = _assessments(
            self._disc(),
            _disc_match(_precision_match("scan-1:1", "Deleted Scenes Play All", "Extra")),
        )

        play_all = by_key["scan-1:1"]
        self.assertEqual(play_all.classification, EXTRA)
        self.assertIn("Play All", " ".join(play_all.evidence))
        # The disc's own movie is untouched by the pairing on another title.
        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)

    def test_a_duplicate_twin_is_not_a_play_all_part(self):
        # The structural passes compose: duplicates are marked first and never enter a play-all's
        # part sum, so a part's twin cannot inflate it.
        titles = [
            make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls", segment_map="99"),
            make_title(1, "Play All", duration=1000, size=9_000_000_000, source="00731.mpls", segment_map="1,2"),
            make_title(2, "Part 1", duration=500, size=1_000_000_000, source="00701.mpls", segment_map="1",
                       chapters=3),
            make_title(3, "Part 1 raw", duration=500, size=1_000_000_000, source="00701.m2ts", segment_map="1"),
            make_title(4, "Part 2", duration=500, size=1_000_000_001, source="00702.mpls", segment_map="2"),
        ]
        by_key = _assessments(titles)

        self.assertEqual(by_key["scan-1:3"].classification, DUPLICATE)
        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)
        self.assertIn("Play All", " ".join(by_key["scan-1:1"].evidence))


class SelectionPreferenceTests(unittest.TestCase):
    """The selection preferences shape the review's defaults: which cut is preferred when a disc
    carries several, and how a play-all and its parts are selected together."""

    @staticmethod
    def _play_all_disc(play_all_duration, part_durations, part_names=("DS 1", "DS 2")):
        titles = [make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls",
                             segment_map="99")]
        titles.append(make_title(1, "Deleted Scenes Play All", duration=play_all_duration,
                                 size=9_000_000_000, source="00731.mpls", segment_map="1,2"))
        for offset, (duration, name) in enumerate(zip(part_durations, part_names)):
            titles.append(make_title(2 + offset, name, duration=duration,
                                     size=1_000_000_000 + offset, source="0070{:d}.mpls".format(offset),
                                     segment_map=str(offset + 1)))
        return titles

    @staticmethod
    def _named_parts(*labels):
        return _disc_match(*[_title_match("scan-1:{:d}".format(2 + offset), label,
                                          feature_type="deleted scenes")
                             for offset, label in enumerate(labels)])

    def test_a_play_all_whose_parts_are_bare_is_selected(self):
        titles = self._play_all_disc(550, (300, 250), part_names=("", ""))
        by_key = _assessments(titles)

        play_all = by_key["scan-1:1"]
        self.assertEqual(play_all.classification, EXTRA)
        self.assertEqual(play_all.selection_recommendation, KEEP)
        self.assertIn("the play-all is selected", " ".join(play_all.evidence))
        # The bare parts stay extras for review: nothing named them.
        for key in ("scan-1:2", "scan-1:3"):
            self.assertEqual(by_key[key].selection_recommendation, REVIEW)

    def test_a_short_play_all_is_selected_and_its_named_parts_are_left_unselected(self):
        # 550 s is under the default 12 minutes: the play-all is selected as one file, and the
        # named parts — keeps on their own — wait in review while it does.
        titles = self._play_all_disc(550, (300, 250))
        by_key = _assessments(titles, self._named_parts("DS 1", "DS 2"))

        play_all = by_key["scan-1:1"]
        self.assertEqual(play_all.selection_recommendation, KEEP)
        self.assertIn("short enough to select as one file", " ".join(play_all.evidence))
        for key in ("scan-1:2", "scan-1:3"):
            part = by_key[key]
            self.assertEqual(part.selection_recommendation, REVIEW)
            self.assertIn("the play-all is selected", " ".join(part.evidence))

    def test_a_long_play_all_with_named_parts_waits_in_review(self):
        # Above the threshold the named parts are selected and the play-all waits for a decision.
        titles = self._play_all_disc(750, (400, 350))
        by_key = _assessments(titles, self._named_parts("DS 1", "DS 2"))

        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)
        for key in ("scan-1:2", "scan-1:3"):
            self.assertEqual(by_key[key].selection_recommendation, KEEP)

    def test_the_threshold_boundary_is_inclusive(self):
        # 720 s is exactly the default 12 minutes: the play-all is selected as one file.
        titles = self._play_all_disc(720, (400, 320))
        by_key = _assessments(titles, self._named_parts("DS 1", "DS 2"))
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, KEEP)

    def test_a_custom_threshold_selects_a_longer_play_all_too(self):
        titles = self._play_all_disc(900, (500, 400))
        by_key = _assessments(titles, self._named_parts("DS 1", "DS 2"),
                              preferences=SelectionPreferences(play_all_minutes=20))
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, KEEP)

    def test_the_both_mode_selects_the_play_all_and_its_parts(self):
        titles = self._play_all_disc(750, (400, 350))
        by_key = _assessments(titles, self._named_parts("DS 1", "DS 2"),
                              preferences=SelectionPreferences(play_all_mode="both"))

        play_all = by_key["scan-1:1"]
        self.assertEqual(play_all.selection_recommendation, KEEP)
        self.assertIn("selected together with its parts", " ".join(play_all.evidence))
        for key in ("scan-1:2", "scan-1:3"):
            self.assertEqual(by_key[key].selection_recommendation, KEEP)

    def test_the_play_all_only_mode_demotes_its_parts_at_any_length(self):
        titles = self._play_all_disc(750, (400, 350))
        by_key = _assessments(titles, self._named_parts("DS 1", "DS 2"),
                              preferences=SelectionPreferences(play_all_mode="play_all"))

        play_all = by_key["scan-1:1"]
        self.assertEqual(play_all.selection_recommendation, KEEP)
        self.assertIn("selected on its own", " ".join(play_all.evidence))
        for key in ("scan-1:2", "scan-1:3"):
            part = by_key[key]
            self.assertEqual(part.selection_recommendation, REVIEW)
            self.assertIn("the play-all is selected", " ".join(part.evidence))

    def test_the_parts_only_mode_leaves_the_play_all_unselected(self):
        # Even a short play-all stays for the user when the mode says parts only.
        titles = self._play_all_disc(550, (300, 250))
        by_key = _assessments(titles, self._named_parts("DS 1", "DS 2"),
                              preferences=SelectionPreferences(play_all_mode="parts"))

        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)
        for key in ("scan-1:2", "scan-1:3"):
            self.assertEqual(by_key[key].selection_recommendation, KEEP)

    @staticmethod
    def _cut_disc(first_name, first_duration, second_name, second_duration):
        return [
            make_title(0, first_name, duration=first_duration, size=8_000_000_000, source="00800.mpls"),
            make_title(1, second_name, duration=second_duration, size=8_500_000_000, source="00801.mpls"),
        ]

    def test_the_cut_preference_default_keeps_every_cut(self):
        titles = self._cut_disc("Movie (Theatrical Cut)", 7200, "Movie (Extended Cut)", 8100)
        match = _disc_match(_title_match("scan-1:0", "Movie (Theatrical Cut)"),
                            _title_match("scan-1:1", "Movie (Extended Cut)"))
        by_key = _assessments(titles, match)

        for key in ("scan-1:0", "scan-1:1"):
            self.assertEqual(by_key[key].selection_recommendation, KEEP)

    def test_the_cut_preference_moves_another_cut_to_review(self):
        titles = self._cut_disc("Movie (Theatrical Cut)", 7200, "Movie (Extended Cut)", 8100)
        match = _disc_match(_title_match("scan-1:0", "Movie (Theatrical Cut)"),
                            _title_match("scan-1:1", "Movie (Extended Cut)"))
        by_key = _assessments(titles, match, preferences=SelectionPreferences(cut_preference="theatrical"))

        self.assertEqual(by_key["scan-1:0"].selection_recommendation, KEEP)
        demoted = by_key["scan-1:1"]
        self.assertEqual(demoted.selection_recommendation, REVIEW)
        self.assertIn("you preferred the theatrical cut", " ".join(demoted.evidence))

    def test_a_label_naming_no_cut_is_left_selected(self):
        # The preference reads only what a label names: a bare title carries no cut to demote.
        titles = self._cut_disc("Movie", 7200, "Movie (Extended Cut)", 8100)
        match = _disc_match(_title_match("scan-1:0", "Movie"),
                            _title_match("scan-1:1", "Movie (Extended Cut)"))
        by_key = _assessments(titles, match, preferences=SelectionPreferences(cut_preference="theatrical"))

        self.assertEqual(by_key["scan-1:0"].selection_recommendation, KEEP)
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)

    def test_the_directors_preference_keeps_a_directors_cut(self):
        titles = self._cut_disc("Movie (Director's Cut)", 8100, "Movie (Theatrical Cut)", 7200)
        match = _disc_match(_title_match("scan-1:0", "Movie (Director's Cut)"),
                            _title_match("scan-1:1", "Movie (Theatrical Cut)"))
        by_key = _assessments(titles, match, preferences=SelectionPreferences(cut_preference="directors"))

        self.assertEqual(by_key["scan-1:0"].selection_recommendation, KEEP)
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)


class MatchConsumingTests(unittest.TestCase):
    """Classification consumes the catalog match: matched extras take their feature's category,
    a match to a real title keeps, competing cuts cite what they matched, and every assessment
    carries its pairing."""

    def test_a_matched_extra_takes_its_feature_type_category(self):
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00800.mpls"),
             make_title(1, "Scene 2", duration=180, source="00812.mpls")],
            _disc_match(_title_match("scan-1:1", "Rooftop Chase", "Deleted Scenes")),
        )

        extra = by_key["scan-1:1"]
        self.assertEqual(extra.classification, DELETED_SCENES)
        # The catalog identified it, so it is kept rather than waiting in review.
        self.assertEqual(extra.selection_recommendation, KEEP)
        self.assertIn("Rooftop Chase", " ".join(extra.evidence))
        self.assertIsNotNone(extra.selected_match)
        self.assertEqual(extra.selected_match.label, "Rooftop Chase")
        self.assertEqual(len(extra.match_candidates), 1)
        # The main feature carries nothing the match did not say about it.
        self.assertIsNone(by_key["scan-1:0"].selected_match)
        self.assertEqual(by_key["scan-1:0"].confidence, "medium")

    def test_a_piece_inherits_the_heading_it_is_listed_under(self):
        # The piece itself names no category; the heading it is listed under does — a piece of a
        # "Bonus trailers for" group is a trailer even when the piece says nothing.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00800.mpls"),
             make_title(1, "Clip 1", duration=1800, source="00812.mpls")],
            _disc_match(_title_match("scan-1:1", "Clip 1", parent_title="Bonus trailers for")),
        )

        self.assertEqual(by_key["scan-1:1"].classification, TRAILERS)
        # The heading's kind is a fallback: a feature_type that names a category still wins.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00800.mpls"),
             make_title(1, "Clip 2", duration=1800, source="00812.mpls")],
            _disc_match(_title_match("scan-1:1", "Clip 2", feature_type="Deleted Scenes",
                                     parent_title="Bonus trailers for")),
        )
        self.assertEqual(by_key["scan-1:1"].classification, DELETED_SCENES)

    def test_feature_types_map_to_the_known_categories(self):
        # DVDCompare's feature_type is free text; the mapping is by keyword, and a type that names
        # no known category stays a plain extra.
        cases = (
            ("Making Of", BEHIND_THE_SCENES),
            ("Documentary", BEHIND_THE_SCENES),
            ("Deleted Scenes", DELETED_SCENES),
            ("Outtakes", DELETED_SCENES),
            ("Interview with the Cast", INTERVIEWS),
            ("featurette (with commentary)", FEATURETTES),
            ("Teaser Trailer", TRAILERS),
            ("Short Film", SHORTS),
            ("Scene Work", SCENES),
            ("Soundtrack CD", EXTRA),
            ("Interactive feature", EXTRA),
            ("by Some Band music video", EXTRA),
        )
        titles = [make_title(0, "Movie", duration=7200, source="00800.mpls")]
        matches = []
        for offset, (feature_type, _) in enumerate(cases):
            titles.append(make_title(offset + 1, "Extra {:d}".format(offset + 1), duration=600,
                                     source="{:05d}.mpls".format(810 + offset)))
            matches.append(_title_match("scan-1:{:d}".format(offset + 1),
                                        "Feature {:d}".format(offset + 1), feature_type))
        by_key = _assessments(titles, _disc_match(*matches))

        for offset, (feature_type, expected) in enumerate(cases):
            key = "scan-1:{:d}".format(offset + 1)
            self.assertEqual(by_key[key].classification, expected, feature_type)

    def test_a_precision_item_type_fills_in_where_the_page_names_no_category(self):
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Trlr", duration=101, source="00712.mpls"),
             make_title(2, "AltEnd", duration=1785, source="00702.mpls"),
             make_title(3, "Reel", duration=327, source="00706.mpls")],
            _disc_match(
                _precision_match("scan-1:1", "Teaser Trailer", "Trailer"),
                _precision_match("scan-1:2", "Alternate Ending", "DeletedScene"),
                _precision_match("scan-1:3", "Gag Reel", "Extra"),
            ),
        )

        self.assertEqual(by_key["scan-1:1"].classification, TRAILERS)
        self.assertEqual(by_key["scan-1:2"].classification, DELETED_SCENES)
        # "Extra" names no category: the title stays a plain extra.
        self.assertEqual(by_key["scan-1:3"].classification, EXTRA)

    def test_the_rows_label_outranks_its_item_type(self):
        # TheDiscDB types pieces coarsely and mis-tags them — an outtakes reel typed "Trailer" —
        # while the row's own description names the piece: a label keyword beats the item_type.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Reel", duration=188, source="00712.mpls")],
            _disc_match(_precision_match("scan-1:1", "Deleted Outtakes", "Trailer")),
        )

        self.assertEqual(by_key["scan-1:1"].classification, DELETED_SCENES)

    def test_a_label_keyword_names_no_category_without_a_pairing(self):
        # The label check is scoped to precision-paired titles: a page feature whose words merely
        # resemble an extras keyword stays classified by the page's feature_type alone, so menu
        # listings like "Scene Selection" are not typed by their titles.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Menu", duration=188, source="00712.mpls")],
            _disc_match(_title_match("scan-1:1", "Deleted Outtakes")),
        )

        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)

    def test_the_pages_feature_type_outranks_the_item_type(self):
        # The page is the finer grain: it calls what TheDiscDB only types "Extra" a making-of.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Focus", duration=534, source="00701.mpls")],
            _disc_match(replace(
                _title_match("scan-1:1", "Filmmaker Focus", "Making Of"),
                precision=_pairing("scan-1:1", "Filmmaker Focus", "Trailer"),
            )),
        )

        self.assertEqual(by_key["scan-1:1"].classification, BEHIND_THE_SCENES)

    def test_a_displaced_page_feature_types_no_category(self):
        # Two titles of one runtime can swap page features, so the runtime pairing can land on a
        # feature the selected evidence does not name: the page's words then describe a piece this
        # title is not, and the row's own label names the category instead.
        row = MatchCandidate(source=SOURCE_THEDISCDB, label="Deleted Outtakes", confidence=0.9)
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Reel", duration=188, source="00712.mpls")],
            _disc_match(replace(
                _title_match("scan-1:1", "Stunt Reel", "Trailer"),
                selected=row,
                precision=_pairing("scan-1:1", "Deleted Outtakes", "Trailer"),
            )),
        )

        self.assertEqual(by_key["scan-1:1"].classification, DELETED_SCENES)

    def test_a_displaced_heading_types_no_category(self):
        # The same displacement through the heading: a feature under a trailers heading the row's
        # label contradicts inherits nothing from it.
        row = MatchCandidate(source=SOURCE_THEDISCDB, label="Deleted Outtakes", confidence=0.9)
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Reel", duration=188, source="00712.mpls")],
            _disc_match(replace(
                _title_match("scan-1:1", "Stunt Reel", parent_title="Bonus trailers for"),
                selected=row,
                precision=_pairing("scan-1:1", "Deleted Outtakes", "Trailer"),
            )),
        )

        self.assertEqual(by_key["scan-1:1"].classification, DELETED_SCENES)

    def test_a_displaced_page_feature_falls_to_the_item_type(self):
        # When neither the displaced feature's words nor the row's label name a category, the
        # item_type fills in as it always did.
        row = MatchCandidate(source=SOURCE_THEDISCDB, label="Gag Collection", confidence=0.9)
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Reel", duration=188, source="00712.mpls")],
            _disc_match(replace(
                _title_match("scan-1:1", "Stunt Reel", "Trailer"),
                selected=row,
                precision=_pairing("scan-1:1", "Gag Collection", "Trailer"),
            )),
        )

        self.assertEqual(by_key["scan-1:1"].classification, TRAILERS)

    def test_the_matched_feature_carries_its_commentary_note(self):
        # A commentary note is an audio fact about the title: it rides the assessment for the
        # review UI, never the name.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Scenes", duration=188, source="00712.mpls")],
            _disc_match(replace(
                _title_match("scan-1:1", "Alternate Scenes"),
                feature=Feature(title="Alternate Scenes", commentary="Commentary by Casey Mercer"),
            )),
        )

        self.assertEqual(by_key["scan-1:1"].commentary, "Commentary by Casey Mercer")
        self.assertIsNone(by_key["scan-1:0"].commentary)

    def test_a_displaced_feature_carries_no_commentary_note(self):
        # The swap caveat applies to the note the same way as the category words: a runtime
        # pairing that landed on another piece carries no note of its own.
        row = MatchCandidate(source=SOURCE_THEDISCDB, label="Deleted Outtakes", confidence=0.9)
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Reel", duration=188, source="00712.mpls")],
            _disc_match(replace(
                _title_match("scan-1:1", "Stunt Reel"),
                feature=Feature(title="Stunt Reel", commentary="Commentary by Casey Mercer"),
                selected=row,
            )),
        )

        self.assertIsNone(by_key["scan-1:1"].commentary)

    def test_a_play_all_keeps_the_matched_feature_note(self):
        # The structural rules claim the title as a play-all, but the note is an audio fact about
        # its pairing whatever classification lands on it — it rides the assessment the same way.
        titles = [
            make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls", segment_map="99"),
            make_title(1, "Deleted Scenes Play All", duration=1000, size=9_000_000_000,
                       source="00731.mpls", segment_map="1,2,3"),
            make_title(2, "DS 1", duration=400, size=1_000_000_000, source="00700.mpls", segment_map="1"),
            make_title(3, "DS 2", duration=350, size=1_000_000_001, source="00701.mpls", segment_map="2"),
            make_title(4, "DS 3", duration=240, size=1_000_000_002, source="00702.mpls", segment_map="3"),
        ]
        noted = replace(
            _title_match("scan-1:1", "Deleted Scenes"),
            feature=Feature(title="Deleted Scenes", commentary="Commentary by Casey Mercer"),
        )
        by_key = _assessments(titles, _disc_match(noted))
        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)
        self.assertEqual(by_key["scan-1:1"].commentary, "Commentary by Casey Mercer")

    def test_the_play_alls_parts_inherit_its_commentary_note(self):
        # The page carries the note on the play-all's feature, not on the parts it plays: the parts
        # carry the same commentary track, so the note inherits down to every part that has none.
        titles = [
            make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls", segment_map="99"),
            make_title(1, "Deleted Scenes Play All", duration=1000, size=9_000_000_000,
                       source="00731.mpls", segment_map="1,2,3"),
            make_title(2, "DS 1", duration=400, size=1_000_000_000, source="00700.mpls", segment_map="1"),
            make_title(3, "DS 2", duration=350, size=1_000_000_001, source="00701.mpls", segment_map="2"),
            make_title(4, "DS 3", duration=240, size=1_000_000_002, source="00702.mpls", segment_map="3"),
        ]
        noted = replace(
            _title_match("scan-1:1", "Deleted Scenes"),
            feature=Feature(title="Deleted Scenes", commentary="Commentary by Casey Mercer"),
        )
        by_key = _assessments(titles, _disc_match(noted))
        for key in ("scan-1:2", "scan-1:3", "scan-1:4"):
            self.assertEqual(by_key[key].commentary, "Commentary by Casey Mercer")
        self.assertIsNone(by_key["scan-1:0"].commentary)

    def test_a_part_with_its_own_note_keeps_it(self):
        # Inheritance fills a part that carries no note of its own; a part the page noted directly
        # stands at its own note.
        titles = [
            make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls", segment_map="99"),
            make_title(1, "Deleted Scenes Play All", duration=1000, size=9_000_000_000,
                       source="00731.mpls", segment_map="1,2,3"),
            make_title(2, "DS 1", duration=400, size=1_000_000_000, source="00700.mpls", segment_map="1"),
            make_title(3, "DS 2", duration=350, size=1_000_000_001, source="00701.mpls", segment_map="2"),
            make_title(4, "DS 3", duration=240, size=1_000_000_002, source="00702.mpls", segment_map="3"),
        ]
        noted = replace(
            _title_match("scan-1:1", "Deleted Scenes"),
            feature=Feature(title="Deleted Scenes", commentary="Commentary by Casey Mercer"),
        )
        own = replace(
            _title_match("scan-1:2", "DS 1"),
            feature=Feature(title="DS 1", commentary="Commentary by the cast"),
        )
        by_key = _assessments(titles, _disc_match(noted, own))
        self.assertEqual(by_key["scan-1:2"].commentary, "Commentary by the cast")
        self.assertEqual(by_key["scan-1:3"].commentary, "Commentary by Casey Mercer")
        self.assertEqual(by_key["scan-1:4"].commentary, "Commentary by Casey Mercer")

    def test_a_precision_pairing_lifts_the_main_feature_confidence(self):
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00001.mpls")],
            _disc_match(replace(
                _title_match("scan-1:0", "Movie"),
                precision=_pairing("scan-1:0", "Movie", "MainMovie"),
            )),
        )

        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)
        self.assertEqual(by_key["scan-1:0"].confidence, "high")

    def test_a_pairing_to_an_unnamed_row_stays_in_review(self):
        # TheDiscDB rows with no description name themselves by index alone: the size pairing is
        # real but identifies nothing, so the extra waits in review rather than keeping.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Mystery", duration=1800)],
            _disc_match(_unnamed_pairing_match("scan-1:1", "TheDiscDB title 3")),
        )

        extra = by_key["scan-1:1"]
        self.assertEqual(extra.classification, EXTRA)
        self.assertEqual(extra.selection_recommendation, REVIEW)
        self.assertIsNotNone(extra.selected_match)

    def test_an_unnamed_pairing_takes_no_category_from_a_runtime_guess(self):
        # The runtime assignment to a page feature is a guess; only a match that names a title
        # carries a category. An unnamed pairing on an interview-length feature stays a plain
        # extra rather than arriving classified "interviews".
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Mystery", duration=300)],
            _disc_match(replace(
                _unnamed_pairing_match("scan-1:1", "TheDiscDB title 24"),
                feature=Feature(title="An Interview", feature_type="audio interview with producer"),
            )),
        )

        extra = by_key["scan-1:1"]
        self.assertEqual(extra.classification, EXTRA)
        self.assertEqual(extra.selection_recommendation, REVIEW)

    def test_unnamed_pairings_do_not_identify_competing_cuts(self):
        # "One of N identified cuts" claims identification; a pairing to a row that names no
        # title carries none, so the cuts still await identification.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00800.mpls"),
             make_title(1, "Movie", duration=8100, source="00801.mpls")],
            _disc_match(_unnamed_pairing_match("scan-1:0", "TheDiscDB title 1"),
                        _unnamed_pairing_match("scan-1:1", "TheDiscDB title 2")),
        )

        for key in ("scan-1:0", "scan-1:1"):
            assessment = by_key[key]
            self.assertEqual(assessment.classification, MAIN_FEATURE)
            self.assertEqual(assessment.selection_recommendation, REVIEW)
            self.assertIn("awaits identification", " ".join(assessment.evidence))

    def test_an_unmatched_extra_stays_a_plain_extra(self):
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Mystery", duration=1800)],
            _disc_match(_title_match("scan-1:0", "Movie")),
        )

        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)
        # Unidentified, it waits in review.
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)
        self.assertIsNone(by_key["scan-1:1"].selected_match)
        self.assertEqual(by_key["scan-1:1"].match_candidates, ())

    def test_named_cuts_at_distinct_runtimes_each_stand(self):
        # Identification says which cut each title is, and cuts at distinct runtimes are different
        # cuts: each stands as a keep, the catalog_main's own logic — the review wait is for cuts
        # the catalog cannot tell apart.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00800.mpls"),
             make_title(1, "Movie", duration=8100, source="00801.mpls")],
            _disc_match(_title_match("scan-1:0", "The Film (Theatrical)"),
                        _title_match("scan-1:1", "The Film (Extended)")),
        )

        for key in ("scan-1:0", "scan-1:1"):
            assessment = by_key[key]
            self.assertEqual(assessment.classification, MAIN_FEATURE)
            self.assertEqual(assessment.selection_recommendation, KEEP)
            self.assertEqual(assessment.confidence, "medium")
            self.assertIn("each cut at its own runtime stands", " ".join(assessment.evidence))

    def test_named_cuts_at_one_runtime_leave_the_choice_in_review(self):
        # Two identifications at one runtime are one cut twice: which stands is a preference, and
        # neither stands over the other.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00800.mpls"),
             make_title(1, "Movie", duration=7200, source="00801.mpls")],
            _disc_match(_title_match("scan-1:0", "The Film (Theatrical)"),
                        _title_match("scan-1:1", "The Film (Extended)")),
        )

        for key in ("scan-1:0", "scan-1:1"):
            assessment = by_key[key]
            self.assertEqual(assessment.classification, MAIN_FEATURE)
            self.assertEqual(assessment.selection_recommendation, REVIEW)
            self.assertIn("which to keep is a preference", " ".join(assessment.evidence))

    def test_one_named_cut_beside_an_unnamed_one_stays_in_review(self):
        # A single identification crowns nothing: the pair still waits, the unnamed cut unnamed.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, source="00800.mpls"),
             make_title(1, "Movie", duration=8100, source="00801.mpls")],
            _disc_match(_title_match("scan-1:0", "The Film (Theatrical)")),
        )

        for key in ("scan-1:0", "scan-1:1"):
            assessment = by_key[key]
            self.assertEqual(assessment.selection_recommendation, REVIEW)
            self.assertIn("awaits identification", " ".join(assessment.evidence))

    def test_matches_are_carried_on_structural_assessments_too(self):
        # The review UI shows the pairing on every row, duplicates included.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200, size=8_000_000_000, source="00800.mpls", chapters=28),
             make_title(1, "Movie", duration=7200, size=8_000_000_000, source="00800.m2ts", chapters=None)],
            _disc_match(_title_match("scan-1:1", "Movie")),
        )

        copy = by_key["scan-1:1"]
        self.assertEqual(copy.classification, DUPLICATE)
        self.assertIsNotNone(copy.selected_match)
        self.assertIsNone(by_key["scan-1:0"].selected_match)


class ClutterTests(unittest.TestCase):
    """Clutter: very short titles and authored clutter names, among the titles the catalog named
    no title for. The skip stays a reviewable recommendation, never automatic."""

    def test_a_very_short_title_is_clutter(self):
        by_key = _assessments([
            make_title(0, "Movie", duration=7200),
            make_title(1, "Bumper", duration=30),
        ])

        clutter = by_key["scan-1:1"]
        self.assertEqual(clutter.classification, CLUTTER)
        self.assertEqual(clutter.selection_recommendation, SKIP)
        self.assertIn("very short", " ".join(clutter.evidence))
        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)

    def test_the_length_rule_holds_with_no_match_consulted(self):
        # Length is a scan fact: clutter needs no catalog run to fire.
        by_key = _assessments([make_title(0, "Bumper", duration=30)])

        self.assertEqual(by_key["scan-1:0"].classification, CLUTTER)
        self.assertEqual(by_key["scan-1:0"].selection_recommendation, SKIP)

    def test_a_matched_short_title_is_not_clutter(self):
        # A match that names a real title is the disc's listing claiming the title is content; it
        # outranks the length rule.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Gallery", duration=30, source="00812.mpls")],
            _disc_match(_title_match("scan-1:1", "Photo Gallery", "featurette")),
        )

        gallery = by_key["scan-1:1"]
        self.assertEqual(gallery.classification, FEATURETTES)
        self.assertEqual(gallery.selection_recommendation, KEEP)

    def test_an_unselected_candidate_identifies_nothing(self):
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Bumper", duration=30)],
            _disc_match(_title_match("scan-1:1", "Something", selected=False)),
        )

        self.assertEqual(by_key["scan-1:1"].classification, CLUTTER)

    def test_an_authored_clutter_name_is_skipped(self):
        by_key = _assessments([make_title(0, "FBI Warning", duration=7200, source="00800.mpls")])

        assessment = by_key["scan-1:0"]
        self.assertEqual(assessment.classification, CLUTTER)
        self.assertEqual(assessment.selection_recommendation, SKIP)
        self.assertIn("FBI Warning", " ".join(assessment.evidence))

    def test_an_unnamed_title_is_exempt_from_the_name_rule(self):
        # On disc sources an unnamed title carries the disc's label; a label that happens to read
        # as clutter is not the disc naming its own title.
        by_key = _assessments(
            [make_title(0, "Credits Reel", duration=7200, source="00800.mpls")],
            label="Credits Reel",
        )

        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)

    def test_an_unnamed_short_pairing_is_clutter(self):
        # The exemption needs a name: a pairing to a row that names no title claims nothing, so
        # the length rule still fires and the junk-length title is clutter.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Bumper", duration=30)],
            _disc_match(_unnamed_pairing_match("scan-1:1", "TheDiscDB title 4")),
        )

        assessment = by_key["scan-1:1"]
        self.assertEqual(assessment.classification, CLUTTER)
        self.assertEqual(assessment.selection_recommendation, SKIP)

    def test_the_clutter_window_triggers_at_45_seconds(self):
        # Junk-length titles cluster under 45 seconds
        by_key = _assessments([
            make_title(0, "Movie", duration=7200),
            make_title(1, "Reel B", duration=44, source="00812.mpls"),
            make_title(2, "Reel C", duration=65, source="00813.mpls"),
        ])

        self.assertEqual(by_key["scan-1:1"].classification, CLUTTER)
        self.assertEqual(by_key["scan-1:2"].classification, EXTRA)

    def test_an_easter_egg_named_title_is_content_not_clutter(self):
        # Easter eggs are content, not clutter — the clutter string set is provisional and names
        # none — and unnamed by the catalog they wait in review like any extra.
        by_key = _assessments([
            make_title(0, "Movie", duration=7200),
            make_title(1, "Easter Egg", duration=120, source="00812.mpls"),
        ])

        egg = by_key["scan-1:1"]
        self.assertEqual(egg.classification, EXTRA)
        self.assertEqual(egg.selection_recommendation, REVIEW)

    def test_a_matched_title_is_exempt_from_the_name_rule(self):
        by_key = _assessments(
            [make_title(0, "Movie", duration=7200),
             make_title(1, "Previews", duration=120, source="00812.mpls")],
            _disc_match(_title_match("scan-1:1", "Trailers", "trailer")),
        )

        trailers = by_key["scan-1:1"]
        self.assertEqual(trailers.classification, TRAILERS)
        self.assertNotEqual(trailers.classification, CLUTTER)


class PlacedBonusDiscTests(unittest.TestCase):
    """A disc the catalog places on a non-film disc still crowns a feature-length title as its
    main feature; only the below-floor fallback stands down, so a bonus disc's longest short stays
    an extra. A page that lists the film on no disc entry places every disc of that film on a
    non-film entry, so the placement must not cost the disc its main feature."""

    @staticmethod
    def _disc(number=2, is_film=False):
        return Disc(number=number, format="Blu-ray", is_film=is_film, title="", features=())

    def test_the_longest_extra_is_not_crowned_on_a_placed_bonus_disc(self):
        # The bonus-disc misfire: below the feature floor the heuristic crowns the longest title
        # left, and the main-feature naming then discards its catalog match.
        by_key = _assessments(
            [make_title(0, "Documentary", duration=2518, source="00800.mpls"),
             make_title(1, "Interview", duration=665, source="00812.mpls")],
            _disc_match(_title_match("scan-1:0", "Rocket Science"), disc=self._disc()),
        )

        for assessment in by_key.values():
            self.assertNotEqual(assessment.classification, MAIN_FEATURE)
        doc = by_key["scan-1:0"]
        self.assertEqual(doc.classification, EXTRA)
        # The named match keeps it rather than waiting in review.
        self.assertEqual(doc.selection_recommendation, KEEP)
        self.assertIsNotNone(doc.selected_match)

    def test_a_feature_length_title_crowns_even_on_a_placed_bonus_disc(self):
        # The feature floor is the gate, not the placement: a 90-minute title reaches it, so it is
        # the disc's main feature wherever the catalog placed the disc.
        by_key = _assessments(
            [make_title(0, "Documentary", duration=5400, source="00800.mpls")],
            _disc_match(disc=self._disc()),
        )

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)

    def test_a_placed_film_disc_keeps_the_duration_heuristic(self):
        by_key = _assessments(
            [make_title(0, "Movie", duration=3900, source="00800.mpls")],
            _disc_match(disc=self._disc(number=1, is_film=True)),
        )

        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)

    def test_a_match_without_a_disc_keeps_the_duration_heuristic(self):
        # A TheDiscDB-only match places the work but not the disc, so nothing says whether the
        # disc carries a main feature.
        by_key = _assessments(
            [make_title(0, "Movie", duration=3900, source="00800.mpls")],
            _disc_match(),
        )

        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)

    def test_a_main_movie_pairing_crowns_on_a_disc_placed_otherwise(self):
        # The classification is the pairing's, not the placement flag's: a disc scraped without a
        # film marker does not keep its identified main movie from being named as such.
        by_key = _assessments(
            [make_title(0, "Movie", duration=7443, source="00800.mpls"),
             make_title(1, "Featurette", duration=600, source="00812.mpls")],
            _disc_match(_precision_match("scan-1:0", "Movie (Main Cut)", "MainMovie"), disc=self._disc()),
        )

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)
        # The heuristic stands down for the whole disc: the pairing names the movie, not the featurette.
        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)


class MainMovieIdentificationTests(unittest.TestCase):
    """TheDiscDB's MainMovie pairing is the classification itself: the duration heuristic, which
    exists to guess what the catalog left unnamed, stands down for a disc the catalog has
    identified."""

    def test_a_main_movie_pairing_outranks_a_longer_unpaired_title(self):
        # The heuristic would crown the 90-minute documentary — longest title on the disc, and no
        # pairing to argue with it — and leave the pairing's 50-minute main movie an extra. An
        # identification is not a guess the heuristic can overrule.
        by_key = _assessments(
            [make_title(0, "Short Movie", duration=3000, source="00800.mpls"),
             make_title(1, "Documentary", duration=5400, source="00812.mpls")],
            _disc_match(_precision_match("scan-1:0", "Short Movie (Main Cut)", "MainMovie"),
                        disc=Disc(number=1, format="Blu-ray", is_film=True, title="", features=())),
        )

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)
        self.assertEqual(main.confidence, "high")
        self.assertIn("identifies it as the disc's main movie", " ".join(main.evidence))
        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)

    def test_a_main_movie_pairing_crowns_a_title_of_unknown_runtime(self):
        # The identification needs no runtime: the heuristic's materials are absent, the pairing's
        # are not.
        by_key = _assessments(
            [make_title(0, "Movie", duration=None, source="00800.mpls")],
            _disc_match(_precision_match("scan-1:0", "Movie", "MainMovie")),
        )

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)

    def test_pairings_at_different_runtimes_both_stand_as_keeps(self):
        # Different runtimes are different cuts — Theatrical and Extended are not the same film
        # twice — so both stand as keeps by default.
        by_key = _assessments(
            [make_title(0, "Theatrical", duration=7200, source="00800.mpls"),
             make_title(1, "Extended", duration=7800, source="00801.mpls")],
            _disc_match(_precision_match("scan-1:0", "Theatrical Cut", "MainMovie"),
                        _precision_match("scan-1:1", "Extended Cut", "MainMovie")),
        )

        for key in ("scan-1:0", "scan-1:1"):
            assessment = by_key[key]
            self.assertEqual(assessment.classification, MAIN_FEATURE)
            self.assertEqual(assessment.selection_recommendation, KEEP)
            self.assertIn("no other pairing shares its runtime", " ".join(assessment.evidence))

    def test_pairings_at_one_runtime_crown_the_first_and_review_the_rest(self):
        # The same runtime twice is a competing-cuts disc: the first in title order stands as the
        # keep — the rip never starts with nothing selected — and the other waits in review, a
        # preference the user flips.
        by_key = _assessments(
            [make_title(0, "Theatrical", duration=7200, source="00800.mpls"),
             make_title(1, "Extended", duration=7200, source="00801.mpls")],
            _disc_match(_precision_match("scan-1:0", "Theatrical Cut", "MainMovie"),
                        _precision_match("scan-1:1", "Extended Cut", "MainMovie")),
        )

        first, second = by_key["scan-1:0"], by_key["scan-1:1"]
        self.assertEqual(first.classification, MAIN_FEATURE)
        self.assertEqual(first.selection_recommendation, KEEP)
        self.assertIn(
            "the first of 2 pairings at one runtime stands; the rest wait in review", " ".join(first.evidence)
        )
        self.assertEqual(second.classification, MAIN_FEATURE)
        self.assertEqual(second.selection_recommendation, REVIEW)
        self.assertIn(
            "another pairing at the same runtime stands as the keep", " ".join(second.evidence)
        )

    def test_keeps_group_by_runtime_so_three_pairings_crown_two(self):
        # The grouping runs across the whole disc: two pairings at one runtime crown only the
        # first, while the pairing at a different runtime stands beside them.
        by_key = _assessments(
            [make_title(0, "Theatrical", duration=7200, source="00800.mpls"),
             make_title(1, "Extended", duration=7200, source="00801.mpls"),
             make_title(2, "Director's", duration=7800, source="00802.mpls")],
            _disc_match(_precision_match("scan-1:0", "Theatrical Cut", "MainMovie"),
                        _precision_match("scan-1:1", "Extended Cut", "MainMovie"),
                        _precision_match("scan-1:2", "Director's Cut", "MainMovie")),
        )

        recommendations = {key: by_key[key].selection_recommendation for key in ("scan-1:0", "scan-1:1", "scan-1:2")}
        self.assertEqual(recommendations, {"scan-1:0": KEEP, "scan-1:1": REVIEW, "scan-1:2": KEEP})


if __name__ == "__main__":
    unittest.main()