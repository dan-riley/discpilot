"""Track-selection module tests: the default-selection choices the review tree's seed applies,
the lone-language and page-ordered fallback rules that stand a non-preferred audio language in,
the core-audio choice, and the quality preferences that compare a track against its language's
siblings."""

import unittest

from discpilot.engine.adapter import ScannedTrack
from discpilot.soundtrack import ListedTrack
from discpilot.track_selection import (
    TrackSelection, auto_default_tracks, auto_forced_tracks, fallback_audio_language,
    select_default_tracks,
)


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


def listed_line(language, descriptive=False):
    """One Soundtrack(s) section line as the page lists it: its language, and whether it names
    the disc's audio-description track."""
    return ListedTrack(language=language, channels=None, families=frozenset(),
                       descriptive=descriptive)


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


class AutoForcedFlagTests(unittest.TestCase):
    """The lone-language rule's forced MKV flag: when the title's audio is all in one language the
    preferred one is not, the preferred language's own selected main subtitle tracks stand forced,
    so players show them over the foreign audio."""

    def _title(self, subs=(("English", 0, False),), audio=("Japanese",)):
        """One video track, the given audio languages, and subtitle tracks as
        (language, stream flags, engine-selected) triples."""
        tracks = [track(0, "Video")]
        for number, language in enumerate(audio, start=1):
            tracks.append(track(number, language=language))
        for offset, (language, flags, selected) in enumerate(subs):
            tracks.append(
                track(len(audio) + 1 + offset, "Subtitles", language, flags=flags, selected=selected))
        return tracks

    def _selection(self, **kwargs):
        defaults = dict(audio_language="preferred", subtitle_selection="preferred",
                        preferred_language="English")
        defaults.update(kwargs)
        return TrackSelection(**defaults)

    def test_the_rule_forces_the_preferred_subtitles(self):
        # The English main stands forced over the Japanese audio; the French main does not.
        tracks = self._title(subs=(("English", 0, False), ("French", 0, False)))
        self.assertEqual(auto_forced_tracks(tracks, self._selection(preferred_language="english")), {2})

    def test_the_derived_variant_never_takes_the_flag(self):
        # The embedded forced variant is usually empty; the main track is the one that rides.
        tracks = self._title(subs=(("English", 0, False), ("English", 2048 | 4096, False)))
        self.assertEqual(auto_forced_tracks(tracks, self._selection()), {2})

    def test_commentary_audio_does_not_break_the_lone_rule(self):
        # The commentary is the lone language too, but commentary does not count toward the rule.
        tracks = self._title() + [track(3, language="Japanese", commentary=True)]
        self.assertEqual(auto_forced_tracks(tracks, self._selection()), {2})

    def test_several_audio_languages_force_nothing(self):
        tracks = self._title(audio=("Japanese", "English"))
        self.assertEqual(auto_forced_tracks(tracks, self._selection()), set())

    def test_the_lone_audio_in_the_preferred_language_forces_nothing(self):
        tracks = self._title(audio=("English",))
        self.assertEqual(auto_forced_tracks(tracks, self._selection()), set())

    def test_the_rule_needs_the_preferred_audio_choice(self):
        tracks = self._title()
        self.assertEqual(auto_forced_tracks(tracks, self._selection(audio_language="all")), set())
        self.assertEqual(auto_forced_tracks(tracks, self._selection(audio_language="default")), set())

    def test_an_empty_preferred_language_forces_nothing(self):
        tracks = self._title()
        self.assertEqual(auto_forced_tracks(tracks, self._selection(preferred_language="")), set())

    def test_none_takes_no_subtitles_to_force(self):
        tracks = self._title()
        self.assertEqual(auto_forced_tracks(tracks, self._selection(subtitle_selection="none")), set())

    def test_default_defers_to_the_engine_selection(self):
        selected = self._title(subs=(("English", 0, True),))
        unselected = self._title(subs=(("English", 0, False),))
        self.assertEqual(auto_forced_tracks(selected, self._selection(subtitle_selection="default")), {2})
        self.assertEqual(auto_forced_tracks(unselected, self._selection(subtitle_selection="default")), set())

    def test_all_forces_only_the_preferred_languages_main(self):
        # Under "all" every main is selected, but only the preferred language's stands forced.
        tracks = self._title(subs=(("English", 0, False), ("French", 0, False)))
        self.assertEqual(
            auto_forced_tracks(tracks, self._selection(subtitle_selection="all")), {2})


