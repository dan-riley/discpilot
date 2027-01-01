"""The commentary identification rules: which track of a title is the commentary — an audio track,
or a text commentary riding a subtitle — and what to call it. The tiers rest on different signals —
the engine's word, the page's word plus position, the release's word plus the soundtrack list, and
position alone — and the first tier that fires wins."""

import unittest

from builders import make_disc, make_title
from discpilot.catalog.base import Disc, Feature, Release
from discpilot.classify import CLUTTER, DUPLICATE, EXTRA, MAIN_FEATURE, TRAILERS, TitleAssessment
from discpilot.commentary import (
    BASIS_FEATURE_NOTE,
    BASIS_FLAG,
    BASIS_NAME,
    BASIS_RELEASE_COMMENTARY,
    BASIS_SHAPE,
    CommentaryIdentification,
    identify_commentaries,
)
from discpilot.discinfo import TrackFacts
from discpilot.matcher import CONF_HIGH, SOURCE_THEDISCDB, DiscMatch, MatchCandidate

# The standing real-disc shape the rules were written against: a main feature whose page lists two
# soundtracks while the disc carries four audio tracks, the surplus stereo one being the commentary.
_MAIN_AUDIO = (
    TrackFacts(number=1, kind="Audio", name="Surround 5.1", language="English", codec="DTS-HD MA", channels=6),
    TrackFacts(number=2, kind="Audio", name="Surround 5.1", language="English", codec="DTS", channels=6, derived=True),
    TrackFacts(number=3, kind="Audio", name="Surround 5.1", language="German", codec="DD", channels=6),
    TrackFacts(number=4, kind="Audio", name="Stereo", language="English", codec="DD", channels=2),
)
_MAIN_LISTED = (("Soundtrack(s)", "English DTS-HD Master Audio 5.1\nGerman Dolby Digital 5.1"),)


def _track(number, name="Stereo", language="English", codec="DD", channels=2, commentary=False, derived=False):
    return TrackFacts(
        number=number,
        kind="Audio",
        name=name,
        language=language,
        codec=codec,
        channels=channels,
        commentary=commentary,
        derived=derived,
    )


def _subtitle(number, language="English", name="", codec="PGS", derived=False):
    return TrackFacts(number=number, kind="Subtitles", name=name, language=language, codec=codec, derived=derived)


def _assessment(key, classification=EXTRA, commentary=None, tracks=(), selected=None):
    return TitleAssessment(
        scan_local_key=key,
        classification=classification,
        selection_recommendation="keep",
        commentary=commentary,
        commentary_tracks=tracks,
        selected_match=selected,
    )


def _match(release=None, disc=None):
    return DiscMatch(
        query="Fake movie", candidates=(), film=None, release=release, disc=disc,
        title_matches=(), confidence=CONF_HIGH, evidence=(),
    )


def _release(commentaries=(), sections=(), discs=()):
    return Release(
        name="Blu-ray ALL America - Fake Studios",
        discs=tuple(discs),
        commentaries=tuple(Feature(title=text) for text in commentaries),
        sections=tuple(sections),
    )


def _stated_disc(commentaries=(), number=1, format="Blu-ray"):
    """A catalog disc carrying the commentary entries its own Extras listing states."""
    return Disc(
        number=number,
        format=format,
        is_film=True,
        commentaries=tuple(Feature(title=text) for text in commentaries),
    )


