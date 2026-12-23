"""Run all engine operations on one dedicated Qt thread."""

import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal, Slot

from discpilot.analysis import DiscAnalysis, analyze_disc
from discpilot.catalog.thediscdb import TheDiscDbMatch
from discpilot.engine.adapter import DiscDrive, EngineAdapter, ScannedTitle
from discpilot.matcher import MatchSelection
from discpilot.naming import JELLYFIN, NamingStyle


@dataclass(frozen=True)
class RipRequest:
    title_numbers: List[int]
    output_folder: str
    track_selections: Dict[Tuple[int, int], bool]
    title_names: Dict[int, str]
    track_names: Dict[Tuple[int, int], str]
    output_names: Dict[int, str]
    # Per-title destination folder relative to output_folder
    title_folders: Optional[Dict[int, str]] = None


class EngineWorker(QObject):
    drives_listed = Signal(object)
    scan_completed = Signal(object)
    analysis_completed = Signal(object)
    rip_completed = Signal(object)
    operation_failed = Signal(str)
    operation_finished = Signal()
    message_received = Signal(str)
    progress_changed = Signal(object)
    analysis_progress = Signal(str)
    shutdown_complete = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._adapter: Optional[EngineAdapter] = None
        self._last_scan: Optional[Tuple[str, List[ScannedTitle]]] = None
        # The last analysis this worker produced; a re-match reuses its scan and precision hit.
        self._last_analysis: Optional[DiscAnalysis] = None
        # The scan's TheDiscDB hit, kept across re-matches: a pinned-page analysis stands alone and
        # carries no precision, but the disc's own hit survives it, so the next combined re-match
        # still rolls the layer in. A fresh analyze() sets it from the new analysis or clears it.
        self._last_precision: Optional[TheDiscDbMatch] = None
        # The query the last analysis searched with, kept across re-matches the way the hit is: a
        # combined re-match re-runs the funnel, and a disc with no label and no title names derives
        # no query of its own — without the carried query a manual search's results would vanish
        # the moment the user clicks through the page combo. A fresh analyze() sets it from the new
        # analysis or clears it.
        self._last_query: Optional[str] = None
        # The naming preset analyses propose for; the main window sets it from the settings before
        # each job starts, so analyze() reads it at job start rather than at construction.
        self.naming_style: NamingStyle = JELLYFIN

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
            analysis = analyze_disc(
                source,
                self._last_scan[1],
                style=self.naming_style,
                on_message=self.message_received.emit,
                on_progress=self.analysis_progress.emit,
            )
            self._last_analysis = analysis
            precision = analysis.match.precision if analysis.match is not None else None
            self._last_precision = precision
            self._last_query = analysis.match.query if analysis.match is not None else None
            self.analysis_completed.emit(analysis)
        except Exception as error:
            self.message_received.emit("analysis failed: {:s}".format(str(error)))

    @Slot(object)
    def rematch(self, selection: MatchSelection) -> None:
        """Re-run the pipeline pinned to what the user chose: a film page (and optionally a
        release on it), or the TheDiscDB pairing alone.

        No search and no TheDiscDB round trip: the scan's titles, the scan's own TheDiscDB hit and
        the scan's id are reused, so a re-match is one page fetch (cached from the first analysis
        when the page was already fetched) plus local pairing, classification and naming. The hit
        rides from `_last_precision`, not the last analysis — a pinned-page result carries no
        precision of its own, but the disc's hit survives the pin. The scan id matters because the
        precision pairings are keyed by it — under a fresh id every pairing would be dropped. A
        combined re-match runs the funnel again, so the query rides from `_last_query`: a pinned
        selection ignores it, and a disc that derives no query of its own would otherwise lose
        every DVDCompare result a manual search had found.
        """
        if self._last_scan is None or self._last_analysis is None:
            self.operation_failed.emit("scan a source before re-matching it")
            # A refused re-match still ends its operation: the UI waits busy on this one.
            self.operation_finished.emit()
            return
        source, titles = self._last_scan
        previous = self._last_analysis
        match = previous.match
        try:
            analysis = analyze_disc(
                source,
                titles,
                style=self.naming_style,
                on_message=self.message_received.emit,
                on_progress=self.analysis_progress.emit,
                selection=selection,
                query=self._last_query,
                candidates=match.candidates if match is not None else (),
                precision=(self._last_precision,) if self._last_precision is not None else (),
                scan_id=previous.facts.scan_id,
            )
            self._last_analysis = analysis
            self.analysis_completed.emit(analysis)
        except Exception as error:
            self.message_received.emit("re-match failed: {:s}".format(str(error)))
        finally:
            self.operation_finished.emit()

    @Slot(str)
    def search(self, query: str) -> None:
        """Manual matching: re-run the pipeline with `query` as the film title to search for.

        Unlike a re-match this searches again — a fresh DVDCompare search on the given title —
        while the scan's own titles ride along: no disc rescan. The scan's TheDiscDB hit rides
        along when it found one; when it did not, the lookup re-runs and the typed title reaches
        TheDiscDB's title search — the fingerprint and size queries are cached from the scan, so
        the new wire traffic is the title search. An empty query falls back to the title derived
        from the disc's label, re-running the default matching with a fresh search. The scan id
        carries over so a reused precision candidate's pairings survive; a scan whose analysis
        never landed still searches, under a fresh id.
        """
        if self._last_scan is None:
            self.operation_failed.emit("scan a source before searching it")
            # A refused search still ends its operation: the UI waits busy on this one.
            self.operation_finished.emit()
            return
        source, titles = self._last_scan
        previous = self._last_analysis
        try:
            analysis = analyze_disc(
                source,
                titles,
                style=self.naming_style,
                on_message=self.message_received.emit,
                on_progress=self.analysis_progress.emit,
                query=query.strip() or None,
                # None, not (): with no hit to reuse the lookup runs again, and its title path
                # searches TheDiscDB for what was typed.
                precision=(self._last_precision,) if self._last_precision is not None else None,
                scan_id=previous.facts.scan_id if previous is not None else None,
            )
            self._last_analysis = analysis
            if analysis.match is not None:
                # A search can find a TheDiscDB hit the scan missed; it must ride into later
                # re-matches, as the scan's own hit does. The query the search answered with rides
                # the same way. A match that never landed keeps what the scan carried.
                self._last_precision = analysis.match.precision
                self._last_query = analysis.match.query
            self.analysis_completed.emit(analysis)
        except Exception as error:
            self.message_received.emit("search failed: {:s}".format(str(error)))
        finally:
            self.operation_finished.emit()

    @Slot(object)
    def rip(self, request: RipRequest) -> None:
        try:
            if self._adapter is None:
                raise RuntimeError("scan a source before starting a rip")
            paths: List[str] = []
            for rel, numbers in _rip_groups(request):
                folder = os.path.join(request.output_folder, rel) if rel else request.output_folder
                group = set(numbers)
                group_names = {key: value for key, value in request.output_names.items() if key in group}
                _remove_existing(folder, group_names)
                try:
                    paths.extend(
                        self._adapter.rip(
                            numbers,
                            folder,
                            {key: value for key, value in request.track_selections.items() if key[0] in group},
                            {key: value for key, value in request.title_names.items() if key in group},
                            {key: value for key, value in request.track_names.items() if key[0] in group},
                            group_names,
                        )
                    )
                except Exception as error:
                    if paths:
                        # Earlier folders are already written; say so rather than let the error
                        # read as if nothing happened.
                        raise RuntimeError(
                            "{:s} ({:d} file(s) were already saved)".format(str(error), len(paths))
                        ) from None
                    raise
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


def _remove_existing(folder: str, names: Dict[int, str]) -> None:
    """Clear the group's destination files so the engine's save overwrites them.

    The main window confirms the overwrites before the rip starts, and the engine refuses
    to save over an existing output, so this clears each group's destinations.
    """
    for name in names.values():
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass


def _rip_groups(request: RipRequest) -> List[Tuple[str, List[int]]]:
    """The rip's titles grouped by destination folder, the output folder itself first.

    The engine saves one job per folder and rejects path separators in filenames, so a library
    folder or an extra's subfolder means one job per destination rather than one job overall.
    """
    folders = request.title_folders or {}
    groups: Dict[str, List[int]] = {}
    for number in request.title_numbers:
        groups.setdefault(folders.get(number, ""), []).append(number)
    return [(rel, sorted(numbers)) for rel, numbers in sorted(groups.items())]

