"""Track-selection module tests: the default-selection choices the review tree's seed applies,
the core-audio choice, and the quality preferences that compare a track against its language's
siblings."""

import unittest

from discpilot.engine.adapter import ScannedTrack
from discpilot.track_selection import TrackSelection, select_default_tracks


def track(number, kind="Audio", language="", codec="", channels=None, flags=0, parent=None,
          selected=False, commentary=False):
    """A ScannedTrack carrying just what the selection reads: kind, language, codec, channels,
    stream flags, the index of the track a derived stream sits under, the commentary flag, and
    the engine's own selection — which the "default" choices defer to."""
    return ScannedTrack(
        number=number, kind=kind, name="", selected=selected, tree_info="",
        label="", type=kind, stream_flags=flags, parent=parent, language=language,
        codec=codec, channels=channels, commentary=commentary,
    )


class LanguageChoiceTests(unittest.TestCase):
    def test_the_default_choice_defers_to_the_engine_selection(self):
        english = track(0, language="English", selected=True)
        german = track(1, language="German")
        self.assertEqual(select_default_tracks([english, german], TrackSelection()), {0})

    def test_an_empty_preferred_language_matches_every_track(self):
        # The engine's favlang matches all when no favourite language is set; the explicit
        # language choices do the same.
        tracks = [track(0, language="English"), track(1, language="German")]
        selection = TrackSelection(audio_language="preferred")
        self.assertEqual(select_default_tracks(tracks, selection), {0, 1})

    def test_the_preferred_choice_takes_only_the_preferred_language(self):
        tracks = [track(0, language="English"), track(1, language="German"), track(2)]
        selection = TrackSelection(audio_language="preferred", preferred_language="english")
        self.assertEqual(select_default_tracks(tracks, selection), {0})

    def test_the_all_choice_takes_every_language(self):
        tracks = [track(0, language="English"), track(1)]
        selection = TrackSelection(audio_language="all")
        self.assertEqual(select_default_tracks(tracks, selection), {0, 1})

    def test_language_comparison_ignores_case_and_surrounding_space(self):
        tracks = [track(0, language=" english ")]
        selection = TrackSelection(audio_language="preferred", preferred_language="English")
        self.assertEqual(select_default_tracks(tracks, selection), {0})

    def test_commentary_tracks_follow_the_audio_choice(self):
        # Commentary is an audio track: the language choice and the toggles apply to it alike.
        commentary = track(1, language="English", flags=1)
        selection = TrackSelection(audio_language="preferred", preferred_language="English")
        self.assertEqual(select_default_tracks([commentary], selection), {1})


