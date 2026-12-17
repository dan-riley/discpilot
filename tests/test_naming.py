import os
import shutil
import tempfile
import unittest
from dataclasses import replace

from builders import make_disc, make_title
from discpilot.classify import DELETED_SCENES, EXTRA, KEEP, MAIN_FEATURE, REVIEW, TitleAssessment, classify_disc
from discpilot.matcher import SOURCE_DVDIGNORE, SOURCE_THEDISCDB, MatchCandidate
from discpilot.naming import (
    JELLYFIN,
    KODI,
    KODI_EXTRAS_FOLDER,
    PLEX,
    SUFFIX,
    DiscNaming,
    WorkInfo,
    detect_existing,
    extras_folder,
    extras_suffix,
    format_edition,
    format_id_tag,
    get_style,
    propose_names,
    sanitize_stem,
)


def _named(assessments, index, candidate):
    """The assessments with one title carrying `candidate` as its selected match."""
    return tuple(
        replace(assessment, selected_match=candidate) if position == index else assessment
        for position, assessment in enumerate(assessments)
    )


def _assessments(titles, categories=None):
    """Assessments for the titles; categories defaults to classify_disc's own answer."""
    if categories is None:
        disc = make_disc(titles)
        return classify_disc(disc)
    return tuple(
        TitleAssessment(
            scan_local_key=title.scan_local_key,
            classification=category,
            selection_recommendation=KEEP if category == MAIN_FEATURE else REVIEW,
        )
        for title, category in zip(titles, categories)
    )


class StyleLookupTests(unittest.TestCase):
    def test_the_three_presets_resolve_by_key(self):
        self.assertIs(get_style("jellyfin"), JELLYFIN)
        self.assertIs(get_style("kodi"), KODI)
        self.assertIs(get_style("plex"), PLEX)

    def test_an_unknown_key_is_an_error(self):
        with self.assertRaises(ValueError):
            get_style("emby")


class TagFormattingTests(unittest.TestCase):
    def test_id_tags_follow_the_server(self):
        self.assertEqual(format_id_tag(PLEX, "tmdb", "603"), " {tmdb-603}")
        self.assertEqual(format_id_tag(JELLYFIN, "tmdb", "603"), " [tmdbid-603]")
        self.assertEqual(format_id_tag(KODI, "tmdb", "603"), "")

    def test_no_id_tags_nothing(self):
        self.assertEqual(format_id_tag(PLEX, "tmdb", None), "")
        self.assertEqual(format_id_tag(JELLYFIN, "tmdb", ""), "")

    def test_editions_follow_the_server(self):
        self.assertEqual(format_edition(PLEX, "Extended"), " {edition-Extended}")
        self.assertEqual(format_edition(JELLYFIN, "Extended"), " - Extended")
        self.assertEqual(format_edition(KODI, "Extended"), " - Extended")

    def test_no_edition_adds_nothing(self):
        self.assertEqual(format_edition(PLEX, None), "")
        self.assertEqual(format_edition(JELLYFIN, ""), "")


class SanitizeTests(unittest.TestCase):
    def test_invalid_characters_become_dashes(self):
        # The engine's sanitizer replaces each invalid character; naming builds on it.
        self.assertEqual(sanitize_stem("Alien: Origins"), "Alien- Origins")

    def test_reserved_device_names_are_escaped(self):
        self.assertEqual(sanitize_stem("CON"), "CON_")
        self.assertEqual(sanitize_stem("nul"), "nul_")
        self.assertEqual(sanitize_stem("COM1"), "COM1_")
        self.assertEqual(sanitize_stem("LPT9"), "LPT9_")

    def test_trailing_spaces_and_dots_drop(self):
        self.assertEqual(sanitize_stem("Movie. "), "Movie")

    def test_a_trailing_mkv_extension_is_not_part_of_the_stem(self):
        self.assertEqual(sanitize_stem("Movie.mkv"), "Movie")

    def test_a_name_with_nothing_usable_raises(self):
        with self.assertRaises(ValueError):
            sanitize_stem("...")


