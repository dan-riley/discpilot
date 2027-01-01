import unittest

from discpilot.discinfo import (
    VideoFacts,
    derive_query,
    disc_facts,
    label_key,
    parse_duration_seconds,
    parse_size_bytes,
    search_attempts,
    title_facts,
)
from discpilot.engine.adapter import ScannedTitle, ScannedTrack


def _track(number, kind, *, name="", language="", codec="", channels=None, commentary=False,
           resolution="", aspect_ratio="", frame_rate=""):
    return ScannedTrack(
        number=number, kind=kind, name=name, selected=True, tree_info="", label="",
        type=kind, stream_flags=0, language=language, codec=codec, channels=channels,
        commentary=commentary, resolution=resolution, aspect_ratio=aspect_ratio,
        frame_rate=frame_rate,
    )


def _title(number=3, **overrides):
    kwargs = dict(
        name="Title 3", duration="1:23:45", size="4.2 GB", chapters="12",
        source="00003.mpls", output_name="title.mkv", selected=True,
        tracks=[], tree_info="Title 3", duration_seconds=5025,
        size_bytes=4_200_000_000, chapter_count=12, segment_map="",
    )
    kwargs.update(overrides)
    return ScannedTitle(number=number, **kwargs)


class ParseDurationTests(unittest.TestCase):
    def test_clock_format_from_real_engine_output(self):
        # verbatim from a makemkvcon TINFO line for a Frozen Planet II disc
        self.assertEqual(parse_duration_seconds("0:50:25"), 3025)

    def test_hours_minutes_seconds(self):
        self.assertEqual(parse_duration_seconds("1:23:45"), 5025)

    def test_minutes_seconds(self):
        self.assertEqual(parse_duration_seconds("50:25"), 3025)

    def test_zero(self):
        self.assertEqual(parse_duration_seconds("0:00:00"), 0)

    def test_days_with_dot_separator(self):
        # "1.02:03:04" is one day, 2h, 3m, 4s — the dot splits days from hours
        self.assertEqual(parse_duration_seconds("1.02:03:04"), 86400 + 7384)

    def test_days_with_colon_separator(self):
        self.assertEqual(parse_duration_seconds("1:02:03:04"), 86400 + 7384)

    def test_whitespace_is_tolerated(self):
        self.assertEqual(parse_duration_seconds("  0:50:25 "), 3025)

    def test_unparseable_returns_none(self):
        for value in ("", "   ", "abc", "1:2:3:4:5", "0:60:00", "0:0:75", "-1:00"):
            self.assertIsNone(parse_duration_seconds(value), value)

    def test_none_input(self):
        self.assertIsNone(parse_duration_seconds(None))


class ParseSizeTests(unittest.TestCase):
    def test_gigabytes(self):
        self.assertEqual(parse_size_bytes("11.9 GB"), 11_900_000_000)

    def test_megabytes(self):
        self.assertEqual(parse_size_bytes("500 MB"), 500_000_000)

    def test_binary_units(self):
        self.assertEqual(parse_size_bytes("1 GiB"), 1024 ** 3)

    def test_plain_number_is_already_bytes(self):
        self.assertEqual(parse_size_bytes("12868485120"), 12_868_485_120)

    def test_comma_as_decimal_separator(self):
        self.assertEqual(parse_size_bytes("11,9 GB"), 11_900_000_000)

    def test_unparseable_returns_none(self):
        for value in ("", "   ", "abc", "11.9 furlongs"):
            self.assertIsNone(parse_size_bytes(value), value)

    def test_none_input(self):
        self.assertIsNone(parse_size_bytes(None))


class LabelKeyTests(unittest.TestCase):
    def test_disc_number_is_removed(self):
        self.assertEqual(label_key("TEST_SERIES_II_D2"), "TEST SERIES II")

    def test_separators_collapse(self):
        self.assertEqual(label_key("some-disc.name"), "SOME DISC NAME")

    def test_season_is_kept_so_seasons_do_not_merge(self):
        self.assertEqual(label_key("TEST_SHOW_G1_S2_D7"), "TEST SHOW G1 S2")
        self.assertEqual(label_key("TEST_SHOW_S1_2"), "TEST SHOW S1")

    def test_trailing_number_kept_for_films(self):
        # a film's trailing number is part of the title, not a disc number
        self.assertEqual(label_key("TEST_MOVIE_2", keep_number=True), "TEST MOVIE 2")

    def test_trailing_number_dropped_for_sets(self):
        self.assertEqual(label_key("TEST_MOVIE_2"), "TEST MOVIE")

    def test_case_is_normalized(self):
        self.assertEqual(label_key("test_movie"), "TEST MOVIE")

    def test_empty(self):
        self.assertEqual(label_key(""), "")
        self.assertEqual(label_key(None), "")

    def test_two_discs_of_a_set_compare_equal(self):
        self.assertEqual(
            label_key("SHOW_S1_D1"), label_key("SHOW_S1_D2"),
        )