class SubtitleChoiceTests(unittest.TestCase):
    def test_the_default_choice_defers_to_the_engine_selection(self):
        tracks = [track(0, "Subtitles", "English", selected=True), track(1, "Subtitles", "German")]
        selection = TrackSelection(preferred_language="English")
        self.assertEqual(select_default_tracks(tracks, selection), {0})

    def test_none_takes_no_subtitles(self):
        tracks = [track(0, "Subtitles", "English", selected=True)]
        selection = TrackSelection(subtitle_selection="none", preferred_language="English")
        self.assertEqual(select_default_tracks(tracks, selection), set())

    def test_the_language_choice_leaves_forced_tracks_to_the_toggle(self):
        # The language choices weigh the non-forced tracks: the forced ones are the toggle's.
        plain = track(0, "Subtitles", "English")
        forced = track(1, "Subtitles", "English", flags=4096)
        selection = TrackSelection(subtitle_selection="preferred", preferred_language="English")
        self.assertEqual(select_default_tracks([plain, forced], selection), {0})

    def test_forced_subtitles_stay_inside_the_language_choice(self):
        # The toggle's reach is the language choice's: the preferred language's forced tracks,
        # never another language's.
        english = track(0, "Subtitles", "English", flags=4096)
        french = track(1, "Subtitles", "French", flags=4096)
        selection = TrackSelection(subtitle_selection="preferred", preferred_language="English",
                                   select_forced_subtitles=True)
        self.assertEqual(select_default_tracks([english, french], selection), {0})

    def test_all_takes_every_languages_forced_tracks_with_the_toggle(self):
        english = track(0, "Subtitles", "English", flags=4096)
        french = track(1, "Subtitles", "French", flags=4096)
        selection = TrackSelection(subtitle_selection="all", select_forced_subtitles=True)
        self.assertEqual(select_default_tracks([english, french], selection), {0, 1})

    def test_all_without_the_toggle_leaves_out_the_forced_tracks(self):
        plain = track(0, "Subtitles", "English")
        forced = track(1, "Subtitles", "German", flags=4096)
        selection = TrackSelection(subtitle_selection="all")
        self.assertEqual(select_default_tracks([plain, forced], selection), {0})

    def test_forced_subtitles_add_nothing_under_none(self):
        # None selects no language, so the toggle has no range to reach into.
        forced = track(0, "Subtitles", "English", flags=4096)
        selection = TrackSelection(subtitle_selection="none", select_forced_subtitles=True)
        self.assertEqual(select_default_tracks([forced], selection), set())

    def test_forced_subtitles_stand_as_the_engine_made_them_under_default(self):
        # "Default" defers to MakeMKV: the toggle adds nothing on top.
        engine_forced = track(0, "Subtitles", "German", flags=4096, selected=True)
        unselected_forced = track(1, "Subtitles", "German", flags=4096)
        selection = TrackSelection(select_forced_subtitles=True)
        self.assertEqual(select_default_tracks([engine_forced, unselected_forced], selection), {0})


class LoneLanguageTests(unittest.TestCase):
    def test_a_lone_non_preferred_language_is_selected_anyway(self):
        # A rip with no audio would be worse than one in the title's only language.
        german = track(0, language="German")
        selection = TrackSelection(audio_language="preferred", preferred_language="English")
        self.assertEqual(select_default_tracks([german], selection), {0})

    def test_lone_audio_still_takes_the_preferred_subtitles(self):
        # The lone language is the audio's business: the English subtitles ride along, the
        # French ones do not.
        german_audio = track(0, language="German")
        english_subs = track(1, "Subtitles", "English")
        french_subs = track(2, "Subtitles", "French")
        selection = TrackSelection(audio_language="preferred", subtitle_selection="preferred",
                                   preferred_language="English")
        self.assertEqual(
            select_default_tracks([german_audio, english_subs, french_subs], selection), {0, 1})

    def test_the_lone_rule_is_audio_only(self):
        # German-only subtitles do no good without the English ones: a non-preferred
        # subtitle is never auto-selected, forced or not.
        german_audio = track(0, language="German")
        german_subs = track(1, "Subtitles", "German")
        forced_subs = track(2, "Subtitles", "German", flags=4096)
        selection = TrackSelection(audio_language="preferred", subtitle_selection="preferred",
                                   preferred_language="English", select_forced_subtitles=True)
        self.assertEqual(
            select_default_tracks([german_audio, german_subs, forced_subs], selection), {0})

    def test_several_languages_do_not_trigger_the_rule(self):
        english = track(0, language="English")
        german = track(1, language="German")
        selection = TrackSelection(audio_language="preferred", preferred_language="English")
        self.assertEqual(select_default_tracks([english, german], selection), {0})

    def test_the_quality_preferences_still_weigh_a_lone_language(self):
        stereo = track(0, language="German", codec="DD", channels=2)
        surround = track(1, language="German", codec="DD", channels=6)
        selection = TrackSelection(audio_language="preferred", preferred_language="English",
                                   prefer_multichannel=True)
        self.assertEqual(select_default_tracks([stereo, surround], selection), {1})

    def test_the_rule_leaves_the_default_choice_alone(self):
        # Default defers to MakeMKV: no lone-language bending on top of the engine's selection.
        german = track(0, language="German")
        selection = TrackSelection(preferred_language="English")
        self.assertEqual(select_default_tracks([german], selection), set())