class FallbackLanguageTests(unittest.TestCase):
    """The page-ordered fallback language: the first language the Soundtrack(s) section lists that
    the disc's audio actually carries — the page leads with a release's primary language, and the
    disc need not match the page track for track."""

    def test_the_first_listed_language_the_disc_carries_wins(self):
        # The disc carries Japanese last; the page's order is the signal, not the disc's.
        tracks = [track(0, "Video"), track(1, language="Russian"), track(2, language="Ukrainian"),
                  track(3, language="Japanese")]
        listed = [listed_line("Japanese"), listed_line("English")]
        self.assertEqual(fallback_audio_language(tracks, listed), "japanese")

    def test_a_listed_language_the_disc_lacks_is_passed_over(self):
        tracks = [track(0, "Video"), track(1, language="Russian")]
        listed = [listed_line("Japanese"), listed_line("French"), listed_line("Russian")]
        self.assertEqual(fallback_audio_language(tracks, listed), "russian")

    def test_a_descriptive_line_is_not_a_default_language(self):
        # The audio-description line does not stand as the release's default language.
        tracks = [track(0, "Video"), track(1, language="English"), track(2, language="Japanese")]
        listed = [listed_line("English", descriptive=True), listed_line("Japanese")]
        self.assertEqual(fallback_audio_language(tracks, listed), "japanese")

    def test_regional_variants_match_their_base_language(self):
        # The page qualifies a variant the engine reports bare ("Spanish (Latin)" vs "Spanish").
        tracks = [track(0, "Video"), track(1, language="Spanish")]
        listed = [listed_line("Spanish (Latin America)")]
        self.assertEqual(fallback_audio_language(tracks, listed), "spanish")

    def test_commentary_does_not_supply_a_language(self):
        tracks = [track(0, "Video"), track(1, language="Japanese", commentary=True)]
        listed = [listed_line("Japanese")]
        self.assertEqual(fallback_audio_language(tracks, listed), None)

    def test_no_shared_language_returns_none(self):
        tracks = [track(0, "Video"), track(1, language="Russian")]
        listed = [listed_line("Japanese"), listed_line("French")]
        self.assertEqual(fallback_audio_language(tracks, listed), None)

    def test_an_empty_list_returns_none(self):
        tracks = [track(0, "Video"), track(1, language="Japanese")]
        self.assertEqual(fallback_audio_language(tracks, []), None)

    def test_a_title_without_audio_returns_none(self):
        tracks = [track(0, "Video"), track(1, "Subtitles", "English")]
        listed = [listed_line("English")]
        self.assertEqual(fallback_audio_language(tracks, listed), None)


