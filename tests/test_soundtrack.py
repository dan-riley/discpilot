"""The Soundtrack(s) section as structured audio data — what a listed track carries, its language,
channel count and codec family — and whether a listing accounts for a disc track."""

import unittest

from discpilot.catalog.base import Release
from discpilot.discinfo import TrackFacts
from discpilot.soundtrack import ListedTrack, base_language, explained, listed_tracks, pair_audio_lines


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
                ListedTrack(language="english", channels=6, families=frozenset({"dts"}),
                            text="English DTS-HD Master Audio 5.1"),
                ListedTrack(language="german", channels=6, families=frozenset({"dolby"}),
                            text="German Dolby Digital 5.1"),
            ),
        )

    def test_a_channel_wording_names_its_count(self):
        listed = listed_tracks(_release(("Soundtrack(s)", "English DTS Stereo\nFrench PCM Mono")))
        self.assertEqual(
            listed,
            (
                ListedTrack(language="english", channels=2, families=frozenset({"dts"}),
                            text="English DTS Stereo"),
                ListedTrack(language="french", channels=1, families=frozenset({"pcm"}),
                            text="French PCM Mono"),
            ),
        )

    def test_a_cut_heading_is_not_a_track(self):
        listed = listed_tracks(_release(("Soundtrack(s)", "Theatrical Cut:\nEnglish Dolby Digital 5.1")))
        self.assertEqual(
            listed,
            (ListedTrack(language="english", channels=6, families=frozenset({"dolby"}),
                         text="English Dolby Digital 5.1"),),
        )

    def test_a_commentary_line_names_the_commentary_not_the_audio(self):
        listed = listed_tracks(
            _release(("Soundtrack(s)", "English Dolby Digital 5.1\nCommentary English Dolby Digital 2.0"))
        )
        self.assertEqual(
            listed,
            (ListedTrack(language="english", channels=6, families=frozenset({"dolby"}),
                         text="English Dolby Digital 5.1"),),
        )

    def test_a_section_that_names_no_track_lists_no_track(self):
        self.assertEqual(listed_tracks(_release(("Soundtrack(s)", "Theatrical Cut:"))), ())

    def test_an_atmos_line_names_its_format(self):
        # The page spells the format out where the engine reports only the base codec. Atmos rides
        # TrueHD on a disc, so the line stands for the truehd family — "Dolby" names the format's
        # maker, not a codec the track carries.
        listed = listed_tracks(_release(("Soundtrack(s)", "English Dolby Atmos\nGerman DTS-HD Master Audio 5.1")))
        self.assertEqual(
            listed,
            (
                ListedTrack(language="english", channels=None, families=frozenset({"truehd"}),
                            formats=frozenset({"atmos"}), text="English Dolby Atmos"),
                ListedTrack(language="german", channels=6, families=frozenset({"dts"}),
                            text="German DTS-HD Master Audio 5.1"),
            ),
        )

    def test_a_dts_x_line_names_its_format(self):
        listed = listed_tracks(_release(("Soundtrack(s)", "English DTS:X\nEnglish DTS X 7.1")))
        self.assertEqual(
            listed,
            (
                ListedTrack(language="english", channels=None, families=frozenset({"dts"}),
                            formats=frozenset({"dts_x"}), text="English DTS:X"),
                ListedTrack(language="english", channels=8, families=frozenset({"dts"}),
                            formats=frozenset({"dts_x"}), text="English DTS X 7.1"),
            ),
        )

    def test_no_soundtrack_section_lists_nothing(self):
        self.assertIsNone(listed_tracks(_release(("Extras", "Something"))))
        self.assertIsNone(listed_tracks(None))

    def test_a_layer_heading_tags_the_lines_under_it(self):
        release = _release(("Soundtrack(s)", "4K:\nEnglish Dolby Atmos\nBlu-ray:\nEnglish Dolby Digital 5.1"))
        listed = listed_tracks(release)
        assert listed is not None
        self.assertEqual([entry.layer for entry in listed], ["4k", "blu-ray"])

    def test_a_cut_heading_leaves_the_standing_layer(self):
        release = _release(("Soundtrack(s)", "Blu-ray:\nTheatrical Cut:\nEnglish Dolby Digital 5.1"))
        listed = listed_tracks(release)
        assert listed is not None
        self.assertEqual(listed[0].layer, "blu-ray")

    def test_the_disc_layer_filter_drops_the_other_layers_lines(self):
        # The combo-page shape: the untagged lead stands on every layer, the layer headings claim
        # the lines below them, and the filter keeps the disc's layer's lines alone.
        release = _release((
            "Soundtrack(s)",
            "English PCM 2.0\n4K:\nEnglish Dolby Atmos\nBlu-ray:\nEnglish Audio Descriptive Dolby Digital 2.0",
        ))
        listed = listed_tracks(release, layer="4k")
        assert listed is not None
        self.assertEqual([entry.text for entry in listed], ["English PCM 2.0", "English Dolby Atmos"])

    def test_no_layer_filter_keeps_every_layers_lines(self):
        release = _release((
            "Soundtrack(s)",
            "4K:\nEnglish Dolby Atmos\nBlu-ray:\nEnglish Audio Descriptive Dolby Digital 2.0",
        ))
        self.assertEqual(len(listed_tracks(release) or ()), 2)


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

    def test_an_atmos_line_stands_for_the_truehd_track_not_the_dolby_ones(self):
        # "Dolby Atmos" would otherwise explain the disc's Dolby Digital tracks and never the
        # TrueHD track the format actually rides.
        listed = self._listed("English Dolby Atmos")
        self.assertTrue(explained(_track(codec="TrueHD", channels=8), listed))
        self.assertFalse(explained(_track(codec="DD", channels=6), listed))