class VideoChoiceTests(unittest.TestCase):
    def test_the_first_video_track_is_always_selected(self):
        # MakeMKV will not rip without a video track, so the first one is always in.
        self.assertEqual(select_default_tracks([track(0, "Video")], TrackSelection()), {0})

    def test_secondary_video_tracks_follow_the_toggle(self):
        tracks = [track(0, "Video"), track(1, "Video")]
        self.assertEqual(select_default_tracks(tracks, TrackSelection()), {0})
        selection = TrackSelection(select_secondary_video=True)
        self.assertEqual(select_default_tracks(tracks, selection), {0, 1})

    def test_other_kinds_are_left_unselected(self):
        tracks = [track(0, "Video"), track(1, "Data")]
        self.assertEqual(select_default_tracks(tracks, TrackSelection()), {0})


class CoreAudioTests(unittest.TestCase):
    def test_all_keeps_every_core_track(self):
        parent = track(0, language="English", codec="DTS-HD MA", channels=6, flags=1024,
                       selected=True)
        core = track(1, language="English", codec="DTS", channels=6, flags=2304, parent=0,
                     selected=True)
        self.assertEqual(select_default_tracks([parent, core], TrackSelection()), {0, 1})

    def test_none_drops_every_core_track(self):
        parent = track(0, language="English", codec="TrueHD", channels=6, selected=True)
        core = track(1, language="English", codec="DD", channels=6, flags=2304, parent=0,
                     selected=True)
        selection = TrackSelection(core_audio="none")
        self.assertEqual(select_default_tracks([parent, core], selection), {0})

    def test_required_keeps_the_dd_core_under_a_truehd_track(self):
        # Players without TrueHD support cannot extract the DD core: it is required.
        truehd = track(0, language="English", codec="TrueHD", channels=6, selected=True)
        dd = track(1, language="English", codec="DD", channels=6, flags=2304, parent=0,
                   selected=True)
        selection = TrackSelection(core_audio="required")
        self.assertEqual(select_default_tracks([truehd, dd], selection), {0, 1})

    def test_required_drops_a_dts_core_under_dts_hd(self):
        # Players decode a DTS core directly, so it is never required.
        hd = track(0, language="English", codec="DTS-HD MA", channels=6, flags=1024,
                   selected=True)
        core = track(1, language="English", codec="DTS", channels=6, flags=2304, parent=0,
                     selected=True)
        selection = TrackSelection(core_audio="required")
        self.assertEqual(select_default_tracks([hd, core], selection), {0})

    def test_the_core_choice_applies_on_top_of_the_engine_selection(self):
        parent = track(0, language="English", codec="DTS-HD MA", channels=6, flags=1024,
                       selected=True)
        core = track(1, language="English", codec="DTS", channels=6, flags=2304, parent=0,
                     selected=True)
        selection = TrackSelection(core_audio="none")
        self.assertEqual(select_default_tracks([parent, core], selection), {0})


class CommentaryTests(unittest.TestCase):
    def test_commentary_rides_in_across_languages(self):
        # Commentary renaming on: the user wants the commentary in, whatever the language
        # choice weighed against.
        commentary = track(0, language="German", codec="DD", channels=6, commentary=True)
        selection = TrackSelection(audio_language="preferred", preferred_language="English",
                                   select_commentary=True)
        self.assertEqual(select_default_tracks([commentary], selection), {0})

    def test_commentary_rides_over_the_quality_preferences(self):
        commentary = track(0, language="German", codec="DD", channels=2, commentary=True)
        surround = track(1, language="German", codec="DD", channels=6)
        selection = TrackSelection(audio_language="all", prefer_multichannel=True,
                                   select_commentary=True)
        self.assertEqual(select_default_tracks([commentary, surround], selection), {0, 1})

    def test_commentary_follows_the_choices_without_the_preference(self):
        commentary = track(0, language="German", codec="DD", channels=6, commentary=True)
        selection = TrackSelection(audio_language="preferred", preferred_language="English")
        self.assertEqual(select_default_tracks([commentary], selection), set())