class FallbackSelectionTests(unittest.TestCase):
    """The fallback language standing in for the preferred one: several audio languages on the
    disc, the preferred matching none — the page's ordering's answer beats a rip without audio."""

    def _selection(self, **kwargs):
        defaults = dict(audio_language="preferred", subtitle_selection="preferred",
                        preferred_language="English")
        defaults.update(kwargs)
        return TrackSelection(**defaults)

    def test_the_fallback_language_is_selected_when_the_preferred_matches_nothing(self):
        tracks = [track(0, "Video"), track(1, language="Russian"), track(2, language="Japanese"),
                  track(3, language="Ukrainian")]
        selection = self._selection()
        self.assertEqual(select_default_tracks(tracks, selection, fallback_language="Japanese"), {0, 2})

    def test_the_fallback_yields_when_the_preferred_matches(self):
        tracks = [track(0, "Video"), track(1, language="English"), track(2, language="Japanese")]
        selection = self._selection()
        self.assertEqual(select_default_tracks(tracks, selection, fallback_language="Japanese"), {0, 1})

    def test_the_lone_rule_answers_first(self):
        # One language on the disc: the lone rule selects it whatever the page's ordering says.
        tracks = [track(0, "Video"), track(1, language="Japanese")]
        selection = self._selection()
        self.assertEqual(select_default_tracks(tracks, selection, fallback_language="French"), {0, 1})

    def test_a_fallback_language_the_disc_lacks_selects_no_audio(self):
        # Several languages, none of them the page's ordering's answer: the rip comes up without
        # audio, and the title row warns.
        tracks = [track(0, "Video"), track(1, language="Russian"), track(2, language="Ukrainian")]
        selection = self._selection()
        self.assertEqual(select_default_tracks(tracks, selection, fallback_language="German"), {0})

    def test_the_fallback_needs_the_preferred_audio_choice(self):
        # "all" takes every language anyway; "default" defers to MakeMKV — no fallback bending.
        tracks = [track(0, "Video"), track(1, language="Japanese"), track(2, language="Russian")]
        self.assertEqual(
            select_default_tracks(tracks, self._selection(audio_language="all"),
                                  fallback_language="Japanese"), {0, 1, 2})
        self.assertEqual(
            select_default_tracks(tracks, self._selection(audio_language="default"),
                                  fallback_language="Japanese"), {0})

    def test_the_quality_preferences_still_weigh_the_fallback_language(self):
        stereo = track(1, language="Japanese", codec="DD", channels=2)
        surround = track(2, language="Japanese", codec="DD", channels=6)
        tracks = [track(0, "Video"), stereo, surround, track(3, language="Russian")]
        selection = self._selection(prefer_multichannel=True)
        self.assertEqual(
            select_default_tracks(tracks, selection, fallback_language="Japanese"), {0, 2})


class AutoDefaultFlagTests(unittest.TestCase):
    """The stand-in's default MKV flag: when an audio stands in for the preferred one — the
    page-ordered fallback or the lone-language rule — the stand-in language's selected audio tracks
    and the preferred language's selected main subtitle tracks stand default too, so players open
    the rip on the tracks DiscPilot chose whichever rule stood the audio in."""

    def _title(self, subs=(("English", 0, False),), audio=("Japanese", "Russian")):
        """One video track, the given audio languages, and subtitle tracks as
        (language, stream flags, engine-selected) triples."""
        tracks = [track(0, "Video")]
        for number, language in enumerate(audio, start=1):
            tracks.append(track(number, language=language))
        for offset, (language, flags, selected) in enumerate(subs):
            tracks.append(
                track(len(audio) + 1 + offset, "Subtitles", language, flags=flags, selected=selected))
        return tracks

    def _selection(self, **kwargs):
        defaults = dict(audio_language="preferred", subtitle_selection="preferred",
                        preferred_language="English")
        defaults.update(kwargs)
        return TrackSelection(**defaults)

    def test_the_fallback_defaults_the_selected_audio_and_subtitles(self):
        # Japanese audio stands in and rides default; the English main subtitle rides default and
        # forced, the French one neither.
        tracks = self._title(subs=(("English", 0, False), ("French", 0, False)))
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(), fallback_language="Japanese"), {1, 3})

    def test_the_lone_rule_defaults_the_selected_audio_and_subtitles(self):
        # One language on the disc: the lone rule stands the audio in, and the audio and the
        # preferred-language subtitle both ride default like any other stand-in.
        tracks = self._title(audio=("Japanese",))
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(), fallback_language="French"), {1, 2})

    def test_the_preferred_audio_defaults_nothing(self):
        tracks = self._title(audio=("English", "Japanese"))
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(), fallback_language="Japanese"), set())

    def test_the_derived_variant_never_takes_the_flag(self):
        # The embedded forced variant is usually empty; the main track is the one that rides.
        tracks = self._title(subs=(("English", 0, False), ("English", 2048 | 4096, False)))
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(), fallback_language="Japanese"), {1, 3})

    def test_a_core_audio_track_never_takes_the_flag(self):
        # The DD core under the TrueHD track is a copy of its parent: the parent rides default.
        tracks = [
            track(0, "Video"),
            track(1, language="Japanese", codec="TrueHD", channels=6, flags=1024),
            track(2, language="Japanese", codec="DD", channels=6, flags=2304, parent=1),
            track(3, language="Russian"),
            track(4, "Subtitles", "English"),
        ]
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(), fallback_language="Japanese"), {1, 4})

    def test_a_commentary_never_takes_the_flag(self):
        tracks = self._title() + [track(4, language="Japanese", commentary=True)]
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(select_commentary=True),
                                fallback_language="Japanese"), {1, 3})

    def test_the_quality_preferences_weigh_which_track_defaults(self):
        # Only the track the preferences keep rides default, not its losing sibling.
        stereo = track(1, language="Japanese", codec="DD", channels=2)
        surround = track(2, language="Japanese", codec="DD", channels=6)
        tracks = [track(0, "Video"), stereo, surround, track(3, language="Russian"),
                  track(4, "Subtitles", "English")]
        selection = self._selection(prefer_multichannel=True)
        self.assertEqual(auto_default_tracks(tracks, selection, fallback_language="Japanese"), {2, 4})

    def test_subtitles_none_still_defaults_the_audio(self):
        tracks = self._title()
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(subtitle_selection="none"),
                                fallback_language="Japanese"), {1})

    def test_the_rule_needs_the_preferred_audio_choice(self):
        tracks = self._title()
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(audio_language="all"),
                                fallback_language="Japanese"), set())
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(audio_language="default"),
                                fallback_language="Japanese"), set())

    def test_an_empty_preferred_language_defaults_nothing(self):
        tracks = self._title()
        self.assertEqual(
            auto_default_tracks(tracks, self._selection(preferred_language=""),
                                fallback_language="Japanese"), set())

    def test_no_fallback_language_defaults_nothing(self):
        tracks = self._title()
        self.assertEqual(auto_default_tracks(tracks, self._selection(), fallback_language=None), set())


