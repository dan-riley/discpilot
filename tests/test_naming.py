import unittest
from dataclasses import replace

from builders import make_disc, make_title
from discpilot.catalog.base import Disc, Feature
from discpilot.classify import (
    DELETED_SCENES,
    EXTRA,
    KEEP,
    MAIN_FEATURE,
    REVIEW,
    TRAILERS,
    TitleAssessment,
    classify_disc,
)
from discpilot.discinfo import TrackFacts
from discpilot.matcher import (
    CONF_NONE,
    SOURCE_DVDIGNORE,
    SOURCE_THEDISCDB,
    DiscMatch,
    MatchCandidate,
    TitleMatch,
)
from discpilot.naming import (
    AudioNameOptions,
    BOTH,
    JELLYFIN,
    KODI,
    KODI_EXTRAS_FOLDER,
    PLEX,
    SEPARATOR_BRACES,
    SEPARATOR_BRACKETS,
    SEPARATOR_DOT,
    SEPARATOR_HYPHEN,
    SUFFIX,
    DiscNaming,
    WorkInfo,
    audio_tag,
    audio_track_name,
    dedupe_output_names,
    extras_folder,
    extras_suffix,
    format_edition,
    format_id_tag,
    get_style,
    preview,
    propose_names,
    reformat_version_suffix,
    rename_proposal,
    resolution_tag,
    sanitize_stem,
    separate_label,
    split_version_label,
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
        # Kodi's scrapers read the bracketed shape since v21 Omega; the preset keeps it off
        # by default, but the format serves the knob when a user turns it on.
        self.assertEqual(format_id_tag(KODI, "tmdb", "603"), " [tmdbid-603]")

    def test_no_id_tags_nothing(self):
        self.assertEqual(format_id_tag(PLEX, "tmdb", None), "")
        self.assertEqual(format_id_tag(JELLYFIN, "tmdb", ""), "")

    def test_editions_follow_the_server(self):
        self.assertEqual(format_edition(PLEX, "Extended"), " {edition-Extended}")
        self.assertEqual(format_edition(JELLYFIN, "Extended"), " - Extended")
        self.assertEqual(format_edition(KODI, "Extended"), " - Extended")
        self.assertEqual(format_edition(replace(JELLYFIN, tag_separator=SEPARATOR_DOT), "Extended"), ".Extended")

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

        # Jellyfin's docs file the id on folder and file: its multiple-versions rule needs the
        # file to begin with the folder's name, id included.
        self.assertEqual(naming.folder, "Movie (1999) [tmdbid-603]")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999) [tmdbid-603]")

    def test_kodi_has_no_id_tag_by_default_but_can_carry_one(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, external_id="603")

        naming = propose_names(disc, _assessments(disc.titles), KODI, work)
        self.assertEqual(naming.folder, "Movie (1999)")

        tagged = propose_names(disc, _assessments(disc.titles), replace(KODI, include_id=True), work)
        self.assertEqual(tagged.folder, "Movie (1999) [tmdbid-603]")
        self.assertEqual(tagged.proposals[0].filename_stem, "Movie (1999) [tmdbid-603]")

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

    def test_the_edition_also_rides_in_the_main_feature_name(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, edition="Extended")

        jellyfin = propose_names(disc, _assessments(disc.titles), JELLYFIN, work)
        self.assertEqual(jellyfin.proposals[0].display_name, "Movie - Extended")

        off = propose_names(disc, _assessments(disc.titles), replace(JELLYFIN, edition_in_file=False), work)
        self.assertEqual(off.proposals[0].display_name, "Movie")


