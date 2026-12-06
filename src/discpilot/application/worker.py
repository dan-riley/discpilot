"""Run all engine operations on one dedicated Qt thread."""

from typing import List, Optional

from PySide6.QtCore import QObject, Signal, Slot

from discpilot.engine.adapter import EngineAdapter


class EngineWorker(QObject):
    scan_completed = Signal(object)
    rip_completed = Signal(object)
    operation_failed = Signal(str)
    operation_finished = Signal()
    message_received = Signal(str)
    progress_changed = Signal(object)
    shutdown_complete = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._adapter: Optional[EngineAdapter] = None

    @Slot(str)
    def scan(self, source: str) -> None:
        try:
            if self._adapter is None:
                self._adapter = EngineAdapter(
                    on_message=self.message_received.emit,
                    on_progress=self.progress_changed.emit,
                )
            titles = self._adapter.scan(source)
            self.scan_completed.emit(titles)
        except Exception as error:
            self.operation_failed.emit(str(error))
        finally:
            self.operation_finished.emit()

    @Slot(list, str)
    def rip(self, title_numbers: List[int], output_folder: str) -> None:
        try:
            if self._adapter is None:
                raise RuntimeError("scan a source before starting a rip")
            paths = self._adapter.rip(title_numbers, output_folder)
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

