"""Tests for the forced-subtitles sheet: the CSV parse over the sheet's own mess, the
title normalization the lookups compare on, the exact-match/year/US-first rules, the cache-first
fetch, the note text the title row wears, and the Track# resolution against a disc's tracks."""

import tempfile
import unittest
from pathlib import Path

from discpilot.catalog.cache import FileCache
from discpilot.engine.adapter import ScannedTrack
from discpilot.sheet import (CACHE_NAMESPACE, ForcedSheet, SheetError, SheetRow, identify_row_track,
                             note_for, normalize_title, parse_rows, resolution_note)

# The sheet's own shape: a header, the messy classification cells, a stray row without one, a
# short row, and a same-titled other-era row the year gate must drop.
CSV = (
    "Type,Region,Title,TimeStamp,Description,Separate/Hardcoded/Forced,Track#,Main Title Stream/Playlist,IMDB\n"
    "Movie,US,Fake Movie (2001),,1st English track has forced subs,Forced,2,,,\n"
    "Movie,UK,Fake Movie (2001),,burned in,Hardcoded,3,,,\n"
    "Movie,US,Fake Movie (2001),,separate forced track,Separate,4,,,\n"
    "Movie,UK,Fake Movie (2001),,uk forced track,Forced,5,,,\n"
    "Movie,US,Fake Movie (2001),,unclear,?,6,,,\n"
    "Movie,US,Fake Movie (1995),,older era,Forced,7,,,\n"
    "Movie,US,Fake Movie Sequel (2005),,no exact match expected,Forced,1,,,\n"
    "Movie,US,Stray Title,,,,,\n"
    "short,row\n"
)


class ParseTests(unittest.TestCase):
    def test_rows_carry_the_sheet_fields(self):
        rows = parse_rows(CSV)
        # The header and the short row drop; the stray row without a classification stays — the
        # lookups filter it, the parse does not guess.
        self.assertEqual(len(rows), 8)
        first = rows[0]
        self.assertEqual(first.disc_type, "Movie")
        self.assertEqual(first.region, "US")
        self.assertEqual(first.title, "Fake Movie (2001)")
        self.assertEqual(first.year, 2001)
        self.assertEqual(first.classification, "Forced")
        self.assertEqual(first.track, "2")
        self.assertIsNone(rows[7].year)

    def test_a_quoted_description_folds_its_newlines(self):
        text = CSV + 'Movie,US,"Quoted Title (2002)",,"line one\nline two",Forced,1,,,\n'
        quoted = parse_rows(text)[-1]
        self.assertEqual(quoted.title, "Quoted Title (2002)")
        self.assertEqual(quoted.year, 2002)
        self.assertEqual(quoted.description, "line one line two")


class NormalizeTests(unittest.TestCase):
    def test_the_form_the_lookups_compare(self):
        self.assertEqual(normalize_title("Fake Movie (2001)"), "fake movie")
        self.assertEqual(normalize_title("Fake & Fake 2"), "fake and fake 2")
        self.assertEqual(normalize_title("Thé Fake Movie"), "fake movie")
        self.assertEqual(normalize_title("Fake Movie [Special Edition]"), "fake movie")
        self.assertEqual(normalize_title("Fake Movie, The (1987)"), "fake movie")
        self.assertEqual(normalize_title("Fake Movie Vol. 2"), "fake movie volume 2")
        self.assertEqual(normalize_title("Fake Movie Pt. 1"), "fake movie part 1")
        self.assertEqual(normalize_title("  Fake   Movie  "), "fake movie")


class LookupTests(unittest.TestCase):
    def _sheet(self):
        return ForcedSheet(fetch=lambda: CSV)

    def test_only_the_exact_title_matches_and_the_useless_rows_drop(self):
        rows = self._sheet().lookup("Fake Movie")
        # The Hardcoded and the "?" rows ask for nothing; the rest stand, US first, the 1995 row
        # trailing because no year gates it.
        self.assertEqual([row.track for row in rows], ["2", "4", "7", "5"])

    def test_a_containing_or_contained_title_is_not_a_match(self):
        sheet = self._sheet()
        self.assertEqual(sheet.lookup("Fake"), ())
        self.assertEqual(sheet.lookup("Movie Sequel"), ())
        # The exact title stands on its own, sequel and original apart.
        self.assertEqual([row.title for row in sheet.lookup("Fake Movie Sequel")], ["Fake Movie Sequel (2005)"])

    def test_case_and_spacing_fold_away(self):
        self.assertEqual(len(self._sheet().lookup("  fake   MOVIE ")), 4)

    def test_the_year_gate_drops_a_same_titled_other_era_row(self):
        sheet = self._sheet()
        rows = sheet.lookup("Fake Movie", year=2001)
        self.assertEqual([row.year for row in rows], [2001, 2001, 2001])
        # With the work unknown the gate lifts: the alert stands rather than stays silent.
        self.assertEqual(len(sheet.lookup("Fake Movie")), 4)

    def test_us_rows_lead(self):
        rows = self._sheet().lookup("Fake Movie", year=2001)
        self.assertEqual([row.region for row in rows], ["US", "US", "UK"])