class MainFeatureCutTests(unittest.TestCase):
    """The main feature's name carries the cut its own matched label names, in the version-label
    slot an edition would fill."""

    @staticmethod
    def _cut_assessments(disc, label="Movie (Theatrical Cut)", source=SOURCE_THEDISCDB):
        return _named(
            _assessments(disc.titles), 0,
            MatchCandidate(source=source, label=label),
        )

    def test_the_matched_cut_rides_the_version_label_slot(self):
        # The classification names the work, but the disc carries a cut: the match's label names
        # it, and the name says which cut this is — in the Name field and the file's tag alike.
        disc = make_disc([make_title(0, "Movie")])
        work = WorkInfo(title="Movie", year=1999)

        naming = propose_names(disc, self._cut_assessments(disc), JELLYFIN, work)

        self.assertEqual(naming.proposals[0].display_name, "Movie - Theatrical Cut")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999) - Theatrical Cut")
        # The folder stays the work's: the servers' docs name nothing else in a library folder.
        self.assertEqual(naming.folder, "Movie (1999)")
        self.assertIn("the thediscdb match names the cut: Theatrical Cut", naming.proposals[0].evidence)

    def test_a_typed_edition_replaces_the_matched_cut(self):
        # The slot holds one version label: the work's own edition stands in place of the match's
        # cut rather than doubling it.
        disc = make_disc([make_title(0, "Movie")])
        work = WorkInfo(title="Movie", year=1999, edition="Special Edition")

        naming = propose_names(disc, self._cut_assessments(disc), JELLYFIN, work)

        self.assertEqual(naming.proposals[0].display_name, "Movie - Special Edition")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999) - Special Edition")

    def test_the_cut_stands_down_with_its_knob_off(self):
        disc = make_disc([make_title(0, "Movie")])
        work = WorkInfo(title="Movie", year=1999)

        naming = propose_names(
            disc, self._cut_assessments(disc), replace(JELLYFIN, edition_in_file=False), work
        )

        self.assertEqual(naming.proposals[0].display_name, "Movie")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999)")

    def test_a_cut_already_in_the_base_title_is_not_doubled(self):
        # The fallback names the disc from the main feature's own authored name; when that name
        # already carries the cut, the match adds nothing.
        disc = make_disc([make_title(0, "Movie (Theatrical Cut)")])

        naming = propose_names(disc, self._cut_assessments(disc), JELLYFIN)

        self.assertEqual(naming.proposals[0].display_name, "Movie (Theatrical Cut)")

    def test_a_dash_formed_label_names_the_cut_too(self):
        # The compare sites' disc entries write the cut after a dash: "The Film - Director's Cut".
        # The version slot takes it the way it takes a bracketed cut — Name field and file tag alike.
        disc = make_disc([make_title(0, "Movie")])
        work = WorkInfo(title="Movie", year=1999)

        naming = propose_names(
            disc,
            self._cut_assessments(disc, label="The Film - Director's Cut", source=SOURCE_DVDIGNORE),
            JELLYFIN,
            work,
        )

        self.assertEqual(naming.proposals[0].display_name, "Movie - Director's Cut")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999) - Director's Cut")
        self.assertIn("the dvdcompare match names the cut: Director's Cut", naming.proposals[0].evidence)

    def test_an_en_dash_formed_label_names_the_cut_too(self):
        disc = make_disc([make_title(0, "Movie")])
        work = WorkInfo(title="Movie", year=1999)

        naming = propose_names(
            disc,
            self._cut_assessments(disc, label="The Film – Director's Cut", source=SOURCE_DVDIGNORE),
            JELLYFIN,
            work,
        )

        self.assertEqual(naming.proposals[0].display_name, "Movie - Director's Cut")

    def test_a_dash_that_is_not_a_cut_leaves_the_name_alone(self):
        # A title's own words after a dash are no version label: the name keeps them whole.
        disc = make_disc([make_title(0, "Movie")])
        work = WorkInfo(title="Movie", year=1999)

        naming = propose_names(disc, self._cut_assessments(disc, label="Movie - The Last Stage"), JELLYFIN, work)

        self.assertEqual(naming.proposals[0].display_name, "Movie")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999)")

    def test_a_dash_cut_already_in_the_base_title_is_not_doubled(self):
        disc = make_disc([make_title(0, "Movie - Director's Cut")])

        naming = propose_names(disc, self._cut_assessments(disc, label="The Film - Director's Cut"), JELLYFIN)

        self.assertEqual(naming.proposals[0].display_name, "Movie - Director's Cut")

    def test_the_proposed_cut_name_survives_a_rename_round_trip(self):
        # Picking the proposal's own name back edits the work to the same title and label: the
        # file re-renders to the same stem, the label replacing the cut it came from.
        disc = make_disc([make_title(0, "Movie")])
        work = WorkInfo(title="Movie", year=1999)

        renamed = rename_proposal(
            disc, self._cut_assessments(disc), JELLYFIN, work, "scan-1:0", "Movie - Theatrical Cut"
        )

        self.assertEqual(renamed.filename_stem, "Movie (1999) - Theatrical Cut")
        self.assertEqual(renamed.display_name, "Movie - Theatrical Cut")