class DescriptiveTests(unittest.TestCase):
    def test_an_audio_description_line_is_flagged(self):
        listed = listed_tracks(_release(("Soundtrack(s)", "English Audio Descriptive Dolby Digital 5.1")))
        assert listed is not None
        self.assertTrue(listed[0].descriptive)
        self.assertEqual(listed[0].text, "English Audio Descriptive Dolby Digital 5.1")

    def test_a_plain_line_is_not_descriptive(self):
        listed = listed_tracks(_release(("Soundtrack(s)", "English Dolby Digital 5.1")))
        assert listed is not None
        self.assertFalse(listed[0].descriptive)

    def test_a_description_line_is_flagged_whatever_its_wording(self):
        for line in ("English Audio Descriptive Dolby Digital 5.1",
                     "English Descriptive Audio Dolby Digital 5.1",
                     "English Audio Description Dolby Digital 2.0"):
            listed = listed_tracks(_release(("Soundtrack(s)", line)))
            assert listed is not None
            self.assertTrue(listed[0].descriptive, line)


def _audio(number, language="English", codec="DD", channels=6, derived=False):
    return TrackFacts(
        number=number, kind="Audio", language=language, codec=codec, channels=channels, derived=derived
    )


class PairAudioLinesTests(unittest.TestCase):
    def _pair(self, tracks, lines, skip=frozenset(), layer=None):
        listed = listed_tracks(_release(("Soundtrack(s)", "\n".join(lines))), layer)
        assert listed is not None
        return pair_audio_lines(tracks, listed, skip)

    def test_lines_pair_to_the_tracks_in_order(self):
        tracks = (_audio(1), _audio(2, language="French"))
        paired = self._pair(tracks, ("English Dolby Digital 5.1", "French Dolby Digital 5.1"))
        self.assertEqual(sorted(paired), [1, 2])
        self.assertEqual(paired[1].language, "english")
        self.assertEqual(paired[2].language, "french")

    def test_a_line_that_takes_no_track_leaves_the_cursor_where_it_was(self):
        # The page's order and the disc's can disagree on one pair — Portuguese before Spanish on
        # the page, the reverse on the disc. The skipped track stays unpaired and the line after
        # it still finds its own; a cursor that ran on would leave the last line nothing to take.
        tracks = (
            _audio(1, codec="TrueHD", channels=8),
            _audio(2),
            _audio(3, channels=2),
            _audio(4, language="French"),
            _audio(5, language="Spanish"),
            _audio(6, language="Portuguese"),
            _audio(7),
        )
        paired = self._pair(
            tracks,
            (
                "English Dolby Atmos",
                "English Dolby Digital 5.1",
                "English Dolby Digital 2.0 surround",
                "French Dolby Digital 5.1",
                "Portuguese Dolby Digital 5.1",
                "Spanish Dolby Digital 5.1",
                "English Audio Descriptive Dolby Digital 5.1",
            ),
        )
        self.assertEqual(sorted(paired), [1, 2, 3, 4, 6, 7])
        self.assertEqual(paired[6].language, "portuguese")
        self.assertTrue(paired[7].descriptive)

    def test_a_derived_core_is_out_of_the_pairing(self):
        # The core is shape-identical to its parent, so a line left to grab the first match would
        # take it off the track the page names.
        tracks = (_audio(1, codec="DTS-HD MA"), _audio(2, codec="DTS", derived=True))
        paired = self._pair(tracks, ("English DTS-HD Master Audio 5.1",))
        self.assertEqual(sorted(paired), [1])

    def test_skip_leaves_an_identified_commentary_to_its_own_name(self):
        # A 5.1 commentary between the main feature and the description track is shape-identical
        # to both; the caller's skip keeps the lines off it.
        tracks = (_audio(1), _audio(2), _audio(3))
        paired = self._pair(
            tracks,
            ("English Dolby Digital 5.1", "English Audio Descriptive Dolby Digital 5.1"),
            skip=frozenset({2}),
        )
        self.assertEqual(sorted(paired), [1, 3])
        self.assertTrue(paired[3].descriptive)

    def test_a_descriptive_line_reaches_past_a_track_the_order_passed(self):
        # The page lists the description last while the disc carries it in the middle: a later
        # line's forward scan takes the track past it and the cursor never runs back, so the
        # descriptive line pairs last, against what is left unpaired.
        tracks = (
            _audio(1, codec="TrueHD", channels=8),
            _audio(2),
            _audio(3, language="French"),
            _audio(4, codec="DD", channels=6),
            _audio(5, language="Spanish"),
            _audio(6, language="German", codec="DD", channels=2),
        )
        paired = self._pair(
            tracks,
            (
                "English Dolby Atmos",
                "English Dolby Digital 5.1",
                "French (Canadian) Dolby Digital 5.1",
                "Spanish (Latin) Dolby Digital 5.1",
                "English Audio Descriptive Dolby Digital 5.1",
            ),
        )
        self.assertEqual(sorted(paired), [1, 2, 3, 4, 5])
        self.assertTrue(paired[4].descriptive)

    def test_another_layers_descriptive_line_names_no_track_of_this_disc(self):
        # The flood's shape: a combo page's Blu-ray layer lists the section's only stereo line,
        # and the 4K disc's DD-stereo extras would each take it as their own name. The disc's
        # layer drops the line; the same page on the Blu-ray layer pairs it to its stereo track.
        lines = ("4K:", "English Dolby Atmos", "Blu-ray:", "English Audio Descriptive Dolby Digital 2.0 surround")
        tracks = (_audio(1, codec="TrueHD", channels=8), _audio(2, codec="DD", channels=2))
        paired = self._pair(tracks, lines, layer="4k")
        self.assertEqual(sorted(paired), [1])
        paired = self._pair((_audio(1, codec="DD", channels=2),), lines, layer="blu-ray")
        self.assertEqual(sorted(paired), [1])
        self.assertTrue(paired[1].descriptive)