class MultichannelTests(unittest.TestCase):
    def test_stereo_loses_to_a_multichannel_track_of_the_same_language(self):
        surround = track(0, language="English", codec="DD", channels=6)
        stereo = track(1, language="English", codec="DD", channels=2)
        selection = TrackSelection(audio_language="all", prefer_multichannel=True,
                                   preferred_language="English")
        self.assertEqual(select_default_tracks([surround, stereo], selection), {0})

    def test_a_language_without_a_multichannel_track_keeps_its_stereo(self):
        stereo = track(0, language="German", codec="DD", channels=2)
        selection = TrackSelection(audio_language="all", prefer_multichannel=True)
        self.assertEqual(select_default_tracks([stereo], selection), {0})

    def test_tracks_without_a_channel_count_are_left_alone(self):
        unknown = track(0, language="English", codec="DD")
        surround = track(1, language="English", codec="DD", channels=6)
        selection = TrackSelection(audio_language="all", prefer_multichannel=True,
                                   preferred_language="English")
        self.assertEqual(select_default_tracks([unknown, surround], selection), {0, 1})

    def test_lossless_decides_first_when_both_preferences_are_on(self):
        # Both checked: only the lossless tracks are kept, even a stereo one — multichannel
        # decides only where nothing is lossless.
        lossless = track(0, language="English", codec="TrueHD", channels=2)
        lossy = track(1, language="English", codec="DD", channels=6)
        selection = TrackSelection(audio_language="all", prefer_multichannel=True,
                                   prefer_lossless=True)
        self.assertEqual(select_default_tracks([lossless, lossy], selection), {0})


class LosslessTests(unittest.TestCase):
    def test_lossy_loses_to_a_lossless_track_of_the_same_language(self):
        truehd = track(0, language="English", codec="TrueHD", channels=6)
        dd = track(1, language="English", codec="DD", channels=6)
        selection = TrackSelection(audio_language="all", prefer_lossless=True,
                                   preferred_language="English")
        self.assertEqual(select_default_tracks([truehd, dd], selection), {0})

    def test_the_dts_core_of_an_hd_track_is_not_lossless(self):
        hd = track(0, language="English", codec="DTS-HD MA", channels=6, flags=1024)
        core = track(1, language="English", codec="DTS", channels=6, flags=2304, parent=0)
        selection = TrackSelection(audio_language="all", prefer_lossless=True)
        self.assertEqual(select_default_tracks([hd, core], selection), {0})

    def test_codec_matching_ignores_case(self):
        flac = track(0, language="English", codec="flac", channels=2)
        dd = track(1, language="English", codec="DD", channels=6)
        selection = TrackSelection(audio_language="all", prefer_lossless=True)
        self.assertEqual(select_default_tracks([flac, dd], selection), {0})

    def test_a_language_without_a_lossless_track_keeps_its_lossy(self):
        dd = track(0, language="German", codec="DD", channels=6)
        selection = TrackSelection(audio_language="all", prefer_lossless=True)
        self.assertEqual(select_default_tracks([dd], selection), {0})

    def test_the_quality_preferences_apply_on_top_of_the_engine_selection(self):
        # The "default" choice defers to MakeMKV; the quality preferences still weigh what
        # it selected.
        truehd = track(0, language="English", codec="TrueHD", channels=6, selected=True)
        dd = track(1, language="English", codec="DD", channels=6, selected=True)
        selection = TrackSelection(prefer_lossless=True)
        self.assertEqual(select_default_tracks([truehd, dd], selection), {0})

    def test_the_quality_preferences_only_touch_audio_tracks(self):
        subtitle = track(0, "Subtitles", "English", selected=True)
        selection = TrackSelection(prefer_multichannel=True, prefer_lossless=True)
        self.assertEqual(select_default_tracks([subtitle], selection), {0})


if __name__ == "__main__":
    unittest.main()