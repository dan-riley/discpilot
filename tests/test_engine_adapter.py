import unittest

from discpilot.engine.adapter import EngineAdapter


class FakeTitle:
    number = 3
    name = "Original title"
    duration = "1:23:45"
    size = "4.2 GB"
    chapters = "12"
    source_file = "00003.mpls"
    output_name = "title.mkv"
    selected = True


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


class FakeSession:
    def __init__(self, on_message, on_progress):
        self.on_message = on_message
        self.on_progress = on_progress
        self.closed = False
        self.rip_args = None

    def open(self, source):
        if source == "fail":
            raise ValueError("scan failed")
        self.source = source
        return {3: FakeTitle()}

    def rip(self, numbers, folder):
        self.rip_args = numbers, folder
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

        def create_session(**callbacks):
            session = FakeSession(**callbacks)
            self.sessions.append(session)
            return session

        self.adapter = EngineAdapter(
            self.messages.append,
            self.progress.append,
            session_factory=create_session,
        )

    def tearDown(self):
        self.adapter.close()

    def test_scan_normalizes_title_without_exposing_engine_object(self):
        titles = self.adapter.scan("disc:0")

        self.assertEqual(len(titles), 1)
        self.assertEqual(titles[0].number, 3)
        self.assertEqual(titles[0].name, "Original title")
        self.assertEqual(titles[0].output_name, "title.mkv")
        self.assertTrue(titles[0].selected)

    def test_rip_uses_selected_title_numbers_and_output_folder(self):
        self.adapter.scan("disc:0")

        paths = self.adapter.rip([3], "/tmp/output")

        self.assertEqual(paths, ["/tmp/output/title.mkv"])
        self.assertEqual(self.sessions[0].rip_args, ([3], "/tmp/output"))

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
