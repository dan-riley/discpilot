import unittest

from discpilot.engine.adapter import (
    DiscDrive,
    EngineAdapter,
    filename_from_title_name,
    track_label,
    track_type,
)


class FakeTitle:
    number = 3
    name = "Original title"
    duration = "1:23:45"
    size = "4.2 GB"
    chapters = "12"
    source_file = "00003.mpls"
    output_name = "title.mkv"
    selected = True

    def __init__(self):
        self.tracks = {0: FakeTrack()}

    def info(self, attribute):
        return "Title summary" if attribute == 30 else ""


class FakeTrack:
    selected = False
    name = "English"

    def __init__(self, kind="Audio", codec="DTS-HD MA", language="English", flags="0"):
        self._values = {
            1: kind,
            2: "English",
            4: language,
            6: codec,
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


class _FakeDriveInfo:
    def __init__(self, number, description, state, has_disc, disk_type=None):
        self.number = number
        self.description = description
        self.state = state
        self.has_disc = has_disc
        self.disk_type = disk_type


class FakeSession:
    def __init__(self, on_message, on_progress):
        self.on_message = on_message
        self.on_progress = on_progress
        self.closed = False
        self.rip_args = None

    def list_drives(self):
        return [
            _FakeDriveInfo(0, "HL-DT-ST BD-RE — Blu-ray", 2, True, 1),
            _FakeDriveInfo(1, "Empty drive", 0, False),
        ]

    def open(self, source):
        if source == "fail":
            raise ValueError("scan failed")
        self.source = source
        if getattr(self, "tracks", None) is not None:
            title = FakeTitle()
            title.tracks = self.tracks
            return {3: title}
        return {3: FakeTitle()}

    def rip(
        self,
        numbers,
        folder,
        names=None,
        titles=None,
        track_selections=None,
        track_names=None,
    ):
        self.rip_args = numbers, folder, names, titles, track_selections, track_names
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

        def create_session(**callbacks):
            session = FakeSession(**callbacks)
            if self.queued_tracks is not None:
                session.tracks = self.queued_tracks
            self.sessions.append(session)
            return session

        self.adapter = EngineAdapter(
            self.messages.append,
            self.progress.append,
            session_factory=create_session,
        )

    def tearDown(self):
        self.adapter.close()

    def test_list_drives_reports_disc_state(self):
        drives = self.adapter.list_drives()

        self.assertEqual(
            drives,
            [
                DiscDrive(
                    number=0, description="HL-DT-ST BD-RE — Blu-ray", has_disc=True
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

    def test_scan_normalizes_title_without_exposing_engine_object(self):
        titles = self.adapter.scan("disc:0")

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
        titles = self.adapter.scan("disc:0")
        tracks = titles[0].tracks
        self.assertEqual([track.parent for track in tracks], [None, None, 1, None])
        self.assertEqual(tracks[2].label, "DTS English")
        self.assertEqual(tracks[2].type, "Audio (Core audio)")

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
            ),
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