class SearchAttemptsTests(unittest.TestCase):
    def test_the_query_is_tried_first_then_tail_dropped(self):
        self.assertEqual(
            search_attempts("Test Movie Remastered"), ("Test Movie Remastered", "Test Movie", "Test")
        )

    def test_punctuation_becomes_a_space_so_the_words_reach_the_catalog(self):
        # A colon glued to a word survives the tail drop ("Test Movie:"), and no catalog entry
        # answers to it — the query is cleaned to words before the drop runs.
        self.assertEqual(
            search_attempts("Test Movie: Special Edition"),
            ("Test Movie Special Edition", "Test Movie Special", "Test Movie", "Test"),
        )

    def test_an_apostrophe_stays_inside_its_word(self):
        # Both catalogs match a title's words as spelled: dropping the apostrophe invents "Movies",
        # which no title carries, and the search answers nothing for it (verified live 2026-12-23).
        self.assertEqual(search_attempts("Test Movie's Cut"), ("Test Movie's Cut", "Test Movie's", "Test"))

    def test_every_apostrophe_class_glyph_folds_to_the_ascii_apostrophe(self):
        # DVDCompare answers nothing for the typographic apostrophe where the ASCII one finds the
        # film (verified live 2026-12-23), so every apostrophe-class glyph folds to the ASCII form.
        for glyph in ("\u2018", "\u2019", "\u02bc", "\u00b4", "`"):
            self.assertEqual(
                search_attempts("Test Movie" + glyph + "s Cut"),
                ("Test Movie's Cut", "Test Movie's", "Test"),
            )

    def test_the_decorative_double_quote_drops_out(self):
        self.assertEqual(search_attempts('Test "Movie" Cut'), ("Test Movie Cut", "Test Movie", "Test"))

    def test_accented_letters_survive(self):
        self.assertEqual(search_attempts("Café Movie"), ("Café Movie", "Café"))

    def test_an_underscore_is_a_word_separator(self):
        self.assertEqual(search_attempts("TEST_MOVIE"), ("TEST MOVIE", "TEST"))

    def test_a_query_of_nothing_but_punctuation_yields_no_attempts(self):
        self.assertEqual(search_attempts("!!!"), ())
        self.assertEqual(search_attempts("   "), ())

    def test_an_article_only_remainder_is_not_searched(self):
        self.assertEqual(search_attempts("The Test Movie"), ("The Test Movie", "The Test"))


class DeriveQueryTests(unittest.TestCase):
    def test_the_longest_title_name_leads_the_query(self):
        # The playlist name is the authored title; the volume label often abbreviates it, so the
        # name leads even when the disc carries a label.
        facts = disc_facts(
            "scan-1", "disc",
            [_title(number=1, name="Trailer", duration_seconds=120),
             _title(number=2, name="The Long Movie", duration_seconds=7200)],
            disc_label="test_movie_2",
        )
        self.assertEqual(derive_query(facts), "The Long Movie")

    def test_the_label_is_the_query_normalized_when_no_title_is_named(self):
        facts = disc_facts("scan-1", "disc", [_title(name="")], disc_label="test_movie_2")
        self.assertEqual(derive_query(facts), "TEST MOVIE 2")

    def test_a_disc_with_no_label_and_no_names_yields_no_query(self):
        facts = disc_facts("scan-1", "disc", [_title(name="")])
        self.assertEqual(derive_query(facts), "")

    def test_the_scaffolding_name_is_passed_over_for_an_authored_one(self):
        # The disc's own listings name playlists by job ("SEG_MainFeature"); the film's authored
        # name rides a sibling playlist, and that is the query — searching the scaffolding finds
        # no page.
        facts = disc_facts(
            "scan-1", "disc",
            [_title(number=1, name="SEG_MainFeature", duration_seconds=6801),
             _title(number=2, name="TEST MOVIE", duration_seconds=6595)],
            disc_label="test_movie_2",
        )
        self.assertEqual(derive_query(facts), "TEST MOVIE")

    def test_the_label_stands_by_when_no_title_carries_an_authored_name(self):
        facts = disc_facts(
            "scan-1", "disc",
            [_title(number=1, name="FPL_MainFeature_EXT", duration_seconds=7200),
             _title(number=2, name="", duration_seconds=120)],
            disc_label="test_movie_2",
        )
        self.assertEqual(derive_query(facts), "TEST MOVIE 2")

    def test_a_content_word_name_is_never_scaffolding(self):
        # A name carrying content words stands whatever its underscores and digits: only the
        # authoring vocabulary makes a name scaffolding.
        facts = disc_facts(
            "scan-1", "disc",
            [_title(number=1, name="SF_DS_03_02_Mt_Rushmore", duration_seconds=2600)],
            disc_label="test_movie",
        )
        self.assertEqual(derive_query(facts), "SF_DS_03_02_Mt_Rushmore")


