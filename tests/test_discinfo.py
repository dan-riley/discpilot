import unittest

from discpilot.discinfo import label_key, parse_duration_seconds, parse_size_bytes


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
        self.assertEqual(label_key("FROZEN_PLANET_II_D2"), "FROZEN PLANET II")

    def test_separators_collapse(self):
        self.assertEqual(label_key("some-disc.name"), "SOME DISC NAME")

    def test_season_is_kept_so_seasons_do_not_merge(self):
        self.assertEqual(label_key("TRANSFORMERS_G1_S2_D7"), "TRANSFORMERS G1 S2")
        self.assertEqual(label_key("FRIENDS_S1_2"), "FRIENDS S1")

    def test_trailing_number_kept_for_films(self):
        # a film's trailing number is part of the title, not a disc number
        self.assertEqual(label_key("THE_SANTA_CLAUSE_2", keep_number=True), "THE SANTA CLAUSE 2")

    def test_trailing_number_dropped_for_sets(self):
        self.assertEqual(label_key("THE_SANTA_CLAUSE_2"), "THE SANTA CLAUSE")

    def test_case_is_normalized(self):
        self.assertEqual(label_key("brave_heart"), "BRAVE HEART")

    def test_empty(self):
        self.assertEqual(label_key(""), "")
        self.assertEqual(label_key(None), "")

    def test_two_discs_of_a_set_compare_equal(self):
        self.assertEqual(
            label_key("SHOW_S1_D1"), label_key("SHOW_S1_D2"),
        )


if __name__ == "__main__":
    unittest.main()