class EngineWordTests(unittest.TestCase):
    def test_a_flagged_track_is_the_commentary(self):
        disc = make_disc([make_title(0, "Movie", audio_tracks=(_track(1), _track(2, commentary=True)))])
        found = identify_commentaries(disc, _match(), (_assessment("scan-1:0"),))
        self.assertEqual(found["scan-1:0"], (CommentaryIdentification(2, None, BASIS_FLAG),))

    def test_a_track_named_for_commentary_is_the_commentary(self):
        disc = make_disc([make_title(0, "Movie", audio_tracks=(_track(1), _track(2, name="Commentary")))])
        found = identify_commentaries(disc, _match(), (_assessment("scan-1:0"),))
        self.assertEqual(found["scan-1:0"], (CommentaryIdentification(2, None, BASIS_NAME),))

    def test_the_engine_word_takes_the_catalog_label(self):
        # The flag identifies the track; the catalog supplies the label — the feature's note on an
        # extra, the release's entry on the main feature.
        disc = make_disc(
            [
                make_title(0, "Movie", duration=7200, audio_tracks=(_track(1), _track(2, commentary=True))),
                make_title(1, "Scenes", duration=188, audio_tracks=(_track(1), _track(2, commentary=True))),
            ]
        )
        match = _match(_release(commentaries=("Commentary by Casey Mercer",)))
        assessments = (
            _assessment("scan-1:0", classification=MAIN_FEATURE),
            _assessment("scan-1:1", commentary="Commentary by the cast"),
        )
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(2, "Commentary by Casey Mercer", BASIS_FLAG),),
        )
        self.assertEqual(
            found["scan-1:1"], (CommentaryIdentification(2, "Commentary by the cast", BASIS_FLAG),)
        )

    def test_several_flagged_tracks_identify_together(self):
        disc = make_disc(
            [make_title(0, "Movie", audio_tracks=(_track(1, commentary=True), _track(2, commentary=True)))]
        )
        found = identify_commentaries(disc, _match(), (_assessment("scan-1:0"),))
        self.assertEqual(
            found["scan-1:0"],
            (
                CommentaryIdentification(1, None, BASIS_FLAG),
                CommentaryIdentification(2, None, BASIS_FLAG),
            ),
        )


class FeatureNoteTests(unittest.TestCase):
    def test_the_notes_title_carries_two_tracks_and_the_commentary_is_the_second(self):
        disc = make_disc([make_title(0, "Scenes", audio_tracks=(_track(1), _track(2)))])
        assessments = (_assessment("scan-1:0", commentary="Commentary by Casey Mercer"),)
        found = identify_commentaries(disc, _match(), assessments)
        self.assertEqual(found["scan-1:0"], (CommentaryIdentification(2, "Commentary by Casey Mercer", BASIS_FEATURE_NOTE),))

    def test_a_derived_core_does_not_make_a_noted_title_two_tracks(self):
        # An extra carrying DTS-HD MA with its derived core is one real track — the note's
        # second-track commentary would land on the core, so the title carries none.
        disc = make_disc(
            [
                make_title(
                    0,
                    "Scenes",
                    audio_tracks=(
                        _track(1, codec="DTS-HD MA", channels=6),
                        _track(2, codec="DTS", channels=6, derived=True),
                    ),
                )
            ]
        )
        assessments = (_assessment("scan-1:0", commentary="Commentary by Casey Mercer"),)
        found = identify_commentaries(disc, _match(), assessments)
        self.assertEqual(found, {})

    def test_the_note_lands_on_the_second_real_track_past_a_derived_core(self):
        disc = make_disc(
            [
                make_title(
                    0,
                    "Scenes",
                    audio_tracks=(
                        _track(1, codec="DTS-HD MA", channels=6),
                        _track(2, codec="DTS", channels=6, derived=True),
                        _track(3),
                    ),
                )
            ]
        )
        assessments = (_assessment("scan-1:0", commentary="Commentary by Casey Mercer"),)
        found = identify_commentaries(disc, _match(), assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(3, "Commentary by Casey Mercer", BASIS_FEATURE_NOTE),),
        )

    def test_a_noted_title_with_one_track_carries_no_commentary_track(self):
        # The page names a commentary the disc's title does not carry as a track of its own: the
        # note stays a fact about the title, and no track is identified.
        disc = make_disc([make_title(0, "Scenes", audio_tracks=(_track(1),))])
        assessments = (_assessment("scan-1:0", commentary="Commentary by Casey Mercer"),)
        self.assertEqual(identify_commentaries(disc, _match(), assessments), {})

    def test_the_main_feature_never_takes_the_second_track_on_its_note_alone(self):
        # The positional hint is the extras' rule; the main feature's commentary is deconflicted
        # against the soundtrack list instead, and without one nothing is identified.
        disc = make_disc([make_title(0, "Movie", duration=7200, audio_tracks=(_track(1), _track(2)))])
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE, commentary="Commentary by Casey Mercer"),)
        self.assertEqual(identify_commentaries(disc, _match(), assessments), {})