class RenameProposalTests(unittest.TestCase):
    def test_an_edited_main_title_re_renders_the_template_with_its_tags(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, external_id="603")

        renamed = rename_proposal(disc, _assessments(disc.titles), JELLYFIN, work, "scan-1:0", "Movie Revisited")

        self.assertEqual(renamed.filename_stem, "Movie Revisited (1999) [tmdbid-603]")

    def test_an_edition_stays_a_tag_when_the_title_is_edited(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, edition="Extended")

        renamed = rename_proposal(disc, _assessments(disc.titles), JELLYFIN, work, "scan-1:0", "Movie Revisited")

        self.assertEqual(renamed.filename_stem, "Movie Revisited (1999) - Extended")

    def test_an_edit_without_identification_stands_alone(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")

        renamed = rename_proposal(disc, _assessments(disc.titles), PLEX, None, "scan-1:0", "My Cut")

        self.assertEqual(renamed.filename_stem, "My Cut")

    def test_a_typed_label_keeps_the_year_and_id_between_title_and_label(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, external_id="603")

        renamed = rename_proposal(
            disc, _assessments(disc.titles), JELLYFIN, work, "scan-1:0", "Movie - Theatrical Cut"
        )

        # The file still begins with the folder's name: year and id land right after the title.
        self.assertEqual(renamed.filename_stem, "Movie (1999) [tmdbid-603] - Theatrical Cut")

    def test_a_typed_label_replaces_the_works_edition(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999, edition="Extended")

        renamed = rename_proposal(disc, _assessments(disc.titles), JELLYFIN, work, "scan-1:0", "Movie - Extended")

        self.assertEqual(renamed.filename_stem, "Movie (1999) - Extended")

    def test_the_split_follows_the_selected_separator(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        work = WorkInfo(title="Movie", year=1999)
        style = replace(JELLYFIN, tag_separator=SEPARATOR_BRACKETS)

        renamed = rename_proposal(disc, _assessments(disc.titles), style, work, "scan-1:0", "Movie [Theatrical Cut]")

        self.assertEqual(renamed.filename_stem, "Movie (1999) [Theatrical Cut]")


class SplitVersionLabelTests(unittest.TestCase):
    def test_the_separator_splits_a_typed_label_from_the_title(self):
        self.assertEqual(
            split_version_label(SEPARATOR_HYPHEN, "Movie - Theatrical Cut"), ("Movie", "Theatrical Cut")
        )
        self.assertEqual(split_version_label(SEPARATOR_DOT, "Movie.Theatrical Cut"), ("Movie", "Theatrical Cut"))
        self.assertEqual(
            split_version_label(SEPARATOR_BRACKETS, "Movie [Theatrical Cut]"), ("Movie", "Theatrical Cut")
        )
        self.assertEqual(split_version_label(SEPARATOR_BRACES, "Movie {Theatrical Cut}"), ("Movie", "Theatrical Cut"))

    def test_text_without_a_split_is_all_title(self):
        # A hyphen inside the title is not the " - " label opener.
        self.assertEqual(split_version_label(SEPARATOR_HYPHEN, "Spider-Man"), ("Spider-Man", ""))
        self.assertEqual(split_version_label(SEPARATOR_DOT, "Movie"), ("Movie", ""))
        # Nothing before the opener, or nothing after it, leaves the text alone.
        self.assertEqual(split_version_label(SEPARATOR_HYPHEN, " - Theatrical Cut"), (" - Theatrical Cut", ""))
        self.assertEqual(split_version_label(SEPARATOR_HYPHEN, "Movie - "), ("Movie - ", ""))


class ReformatVersionSuffixTests(unittest.TestCase):
    def test_a_trailing_bracket_becomes_the_styles_label(self):
        # The catalog brackets the cut a title carries; the style separates a version label
        # from the title with its own opener instead.
        self.assertEqual(
            reformat_version_suffix(SEPARATOR_HYPHEN, "Movie (Theatrical Cut)"), "Movie - Theatrical Cut"
        )
        self.assertEqual(reformat_version_suffix(SEPARATOR_DOT, "Movie (Theatrical Cut)"), "Movie.Theatrical Cut")
        self.assertEqual(
            reformat_version_suffix(SEPARATOR_BRACKETS, "Movie (Theatrical Cut)"), "Movie [Theatrical Cut]"
        )
        self.assertEqual(
            reformat_version_suffix(SEPARATOR_BRACES, "Movie (Theatrical Cut)"), "Movie {Theatrical Cut}"
        )

    def test_only_the_trailing_bracket_is_the_label(self):
        # The last bracket group is the cut; a bracket before it stands as part of the title.
        self.assertEqual(
            reformat_version_suffix(SEPARATOR_HYPHEN, "Movie (Director's Cut) (Remastered)"),
            "Movie (Director's Cut) - Remastered",
        )

    def test_brackets_that_are_not_version_labels_stand(self):
        # No bracket at all; a bracket holding no word is part of the title, not a label; a
        # bracket-only label has no title to carry one.
        self.assertEqual(reformat_version_suffix(SEPARATOR_HYPHEN, "Movie"), "Movie")
        self.assertEqual(reformat_version_suffix(SEPARATOR_HYPHEN, "Movie (2005)"), "Movie (2005)")
        self.assertEqual(reformat_version_suffix(SEPARATOR_HYPHEN, "Movie ()"), "Movie ()")
        self.assertEqual(reformat_version_suffix(SEPARATOR_HYPHEN, "(Theatrical Cut)"), "(Theatrical Cut)")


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

    def test_both_style_files_extras_in_a_folder_and_suffixes_the_name(self):
        style = replace(PLEX, extras_style=BOTH)
        disc = make_disc([make_title(0, "Movie"), make_title(1, "Making Of", duration=1800)])

        naming = propose_names(disc, _assessments(disc.titles), style)

        self.assertEqual(naming.proposals[1].output_subfolder, "Other")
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

    def test_a_parenthesized_cut_in_a_matched_name_becomes_the_styles_label(self):
        # The catalog brackets the cut a title carries; the proposal reads the way the style
        # files it — the label under the style's separator, not in the catalog's brackets.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)])
        assessments = _named(
            _assessments(disc.titles), 1,
            MatchCandidate(source=SOURCE_THEDISCDB, label="Movie (Theatrical Cut)"),
        )

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "Movie - Theatrical Cut")
        self.assertEqual(naming.proposals[1].filename_stem, "Movie - Theatrical Cut")
        # The evidence still quotes what the catalog said.
        self.assertIn(
            "named from the thediscdb match: Movie (Theatrical Cut)", naming.proposals[1].evidence
        )

    def test_an_unnamed_match_leaves_the_working_name_alone(self):
        # A TheDiscDB row that names no title identifies a row, not content: its placeholder is no
        # name, and the extra keeps the name the disc gave it.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)])
        placeholder = MatchCandidate(source=SOURCE_THEDISCDB, label="TheDiscDB title 16", named=False)
        assessments = _named(_assessments(disc.titles), 1, placeholder)

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "SF_12_Credits")
        self.assertEqual(naming.proposals[1].filename_stem, "SF_12_Credits")

    def test_an_unnamed_extra_takes_the_works_title(self):
        # An extra the disc left unnamed too stands under the work's title — the same name the main
        # feature carries — so renaming the work carries through to it.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "", duration=600)])

        naming = propose_names(disc, _assessments(disc.titles), PLEX, WorkInfo(title="Some Movie", year=1999))

        self.assertEqual(naming.proposals[1].display_name, "Some Movie")
        self.assertEqual(naming.proposals[1].filename_stem, "Some Movie")

    def test_an_unnamed_extra_keeps_the_name_the_disc_authored_over_the_work_title(self):
        # In a test disc, the disc authors a comment name for the extra, the catalog names
        # nothing for it, and the proposal used to rename it after the work — the authored name stood
        # in the Name field at scan time and vanished once the analysis landed.
        disc = make_disc(
            [make_title(0, "Movie"), make_title(1, "Scene Selection", duration=600)], label="MOVIE LABEL"
        )

        naming = propose_names(disc, _assessments(disc.titles), PLEX, WorkInfo(title="Some Movie", year=1999))

        self.assertEqual(naming.proposals[1].display_name, "Scene Selection")
        self.assertEqual(naming.proposals[1].filename_stem, "Scene Selection")

    def test_a_named_extra_ignores_the_works_title(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)])
        assessments = _named(_assessments(disc.titles), 1, MatchCandidate(source=SOURCE_DVDIGNORE, label="Credits"))

        naming = propose_names(disc, assessments, PLEX, WorkInfo(title="Some Movie", year=1999))

        self.assertEqual(naming.proposals[1].display_name, "Credits")
        self.assertEqual(naming.proposals[1].filename_stem, "Credits")

    def test_an_unnamed_extra_takes_the_disc_label_without_identification(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SOME_MOVIE", duration=1800)], label="SOME_MOVIE")

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        self.assertEqual(naming.proposals[1].display_name, "SOME_MOVIE")

    def test_unnamed_extras_sharing_the_works_title_take_title_numbers_on_the_file(self):
        disc = make_disc([
            make_title(0, "Movie"),
            make_title(1, "", duration=1800),
            make_title(2, "", duration=1700),
        ])

        naming = propose_names(disc, _assessments(disc.titles), PLEX, WorkInfo(title="Some Movie", year=1999))

        # Both carry the work's title as their name; only the filenames take the title numbers.
        self.assertEqual(naming.proposals[1].display_name, "Some Movie")
        self.assertEqual(naming.proposals[2].display_name, "Some Movie")
        self.assertEqual(naming.proposals[1].filename_stem, "Some Movie")
        self.assertEqual(naming.proposals[2].filename_stem, "Some Movie_t02")

    def test_the_main_feature_ignores_its_feature_match(self):
        # The work's own title names the main feature; a catalog feature matched to it changes
        # nothing about that.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)], label="SOME_MOVIE")
        assessments = _named(_assessments(disc.titles), 0, MatchCandidate(source=SOURCE_DVDIGNORE, label="Main Movie"))

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[0].display_name, "SOME_MOVIE")

    def test_a_placed_bonus_disc_names_its_longest_title_from_its_match(self):
        # The bonus-disc misfire end to end: the longest title left is a 41-minute documentary the
        # catalog matched exactly. The catalog places the disc on a non-film disc, so no title is
        # the main feature and the documentary takes its matched name like any other extra.
        disc = make_disc([
            make_title(0, "Documentary", duration=2518, source="00800.mpls"),
            make_title(1, "Interview", duration=665, source="00812.mpls"),
        ])
        bonus = Disc(number=2, format="Blu-ray", is_film=False, title="", features=())
        candidate = MatchCandidate(source=SOURCE_DVDIGNORE, label="Rocket Science")
        pairing = TitleMatch(
            scan_local_key="scan-1:0", candidates=(candidate,), selected=candidate,
            feature=Feature(title="Rocket Science"), runtime_delta=0, evidence=("paired by runtime",),
        )
        match = DiscMatch(
            query="Movie", candidates=(), film=None, release=None, disc=bonus,
            title_matches=(pairing,), confidence=CONF_NONE, evidence=(),
        )
        assessments = classify_disc(disc, match)

        naming = propose_names(disc, assessments, KODI, WorkInfo(title="Some Movie", year=2013))

        self.assertEqual(naming.proposals[0].display_name, "Rocket Science")
        self.assertEqual(naming.proposals[0].filename_stem, "Rocket Science")
        self.assertEqual(naming.proposals[0].category, EXTRA)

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


