"""Engine operations run on one dedicated Qt thread, catalog jobs on another.

The engine holds the MakeMKV session and does one disc operation at a time; the catalog — search,
page fetches, TheDiscDB lookups, pairing, classification, naming — never touches the engine. So
the analysis, a re-match and a search run on their own thread and go ahead beside an engine
operation, a rip included: a version pick never waits behind the rip the engine is running.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal, Slot

from discpilot.analysis import DiscAnalysis, analyze_disc
from discpilot.catalog.cache import FileCache, default_cache_dir
from discpilot.catalog.dvdcompare import DvdCompareCatalog
from discpilot.catalog.thediscdb import TheDiscDbMatch
from discpilot.classify import SelectionPreferences
from discpilot.engine.adapter import EngineAdapter, ScannedTitle
from discpilot.matcher import MatchSelection
from discpilot.naming import JELLYFIN, NamingStyle
from discpilot.sheet import ForcedSheet


def _film_cache() -> DvdCompareCatalog:
    """A cache-backed DVDCompare client for the version precompute: its `cached_film` peek says
    which candidate pages the cache already holds, so a precomputed view never fetches."""
    return DvdCompareCatalog(cache=FileCache(default_cache_dir()))


def _forced_sheet() -> ForcedSheet:
    """A cache-backed forced-subtitles sheet: the first analysis of the week fetches it,
    the rest read the cache, exactly like the catalog clients."""
    return ForcedSheet(FileCache(default_cache_dir()))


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
    # MKV flag names to write per (title, track) pair; tracks left out keep the engine's flags
    track_flags: Dict[Tuple[int, int], FrozenSet[str]] = field(default_factory=dict)


class EngineWorker(QObject):
    """The engine's half of the work: drive listing, scanning and ripping — the operations that
    hold the MakeMKV session, one at a time."""

    drives_listed = Signal(object)
    scan_completed = Signal(object, str)
    rip_completed = Signal(object)
    operation_failed = Signal(str)
    operation_finished = Signal()
    message_received = Signal(str)
    progress_changed = Signal(object)
    shutdown_complete = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._adapter: Optional[EngineAdapter] = None
        # Set from the settings by the window; _apply_settings keeps it current.
        self.min_title_length: Optional[int] = None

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
        """Read the disc's titles. The analysis is not run here: the window hands the titles to
        the catalog worker when they land, and this operation_finished closes the engine's own
        half — the window keeps the operation busy across the handoff until the catalog's ends."""
        try:
            if self._adapter is None:
                self._adapter = EngineAdapter(
                    on_message=self.message_received.emit,
                    on_progress=self.progress_changed.emit,
                )
            titles, disc_label = self._adapter.scan(source, self.min_title_length)
            self.scan_completed.emit(titles, disc_label)
        except Exception as error:
            self.operation_failed.emit(str(error))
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
                            track_flags={
                                key: value for key, value in request.track_flags.items() if key[0] in group
                            },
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