class ReleaseCommentaryTests(unittest.TestCase):
    def _main_disc(self, audio=_MAIN_AUDIO):
        return make_disc([make_title(0, "Movie", duration=8158, audio_tracks=audio)])

    def test_the_unexplained_stereo_track_is_the_commentary(self):
        # The real-disc shape: the page lists two soundtracks, the disc carries four audio tracks —
        # the derived core belongs to its parent, the two listed tracks are explained, and the
        # surplus stereo track takes the release's entry as its label.
        disc = self._main_disc()
        match = _match(_release(commentaries=("Commentary by Casey Mercer",), sections=_MAIN_LISTED))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(4, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),),
        )

    def test_a_derived_track_is_never_a_candidate(self):
        # With the derived track excluded the stereo surplus is one track and identifies; were the
        # core a candidate, two stereo leftovers would be a guess rather than an identification.
        audio = (
            _track(1, language="English", codec="DD", channels=6),
            _track(2, codec="DD", channels=2, derived=True),
            _track(3, codec="DD", channels=2),
        )
        disc = self._main_disc(audio)
        match = _match(_release(commentaries=("Commentary by Casey Mercer",), sections=(("Soundtrack(s)", "English Dolby Digital 5.1"),)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"], (CommentaryIdentification(3, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),)
        )

    def test_a_dts_track_is_explained_by_a_dts_hd_listing(self):
        # The listing covers the core: a disc DTS track and a DTS-HD listing share the dts family,
        # so nothing is surplus and no commentary is identified.
        audio = (_track(1, codec="DTS", channels=6),)
        disc = self._main_disc(audio)
        match = _match(_release(commentaries=("Commentary by Casey Mercer",), sections=(("Soundtrack(s)", "English DTS-HD Master Audio 5.1"),)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_without_a_soundtrack_section_the_release_word_stands_down(self):
        disc = self._main_disc()
        match = _match(_release(commentaries=("Commentary by Casey Mercer",)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_a_section_that_names_no_track_names_no_commentary(self):
        # Cut headings are not tracks: a section of nothing but headings lists no audio, and the
        # deconfliction stands down rather than guess among the disc's tracks.
        disc = self._main_disc()
        match = _match(_release(commentaries=("Commentary by Casey Mercer",), sections=(("Soundtrack(s)", "Theatrical Cut:"),)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_a_commentary_line_does_not_explain_a_disc_track(self):
        # The section's commentary line names the commentary rather than the feature's audio: the
        # disc's stereo leftover stays a candidate and identifies.
        audio = (
            _track(1, codec="DD", channels=6),
            _track(2, codec="DD", channels=2),
        )
        disc = self._main_disc(audio)
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer",),
                sections=(("Soundtrack(s)", "English Dolby Digital 5.1\nCommentary English Dolby Digital 2.0"),),
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"], (CommentaryIdentification(2, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),)
        )

    def test_another_layers_line_explains_no_commentary_candidate(self):
        # The combo page's Blu-ray layer lists a descriptive stereo line; on the 4K disc it
        # explains nothing, and the disc's unexplained stereo track stays the candidate.
        audio = (
            _track(1, language="English", codec="DTS-HD MA", channels=6),
            _track(2, codec="DD", channels=2),
        )
        disc = make_disc([make_title(0, "Movie", duration=8158, video="3840x2160", audio_tracks=audio)])
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer",),
                sections=((
                    "Soundtrack(s)",
                    "4K:\nEnglish DTS-HD Master Audio 5.1\nBlu-ray:\nEnglish Audio Descriptive Dolby Digital 2.0",
                ),),
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"], (CommentaryIdentification(2, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),)
        )

    def test_two_unexplained_tracks_are_a_guess_not_an_identification(self):
        audio = (
            _track(1, codec="DD", channels=6),
            _track(2, language="German", codec="DD", channels=6),
            _track(3, language="French", codec="DD", channels=6),
        )
        disc = self._main_disc(audio)
        match = _match(_release(commentaries=("Commentary by Casey Mercer",), sections=(("Soundtrack(s)", "English Dolby Digital 5.1"),)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_two_entries_with_one_track_are_a_mismatch_and_stand_down(self):
        # The page listing two commentaries with one unexplained track to fill does not pair: a
        # count mismatch is a guess rather than an identification.
        disc = self._main_disc()
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer", "Commentary by the cast"),
                sections=_MAIN_LISTED,
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_the_entries_pair_with_the_unexplained_tracks_in_order(self):
        # A page listing several commentaries has several unexplained tracks to fill: each takes
        # the entry in track order.
        audio = (
            _track(1, codec="DD", channels=6),
            _track(2, channels=2),
            _track(3, channels=2),
        )
        disc = self._main_disc(audio)
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer", "Commentary by the cast"),
                sections=(("Soundtrack(s)", "English Dolby Digital 5.1"),),
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (
                CommentaryIdentification(2, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),
                CommentaryIdentification(3, "Commentary by the cast", BASIS_RELEASE_COMMENTARY),
            ),
        )

    def test_stereo_commentaries_stand_when_the_listing_is_silent_on_channels(self):
        # The Blade Runner 4K shape: the page lists "English Dolby Atmos" — silent on channels —
        # and the disc carries the Atmos track, a DD 5.1 and three DD 2.0 commentaries. The silent
        # listing swallows no stereo track, the surplus stereo preference picks the three, and the
        # entries pair with them in track order.
        audio = (
            _track(1, name="TrueHD Atmos", codec="TrueHD", channels=8),
            _track(2, codec="DD", channels=6),
            _track(3),
            _track(4),
            _track(5),
        )
        disc = self._main_disc(audio)
        match = _match(
            _release(
                commentaries=(
                    "Commentary by Casey Mercer",
                    "Commentary by Robin Vale",
                    "Commentary by the crew",
                ),
                sections=(("Soundtrack(s)", "English Dolby Atmos\nEnglish Dolby Digital 5.1\n"
                                            "Japanese Dolby Digital 2.0 surround"),),
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (
                CommentaryIdentification(3, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),
                CommentaryIdentification(4, "Commentary by Robin Vale", BASIS_RELEASE_COMMENTARY),
                CommentaryIdentification(5, "Commentary by the crew", BASIS_RELEASE_COMMENTARY),
            ),
        )

    def test_a_regional_qualifier_still_explains_its_track(self):
        # The page lists "Spanish (Latin) Dolby Digital 2.0" while the engine spells the track's
        # language "Spanish": the base language is the language, so the track is explained rather
        # than a leftover candidate that would tip the count into a mismatch.
        audio = (
            _track(1, name="Surround 5.1", codec="DTS-HD MA", channels=6),
            _track(2, language="Spanish", codec="DD", channels=2),
            _track(3),
        )
        disc = self._main_disc(audio)
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer",),
                sections=(("Soundtrack(s)", "English DTS-HD Master Audio 5.1\nSpanish (Latin) Dolby Digital 2.0 dual mono"),),
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(3, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),),
        )

    def test_surplus_multichannel_leftovers_lose_to_the_stereo_commentaries(self):
        # The page lists three soundtracks and two commentaries, while the disc carries the listed
        # tracks plus a secondary multichannel English track the page did not list and the two
        # stereo commentaries: the leftovers outnumber the entries, the surplus is main audio, and
        # the stereo leftovers pair with the entries in track order.
        audio = (
            _track(1, name="Surround 7.1", codec="TrueHD", channels=8),
            _track(2, name="Surround 5.1", codec="DD", channels=6),
            _track(3),
            _track(4),
            _track(5, language="French", codec="DD", channels=6),
            _track(6, language="Spanish", codec="DD", channels=2),
        )
        disc = self._main_disc(audio)
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer", "Commentary by the cast"),
                sections=(
                    ("Soundtrack(s)", "English Dolby TrueHD 7.1\nFrench Dolby Digital 5.1\nSpanish (Latin) Dolby Digital 2.0 dual mono"),
                ),
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (
                CommentaryIdentification(3, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),
                CommentaryIdentification(4, "Commentary by the cast", BASIS_RELEASE_COMMENTARY),
            ),
        )

    def test_a_stereo_surplus_that_cannot_fill_the_entries_stands_down(self):
        # Three stereo leftovers against two entries: the stereo rule needs the stereo count to
        # match the entries, or the pairing is a guess.
        audio = (
            _track(1, name="Surround 7.1", codec="TrueHD", channels=8),
            _track(2, name="Surround 5.1", codec="DD", channels=6),
            _track(3),
            _track(4),
            _track(5),
        )
        disc = self._main_disc(audio)
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer", "Commentary by the cast"),
                sections=(("Soundtrack(s)", "English Dolby TrueHD 7.1"),),
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_the_matched_discs_own_entries_identify(self):
        # A page stating its commentaries under Extras attaches them to the disc that lists them:
        # the matched disc's entries pair with its leftovers exactly as a section's would.
        matched = _stated_disc(commentaries=("Commentary by Casey Mercer",), number=2, format="Blu-ray")
        match = _match(_release(sections=_MAIN_LISTED, discs=(matched,)), disc=matched)
        disc = self._main_disc()
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(4, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),),
        )

    def test_a_sibling_discs_entries_never_reach_the_ripped_disc(self):
        # The combo shape: the commentary rides the Blu-ray disc alone and the rip is of the 4K
        # disc, which states none — the sibling's entry is not on the ripped disc, nothing fires.
        sibling = _stated_disc(commentaries=("Commentary by Casey Mercer",), number=2, format="Blu-ray")
        ripped = _stated_disc(number=1, format="Blu-ray 4K")
        match = _match(_release(sections=_MAIN_LISTED, discs=(ripped, sibling)), disc=ripped)
        disc = self._main_disc()
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})


