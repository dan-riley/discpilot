"""Elapsed/ETA smoothing for the progress bars, ported from the stock GUI's CProgressItem
(makemkv-oss makemkvgui/src/progress.cpp): two measurement points, a 7:1 blend, and the
stock's gates. The clock is injectable so tests can drive time."""
import time
from typing import Callable, List, Optional

# Stock gates: label updates throttle to 333ms, the ETA appears only past 1% and 15s,
# an elapsed-only label past 5s, and a measurement point rolls over once the other window
# has run two minutes with real progress in it. The fractions are of the bar's maximum.
THROTTLE_MS = 333
ETA_MIN_MS = 15000
ETA_MIN_FRACTION = 100
ELAPSED_ONLY_MS = 5000
ROLLOVER_MS = 120000
ROLLOVER_FRACTION = 80

# The engine's app strings 6039/6040, verbatim: "Elapsed: %1" and "Elapsed: %1 / Remaining : %2".
ELAPSED_ETA = "Elapsed: %s / Remaining : %s"
ELAPSED_ONLY = "Elapsed: %s"


def msec_to_string(msec: int) -> str:
    """The stock's time format: H:MM:SS with the hours unpadded."""
    seconds, rest = divmod(msec // 1000, 60)
    hour, minute = divmod(seconds, 60)
    return "%d:%02d:%02d" % (hour, minute, rest)


class ProgressTiming:
    """One bar's elapsed/ETA state. update() returns the label text to show, "" to clear
    it, or None to keep the previous text."""

    def __init__(self, clock: Optional[Callable[[], float]] = None):
        self._clock = clock or time.monotonic
        self._value = 0
        self._last_update = 0
        self._notime = False
        self._index = 0
        self._times: List[float] = [0.0, 0.0]
        self._bases: List[int] = [0, 0]
        self._starts: List[int] = [0, 0]
        self.reset()

    def reset(self, keep_notime: bool = False) -> None:
        """Start over: both measurement points restart and the accumulated time drops."""
        now = self._clock()
        self._value = 0
        self._last_update = 0
        self._index = 0
        self._times = [now, now]
        self._bases = [0, 0]
        self._starts = [0, 0]
        if not keep_notime:
            self._notime = False

    def disable_time(self) -> None:
        """The engine said this stage has no meaningful time; the label stays cleared
        until the next job resets it, the way the stock GUI keeps the flag."""
        self._notime = True

    def _elapsed_ms(self, index: int) -> int:
        return int((self._clock() - self._times[index]) * 1000)

    def update(self, value: int, maximum: int = 65536) -> Optional[str]:
        if value == 0 and self._value != 0:
            # A new track: the stock restarts the timing but keeps the no-time flag.
            self.reset(keep_notime=True)
            return ""
        self._value = value
        if self._notime or value == maximum:
            return None
        index, other = self._index, self._index ^ 1
        elapsed = self._elapsed_ms(index)
        if elapsed - self._last_update < THROTTLE_MS:
            return None
        self._last_update = elapsed
        text: Optional[str] = None
        if value - self._starts[index] >= maximum // ETA_MIN_FRACTION and elapsed >= ETA_MIN_MS:
            remaining = maximum - value
            eta1 = (elapsed * remaining) // (value - self._starts[index])
            eta2 = ((elapsed + self._bases[index]) * remaining) // value
            eta = (eta1 * 7 + eta2) // 8
            text = ELAPSED_ETA % (msec_to_string(elapsed + self._bases[index]), msec_to_string(eta))
        elif elapsed > ELAPSED_ONLY_MS:
            text = ELAPSED_ONLY % msec_to_string(elapsed)
        # Point rollover: fold the finished window into its base and switch points, so a
        # long job's rates keep their recent shape instead of averaging from the start.
        other_elapsed = self._elapsed_ms(other)
        if other_elapsed > ROLLOVER_MS and value - self._starts[other] >= maximum // ROLLOVER_FRACTION:
            self._bases[index] += elapsed
            self._times[index] = self._clock()
            self._starts[index] = value
            self._last_update = other_elapsed
            self._index = other
        return text