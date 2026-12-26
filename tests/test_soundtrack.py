"""The Soundtrack(s) section as structured audio data — what a listed track carries, its language,
channel count and codec family — and whether a listing accounts for a disc track."""

import unittest

from discpilot.catalog.base import Release
from discpilot.discinfo import TrackFacts
from discpilot.soundtrack import ListedTrack, base_language, explained, listed_tracks


def _release(*sections):
    return Release(name="Blu-ray ALL America - Fake Studios", sections=sections)


def _track(language="English", codec="DD", channels=6):
    return TrackFacts(number=1, kind="Audio", language=language, codec=codec, channels=channels)


class ListedTracksTests(unittest.TestCase):
    def test_a_line_names_its_language_channels_and_family(self):
        release = _release(("Soundtrack(s)", "English DTS-HD Master Audio 5.1\nGerman Dolby Digital 5.1"))
        self.assertEqual(
            listed_tracks(release),
            (
                ListedTrack(language="english", channels=6, families=frozenset({"dts"})),
                ListedTrack(language="german", channels=6, families=frozenset({"dolby"})),
            ),
        )

    def test_a_channel_wording_names_its_count(self):
        listed = listed_tracks(_release(("Soundtrack(s)", "English DTS Stereo\nFrench PCM Mono")))
        self.assertEqual(
            listed,
            (
                ListedTrack(language="english", channels=2, families=frozenset({"dts"})),
                ListedTrack(language="french", channels=1, families=frozenset({"pcm"})),
            ),
        )

    def test_a_cut_heading_is_not_a_track(self):
        listed = listed_tracks(_release(("Soundtrack(s)", "Theatrical Cut:\nEnglish Dolby Digital 5.1")))
        self.assertEqual(
            listed, (ListedTrack(language="english", channels=6, families=frozenset({"dolby"})),)
        )

    def test_a_commentary_line_names_the_commentary_not_the_audio(self):
        listed = listed_tracks(
            _release(("Soundtrack(s)", "English Dolby Digital 5.1\nCommentary English Dolby Digital 2.0"))
        )
        self.assertEqual(
            listed, (ListedTrack(language="english", channels=6, families=frozenset({"dolby"})),)
        )

    def test_a_section_that_names_no_track_lists_no_track(self):
        self.assertEqual(listed_tracks(_release(("Soundtrack(s)", "Theatrical Cut:"))), ())

    def test_no_soundtrack_section_lists_nothing(self):
        self.assertIsNone(listed_tracks(_release(("Extras", "Something"))))
        self.assertIsNone(listed_tracks(None))


class BaseLanguageTests(unittest.TestCase):
    def test_a_regional_qualifier_reads_as_the_bare_language(self):
        self.assertEqual(base_language("spanish latin"), "spanish")
        self.assertEqual(base_language("english"), "english")


class ExplainedTests(unittest.TestCase):
    def _listed(self, text):
        listed = listed_tracks(_release(("Soundtrack(s)", text)))
        assert listed is not None
        return listed

    def test_a_listing_accounts_for_the_track_it_names(self):
        self.assertTrue(explained(_track(language="German"), self._listed("German Dolby Digital 5.1")))

    def test_a_different_language_does_not_explain(self):
        self.assertFalse(explained(_track(language="English"), self._listed("German Dolby Digital 5.1")))

    def test_a_regional_qualifier_explains_the_bare_language(self):
        self.assertTrue(
            explained(
                _track(language="Spanish", codec="DD", channels=2),
                self._listed("Spanish (Latin) Dolby Digital 2.0"),
            )
        )

    def test_a_channel_mismatch_does_not_explain(self):
        self.assertFalse(explained(_track(channels=8), self._listed("English Dolby Digital 5.1")))

    def test_disjoint_codecs_do_not_explain(self):
        self.assertFalse(explained(_track(codec="PCM"), self._listed("English Dolby Digital 5.1")))

    def test_a_dts_hd_listing_covers_a_dts_track(self):
        self.assertTrue(explained(_track(codec="DTS"), self._listed("English DTS-HD Master Audio 5.1")))

    def test_a_listing_that_names_only_the_language_excludes_nothing_else(self):
        self.assertTrue(explained(_track(codec="PCM", channels=8), self._listed("English")))

    def test_a_listing_silent_on_channels_does_not_explain_a_stereo_track(self):
        # Specific shape seen: the page's "English Dolby Atmos" line states no channels, and
        # a stereo track — very likely a commentary — stands as a candidate rather than being
        # swallowed by the silent listing.
        self.assertFalse(explained(_track(codec="DD", channels=2), self._listed("English Dolby Atmos")))

    def test_a_listing_that_states_stereo_explains_a_stereo_track(self):
        # A page that means stereo says so, and the stated count accounts for the track.
        self.assertTrue(explained(_track(codec="DD", channels=2), self._listed("English Dolby Digital 2.0")))