class FallbackForcedFlagTests(unittest.TestCase):
    """The fallback's forced flag: when the page-ordered language stands in for the preferred one,
    the preferred language's selected main subtitle tracks ride forced — the lone-language
    rule's answer, for audio in any language the preferred one is not."""

    def _title(self, subs=(("English", 0, False),), audio=("Japanese", "Russian")):
        """One video track, the given audio languages, and subtitle tracks as
        (language, stream flags, engine-selected) triples."""
        tracks = [track(0, "Video")]
        for number, language in enumerate(audio, start=1):
            tracks.append(track(number, language=language))
        for offset, (language, flags, selected) in enumerate(subs):
            tracks.append(
                track(len(audio) + 1 + offset, "Subtitles", language, flags=flags, selected=selected))
        return tracks

    def _selection(self, **kwargs):
        defaults = dict(audio_language="preferred", subtitle_selection="preferred",
                        preferred_language="English")
        defaults.update(kwargs)
        return TrackSelection(**defaults)

    def test_the_fallback_forces_the_preferred_subtitles(self):
        # Japanese audio stands in; the English main rides forced, the French one does not.
        tracks = self._title(subs=(("English", 0, False), ("French", 0, False)))
        self.assertEqual(
            auto_forced_tracks(tracks, self._selection(), fallback_language="Japanese"), {3})

    def test_the_derived_variant_never_takes_the_flag(self):
        # The embedded forced variant is usually empty; the main track is the one that rides.
        tracks = self._title(subs=(("English", 0, False), ("English", 2048 | 4096, False)))
        self.assertEqual(auto_forced_tracks(tracks, self._selection(), fallback_language="Japanese"), {3})

    def test_the_preferred_audio_forces_nothing_under_a_fallback(self):
        tracks = self._title(audio=("English", "Japanese"))
        self.assertEqual(
            auto_forced_tracks(tracks, self._selection(), fallback_language="Japanese"), set())

    def test_the_rule_needs_the_preferred_audio_choice(self):
        tracks = self._title()
        self.assertEqual(
            auto_forced_tracks(tracks, self._selection(audio_language="all"),
                               fallback_language="Japanese"), set())
        self.assertEqual(
            auto_forced_tracks(tracks, self._selection(audio_language="default"),
                               fallback_language="Japanese"), set())

    def test_an_empty_preferred_language_forces_nothing(self):
        tracks = self._title()
        self.assertEqual(
            auto_forced_tracks(tracks, self._selection(preferred_language=""),
                               fallback_language="Japanese"), set())

    def test_no_fallback_language_forces_nothing(self):
        tracks = self._title()
        self.assertEqual(auto_forced_tracks(tracks, self._selection(), fallback_language=None), set())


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