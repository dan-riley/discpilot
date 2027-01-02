import unittest
from unittest import mock

from discpilot.engine.adapter import (
    DiscDrive,
    EngineAdapter,
    PROGRESS_ROW_FREE_SPACE,
    filename_from_title_name,
    track_label,
    track_type,
)


class FakeTitle:
    number = 3
    name = "Original title"
    output_name = "title.mkv"
    selected = True

    def __init__(self, duration="1:23:45", size="4.2 GB", chapters="12",
                 source_file="00003.mpls", attributes=None):
        self.duration = duration
        self.size = size
        self.chapters = chapters
        self.source_file = source_file
        self.tracks = {0: FakeTrack()}
        self._values = dict(attributes or {})
        self._values[30] = "Title summary"

    def info(self, attribute):
        return self._values.get(attribute, "")


class FakeTrack:
    selected = False
    name = "English"

    def __init__(self, kind="Audio", codec="DTS-HD MA", language="English", flags="0", channels="6",
                 mkv_flags=None):
        self.mkv_flags = set(mkv_flags or ())
        self._values = {
            1: kind,
            2: "English",
            4: language,
            6: codec,
            14: channels,
            22: flags,
            30: "English (DTS-HD MA 5.1)",
        }

    def info(self, attribute):
        return self._values.get(attribute, "")


class FakeMessage:
    code = 1001
    text = "Engine message"


class FakeMessageWithEmptyText:
    code = 1006
    text = ""


class FakeProgress:
    current = 25
    total = 100
    maximum = 100
    current_name = "Title 3"
    total_name = "Saving"
    info = ()
    no_time = False


class FakeProgressWithRows:
    """A rip's progress event: the engine's layout rows, including the free-space row
    whose value is the output folder rather than a readable value."""

    current = 32768
    total = 16384
    maximum = 65536
    current_name = "Saving to MKV file"
    total_name = "Saving all titles to MKV files"
    info = (
        (5026, "Source", "/media/fictional/disc"),
        (5029, "Read rate", "12.3 M/s [4.2X]"),
        (PROGRESS_ROW_FREE_SPACE, "Free space", "/media/fictional/output"),
    )
    no_time = False


class _FakeDriveInfo:
    def __init__(self, number, description, state, has_disc, disk_type=None, label=""):
        self.number = number
        self.description = description
        self.state = state
        self.has_disc = has_disc
        self.disk_type = disk_type
        self.label = label


class FakeSession:
    def __init__(self, on_message, on_progress):
        self.on_message = on_message
        self.on_progress = on_progress
        self.closed = False
        self.rip_args = None
        self.title_kwargs = {}
        # The volume label the engine's drive event reports for the disc. open() fills drive_info
        # for the drive the source names, the way the engine's drive callback does.
        self.disc_label = "MOVIE"
        self.drive_info = {}

    def list_drives(self):
        return [
            _FakeDriveInfo(0, "HL-DT-ST BD-RE — Blu-ray (MOVIE)", 2, True, 1, label="MOVIE"),
            _FakeDriveInfo(1, "Empty drive", 0, False),
        ]

    def open(self, source, min_length=None):
        if source == "fail":
            raise ValueError("scan failed")
        self.source = source
        self.open_min_length = min_length
        kind, _, rest = source.partition(":")
        if kind == "disc" and rest.isdigit():
            self.drive_info[int(rest)] = {"name": "Fake drive", "label": self.disc_label, "device": "", "disk_type": None}
        if getattr(self, "tracks", None) is not None:
            title = FakeTitle(**self.title_kwargs)
            title.tracks = self.tracks
            return {3: title}
        return {3: FakeTitle(**self.title_kwargs)}

    def rip(
        self,
        numbers,
        folder,
        names=None,
        titles=None,
        track_selections=None,
        track_names=None,
        track_flags=None,
    ):
        self.rip_args = numbers, folder, names, titles, track_selections, track_names, track_flags
        return [folder + "/title.mkv"]

    def cancel(self):
        self.cancelled = True

    def close(self):
        self.closed = True


