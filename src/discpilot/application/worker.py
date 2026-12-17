"""Run all engine operations on one dedicated Qt thread."""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal, Slot

from discpilot.analysis import analyze_disc
from discpilot.engine.adapter import DiscDrive, EngineAdapter, ScannedTitle


@dataclass(frozen=True)
class RipRequest:
    title_numbers: List[int]
    output_folder: str
    track_selections: Dict[Tuple[int, int], bool]
    title_names: Dict[int, str]
    track_names: Dict[Tuple[int, int], str]
    output_names: Dict[int, str]


class EngineWorker(QObject):
    drives_listed = Signal(object)
    scan_completed = Signal(object)
    analysis_completed = Signal(object)
    rip_completed = Signal(object)
    operation_failed = Signal(str)
    operation_finished = Signal()
    message_received = Signal(str)
    progress_changed = Signal(object)
    shutdown_complete = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._adapter: Optional[EngineAdapter] = None
        self._last_scan: Optional[Tuple[str, List[ScannedTitle]]] = None

    @Slot()
    def list_drives(self) -> None:
        try:
            if self._adapter is None:
                self._adapter = EngineAdapter(
                    on_message=self.message_received.emit,
                    on_progress=self.progress_changed.emit,
                )
            drives = self._adapter.list_drives()
            self.drives_listed.emit(drives)
        except Exception as error:
            self.operation_failed.emit(str(error))

    @Slot(str)
    def scan(self, source: str) -> None:
        try:
            if self._adapter is None:
                self._adapter = EngineAdapter(
                    on_message=self.message_received.emit,
                    on_progress=self.progress_changed.emit,
                )
            titles = self._adapter.scan(source)
            self._last_scan = (source, titles)
            self.scan_completed.emit(titles)
            self.analyze(source)
        except Exception as error:
            self.operation_failed.emit(str(error))
        finally:
            self.operation_finished.emit()

    @Slot(str)
    def analyze(self, source: str) -> None:
        """Run the full naming pipeline over a scanned source and emit the analysis.

        Works from the titles the last scan of this source returned; scan() runs it automatically
        right after every scan. Catalog failures are reported on the message log and degrade the
        analysis to the scan alone — they are not operation failures, the scan itself succeeded.
        """
        if self._last_scan is None or self._last_scan[0] != source:
            self.operation_failed.emit("scan {:s} before analyzing it".format(source))
            return
        try:
            analysis = analyze_disc(source, self._last_scan[1], on_message=self.message_received.emit)
            self.analysis_completed.emit(analysis)
        except Exception as error:
            self.message_received.emit("analysis failed: {:s}".format(str(error)))

    @Slot(object)
    def rip(self, request: RipRequest) -> None:
        try:
            if self._adapter is None:
                raise RuntimeError("scan a source before starting a rip")
            paths = self._adapter.rip(
                request.title_numbers,
                request.output_folder,
                request.track_selections,
                request.title_names,
                request.track_names,
                request.output_names,
            )
            self.rip_completed.emit(paths)
        except Exception as error:
            self.operation_failed.emit(str(error))
        finally:
            self.operation_finished.emit()

    def request_cancel(self) -> None:
        # Session.cancel() is explicitly safe to call from another thread.
        if self._adapter is not None:
            self._adapter.cancel()

    @Slot()
    def shutdown(self) -> None:
        try:
            if self._adapter is not None:
                self._adapter.close()
                self._adapter = None
        except Exception as error:
            self.operation_failed.emit("Could not close the MakeMKV session: {}".format(error))
        finally:
            self.shutdown_complete.emit()