class FolderAndStemTests(unittest.TestCase):
    def test_plex_folder_carries_the_year_and_id(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, external_id="603")

        naming = propose_names(disc, _assessments(disc.titles), PLEX, work)

        self.assertEqual(naming.folder, "Movie (1999) {tmdb-603}")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999)")

    def test_jellyfin_folder_uses_its_own_id_tag(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, external_id="603")

        naming = propose_names(disc, _assessments(disc.titles), JELLYFIN, work)

        self.assertEqual(naming.folder, "Movie (1999) [tmdbid-603]")

    def test_kodi_has_no_id_tag(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, external_id="603")

        naming = propose_names(disc, _assessments(disc.titles), KODI, work)

        self.assertEqual(naming.folder, "Movie (1999)")

    def test_an_unknown_year_leaves_no_empty_parentheses(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        self.assertEqual(naming.folder, "MOVIE")
        self.assertEqual(naming.proposals[0].filename_stem, "MOVIE")

    def test_editions_land_in_the_file_name_only(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, edition="Extended")

        plex = propose_names(disc, _assessments(disc.titles), PLEX, work)
        self.assertEqual(plex.proposals[0].filename_stem, "Movie (1999) {edition-Extended}")
        self.assertEqual(plex.folder, "Movie (1999)")

        jellyfin = propose_names(disc, _assessments(disc.titles), JELLYFIN, work)
        self.assertEqual(jellyfin.proposals[0].filename_stem, "Movie (1999) - Extended")


class FallbackNameTests(unittest.TestCase):
    def test_without_identification_the_disc_label_names_the_film(self):
        disc = make_disc([make_title(0, "Main"), make_title(1, "Making Of", duration=1800)])

        naming = propose_names(disc, _assessments(disc.titles), PLEX, None)

        # No label here, so the main feature's own name carries the folder.
        self.assertEqual(naming.folder, "Main")
        self.assertIn("no identification", " ".join(naming.proposals[0].evidence))

    def test_the_disc_label_wins_over_the_main_feature_name(self):
        disc = make_disc([make_title(0, "Main")], label="SOME_MOVIE")

        naming = propose_names(disc, _assessments(disc.titles), KODI)

        self.assertEqual(naming.folder, "SOME_MOVIE")
        self.assertEqual(naming.proposals[0].display_name, "SOME_MOVIE")


class ExtrasTests(unittest.TestCase):
    def test_extras_file_in_category_folders_elsewhere_and_one_extras_folder_for_kodi(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "Making Of", duration=1800)])
        assessments = _assessments(disc.titles)

        plex = propose_names(disc, assessments, PLEX)
        self.assertEqual(plex.proposals[1].output_subfolder, "Other")

        kodi = propose_names(disc, assessments, KODI)
        self.assertEqual(kodi.proposals[1].output_subfolder, KODI_EXTRAS_FOLDER)

    def test_suffix_style_files_extras_next_to_the_film(self):
        style = replace(PLEX, extras_style=SUFFIX)
        disc = make_disc([make_title(0, "Movie"), make_title(1, "Making Of", duration=1800)])

        naming = propose_names(disc, _assessments(disc.titles), style)

        self.assertIsNone(naming.proposals[1].output_subfolder)
        self.assertEqual(naming.proposals[1].filename_stem, "Making Of-other")

    def test_extras_keep_their_working_name(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_02_AltEnding", duration=600)])

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        self.assertEqual(naming.proposals[1].display_name, "SF_02_AltEnding")
        self.assertEqual(naming.proposals[1].category, EXTRA)

    def test_an_extras_name_comes_from_the_match_that_named_it(self):
        # The disc's authored name is a filename fragment; the catalog's feature title is the
        # content's own name, and that is what the extra should be called.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)])
        assessments = _named(_assessments(disc.titles), 1, MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits"))

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "Credits")
        self.assertEqual(naming.proposals[1].filename_stem, "Credits")
        self.assertIn("named from the dvdcompare match: Credits", naming.proposals[1].evidence)

    def test_an_unnamed_match_leaves_the_working_name_alone(self):
        # A TheDiscDB row that names no title identifies a row, not content: its placeholder is no
        # name, and the extra keeps the name the disc gave it.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)])
        placeholder = MatchCandidate(source=SOURCE_THEDISCDB, label="TheDiscDB title 16", named=False)
        assessments = _named(_assessments(disc.titles), 1, placeholder)

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "SF_12_Credits")
        self.assertEqual(naming.proposals[1].filename_stem, "SF_12_Credits")

    def test_the_main_feature_ignores_its_feature_match(self):
        # The work's own title names the main feature; a catalog feature matched to it changes
        # nothing about that.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)], label="SOME_MOVIE")
        assessments = _named(_assessments(disc.titles), 0, MatchCandidate(source=SOURCE_DVDIGNORE, label="Main Movie"))

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[0].display_name, "SOME_MOVIE")

    def test_extras_folder_and_suffix_maps(self):
        self.assertEqual(extras_folder(PLEX, "Featurettes"), "Featurettes")
        self.assertEqual(extras_folder(PLEX, None), "Other")
        self.assertEqual(extras_folder(KODI, "Featurettes"), KODI_EXTRAS_FOLDER)
        self.assertEqual(extras_suffix("Deleted Scenes"), "deleted")
        self.assertEqual(extras_suffix(None), "other")

    def test_a_matched_category_drives_the_extras_placement(self):
        # A classification naming a known category (what a catalog match produces) decides the
        # folder or suffix; an unknown one still falls back to "Other".
        disc = make_disc([make_title(0, "Movie"), make_title(1, "DS_01", duration=1800)])
        assessments = _assessments(disc.titles, [MAIN_FEATURE, DELETED_SCENES])

        plex = propose_names(disc, assessments, PLEX)
        self.assertEqual(plex.proposals[1].output_subfolder, DELETED_SCENES)
        self.assertEqual(plex.proposals[1].category, DELETED_SCENES)

        suffix = replace(PLEX, extras_style=SUFFIX)
        naming = propose_names(disc, assessments, suffix)
        self.assertEqual(naming.proposals[1].filename_stem, "DS_01-deleted")