class TitleFactsTests(unittest.TestCase):
    def test_facts_carry_parsed_numerics_and_scan_local_identity(self):
        facts = title_facts(_title(), "scan-1")

        # The bare MakeMKV number is never the identity: numbering changes across scans.
        self.assertEqual(facts.scan_local_key, "scan-1:3")
        self.assertEqual(facts.make_mkv_number, 3)
        self.assertEqual(facts.original_name, "Title 3")
        self.assertEqual(facts.duration_seconds, 5025)
        self.assertEqual(facts.size_bytes, 4_200_000_000)
        self.assertEqual(facts.chapter_count, 12)

    def test_source_file_and_segment_map_are_carried(self):
        # TheDiscDB pairs titles on exactly these two fields.
        facts = title_facts(_title(source="00800.mpls", segment_map="0-65535"), "scan-1")

        self.assertEqual(facts.source_file, "00800.mpls")
        self.assertEqual(facts.segment_map, "0-65535")

    def test_tracks_are_split_by_kind(self):
        title = _title(tracks=[
            _track(0, "Video", codec="HEVC", resolution="1920x1080",
                   aspect_ratio="16:9", frame_rate="23.976"),
            _track(1, "Audio", language="English", codec="DTS-HD MA", channels=6),
            _track(2, "Audio", language="English", codec="DTS", channels=6),
            _track(3, "Subtitles", language="English", codec="PGS"),
        ])

        facts = title_facts(title, "scan-1")

        self.assertEqual(
            facts.video,
            VideoFacts(codec="HEVC", resolution="1920x1080", aspect_ratio="16:9", frame_rate="23.976"),
        )
        # The DTS core nested under the DTS-HD track stays visible: classification needs to see it.
        self.assertEqual(len(facts.audio_tracks), 2)
        self.assertEqual(facts.audio_tracks[0].channels, 6)
        self.assertEqual(len(facts.subtitle_tracks), 1)
        self.assertEqual(facts.subtitle_tracks[0].language, "English")

    def test_title_without_a_video_track_has_no_video_facts(self):
        facts = title_facts(_title(tracks=[_track(0, "Audio")]), "scan-1")

        self.assertIsNone(facts.video)

    def test_unknown_kinds_stay_out_of_the_facts(self):
        facts = title_facts(_title(tracks=[_track(0, "Collection")]), "scan-1")

        self.assertIsNone(facts.video)
        self.assertEqual(facts.audio_tracks, ())
        self.assertEqual(facts.subtitle_tracks, ())

    def test_singular_subtitle_spelling_matches(self):
        facts = title_facts(_title(tracks=[_track(0, "Subtitle", language="English")]), "scan-1")

        self.assertEqual(len(facts.subtitle_tracks), 1)

    def test_commentary_is_carried(self):
        facts = title_facts(_title(tracks=[_track(0, "Audio", commentary=True)]), "scan-1")

        self.assertTrue(facts.audio_tracks[0].commentary)

    def test_track_name_is_carried(self):
        # Classification reads track names to spot commentary tracks the engine's flags miss.
        facts = title_facts(_title(tracks=[_track(1, "Audio", name="English Commentary")]), "scan-1")

        self.assertEqual(facts.audio_tracks[0].name, "English Commentary")


class DiscFactsTests(unittest.TestCase):
    def test_disc_facts_groups_titles_under_the_scan_identity(self):
        facts = disc_facts(
            scan_id="scan-1",
            source_kind="disc",
            titles=[_title(0), _title(1)],
            disc_label="FROZEN_PLANET_II_D2",
            disc_type="Blu-ray",
        )

        self.assertEqual(facts.scan_id, "scan-1")
        self.assertEqual(facts.source_kind, "disc")
        self.assertEqual(facts.disc_label, "FROZEN_PLANET_II_D2")
        self.assertEqual(facts.disc_type, "Blu-ray")
        self.assertEqual([t.make_mkv_number for t in facts.titles], [0, 1])
        self.assertEqual([t.scan_local_key for t in facts.titles], ["scan-1:0", "scan-1:1"])

    def test_file_source_has_no_disc_label_or_type(self):
        facts = disc_facts("scan-1", "file", [_title()])

        self.assertEqual(facts.disc_label, "")
        self.assertEqual(facts.disc_type, "")


if __name__ == "__main__":
    unittest.main()