class CacheTests(unittest.TestCase):
    def test_the_second_reader_hits_the_cache_not_the_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = FileCache(Path(tmp))
            calls = []

            def fetch():
                calls.append(1)
                return CSV

            self.assertEqual(len(ForcedSheet(cache=cache, fetch=fetch).rows()), 8)
            self.assertEqual(len(ForcedSheet(cache=cache, fetch=fetch).rows()), 8)
            self.assertEqual(calls, [1])

    def test_a_corrupt_cache_entry_is_a_miss_not_an_empty_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = FileCache(Path(tmp))
            cache.set(CACHE_NAMESPACE, "rows", {"rows": [{"title": "half a row"}]})
            calls = []

            def fetch():
                calls.append(1)
                return CSV

            self.assertEqual(len(ForcedSheet(cache=cache, fetch=fetch).rows()), 8)
            self.assertEqual(calls, [1])

    def test_a_fetch_failure_raises_sheet_error(self):
        def boom():
            raise SheetError("the forced-subtitles sheet could not be fetched")

        with self.assertRaises(SheetError):
            ForcedSheet(fetch=boom).rows()


def _row(classification, region="US", description="", track=""):
    return SheetRow(
        disc_type="Movie", region=region, title="Fake Movie (2001)", year=None, timestamp="",
        description=description, classification=classification, track=track, playlist="", imdb="",
    )


class NoteTests(unittest.TestCase):
    def test_one_row_says_what_and_the_sheet_words(self):
        note = note_for([_row("Forced", description="1st English track has forced subs")])
        self.assertEqual(
            note, "Forced subtitles noted on the forced subs sheet — 1st English track has forced subs"
        )

    def test_several_rows_count_and_a_non_us_top_row_says_so(self):
        note = note_for([_row("Forced"), _row("Separate", region="UK")])
        self.assertEqual(note, "Forced and separate subtitles noted on the forced subs sheet (2 rows)")
        uk_top = note_for([_row("Forced", region="UK")])
        self.assertEqual(uk_top, "Forced subtitles noted on the forced subs sheet (UK row)")

    def test_a_typo_separate_row_still_reads_separate(self):
        note = note_for([_row("Seperate")])
        self.assertTrue(note.startswith("Separate subtitles noted"))

    def test_a_long_description_is_truncated(self):
        note = note_for([_row("Forced", description="x" * 300)])
        self.assertTrue(note.endswith("…"))
        self.assertLess(len(note), 200)

    def test_no_rows_no_note(self):
        self.assertEqual(note_for([]), "")


def _track(number, kind="Subtitles", language=""):
    return ScannedTrack(
        number=number, kind=kind, name="", selected=False, tree_info="",
        label="", type=kind, stream_flags=0, language=language,
    )


def _disc():
    """A title in the shape the sheet's authors describe: video, two audio tracks, then two
    English and one Spanish subtitle track."""
    return [
        _track(0, kind="Video"),
        _track(1, kind="Audio", language="English"),
        _track(2, kind="Audio", language="Spanish"),
        _track(3, language="English"),
        _track(4, language="English"),
        _track(5, language="Spanish"),
    ]