class EngineAdapterTests(unittest.TestCase):
    def setUp(self):
        self.sessions = []
        self.messages = []
        self.progress = []
        self.queued_tracks = None
        self.title_kwargs = {}
        self.queued_disc_label = "MOVIE"

        def create_session(**callbacks):
            session = FakeSession(**callbacks)
            if self.queued_tracks is not None:
                session.tracks = self.queued_tracks
            session.title_kwargs = self.title_kwargs
            session.disc_label = self.queued_disc_label
            self.sessions.append(session)
            return session

        self.adapter = EngineAdapter(
            self.messages.append,
            self.progress.append,
            session_factory=create_session,
        )

    def tearDown(self):
        self.adapter.close()

    def test_list_drives_reports_disc_state_and_label(self):
        drives = self.adapter.list_drives()

        self.assertEqual(
            drives,
            [
                DiscDrive(
                    number=0, description="HL-DT-ST BD-RE — Blu-ray (MOVIE)", has_disc=True,
                    label="MOVIE",
                ),
                DiscDrive(number=1, description="Empty drive", has_disc=False),
            ],
        )
        self.assertEqual(len(self.sessions), 1)
        self.adapter.scan("disc:0")
        # The scan replaces the drive-list session with a fresh one.
        self.assertEqual(len(self.sessions), 2)
        self.assertTrue(self.sessions[0].closed)
        self.assertFalse(self.sessions[1].closed)

    def test_scan_sends_the_minimum_title_length_to_the_engine(self):
        self.adapter.scan("disc:0", 20)
        self.assertEqual(self.sessions[0].open_min_length, 20)

    def test_scan_sends_no_minimum_length_when_none_is_given(self):
        self.adapter.scan("disc:0")
        self.assertIsNone(self.sessions[0].open_min_length)

    def test_scan_reports_the_volume_label_the_engine_reported_for_the_disc(self):
        # The label is the one the session that opened the disc reported — never a previous
        # drive listing's, which can belong to the disc scanned before it.
        _, disc_label = self.adapter.scan("disc:0")

        self.assertEqual(disc_label, "MOVIE")

    def test_scan_reports_no_label_for_an_unlabelled_disc_or_a_file_source(self):
        self.queued_disc_label = ""
        _, disc_label = self.adapter.scan("disc:0")
        self.assertEqual(disc_label, "")

        self.queued_disc_label = "MOVIE"
        _, file_label = self.adapter.scan("file:/movies/the-movie")
        self.assertEqual(file_label, "")

    def test_scan_normalizes_title_without_exposing_engine_object(self):
        titles, _ = self.adapter.scan("disc:0")

        self.assertEqual(len(titles), 1)
        self.assertEqual(titles[0].number, 3)
        self.assertEqual(titles[0].name, "Original title")
        self.assertEqual(titles[0].output_name, "title.mkv")
        self.assertTrue(titles[0].selected)
        self.assertEqual(titles[0].tracks[0].kind, "Audio")
        self.assertEqual(titles[0].tracks[0].name, "English")
        self.assertEqual(titles[0].tracks[0].tree_info, "English (DTS-HD MA 5.1)")
        self.assertEqual(titles[0].tracks[0].label, "DTS-HD MA English")
        self.assertEqual(titles[0].tracks[0].type, "Audio")
        self.assertEqual(titles[0].tree_info, "Title summary")
        self.assertFalse(titles[0].tracks[0].selected)

    def test_scan_parses_numeric_facts_alongside_engine_strings(self):
        titles, _ = self.adapter.scan("disc:0")

        title = titles[0]
        # The engine strings stay for diagnostics; the parsed numerics are for matching.
        self.assertEqual(title.duration, "1:23:45")
        self.assertEqual(title.size, "4.2 GB")
        self.assertEqual(title.duration_seconds, 5025)
        self.assertEqual(title.size_bytes, 4_200_000_000)
        self.assertEqual(title.chapter_count, 12)
        self.assertEqual(title.segment_map, "")

    def test_scan_prefers_exact_disk_size_bytes_and_carries_segment_map(self):
        # ap_iaDiskSizeBytes (11) is exact bytes; the human-readable string is only the fallback.
        self.title_kwargs = {"attributes": {11: "12868485120", 26: "0-3, 7"}}

        titles, _ = self.adapter.scan("disc:0")

        self.assertEqual(titles[0].size_bytes, 12_868_485_120)
        self.assertEqual(titles[0].segment_map, "0-3, 7")

    def test_scan_uses_the_discs_own_comment_as_the_title_name(self):
        # A disc that authors names in ap_iaComment (49): the special's working name is
        # the comment, and the comment itself stays on the title for the details pane.
        self.title_kwargs = {"attributes": {49: "SF_07_FakeSpecial"}}

        titles, _ = self.adapter.scan("disc:0")

        self.assertEqual(titles[0].name, "SF_07_FakeSpecial")
        self.assertEqual(titles[0].comment, "SF_07_FakeSpecial")

    def test_main_feature_and_uncommented_titles_keep_the_engine_name(self):
        self.title_kwargs = {"attributes": {49: "FPL_MainFeature"}}

        titles, _ = self.adapter.scan("disc:0")

        self.assertEqual(titles[0].name, "Original title")
        self.assertEqual(titles[0].comment, "FPL_MainFeature")

        # A disc that authors no comment (or a title the comment does not cover) keeps
        # the engine's name; the comment stays empty for the details pane.
        self.title_kwargs = {}
        titles, _ = self.adapter.scan("disc:0")
        self.assertEqual(titles[0].name, "Original title")
        self.assertEqual(titles[0].comment, "")

    def test_a_main_feature_marker_variant_keeps_the_engine_name(self):
        # The marker is a family: "FPL_MainFeature_EXT" is the main feature's marker with an
        # edition suffix, still no title — the playlist's own name stands as the working name,
        # so the search query a disc derives carries the film's title, not the studio's flag.
        self.title_kwargs = {"attributes": {49: "FPL_MainFeature_EXT"}}

        titles, _ = self.adapter.scan("disc:0")

        self.assertEqual(titles[0].name, "Original title")
        self.assertEqual(titles[0].comment, "FPL_MainFeature_EXT")

    def test_unparseable_chapters_stay_unknown_rather_than_zero(self):
        self.title_kwargs = {"chapters": "n/a"}

        titles, _ = self.adapter.scan("disc:0")

        self.assertIsNone(titles[0].chapter_count)

    def test_scan_exposes_structured_track_facts(self):
        titles, _ = self.adapter.scan("disc:0")

        track = titles[0].tracks[0]
        self.assertEqual(track.language, "English")
        self.assertEqual(track.codec, "DTS-HD MA")
        self.assertEqual(track.channels, 6)
        self.assertFalse(track.commentary)

    def test_commentary_stream_flags_mark_the_track(self):
        self.queued_tracks = {
            0: FakeTrack(flags="1"),     # DirectorsComments
            1: FakeTrack(flags="2"),     # AlternateDirectorsComments
            2: FakeTrack(flags="1024"),  # HasCoreAudio: not commentary
        }

        titles, _ = self.adapter.scan("disc:0")
        tracks = titles[0].tracks

        self.assertTrue(tracks[0].commentary)
        self.assertTrue(tracks[1].commentary)
        self.assertFalse(tracks[2].commentary)
        # The info pane's Flags row says what the flags mean; the tree's Type annotation does not —
        # the stock GUI shows commentary in its info pane only.
        self.assertIn(("Flags", "Commentary"), tracks[0].details)
        self.assertIn(("Flags", "Alternate commentary"), tracks[1].details)
        self.assertNotIn("Commentary", tracks[0].type)

    def test_track_label_mirrors_tree_info_without_the_name(self):
        # The engine's TreeInfo is "<codec short> <Name> <language>"; the
        # label keeps that shape but omits the Name and the kind so the UI's
        # Name column is not duplicated and the kind gets its own column.
        self.assertEqual(track_label("DTS-HD MA", "English"), "DTS-HD MA English")
        self.assertEqual(track_label("PGS", ""), "PGS")
        self.assertEqual(track_label("", ""), "")
        self.assertEqual(track_label("", "English"), "English")

    def test_track_type_annotates_stock_gui_flags(self):
        self.assertEqual(track_type("Audio", 0), "Audio")
        self.assertEqual(track_type("Subtitles", 4096), "Subtitles (Forced)")
        self.assertEqual(track_type("Audio", 256), "Audio (Core audio)")
        self.assertEqual(track_type("", 4096), "Forced")

    def test_derived_audio_stream_nests_under_its_parent(self):
        # A DTS core embedded in a DTS-HD track arrives as a separate track
        # with the DerivedStream flag (2048); the stock GUI nests it under the
        # track that has core audio instead of showing it as a sibling.
        self.queued_tracks = {
            0: FakeTrack(kind="Video", codec="MpegH", language=""),
            1: FakeTrack(kind="Audio", codec="DTS-HD MA", flags="1024"),
            2: FakeTrack(kind="Audio", codec="DTS", flags="2304"),
            3: FakeTrack(kind="Subtitles", codec="PGS", language="English", flags="0"),
        }
        titles, _ = self.adapter.scan("disc:0")
        tracks = titles[0].tracks
        self.assertEqual([track.parent for track in tracks], [None, None, 1, None])
        self.assertEqual(tracks[2].label, "DTS English")
        self.assertEqual(tracks[2].type, "Audio (Core audio)")

    def test_scan_carries_the_mkv_flags_the_engine_reports(self):
        # The flags a disc carries ride along on the scanned track: the review UI reads them to
        # show its current state, and the rip plan writes reviewed values back through track_flags.
        self.queued_tracks = {
            0: FakeTrack(kind="Video", codec="MpegH", language=""),
            1: FakeTrack(kind="Audio", codec="DTS-HD MA", flags="1024", mkv_flags={"default"}),
            2: FakeTrack(kind="Subtitles", codec="PGS", language="English", flags="6144",
                         mkv_flags={"default", "forced"}),
        }

        titles, _ = self.adapter.scan("disc:0")
        tracks = titles[0].tracks

        self.assertEqual(tracks[0].mkv_flags, frozenset())
        self.assertEqual(tracks[1].mkv_flags, frozenset({"default"}))
        self.assertEqual(tracks[2].mkv_flags, frozenset({"default", "forced"}))

    def test_rip_uses_selected_title_numbers_and_output_folder(self):
        self.adapter.scan("disc:0")

        paths = self.adapter.rip(
            [3],
            "/tmp/output",
            {(3, 0): True},
            {3: "Renamed title"},
            {(3, 0): "Main audio"},
            {3: "Renamed title.mkv"},
        )

        self.assertEqual(paths, ["/tmp/output/title.mkv"])
        self.assertEqual(
            self.sessions[0].rip_args,
            (
                [3],
                "/tmp/output",
                {3: "Renamed title.mkv"},
                {3: "Renamed title"},
                {(3, 0): True},
                {(3, 0): "Main audio"},
                {},
            ),
        )

    def test_rip_passes_track_flags_to_the_session(self):
        self.adapter.scan("disc:0")

        self.adapter.rip([3], "/tmp/output", track_flags={(3, 0): frozenset({"forced"})})

        self.assertEqual(
            self.sessions[0].rip_args,
            ([3], "/tmp/output", {}, {}, {}, {}, {(3, 0): frozenset({"forced"})}),
        )

    def test_title_name_generates_safe_unique_filename(self):
        self.assertEqual(
            filename_from_title_name("Alien: Origins"),
            "Alien- Origins.mkv",
        )
        self.assertEqual(filename_from_title_name("Film.mkv"), "Film.mkv")

    def test_engine_callbacks_are_normalized(self):
        self.adapter.scan("disc:0")
        self.sessions[0].on_message(FakeMessage())
        self.sessions[0].on_progress(FakeProgress())

        self.assertEqual(self.messages, ["Engine message"])
        self.assertEqual(self.progress[0].current_name, "Title 3")
        self.assertEqual(self.progress[0].maximum, 100)
        self.assertEqual(self.progress[0].info, ())
        self.assertFalse(self.progress[0].no_time)

    def test_info_rows_pass_through_except_the_free_space_row(self):
        self.adapter.scan("disc:0")
        with mock.patch("discpilot.engine.adapter.shutil.disk_usage") as usage:
            usage.return_value = mock.Mock(free=40 * 1024 ** 3)
            self.sessions[0].on_progress(FakeProgressWithRows())

        self.assertEqual(self.progress[0].info[0], (5026, "Source", "/media/fictional/disc"))
        self.assertEqual(self.progress[0].info[1], (5029, "Read rate", "12.3 M/s [4.2X]"))
        self.assertEqual(self.progress[0].info[2], (PROGRESS_ROW_FREE_SPACE, "Free space", "40.0 G"))

    def test_the_free_space_row_is_empty_when_the_folder_cannot_be_read(self):
        self.adapter.scan("disc:0")
        with mock.patch("discpilot.engine.adapter.shutil.disk_usage", side_effect=OSError):
            self.sessions[0].on_progress(FakeProgressWithRows())

        values = dict((code, value) for code, _, value in self.progress[0].info)
        self.assertEqual(values[PROGRESS_ROW_FREE_SPACE], "")

    def test_empty_engine_messages_are_not_forwarded(self):
        self.adapter.scan("disc:0")
        self.sessions[0].on_message(FakeMessageWithEmptyText())

        self.assertEqual(self.messages, [])

    def test_cancel_reaches_active_session(self):
        self.adapter.scan("disc:0")

        self.adapter.cancel()

        self.assertTrue(self.sessions[0].cancelled)

    def test_failed_scan_closes_engine_session_and_preserves_error(self):
        with self.assertRaisesRegex(ValueError, "scan failed"):
            self.adapter.scan("fail")

        self.assertTrue(self.sessions[0].closed)


if __name__ == "__main__":
    unittest.main()