class TimedEntryTests(unittest.TestCase):
    """A timed commentary entry states the runtime of the title it rides: it is that title's
    commentary, and never counts against the main feature's tracks."""

    def _extras_shape(self):
        # The real-disc shape: the page states the film's commentary untimed and two extras'
        # commentaries timed at their own runtimes; the disc carries the film at one runtime and
        # the two extras at theirs.
        disc = make_disc(
            [
                make_title(0, "Movie", duration=8158, audio_tracks=_MAIN_AUDIO),
                make_title(1, "Opening", duration=194, audio_tracks=(_track(1), _track(2))),
                make_title(2, "Scenes", duration=844, audio_tracks=(_track(1), _track(2))),
            ]
        )
        match = _match(
            Release(
                name="Blu-ray ALL America - Fake Studios",
                commentaries=(
                    Feature(title="Commentary by Casey Mercer"),
                    Feature(title="Opening commentary", runtime_seconds=194),
                    Feature(title="Scenes commentary", runtime_seconds=844),
                ),
                sections=_MAIN_LISTED,
            )
        )
        assessments = (
            _assessment("scan-1:0", classification=MAIN_FEATURE),
            _assessment("scan-1:1"),
            _assessment("scan-1:2"),
        )
        return disc, match, assessments

    def test_the_films_entry_pairs_with_the_films_track_alone(self):
        # The extras' timed entries belong to the extras' titles: the main feature's unexplained
        # stereo track pairs with the film's untimed entry, and the count matches.
        disc, match, assessments = self._extras_shape()
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(4, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),),
        )

    def test_a_timed_entry_at_the_main_features_runtime_is_the_films(self):
        # A commentary timed at the main feature's own runtime rides the main feature.
        disc = make_disc([make_title(0, "Movie", duration=8158, audio_tracks=_MAIN_AUDIO)])
        match = _match(
            Release(
                name="Blu-ray ALL America - Fake Studios",
                commentaries=(Feature(title="Commentary by Casey Mercer", runtime_seconds=8158),),
                sections=_MAIN_LISTED,
            )
        )
        found = identify_commentaries(disc, match, (_assessment("scan-1:0", classification=MAIN_FEATURE),))
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(4, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),),
        )

    def test_a_timed_entry_that_matches_no_title_rides_nothing(self):
        # A timed entry whose runtime matches no title on the disc belongs to no title here: the
        # main feature's count stays empty and the identification stands down.
        disc = make_disc([make_title(0, "Movie", duration=8158, audio_tracks=_MAIN_AUDIO)])
        match = _match(
            Release(
                name="Blu-ray ALL America - Fake Studios",
                commentaries=(Feature(title="Commentary by Casey Mercer", runtime_seconds=3600),),
                sections=_MAIN_LISTED,
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_the_engine_word_takes_the_films_entry_not_an_extras(self):
        # The flagged track's label is the main feature's own entry, not the first entry the page
        # states: an extra's timed entry listed ahead of the film's never labels the film's track.
        disc = make_disc(
            [
                make_title(
                    0, "Movie", duration=8158,
                    audio_tracks=(
                        _track(1, name="Surround 5.1", language="English", codec="DTS-HD MA", channels=6),
                        _track(2, commentary=True),
                    ),
                ),
                make_title(1, "Opening", duration=194, audio_tracks=(_track(1), _track(2))),
            ]
        )
        match = _match(
            Release(
                name="Blu-ray ALL America - Fake Studios",
                commentaries=(
                    Feature(title="Opening commentary", runtime_seconds=194),
                    Feature(title="Commentary by Casey Mercer"),
                ),
                sections=_MAIN_LISTED,
            )
        )
        assessments = (
            _assessment("scan-1:0", classification=MAIN_FEATURE),
            _assessment("scan-1:1"),
        )
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(2, "Commentary by Casey Mercer", BASIS_FLAG),),
        )


