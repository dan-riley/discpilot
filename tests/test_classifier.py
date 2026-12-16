import unittest

from discpilot.classify import (
    DUPLICATE,
    EXTRA,
    KEEP,
    MAIN_FEATURE,
    REVIEW,
    SKIP,
    classify_disc,
)
from discpilot.discinfo import TrackFacts
from builders import make_disc, make_title


def _assessments(titles):
    """Classify one disc and index the assessments by scan-local key."""
    disc = make_disc(titles)
    return {assessment.scan_local_key: assessment for assessment in classify_disc(disc)}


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
        # work, so the honest fallback is extra-for-review rather than a bogus main feature.
        episodes = [
            make_title(i, "Episode {:d}".format(i + 1), duration=2640, source="{:05d}.mpls".format(400 + i))
            for i in range(8)
        ]
        by_key = _assessments(episodes)

        for assessment in by_key.values():
            self.assertEqual(assessment.classification, EXTRA)
            self.assertEqual(assessment.selection_recommendation, REVIEW)
        self.assertIn("episode-like", " ".join(by_key["scan-1:0"].evidence))


class NameIndependenceTests(unittest.TestCase):
    def test_names_are_not_consulted(self):
        # v1 matched title names for clutter, play-all and cut words; real discs almost never carry
        # authored names, so the trimmed classifier ignores them entirely.
        by_key = _assessments([
            make_title(0, "FBI Warning Play All", duration=7200, source="00800.mpls"),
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
    """A title whose runtime is the sum of other titles' is a play-all: an extra for review,
    never a skip — which of play-all and pieces to keep is a user preference."""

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
        # The parts keep their own assessments and are not skipped.
        for key in ("scan-1:2", "scan-1:3", "scan-1:4"):
            self.assertEqual(by_key[key].classification, EXTRA)
            self.assertEqual(by_key[key].selection_recommendation, REVIEW)
        # The movie is untouched by the play-all.
        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)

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


if __name__ == "__main__":
    unittest.main()