class GroupingTests(unittest.TestCase):
    """A feature listed under a catalog heading is named after the heading; the trailers prefix
    sits beneath that setting and stands in for the heading on anything classified a trailer."""

    def test_a_feature_under_a_heading_is_named_after_the_heading(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)])
        assessments = _named(
            _assessments(disc.titles), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Rooftop Chase", parent_title="Deleted Scenes"),
        )

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "Deleted Scenes - Rooftop Chase")
        self.assertIn("grouped under its parent feature", naming.proposals[1].evidence)

    def test_trailers_take_their_own_prefix_instead_of_the_heading(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Trailer", duration=120)])
        assessments = _named(
            _assessments(disc.titles, [MAIN_FEATURE, TRAILERS]), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Theatrical Trailer",
                           parent_title="Bonus trailers for"),
        )

        naming = propose_names(disc, assessments, PLEX)

        # The trailing "Trailer" the prefix already says drops with it.
        self.assertEqual(naming.proposals[1].display_name, "Trailers - Theatrical")
        self.assertIn('grouped under the "Trailers - " prefix', naming.proposals[1].evidence)

    def test_a_trailer_under_another_heading_keeps_the_heading(self):
        # The "Trailers - " prefix stands in for a trailers heading only: under another group the
        # heading names the piece, and a trailers prefix there would misplace it.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Demo", duration=120)])
        assessments = _named(
            _assessments(disc.titles, [MAIN_FEATURE, TRAILERS]), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Cabinet Demo Reel", parent_title="Archives"),
        )

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "Archives - Cabinet Demo Reel")
        self.assertIn("grouped under its parent feature", naming.proposals[1].evidence)

    def test_a_trailer_named_only_trailer_stands_as_the_prefix_alone(self):
        # The strip empties the name; the prefix alone carries what the name said.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Trailer", duration=120)])
        assessments = _named(
            _assessments(disc.titles, [MAIN_FEATURE, TRAILERS]), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Trailer", parent_title="Bonus trailers for"),
        )

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "Trailers")

    def test_a_numbered_trailer_keeps_its_word(self):
        # The strip is for a trailing "Trailer"; a number after it is part of the name.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Trailer", duration=120)])
        assessments = _named(
            _assessments(disc.titles, [MAIN_FEATURE, TRAILERS]), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Trailer 2", parent_title="Bonus trailers for"),
        )

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "Trailers - Trailer 2")

    def test_the_separators_before_a_trailers_word_drop_with_it(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Trailer", duration=120)])
        assessments = _named(
            _assessments(disc.titles, [MAIN_FEATURE, TRAILERS]), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Theatrical - Trailer",
                           parent_title="Bonus trailers for"),
        )

        naming = propose_names(disc, assessments, PLEX)

        self.assertEqual(naming.proposals[1].display_name, "Trailers - Theatrical")

    def test_an_unnamed_trailer_takes_the_prefix_too(self):
        # The prefix stands on the classification alone: an extra the catalog left unnamed keeps
        # the name the disc authored for it, prefixed.
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Trailer", duration=120)])

        naming = propose_names(disc, _assessments(disc.titles, [MAIN_FEATURE, TRAILERS]), PLEX,
                               WorkInfo(title="Some Movie", year=1999))

        self.assertEqual(naming.proposals[1].display_name, "Trailers - SF_12")

    def test_flattening_leaves_features_under_their_own_names(self):
        style = replace(PLEX, group_features=False)
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Credits", duration=600)])
        assessments = _named(
            _assessments(disc.titles), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Rooftop Chase", parent_title="Deleted Scenes"),
        )

        naming = propose_names(disc, assessments, style)

        self.assertEqual(naming.proposals[1].display_name, "Rooftop Chase")

    def test_trailers_without_the_prefix_setting_keep_their_heading(self):
        style = replace(PLEX, group_trailers=False)
        disc = make_disc([make_title(0, "Movie"), make_title(1, "SF_12_Trailer", duration=120)])
        assessments = _named(
            _assessments(disc.titles, [MAIN_FEATURE, TRAILERS]), 1,
            MatchCandidate(source=SOURCE_DVDIGNORE, label="Theatrical Trailer",
                           parent_title="Bonus trailers for"),
        )

        naming = propose_names(disc, assessments, style)

        self.assertEqual(naming.proposals[1].display_name, "Bonus trailers for - Theatrical Trailer")