class ShapeTests(unittest.TestCase):
    def test_an_extra_with_two_tracks_carries_the_second_as_an_unlabelled_commentary(self):
        disc = make_disc([make_title(0, "Scenes", audio_tracks=(_track(1), _track(2)))])
        found = identify_commentaries(disc, _match(), (_assessment("scan-1:0"),))
        self.assertEqual(found["scan-1:0"], (CommentaryIdentification(2, None, BASIS_SHAPE),))

    def test_the_shape_rule_reaches_the_named_extras_categories(self):
        disc = make_disc([make_title(0, "Trailer", audio_tracks=(_track(1), _track(2)))])
        found = identify_commentaries(disc, _match(), (_assessment("scan-1:0", classification=TRAILERS),))
        self.assertEqual(found["scan-1:0"], (CommentaryIdentification(2, None, BASIS_SHAPE),))

    def test_a_derived_core_is_not_a_second_track(self):
        # DTS-HD MA with its derived core is one real track: the shape's second track does not
        # exist, and the core is never the commentary.
        disc = make_disc(
            [
                make_title(
                    0,
                    "Scenes",
                    audio_tracks=(
                        _track(1, codec="DTS-HD MA", channels=6),
                        _track(2, codec="DTS", channels=6, derived=True),
                    ),
                )
            ]
        )
        self.assertEqual(identify_commentaries(disc, _match(), (_assessment("scan-1:0"),)), {})

    def test_one_track_or_a_ton_of_them_is_not_the_shape(self):
        # An extra with one track carries no commentary; one with a ton is the duplicates problem,
        # deferred — the two-track shape is the signal, and neither end of it fires.
        single = make_disc([make_title(0, "Scenes", audio_tracks=(_track(1),))])
        self.assertEqual(identify_commentaries(single, _match(), (_assessment("scan-1:0"),)), {})
        many = make_disc(
            [make_title(0, "Scenes", audio_tracks=(
                _track(1), _track(2), _track(3), _track(4), _track(5), _track(6), _track(7),
            ))]
        )
        self.assertEqual(identify_commentaries(many, _match(), (_assessment("scan-1:0"),)), {})

    def test_duplicates_and_clutter_take_no_shape_identification(self):
        # A duplicate's extra track is as likely a copy artifact as a commentary — the standing
        # disc pairs same-runtime titles with one track against their two-track twins.
        for classification in (DUPLICATE, CLUTTER, MAIN_FEATURE):
            disc = make_disc([make_title(0, "Movie", audio_tracks=(_track(1), _track(2)))])
            found = identify_commentaries(disc, _match(), (_assessment("scan-1:0", classification=classification),))
            self.assertEqual(found, {}, classification)


