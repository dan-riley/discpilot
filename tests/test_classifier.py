import unittest

from discpilot.classify import (
    EXTRA,
    KEEP,
    MAIN_FEATURE,
    REVIEW,
    classify_disc,
)
from discpilot.discinfo import DiscFacts, TitleFacts, VideoFacts


def _title(number=0, name="Title", duration=7200, size=None, source="", video="1920x1080",
           chapters=10, segment_map="", audio_tracks=()):
    return TitleFacts(
        scan_local_key="scan-1:{:d}".format(number),
        make_mkv_number=number,
        original_name=name,
        duration_seconds=duration,
        size_bytes=size,
        chapter_count=chapters,
        source_file=source,
        segment_map=segment_map,
        video=VideoFacts(resolution=video) if video is not None else None,
        audio_tracks=tuple(audio_tracks),
        subtitle_tracks=(),
    )


def _assessments(titles):
    """Classify one disc and index the assessments by scan-local key."""
    disc = DiscFacts(scan_id="scan-1", source_kind="disc", disc_label="", disc_type="", titles=tuple(titles))
    return {assessment.scan_local_key: assessment for assessment in classify_disc(disc)}


class SingleMovieTests(unittest.TestCase):
    def test_the_longest_title_is_the_main_feature(self):
        by_key = _assessments([
            _title(0, "Movie", duration=7200, source="00800.mpls"),
            _title(1, "Making Of", duration=3600, source="00812.mpls"),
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
        by_key = _assessments([_title(0, "Movie", duration=3900, source="00800.mpls")])

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)
        self.assertIn("longest title on the disc", " ".join(main.evidence))


class VersionTests(unittest.TestCase):
    def test_a_featurette_below_the_version_window_is_an_extra(self):
        by_key = _assessments([
            _title(0, "Movie", duration=8100),        # 135 min
            _title(1, "Making Of", duration=3600),    # 60 min, outside the 75-minute window
        ])

        self.assertEqual(by_key["scan-1:0"].classification, MAIN_FEATURE)
        self.assertEqual(by_key["scan-1:1"].classification, EXTRA)
        self.assertEqual(by_key["scan-1:1"].selection_recommendation, REVIEW)

    def test_several_feature_length_versions_all_go_to_review(self):
        # The classifier will not choose between cuts before catalogue identification says what
        # should be on the disc; both stay main-feature candidates for the user to decide.
        by_key = _assessments([
            _title(0, "Movie", duration=7200, source="00800.mpls"),
            _title(1, "Movie", duration=8100, source="00801.mpls"),
        ])

        for key in ("scan-1:0", "scan-1:1"):
            assessment = by_key[key]
            self.assertEqual(assessment.classification, MAIN_FEATURE)
            self.assertEqual(assessment.selection_recommendation, REVIEW)
            self.assertIsNone(assessment.confidence)
            self.assertIn("awaits identification", " ".join(assessment.evidence))

    def test_episode_like_disc_gets_no_main_feature(self):
        # Eight same-length titles read as episodes; episode detection arrives with the catalogue
        # work, so the honest fallback is extra-for-review rather than a bogus main feature.
        episodes = [
            _title(i, "Episode {:d}".format(i + 1), duration=2640, source="{:05d}.mpls".format(400 + i))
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
            _title(0, "FBI Warning Play All", duration=7200, source="00800.mpls"),
        ])

        main = by_key["scan-1:0"]
        self.assertEqual(main.classification, MAIN_FEATURE)
        self.assertEqual(main.selection_recommendation, KEEP)


class EdgeCaseTests(unittest.TestCase):
    def test_unknown_duration_is_an_extra_for_review(self):
        by_key = _assessments([_title(0, "Mystery", duration=None)])

        assessment = by_key["scan-1:0"]
        self.assertEqual(assessment.classification, EXTRA)
        self.assertEqual(assessment.selection_recommendation, REVIEW)
        self.assertIn("duration unknown", " ".join(assessment.evidence))

    def test_a_title_without_video_is_an_extra(self):
        by_key = _assessments([_title(0, "Audio Only", duration=3600, video=None)])

        assessment = by_key["scan-1:0"]
        self.assertEqual(assessment.classification, EXTRA)
        self.assertIn("no video track", " ".join(assessment.evidence))

    def test_empty_disc(self):
        disc = DiscFacts(scan_id="scan-1", source_kind="disc", disc_label="", disc_type="", titles=())

        self.assertEqual(classify_disc(disc), ())

    def test_assessments_carry_the_title_scan_local_keys(self):
        titles = (_title(4), _title(5))
        disc = DiscFacts(scan_id="scan-9", source_kind="disc", disc_label="", disc_type="", titles=titles)

        assessments = classify_disc(disc)

        # The classifier passes identities through; it never invents its own.
        self.assertEqual([a.scan_local_key for a in assessments], [t.scan_local_key for t in titles])


if __name__ == "__main__":
    unittest.main()