class TagHelperTests(unittest.TestCase):
    def test_separators_shape_each_style(self):
        self.assertEqual(separate_label(SEPARATOR_HYPHEN, "2160p"), " - 2160p")
        self.assertEqual(separate_label(SEPARATOR_DOT, "2160p"), ".2160p")
        self.assertEqual(separate_label(SEPARATOR_BRACKETS, "2160p"), " [2160p]")
        self.assertEqual(separate_label(SEPARATOR_BRACES, "2160p"), " {2160p}")

    def test_resolution_tags_name_the_pixel_height(self):
        self.assertEqual(resolution_tag("3840x2160"), " - 2160p")
        self.assertEqual(resolution_tag("4096x2160"), " - 2160p")
        self.assertEqual(resolution_tag("1920x1080"), " - 1080p")
        self.assertEqual(resolution_tag("1280x720"), " - 720p")
        self.assertEqual(resolution_tag("720x480"), " - 480p")

    def test_a_resolution_below_the_bands_or_without_a_pair_tags_nothing(self):
        self.assertEqual(resolution_tag("320x240"), "")
        self.assertEqual(resolution_tag("1080p"), "")
        self.assertEqual(resolution_tag(""), "")

    def test_audio_tags_come_from_the_first_non_commentary_track(self):
        title = make_title(
            0,
            "Movie",
            audio_tracks=(
                TrackFacts(number=0, kind="Audio", name="Commentary", codec="DTS-HD MA", commentary=True),
                TrackFacts(number=1, kind="Audio", codec="TrueHD"),
            ),
        )
        self.assertEqual(audio_tag(title), " - TrueHD")

    def test_an_empty_codec_or_no_tracks_tags_nothing(self):
        self.assertEqual(audio_tag(make_title(0, "Movie")), "")
        self.assertEqual(audio_tag(make_title(0, "Movie", audio_tracks=(TrackFacts(0, "Audio", codec="  "),))), "")