class TextCommentaryTests(unittest.TestCase):
    """A text commentary is a subtitle track, not audio: the release's entry names it, and the
    position is the main feature's last real English subtitle."""

    def _disc(self, subtitles, audio=(_track(1, codec="DTS-HD MA", channels=6),)):
        return make_disc([make_title(0, "Movie", duration=8158, audio_tracks=audio, subtitle_tracks=subtitles)])

    def test_a_text_commentary_lands_on_the_last_english_subtitle(self):
        disc = self._disc((_subtitle(5), _subtitle(6, language="French"), _subtitle(7)))
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer",)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(7, "Text Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY, text=True),),
        )

    def test_a_derived_forced_variant_belongs_to_its_parent_not_the_commentary(self):
        # The disc's last English subtitle is the forced variant derived for the hearing impaired:
        # a copy of its parent track, so the commentary lands on the last real one instead.
        disc = self._disc(
            (
                _subtitle(5),
                _subtitle(6, language="French"),
                _subtitle(7),
                _subtitle(8, name="Subtitles (Forced)", derived=True),
            )
        )
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer",)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(7, "Text Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY, text=True),),
        )

    def test_the_text_commentary_rides_alongside_the_audio_identifications(self):
        # A disc carrying both: the audio entry pairs with the stereo leftover as tier 3 always
        # did, and the text entry lands on the last English subtitle beside it.
        disc = self._disc(
            (_subtitle(5), _subtitle(6, language="French"), _subtitle(7)), audio=_MAIN_AUDIO
        )
        match = _match(
            _release(
                commentaries=("Commentary by Casey Mercer", "Text Commentary by Robin Vale"),
                sections=_MAIN_LISTED,
            )
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (
                CommentaryIdentification(4, "Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY),
                CommentaryIdentification(7, "Text Commentary by Robin Vale", BASIS_RELEASE_COMMENTARY, text=True),
            ),
        )

    def test_a_title_carrying_no_english_subtitle_leaves_nothing_to_place(self):
        disc = self._disc((_subtitle(5, language="French"),))
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer",)))
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_two_text_entries_leave_the_order_unstated_and_stand_down(self):
        disc = self._disc((_subtitle(5), _subtitle(6)))
        match = _match(
            _release(commentaries=("Text Commentary by Casey Mercer", "Text Commentary by Robin Vale"))
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_a_text_entry_on_another_title_identifies_nothing(self):
        # The text commentary rides the main feature; an extra's subtitles are the extra's own.
        disc = self._disc((_subtitle(5), _subtitle(6)))
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer",)))
        assessments = (_assessment("scan-1:0", classification=EXTRA),)
        self.assertEqual(identify_commentaries(disc, match, assessments), {})

    def test_a_discs_own_text_entry_names_it(self):
        # The entry rides the disc that states it: the matched disc's text entry lands on the
        # last English subtitle exactly as a section's would.
        disc = self._disc((_subtitle(5), _subtitle(6, language="French"), _subtitle(7)))
        matched = _stated_disc(commentaries=("Text Commentary by Casey Mercer",))
        match = _match(_release(discs=(matched,)), disc=matched)
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE),)
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(7, "Text Commentary by Casey Mercer", BASIS_RELEASE_COMMENTARY, text=True),),
        )

    def _two_cut_disc(self):
        # Two main features — the two cuts of one film — each carrying its own subtitles.
        return make_disc(
            [
                make_title(
                    0, "Movie", duration=8158, audio_tracks=(_track(1, codec="DTS-HD MA", channels=6),),
                    subtitle_tracks=(_subtitle(5), _subtitle(6)),
                ),
                make_title(
                    1, "Movie", duration=7800, audio_tracks=(_track(1, codec="DTS-HD MA", channels=6),),
                    subtitle_tracks=(_subtitle(5), _subtitle(6)),
                ),
            ]
        )

    def test_a_cut_named_text_entry_rides_only_the_cut_it_names(self):
        disc = self._two_cut_disc()
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer (Director's Cut)",)))
        assessments = (
            _assessment(
                "scan-1:0", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Director's Cut)"),
            ),
            _assessment(
                "scan-1:1", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Theatrical Cut)"),
            ),
        )
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:0"],
            (CommentaryIdentification(6, "Text Commentary by Casey Mercer (Director's Cut)",
                                      BASIS_RELEASE_COMMENTARY, text=True),),
        )
        self.assertNotIn("scan-1:1", found)

    def test_a_version_worded_entry_names_its_cut_like_a_cut_worded_one(self):
        # "Version" and "cut" say the same thing: "(Theatrical Version)" picks the theatrical cut
        # like "(Theatrical Cut)" does.
        disc = self._two_cut_disc()
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer (Theatrical Version)",)))
        assessments = (
            _assessment(
                "scan-1:0", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Director's Cut)"),
            ),
            _assessment(
                "scan-1:1", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Theatrical Version)"),
            ),
        )
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:1"],
            (CommentaryIdentification(6, "Text Commentary by Casey Mercer (Theatrical Version)",
                                      BASIS_RELEASE_COMMENTARY, text=True),),
        )
        self.assertNotIn("scan-1:0", found)

    def test_an_edition_worded_entry_names_its_cut_like_a_cut_worded_one(self):
        # "Edition" says the same thing under another name: "(Extended Edition)" picks the
        # extended cut like "(Extended Cut)" does.
        disc = self._two_cut_disc()
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer (Extended Edition)",)))
        assessments = (
            _assessment(
                "scan-1:0", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Director's Cut)"),
            ),
            _assessment(
                "scan-1:1", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Extended Edition)"),
            ),
        )
        found = identify_commentaries(disc, match, assessments)
        self.assertEqual(
            found["scan-1:1"],
            (CommentaryIdentification(6, "Text Commentary by Casey Mercer (Extended Edition)",
                                      BASIS_RELEASE_COMMENTARY, text=True),),
        )
        self.assertNotIn("scan-1:0", found)

    def test_a_cut_the_main_features_do_not_carry_leaves_the_entry_unplaced(self):
        disc = self._two_cut_disc()
        match = _match(_release(commentaries=("Text Commentary by Casey Mercer (Director's Cut)",)))
        assessments = (
            _assessment(
                "scan-1:0", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Theatrical Cut)"),
            ),
            _assessment(
                "scan-1:1", classification=MAIN_FEATURE,
                selected=MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Theatrical Cut)"),
            ),
        )
        self.assertEqual(identify_commentaries(disc, match, assessments), {})


class ScanAloneTests(unittest.TestCase):
    def test_the_scan_alone_identifies_what_it_can(self):
        # Without the catalog the engine's word and the two-track shape still identify — only the
        # label waits for the page.
        disc = make_disc(
            [
                make_title(0, "Movie", duration=7200, audio_tracks=(_track(1), _track(2, commentary=True))),
                make_title(1, "Scenes", audio_tracks=(_track(1), _track(2))),
            ]
        )
        assessments = (_assessment("scan-1:0", classification=MAIN_FEATURE), _assessment("scan-1:1"))
        found = identify_commentaries(disc, None, assessments)
        self.assertEqual(found["scan-1:0"], (CommentaryIdentification(2, None, BASIS_FLAG),))
        self.assertEqual(found["scan-1:1"], (CommentaryIdentification(2, None, BASIS_SHAPE),))

    def test_titles_without_identifications_are_absent(self):
        disc = make_disc([make_title(0, "Movie", duration=7200, audio_tracks=(_track(1),))])
        self.assertEqual(identify_commentaries(disc, _match(), (_assessment("scan-1:0", classification=MAIN_FEATURE),)), {})


if __name__ == "__main__":
    unittest.main()