import unittest

from discpilot.ui.progress import ProgressTiming, msec_to_string


class FakeClock:
    """A monotonic clock the test moves by hand; advance() takes milliseconds."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, ms):
        self.now += ms / 1000.0


class MsecToStringTests(unittest.TestCase):
    def test_the_stock_time_format(self):
        self.assertEqual(msec_to_string(0), "0:00:00")
        self.assertEqual(msec_to_string(61000), "0:01:01")
        self.assertEqual(msec_to_string(3723000), "1:02:03")


class ProgressTimingTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.timing = ProgressTiming(self.clock)

    def test_no_label_below_the_first_gates(self):
        # The first update always lands within the 333ms throttle of the reset.
        self.assertIsNone(self.timing.update(1000))
        self.clock.advance(4000)
        # Past the throttle but below 5s: still no label.
        self.assertIsNone(self.timing.update(2000))

    def test_elapsed_only_after_five_seconds(self):
        self.clock.advance(6000)
        self.assertEqual(self.timing.update(1000), "Elapsed: 0:00:06")

    def test_label_updates_throttle_to_333ms(self):
        self.clock.advance(6000)
        self.assertEqual(self.timing.update(1000), "Elapsed: 0:00:06")
        self.clock.advance(100)
        self.assertIsNone(self.timing.update(1500))
        self.clock.advance(300)
        self.assertEqual(self.timing.update(2000), "Elapsed: 0:00:06")

    def test_no_eta_below_one_percent_of_the_bar(self):
        self.clock.advance(16000)
        # 500 of 65536 is under the 1% gate, so the label stays elapsed-only.
        self.assertEqual(self.timing.update(500), "Elapsed: 0:00:16")

    def test_eta_appears_past_one_percent_and_fifteen_seconds(self):
        self.clock.advance(16000)
        # Both estimates agree while the base is zero: 16s buys 2000 of 65536, so the
        # remaining 63536 needs 16s * 63536 / 2000 = 508288ms = 0:08:28.
        self.assertEqual(self.timing.update(2000), "Elapsed: 0:00:16 / Remaining : 0:08:28")

    def test_the_label_freezes_at_full_scale(self):
        self.clock.advance(6000)
        self.timing.update(1000)
        self.clock.advance(1000)
        self.assertIsNone(self.timing.update(65536))
        self.clock.advance(6000)
        self.assertIsNone(self.timing.update(65536))

    def test_a_new_track_restarts_the_timing(self):
        self.clock.advance(6000)
        self.assertEqual(self.timing.update(1000), "Elapsed: 0:00:06")
        self.assertEqual(self.timing.update(0), "")
        self.clock.advance(6000)
        self.assertEqual(self.timing.update(1000), "Elapsed: 0:00:06")

    def test_disable_time_holds_until_the_next_job(self):
        self.clock.advance(6000)
        self.timing.update(1000)
        self.timing.disable_time()
        self.clock.advance(1000)
        self.assertIsNone(self.timing.update(2000))
        self.timing.reset()
        self.clock.advance(6000)
        self.assertEqual(self.timing.update(1000), "Elapsed: 0:00:06")

    def test_the_rollover_folds_the_finished_window_into_its_base(self):
        self.clock.advance(121000)
        self.timing.update(1000)
        # The other window ran past two minutes with real progress in it: point 0's
        # window folds into its base and the timing switches to point 1.
        self.assertEqual(self.timing._bases[0], 121000)
        self.assertEqual(self.timing._starts[0], 1000)
        self.assertEqual(self.timing._index, 1)

    def test_the_folded_base_blends_into_the_eta_seven_to_one(self):
        self.clock.advance(121000)
        self.timing.update(1000)  # point 0's window folds into its base
        self.clock.advance(1000)
        self.timing.update(2000)
        self.clock.advance(121000)
        self.timing.update(3000)  # point 1's window folds; the timing switches back
        self.clock.advance(1000)
        # Point 0 now carries 123s of its own plus the 121s folded into its base. The
        # window estimate is 123s * 61536 / 3000 = 2522976ms; the whole-run estimate
        # adds the base: 244s * 61536 / 4000 = 3753696ms; the blend is (7:1) 2676816ms.
        self.assertEqual(self.timing.update(4000), "Elapsed: 0:04:04 / Remaining : 0:44:36")