class IdentifyTests(unittest.TestCase):
    def test_a_bare_number_counts_through_the_whole_track_list(self):
        target = identify_row_track(_row("Forced", track="4"), _disc())
        self.assertIsNotNone(target)
        self.assertEqual(target.number, 3)

    def test_a_number_landing_on_audio_or_video_resolves_to_nothing(self):
        self.assertIsNone(identify_row_track(_row("Forced", track="1"), _disc()))
        self.assertIsNone(identify_row_track(_row("Forced", track="2"), _disc()))

    def test_a_number_beyond_the_track_list_resolves_to_nothing(self):
        self.assertIsNone(identify_row_track(_row("Forced", track="12"), _disc()))

    def test_a_language_ordinal_counts_that_languages_subtitle_tracks(self):
        target = identify_row_track(_row("Forced", track="2nd EN"), _disc())
        self.assertIsNotNone(target)
        self.assertEqual(target.number, 4)

    def test_the_abbreviations_fold_to_the_engine_word(self):
        for cell in ("1st ENG", "1st English", "1st EN"):
            target = identify_row_track(_row("Forced", track=cell), _disc())
            self.assertIsNotNone(target, cell)
            self.assertEqual(target.number, 3, cell)

    def test_an_ordinal_beyond_the_languages_tracks_resolves_to_nothing(self):
        self.assertIsNone(identify_row_track(_row("Forced", track="4th EN"), _disc()))

    def test_an_ordinal_ignores_audio_tracks_of_the_same_language(self):
        # The English audio tracks sit earlier in the list; counting them would pick track 1.
        target = identify_row_track(_row("Forced", track="1st EN"), _disc())
        self.assertEqual(target.number, 3)

    def test_a_descriptive_cell_reads_its_position(self):
        target = identify_row_track(_row("Forced", track="TRACK 5 - the foreign language subs are forced"), _disc())
        self.assertEqual(target.number, 4)

    def test_a_hybrid_cell_resolves_when_position_and_ordinal_agree(self):
        # Position 4 is the 1st English subtitle track (number 3), which is what "1st EN" names.
        target = identify_row_track(_row("Forced", track="4(1st EN)"), _disc())
        self.assertEqual(target.number, 3)

    def test_a_hybrid_cell_disagreeing_resolves_to_nothing(self):
        # Position 6 lands on the Spanish track while "2nd EN" names track 4.
        self.assertIsNone(identify_row_track(_row("Forced", track="6(2nd EN)"), _disc()))

    def test_a_composite_cell_resolves_to_nothing(self):
        for cell in ("5 or 3", "2 / 8", "2 or 6 or 4", "1 or 2 Eng"):
            self.assertIsNone(identify_row_track(_row("Forced", track=cell), _disc()), cell)

    def test_several_unpaired_numbers_resolve_to_nothing(self):
        self.assertIsNone(identify_row_track(_row("Forced", track="3 5"), _disc()))

    def test_an_unreadable_language_word_resolves_to_nothing(self):
        self.assertIsNone(identify_row_track(_row("Forced", track="2nd Elvish"), _disc()))

    def test_a_question_mark_or_empty_cell_falls_back_to_the_description(self):
        disc = _disc()
        self.assertIsNone(identify_row_track(_row("Forced", track="?"), disc))
        self.assertIsNone(identify_row_track(_row("Forced", track=""), disc))
        described = _row("Forced", track="?", description="the 2nd English subtitle track carries only foreign")
        self.assertEqual(identify_row_track(described, disc).number, 4)

    def test_an_empty_cell_with_a_descriptive_ordinal_resolves(self):
        described = _row("Separate", track="", description="1st English subtitle track contains only the foreign language")
        self.assertEqual(identify_row_track(described, _disc()).number, 3)

    def test_the_track_cell_leads_over_the_description(self):
        row = _row("Forced", track="6", description="the 2nd English subtitle track carries forced content")
        self.assertEqual(identify_row_track(row, _disc()).number, 5)

    def test_region_paired_numbers_pick_the_rows_region(self):
        us = identify_row_track(_row("Forced", region="USA/Canada", track="4 (US) 6 (UK)"), _disc())
        self.assertEqual(us.number, 3)
        uk = identify_row_track(_row("Forced", region="UK", track="4 (US) 6 (UK)"), _disc())
        self.assertEqual(uk.number, 5)
        other = _row("Forced", region="JP", track="4 (US) 6 (UK)")
        self.assertIsNone(identify_row_track(other, _disc()))

    def test_the_track_list_order_is_the_engine_order_not_the_input_order(self):
        shuffled = list(reversed(_disc()))
        self.assertEqual(identify_row_track(_row("Forced", track="4"), shuffled).number, 3)


class ResolutionNoteTests(unittest.TestCase):
    def test_every_row_matched_says_what_was_done(self):
        rows = [_row("Forced", track="4", description="forced subs")]
        targets = [identify_row_track(row, _disc()) for row in rows]
        self.assertEqual(
            resolution_note(rows, targets),
            "Forced subtitles noted on the forced subs sheet — selected and flagged track 4 — forced subs",
        )

    def test_no_row_matched_asks_for_the_review(self):
        rows = [_row("Forced", track="?", description="unclear")]
        self.assertEqual(
            resolution_note(rows, [None]),
            "Forced subtitles noted on the forced subs sheet — no row matched a track — "
            "review the subtitle tracks manually — unclear",
        )

    def test_a_partial_match_names_both_halves(self):
        rows = [_row("Forced", track="4"), _row("Separate", track="1")]
        targets = [identify_row_track(row, _disc()) for row in rows]
        note = resolution_note(rows, targets)
        self.assertIn("Forced and separate subtitles noted on the forced subs sheet (2 rows)", note)
        self.assertIn("selected and flagged track 4", note)
        self.assertIn("could not match 1 of 2 rows — review the subtitle tracks manually", note)

    def test_two_rows_on_one_track_name_it_once(self):
        rows = [_row("Forced", track="4"), _row("Separate", track="4")]
        targets = [identify_row_track(row, _disc()) for row in rows]
        self.assertEqual(
            resolution_note(rows, targets),
            "Forced and separate subtitles noted on the forced subs sheet (2 rows) — selected and flagged track 4",
        )

    def test_several_tracks_read_as_a_list(self):
        rows = [_row("Forced", track="4"), _row("Forced", track="5")]
        targets = [identify_row_track(row, _disc()) for row in rows]
        self.assertIn("selected and flagged tracks 4 and 5", resolution_note(rows, targets))


if __name__ == "__main__":
    unittest.main()