class TrackNameTests(unittest.TestCase):
    """The descriptive default name for an audio track: the codec plus the layout the engine
    reports (parenthetical modifiers stripped), the page's formats (Atmos, DTS:X) standing in for
    the layout they imply. The AudioNameOptions turn each part off, rename the codec and the
    descriptive label, and add the language tag."""

    @staticmethod
    def _track(codec="DTS-HD MA", channels=None, channel_layout="", **kwargs):
        return TrackFacts(
            number=1, kind="Audio", codec=codec, channels=channels, channel_layout=channel_layout, **kwargs
        )

    def test_the_codec_and_the_layout_the_engine_reports(self):
        self.assertEqual(audio_track_name(self._track(channel_layout="7.1")), "DTS-HD MA 7.1")
        self.assertEqual(audio_track_name(self._track(codec="AC3", channel_layout="5.1")), "AC3 5.1")
        self.assertEqual(audio_track_name(self._track(codec="AAC", channel_layout="stereo")), "AAC Stereo")

    def test_the_layout_word_loses_its_parenthetical_modifiers(self):
        self.assertEqual(audio_track_name(self._track(channel_layout="5.1(side)")), "DTS-HD MA 5.1")
        self.assertEqual(audio_track_name(self._track(codec="DTS", channel_layout="7.1(wide)")), "DTS 7.1")

    def test_the_layout_word_is_capitalised(self):
        # The engine's layout words arrive lower-case ("stereo"); the name capitalises them.
        # Words that are already cased stand as they are; numbers are untouched.
        self.assertEqual(audio_track_name(self._track(codec="DD", channel_layout="stereo")), "DD Stereo")
        self.assertEqual(audio_track_name(self._track(codec="DD", channel_layout="mono")), "DD Mono")
        self.assertEqual(
            audio_track_name(self._track(codec="DTS", channel_layout="Surround 5.1")), "DTS Surround 5.1"
        )

    def test_a_track_without_a_layout_names_the_codec_alone(self):
        self.assertEqual(audio_track_name(self._track(codec="DTS", channels=4)), "DTS")
        self.assertEqual(audio_track_name(self._track(codec="DTS")), "DTS")

    def test_atmos_and_dts_x_stand_in_for_the_layout(self):
        # Each implies the layout, so the name carries the format alone even with one reported.
        self.assertEqual(
            audio_track_name(
                self._track(codec="TrueHD", channels=8, channel_layout="7.1"), frozenset({"atmos"})
            ),
            "TrueHD Atmos",
        )
        self.assertEqual(
            audio_track_name(
                self._track(codec="DTS-HD MA", channels=8, channel_layout="7.1"), frozenset({"dts_x"})
            ),
            "DTS:X",
        )

    def test_an_empty_codec_leaves_the_layout(self):
        self.assertEqual(audio_track_name(self._track(codec="  ", channel_layout="5.1")), "5.1")

    def test_a_track_without_codec_or_layout_names_nothing(self):
        self.assertEqual(audio_track_name(self._track(codec="  ")), "")

    def test_the_mapping_renames_the_codec(self):
        names = AudioNameOptions(codec_names={"DD": "Dolby Digital"})
        self.assertEqual(
            audio_track_name(self._track(codec="DD", channel_layout="5.1"), options=names),
            "Dolby Digital 5.1",
        )

    def test_the_lookup_is_case_insensitive(self):
        names = AudioNameOptions(codec_names={"dd": "Dolby Digital"})
        self.assertEqual(
            audio_track_name(self._track(codec="DD", channel_layout="stereo"), options=names),
            "Dolby Digital Stereo",
        )

    def test_a_codec_without_a_row_keeps_its_engine_text(self):
        names = AudioNameOptions(codec_names={"DD": "Dolby Digital"})
        self.assertEqual(
            audio_track_name(self._track(codec="DTS", channel_layout="5.1"), options=names), "DTS 5.1"
        )

    def test_each_part_turns_off_on_its_own(self):
        track = self._track(codec="DTS-HD MA", channel_layout="5.1", language="English")
        self.assertEqual(audio_track_name(track, options=AudioNameOptions(include_codec=False)), "5.1")
        self.assertEqual(audio_track_name(track, options=AudioNameOptions(include_channels=False)), "DTS-HD MA")
        self.assertEqual(
            audio_track_name(track, options=AudioNameOptions(include_channels=False, include_codec=False)), ""
        )

    def test_the_language_tags_the_name(self):
        track = self._track(codec="DD", channel_layout="stereo", language="Japanese")
        self.assertEqual(
            audio_track_name(track, options=AudioNameOptions(include_language=True)), "DD Stereo (Japanese)"
        )

    def test_the_preferred_language_drops_the_tag_when_asked(self):
        track = self._track(codec="DD", channel_layout="stereo", language="english")
        names = AudioNameOptions(include_language=True, preferred_language="English")
        self.assertEqual(audio_track_name(track, options=names), "DD Stereo")
        # The filter off (or no preferred language): the tag stands whatever the language is.
        self.assertEqual(
            audio_track_name(
                track, options=AudioNameOptions(include_language=True, language_only_for_non_preferred=False)
            ),
            "DD Stereo (english)",
        )
        self.assertEqual(
            audio_track_name(track, options=AudioNameOptions(include_language=True, preferred_language="  ")),
            "DD Stereo (english)",
        )

    def test_a_languageless_track_tags_nothing_even_with_the_part_on(self):
        track = self._track(codec="DTS", channel_layout="5.1")
        self.assertEqual(
            audio_track_name(track, options=AudioNameOptions(include_language=True, preferred_language="English")),
            "DTS 5.1",
        )

    def test_a_descriptive_track_takes_its_label(self):
        # The audio-description track's identity is the label the setting gives, not what it
        # carries or the page's wording for it.
        track = self._track(codec="DD", channel_layout="5.1", language="English")
        self.assertEqual(audio_track_name(track, descriptive=True), "Descriptive Audio")

    def test_the_setting_renames_the_descriptive_label(self):
        track = self._track(codec="DD", channel_layout="5.1", language="English")
        self.assertEqual(
            audio_track_name(track, options=AudioNameOptions(descriptive_name="Audio Description"),
                             descriptive=True),
            "Audio Description",
        )
        # An emptied label falls back to the default: the name always has one.
        self.assertEqual(
            audio_track_name(track, options=AudioNameOptions(descriptive_name="  "), descriptive=True),
            "Descriptive Audio",
        )

    def test_the_language_tag_still_rides_a_descriptive_name(self):
        track = self._track(codec="DD", channel_layout="5.1", language="English")
        names = AudioNameOptions(include_language=True, preferred_language="English")
        self.assertEqual(
            audio_track_name(track, options=names, descriptive=True), "Descriptive Audio"
        )
        # No preferred language to filter against: the tag stands like any track's.
        self.assertEqual(
            audio_track_name(track, options=AudioNameOptions(include_language=True), descriptive=True),
            "Descriptive Audio (English)",
        )