class CatalogWorker(QObject):
    """The catalog's half: the analysis, a re-match, a search, and the wire-free version
    precompute. Never the engine — these run beside an engine operation, a rip included."""

    analysis_completed = Signal(object)
    # A precomputed version's analysis — (MatchSelection, DiscAnalysis) — memoized by the UI so a
    # combo switch to that version is a read. Never rendered on arrival; the screen stays where
    # the user is reading.
    version_ready = Signal(object, object)
    operation_failed = Signal(str)
    operation_finished = Signal()
    message_received = Signal(str)
    analysis_progress = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        # The last scan's source, titles, and the drive's disc label — every pipeline run
        # (the analysis, a re-match, a search, a precomputed version) rebuilds the facts from
        # these, so the label rides along with them.
        self._last_scan: Optional[Tuple[str, List[ScannedTitle], str]] = None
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
        # The selection preferences analyses follow, set from the settings the same way.
        self.preferences: SelectionPreferences = SelectionPreferences()
        # Whether commentary identification runs at all, set from the settings the same way.
        self.rename_commentary: bool = True
        # Whether the forced-subtitles sheet is consulted at all, set from the settings
        # the same way; off by default, so the sheet is never fetched until the user opts in.
        self.use_forced_subs_sheet: bool = False

    def _forced_subs_sheet(self) -> Optional[ForcedSheet]:
        """The forced-subtitles sheet when the setting is on, None when it is off — the
        sheet is then never fetched, cached or consulted at all."""
        return _forced_sheet() if self.use_forced_subs_sheet else None

    @Slot(str, object, str)
    def analyze(self, source: str, titles: List[ScannedTitle], disc_label: str = "") -> None:
        """Run the full naming pipeline over a freshly scanned source and emit the analysis. The
        window calls this with the titles the engine's scan returned and the disc's drive-reported
        label — the scan itself never runs the pipeline. Catalog failures are reported on the
        message log and degrade the analysis to the scan alone: they are not operation failures,
        the scan itself succeeded."""
        self._last_scan = (source, titles, disc_label)
        try:
            analysis = analyze_disc(
                source,
                titles,
                style=self.naming_style,
                preferences=self.preferences,
                rename_commentary=self.rename_commentary,
                disc_label=disc_label,
                sheet=self._forced_subs_sheet(),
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
        else:
            self._precompute_views(source, titles, analysis, disc_label)
        finally:
            self.operation_finished.emit()

    def _precompute_views(
        self, source: str, titles: List[ScannedTitle], analysis: DiscAnalysis, disc_label: str
    ) -> None:
        """Compute the versions a combo switch can show without the wire — the TheDiscDB pairing
        when the scan found one, and every candidate page whose content the cache already holds —
        and emit each as `version_ready`. Switching to them is then a read of the UI's memo.

        The views run quietly: no stage messages, no marquee — the analysis they hang off already
        landed. A view that fails is logged and skipped; its version computes on its first pick
        instead, exactly like one the cache does not hold."""
        match = analysis.match
        candidates = match.candidates if match is not None else ()
        precision = self._last_precision
        try:
            if precision is not None and precision.item.title:
                selection = MatchSelection(thediscdb=True)
                view = analyze_disc(
                    source,
                    titles,
                    style=self.naming_style,
                    preferences=self.preferences,
                    rename_commentary=self.rename_commentary,
                    disc_label=disc_label,
                    selection=selection,
                    query=self._last_query,
                    candidates=candidates,
                    precision=(precision,),
                    sheet=self._forced_subs_sheet(),
                    scan_id=analysis.facts.scan_id,
                )
                self.version_ready.emit(selection, view)
            film_ids = tuple(dict.fromkeys(c.film_id for c in candidates if c.film_id is not None))
            if film_ids:
                cache = _film_cache()
                for film_id in film_ids:
                    if cache.cached_film(film_id) is None:
                        continue
                    selection = MatchSelection(page_id=film_id)
                    view = analyze_disc(
                        source,
                        titles,
                        style=self.naming_style,
                        preferences=self.preferences,
                        rename_commentary=self.rename_commentary,
                        disc_label=disc_label,
                        selection=selection,
                        query=self._last_query,
                        candidates=candidates,
                        precision=(precision,) if precision is not None else (),
                        sheet=self._forced_subs_sheet(),
                        scan_id=analysis.facts.scan_id,
                    )
                    self.version_ready.emit(selection, view)
        except Exception as error:
            self.message_received.emit("precomputing versions failed: {:s}".format(str(error)))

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
        combined re-match re-runs the funnel over the results the last search already returned —
        the query rides from `_last_query` to rank them, never to search again — so a disc that
        derives no query of its own keeps every DVDCompare result a manual search had found.
        """
        if self._last_scan is None or self._last_analysis is None:
            self.operation_failed.emit("scan a source before re-matching it")
            # A refused re-match still ends its operation: the UI waits busy on this one.
            self.operation_finished.emit()
            return
        source, titles, disc_label = self._last_scan
        previous = self._last_analysis
        match = previous.match
        try:
            analysis = analyze_disc(
                source,
                titles,
                style=self.naming_style,
                preferences=self.preferences,
                rename_commentary=self.rename_commentary,
                disc_label=disc_label,
                on_message=self.message_received.emit,
                on_progress=self.analysis_progress.emit,
                selection=selection,
                query=self._last_query,
                candidates=match.candidates if match is not None else (),
                precision=(self._last_precision,) if self._last_precision is not None else (),
                sheet=self._forced_subs_sheet(),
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
        source, titles, disc_label = self._last_scan
        previous = self._last_analysis
        try:
            analysis = analyze_disc(
                source,
                titles,
                style=self.naming_style,
                preferences=self.preferences,
                rename_commentary=self.rename_commentary,
                disc_label=disc_label,
                on_message=self.message_received.emit,
                on_progress=self.analysis_progress.emit,
                query=query.strip() or None,
                # None, not (): with no hit to reuse the lookup runs again, and its title path
                # searches TheDiscDB for what was typed.
                precision=(self._last_precision,) if self._last_precision is not None else None,
                sheet=self._forced_subs_sheet(),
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
        else:
            # A fresh search brings fresh candidates: their wire-free versions precompute the
            # same way a scan's do, under the hit and query the search settled on.
            self._precompute_views(source, titles, analysis, disc_label)
        finally:
            self.operation_finished.emit()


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