class CollisionTests(unittest.TestCase):
    def test_two_titles_with_one_name_get_distinct_stems(self):
        disc = make_disc([make_title(0, "Movie", duration=7200), make_title(1, "Movie", duration=8100)])
        # Both feature-length: the classifier leaves the cuts unresolved, so both are main
        # features and propose the same stem until the user decides.
        assessments = _assessments(disc.titles)
        self.assertTrue(all(a.classification == MAIN_FEATURE for a in assessments))

        naming = propose_names(disc, assessments, PLEX, WorkInfo(title="Movie", year=1999))

        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999)")
        self.assertEqual(naming.proposals[1].filename_stem, "Movie (1999)_t01")
        self.assertIn("collision", " ".join(naming.proposals[1].evidence))

    def test_repeated_collisions_take_their_title_numbers(self):
        disc = make_disc([
            make_title(0, "Movie"),
            make_title(1, "Making Of", duration=1800),
            make_title(2, "Making Of", duration=1700),
            make_title(3, "Making Of", duration=1600),
        ])

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        stems = [proposal.filename_stem for proposal in naming.proposals[1:]]
        self.assertEqual(stems, ["Making Of", "Making Of_t02", "Making Of_t03"])

    def test_collisions_are_case_insensitive(self):
        disc = make_disc([
            make_title(0, "Movie"),
            make_title(1, "Making Of", duration=1800),
            make_title(2, "MAKING OF", duration=1200),
        ])

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        # Both extras file in the same subfolder, so the case difference must not hide a collision.
        self.assertEqual(naming.proposals[1].filename_stem, "Making Of")
        self.assertEqual(naming.proposals[2].filename_stem, "MAKING OF_t02")
        self.assertIn("collision", " ".join(naming.proposals[2].evidence))

    def test_title_numbers_past_99_are_not_capped(self):
        # {:02d} pads to at least two digits; a 100+ title disc must still get unique names.
        disc = make_disc([
            make_title(0, "Movie"),
            make_title(100, "Making Of", duration=1800),
            make_title(101, "Making Of", duration=1700),
        ])

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        self.assertEqual(naming.proposals[1].filename_stem, "Making Of")
        self.assertEqual(naming.proposals[2].filename_stem, "Making Of_t101")

    def test_a_nameless_title_keeps_its_number(self):
        disc = make_disc([make_title(0, "Movie"), make_title(7, "", duration=1800)])

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        self.assertEqual(naming.proposals[1].filename_stem, "Title 7")
        self.assertIn("no name available", " ".join(naming.proposals[1].evidence))


class ProposeNamesContractTests(unittest.TestCase):
    def test_one_assessment_per_title_is_required(self):
        disc = make_disc([make_title(0), make_title(1)])

        with self.assertRaises(ValueError):
            propose_names(disc, _assessments(disc.titles)[:1], PLEX)

    def test_proposals_carry_the_scan_local_keys_and_classifications(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "Making Of", duration=1800)])
        assessments = _assessments(disc.titles)

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual([p.scan_local_key for p in naming.proposals], [t.scan_local_key for t in disc.titles])
        self.assertEqual([p.category for p in naming.proposals], [a.classification for a in assessments])

    def test_the_disc_naming_names_its_style(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")

        naming = propose_names(disc, _assessments(disc.titles), KODI)

        self.assertIsInstance(naming, DiscNaming)
        self.assertIs(naming.style, KODI)


class DetectExistingTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="discpilot-naming-test-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def _naming(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "Making Of", duration=1800)])
        return propose_names(disc, _assessments(disc.titles), PLEX)

    def test_an_existing_file_is_reported(self):
        naming = self._naming()
        os.makedirs(os.path.join(self.root, naming.folder))
        with open(os.path.join(self.root, naming.folder, "Movie.mkv"), "w"):
            pass

        existing = detect_existing(self.root, naming)

        self.assertEqual([p.filename_stem for p in existing], ["Movie"])

    def test_the_check_is_case_insensitive(self):
        naming = self._naming()
        os.makedirs(os.path.join(self.root, naming.folder))
        with open(os.path.join(self.root, naming.folder, "MOVIE.mkv"), "w"):
            pass

        existing = detect_existing(self.root, naming)

        self.assertEqual([p.filename_stem for p in existing], ["Movie"])

    def test_extras_in_their_subfolder_are_found_too(self):
        naming = self._naming()
        extras_dir = os.path.join(self.root, naming.folder, naming.proposals[1].output_subfolder)
        os.makedirs(extras_dir)
        with open(os.path.join(extras_dir, "Making Of.mkv"), "w"):
            pass

        existing = detect_existing(self.root, naming)

        self.assertEqual([p.filename_stem for p in existing], ["Making Of"])

    def test_a_missing_output_root_reports_nothing(self):
        naming = self._naming()

        self.assertEqual(detect_existing(os.path.join(self.root, "nowhere"), naming), ())

    def test_nothing_existing_reports_nothing(self):
        naming = self._naming()
        os.makedirs(os.path.join(self.root, naming.folder))

        self.assertEqual(detect_existing(self.root, naming), ())


if __name__ == "__main__":
    unittest.main()