class NamingKnobTests(unittest.TestCase):
    """The per-style knobs: their defaults preserve each preset's stock output (the tests above
    pin that), and each knob empties the attribute it gates."""

    def test_the_year_can_drop_from_the_folder_only(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        style = replace(PLEX, year_in_folder=False)

        naming = propose_names(disc, _assessments(disc.titles), style, WorkInfo(title="Movie", year=1999))

        self.assertEqual(naming.folder, "Movie")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999)")

    def test_the_year_can_drop_from_the_file_only(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        style = replace(PLEX, year_in_file=False)

        naming = propose_names(disc, _assessments(disc.titles), style, WorkInfo(title="Movie", year=1999))

        self.assertEqual(naming.folder, "Movie (1999)")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie")

    def test_the_edition_can_drop(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        style = replace(PLEX, edition_in_file=False)
        work = WorkInfo(title="Movie", year=1999, edition="Extended")

        naming = propose_names(disc, _assessments(disc.titles), style, work)

        self.assertEqual(naming.proposals[0].filename_stem, "Movie (1999)")

    def test_the_id_tag_can_drop(self):
        disc = make_disc([make_title(0, "Movie")], label="MOVIE")
        style = replace(PLEX, include_id=False)
        work = WorkInfo(title="Movie", year=1999, external_id="603")

        naming = propose_names(disc, _assessments(disc.titles), style, work)

        self.assertEqual(naming.folder, "Movie (1999)")

    def test_resolution_tags_come_from_the_main_feature(self):
        disc = make_disc([
            make_title(0, "Movie", video="3840x2160"),
            make_title(1, "Making Of", duration=600, video="1920x1080"),
        ])
        style = replace(PLEX, include_resolution=True)

        naming = propose_names(disc, _assessments(disc.titles), style, WorkInfo(title="Movie", year=2001))

        # The resolution labels the file; the folder carries only the year (and the id).
        self.assertEqual(naming.folder, "Movie (2001)")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie (2001) - 2160p")

    def test_resolution_is_off_by_default(self):
        disc = make_disc([make_title(0, "Movie", video="3840x2160")], label="MOVIE")

        naming = propose_names(disc, _assessments(disc.titles), PLEX, WorkInfo(title="Movie", year=2001))

        self.assertEqual(naming.folder, "Movie (2001)")

    def test_a_title_without_video_tags_no_resolution(self):
        disc = make_disc([make_title(0, "Movie", video="")])
        style = replace(PLEX, include_resolution=True)

        naming = propose_names(disc, _assessments(disc.titles), style)

        self.assertEqual(naming.folder, "Movie")
        self.assertEqual(naming.proposals[0].filename_stem, "Movie")

    def test_an_unplaced_disc_resolves_its_tags_from_the_first_video_title(self):
        # With no main feature among the assessments (an ambiguous disc), the first title
        # carrying video stands in for the disc's resolution. The tags label the main feature's
        # file only, so nothing here carries one — the point is that the stand-in resolves
        # without a main feature to trip over.
        disc = make_disc([make_title(0, "", video="1920x1080"), make_title(1, "", video="3840x2160")])
        assessments = _assessments(disc.titles, [EXTRA, EXTRA])
        style = replace(PLEX, include_resolution=True)

        naming = propose_names(disc, assessments, style, WorkInfo(title="Movie"))

        self.assertEqual(naming.folder, "Movie")
        # Both titles are unnamed extras, so both stand under the work's title; neither carries a tag.
        self.assertEqual(naming.proposals[0].filename_stem, "Movie")

    def test_audio_is_off_by_default(self):
        disc = make_disc([make_title(0, "Movie", audio_tracks=(TrackFacts(0, "Audio", codec="TrueHD"),))])

        naming = propose_names(disc, _assessments(disc.titles), PLEX)

        self.assertEqual(naming.proposals[0].filename_stem, "Movie")

    def test_audio_tags_lands_after_the_resolution(self):
        tracks = (TrackFacts(0, "Audio", codec="DTS-HD MA"),)
        disc = make_disc([make_title(0, "Movie", video="3840x2160", audio_tracks=tracks)])
        style = replace(PLEX, include_resolution=True, include_audio=True)

        naming = propose_names(disc, _assessments(disc.titles), style, WorkInfo(title="Movie", year=2001))

        self.assertEqual(naming.proposals[0].filename_stem, "Movie (2001) - 2160p - DTS-HD MA")

    def test_a_single_extras_folder_name_overrides_the_categories(self):
        disc = make_disc([make_title(0, "Movie"), make_title(1, "DS_01", duration=1800)])
        assessments = _assessments(disc.titles, [MAIN_FEATURE, DELETED_SCENES])
        style = replace(JELLYFIN, extras_folder_name="Extras")

        naming = propose_names(disc, assessments, style)

        self.assertEqual(naming.proposals[1].output_subfolder, "Extras")
        self.assertEqual(naming.proposals[1].category, DELETED_SCENES)

    def test_the_extras_folder_helper_honors_the_style_field(self):
        self.assertEqual(extras_folder(replace(PLEX, extras_folder_name="Bonus"), "Featurettes"), "Bonus")
        self.assertEqual(extras_folder(replace(PLEX, extras_folder_name=""), "Featurettes"), "Featurettes")


class PreviewTests(unittest.TestCase):
    """The settings dialog's example: folder, main file, and where an extra files."""

    def test_the_preview_shows_every_tag_the_work_carries(self):
        folder, movie, extras = preview(JELLYFIN)
        self.assertEqual(folder, "Example Movie (1999) [tmdbid-603]")
        self.assertEqual(movie, "Example Movie (1999) [tmdbid-603] - Director's Cut.mkv")
        self.assertEqual(extras, "deleted scenes/Deleted Scene.mkv")

    def test_the_extras_path_follows_the_style(self):
        _, _, kodi = preview(KODI)
        self.assertEqual(kodi, "Extras/Deleted Scene.mkv")
        _, _, suffix = preview(replace(PLEX, extras_style=SUFFIX))
        self.assertEqual(suffix, "Deleted Scene-deleted.mkv")
        _, _, both = preview(replace(PLEX, extras_style=BOTH))
        self.assertEqual(both, "deleted scenes/Deleted Scene-deleted.mkv")

    def test_the_tags_appear_when_their_knobs_are_on(self):
        style = replace(PLEX, include_resolution=True, include_audio=True)
        folder, movie, _ = preview(style)
        self.assertEqual(folder, "Example Movie (1999) {tmdb-603}")
        self.assertEqual(movie, "Example Movie (1999) {edition-Director's Cut} - 2160p - DTS-HD MA.mkv")

    def test_the_separator_shapes_every_file_label(self):
        style = replace(
            JELLYFIN, tag_separator=SEPARATOR_DOT, include_resolution=True, include_audio=True
        )
        folder, movie, _ = preview(style)
        self.assertEqual(folder, "Example Movie (1999) [tmdbid-603]")
        self.assertEqual(movie, "Example Movie (1999) [tmdbid-603].Director's Cut.2160p.DTS-HD MA.mkv")

        style = replace(JELLYFIN, tag_separator=SEPARATOR_BRACKETS, include_resolution=True)
        _, movie, _ = preview(style)
        self.assertEqual(movie, "Example Movie (1999) [tmdbid-603] [Director's Cut] [2160p].mkv")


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


class DedupeOutputNamesTests(unittest.TestCase):
    """The final-name dedupe pass: the engine's _t07 convention applied to the wired filenames of one folder."""

    def test_distinct_names_pass_through_unchanged(self):
        entries = [("Movie.mkv", 0), ("Trailer.mkv", 1)]
        self.assertEqual(dedupe_output_names(entries), ("Movie.mkv", "Trailer.mkv"))

    def test_a_repeat_appends_the_later_titles_number(self):
        entries = [("Movie.mkv", 4), ("Movie.mkv", 7)]
        self.assertEqual(dedupe_output_names(entries), ("Movie.mkv", "Movie_t07.mkv"))

    def test_the_check_is_case_insensitive(self):
        # The repeat keeps its own casing and gains the number, the same rule _resolve_collisions
        # applies to proposals.
        entries = [("Movie.mkv", 4), ("movie.mkv", 7), ("MOVIE.mkv", 9)]
        self.assertEqual(
            dedupe_output_names(entries), ("Movie.mkv", "movie_t07.mkv", "MOVIE_t09.mkv")
        )

    def test_a_taken_number_steps_forward(self):
        entries = [("Movie_t07.mkv", 7), ("Movie.mkv", 4), ("Movie.mkv", 7)]
        self.assertEqual(
            dedupe_output_names(entries), ("Movie_t07.mkv", "Movie.mkv", "Movie_t08.mkv")
        )

    def test_an_empty_set_stays_empty(self):
        self.assertEqual(dedupe_output_names([]), ())


if __name__ == "__main__":
    unittest.main()