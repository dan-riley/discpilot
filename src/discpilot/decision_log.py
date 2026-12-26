"""The decision log: what the pipeline proposed against what the user finally chose, at rip time.

Widescale testing refines the algorithms by comparing the automatic selections — classification,
recommendation, proposed names, the match — against what the user actually did with them: which
titles were kept or dropped, which names were edited, which page or release the disc was
re-matched on (docs/auto-naming-plan.md's coverage measurement). One JSON record is appended per
rip to `decision-log.jsonl` beside `settings.json`. Nothing is ever sent anywhere and no
credential ever enters a record: the file stays on the user's machine.

A record is written at the rip gate, where the selection is final — the tree's check state is
kept/removed, the Name field holds the final name, and the review session holds how each name
came to stand. Records join to a scan by scan_id; re-ripping the same scan appends another.

The log reads back, too: "Reload rip state" matches a record to the disc on screen — by source
kind, label, and the titles the two scans share, never by the whole title list (the min-length
setting changes how many titles a scan reports) nor scan_id, which is a per-scan UUID — and
restores that rip's selection, names, track names and checks, match resolutions, Movie field, and
output folder.
"""

import importlib.metadata
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from .matcher import MatchCandidate, MatchSelection
from .settings import NAMING_KNOBS

if TYPE_CHECKING:
    from .analysis import DiscAnalysis
    from .catalog.thediscdb import TheDiscDbMatch
    from .classify import TitleAssessment
    from .discinfo import TitleFacts
    from .naming import DiscNaming, NameProposal
    from .review import ReviewSession
    from .settings import AppSettings

# The record's kind and schema version: a record that changes shape bumps the schema.
RECORD = "rip"
SCHEMA = 3

# The settings fields that pin a naming customization: the attribute knobs, plus the extras
# placement, the separator and the grouping toggles, which AppSettings keeps outside NAMING_KNOBS.
_PINNED_FIELDS = NAMING_KNOBS + ("extras_style", "extras_folder", "tag_separator", "group_features", "group_trailers")

LOG_FILENAME = "decision-log.jsonl"


@dataclass(frozen=True)
class RipTrackRow:
    """One track row's rip-time state: the engine's track name against the user's, and the check
    the track stands at. `number` is the engine's track number within its title — stable across
    scans for one disc's title, unlike the title number itself."""

    number: int
    kind: str
    original_name: str
    final_name: str
    kept: bool


@dataclass(frozen=True)
class RipRow:
    """One title's rip-time state: what the tree showed and what the rip carries.

    `filename` and `folder` are the wired output filename and the destination relative to the
    output folder, and None for a title the rip does not carry. `tracks` are the title's track
    rows as the tree stood at the gate.
    """

    number: int
    scan_local_key: Optional[str]
    final_name: str
    kept: bool
    filename: Optional[str] = None
    folder: Optional[str] = None
    tracks: Tuple[RipTrackRow, ...] = ()


def app_version() -> str:
    """The installed package's version, "unknown" when its metadata is not reachable."""
    try:
        return importlib.metadata.version("discpilot")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def build_rip_record(
    rows: Sequence[RipRow],
    *,
    analysis: Optional["DiscAnalysis"] = None,
    naming: Optional["DiscNaming"] = None,
    review: Optional["ReviewSession"] = None,
    pick: Optional[MatchSelection] = None,
    precision: Optional["TheDiscDbMatch"] = None,
    movie_override: Optional[str] = None,
    output_folder: str = "",
    settings: Optional["AppSettings"] = None,
    classification_overrides: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """One rip's decision record: the disc's match, the user's pick, and every title's proposal
    against its final state.

    `naming` is the naming the rows stood under at rip time — the analysis's own proposals, or
    the re-rendered ones after a Movie-field rename or a settings change. `precision` is the
    disc's TheDiscDB hit, which outlives the analyses that ride under a pinned page. `settings`
    supplies the configuration snapshot: the preset plus only the knobs the user pinned.
    `classification_overrides` are the user's corrections over the classifier's verdicts, keyed
    by scan_local_key: the record stands them beside the classifier's own as `final_classification`.
    """
    facts = analysis.facts if analysis is not None else None
    match = analysis.match if analysis is not None else None
    assessments = _by_key(analysis.assessments) if analysis is not None else {}
    proposals = _by_key(naming.proposals) if naming is not None else {}
    titles_by_number = {title.make_mkv_number: title for title in facts.titles} if facts is not None else {}
    return {
        "record": RECORD,
        "schema": SCHEMA,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "app_version": app_version(),
        "scan_id": facts.scan_id if facts is not None else None,
        "source_kind": facts.source_kind if facts is not None else None,
        "disc_label": facts.disc_label if facts is not None else None,
        "output_folder": output_folder,
        "library_folder": naming.folder if naming is not None else "",
        "naming_settings": _naming_settings_dict(settings),
        "pick": _pick_dict(pick),
        "movie_override": movie_override,
        "match": _match_dict(match, precision),
        "titles": [
            _title_dict(row, titles_by_number, assessments, proposals, review, classification_overrides)
            for row in rows
        ],
    }


def log_path_for(settings_path: Path) -> Path:
    """The log file beside the settings file: `data/decision-log.jsonl` in a portable build, the
    platform's config directory otherwise — wherever the user's data already lives."""
    return settings_path.parent / LOG_FILENAME


def append_record(path: Path, record: Dict[str, Any]) -> bool:
    """Append one record as a JSON line; False when the file cannot be written — a logging
    failure is reported by the caller, never raised into the rip."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def read_records(path: Path) -> List[Dict[str, Any]]:
    """Every parseable record in the log, oldest first. A line that does not parse is skipped —
    a log damaged partway still yields everything readable."""
    records: List[Dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return records
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def find_rip_record(
    path: Path,
    *,
    source_kind: Optional[str],
    disc_label: Optional[str],
    titles: Sequence[Tuple[int, str, Optional[int], Optional[int]]],
) -> Optional[Dict[str, Any]]:
    """The most recent record describing the same disc as these facts, or None when the log holds
    none. `titles` carries each title's (make_mkv_number, original_name, duration_seconds,
    size_bytes); the number no longer takes part in identity — MakeMKV renumbers a scan's titles
    when the min-length setting changes which of them the scan reports.

    Identity is the source kind and at least one title shared by content — name, duration, and
    size together. The disc label takes part only when both sides name one — a drive need not
    report a label, and its absence on either side blocks no match. The title lists never have to
    match whole: a scan under a different min-length setting reports a different number of titles
    for the same disc, and the record still matches on the titles the two scans share; the
    restore notes the rest. Name and duration alone are no identity: a combo disc's two layers
    report the same playlists under the same names and runtimes, and only the size tells the 4K
    layer from the Blu-ray — a name-only overlap would match one layer's record to the other. The
    scan_id never matches: it is a per-scan UUID."""
    wanted_kind = source_kind or ""
    wanted_label = disc_label or ""
    wanted = {(name, duration, size) for _, name, duration, size in titles}
    for record in reversed(read_records(path)):
        if record.get("record") != RECORD:
            continue
        if (record.get("source_kind") or "") != wanted_kind:
            continue
        record_label = record.get("disc_label") or ""
        if wanted_label and record_label and wanted_label != record_label:
            continue
        if any((name, duration, size) in wanted for name, duration, size in _record_title_rows(record)):
            return record
    return None


# -- internals -----------------------------------------------------------------------------------


def _record_title_rows(record: Dict[str, Any]) -> List[Tuple[str, Optional[int], Optional[int]]]:
    """A record's title rows as (original_name, duration_seconds, size_bytes), coercing fields of
    the wrong type to absent; a row whose name is not text is dropped."""
    rows: List[Tuple[str, Optional[int], Optional[int]]] = []
    for row in record.get("titles") or []:
        if not isinstance(row, dict):
            continue
        name = row.get("original_name")
        if not isinstance(name, str):
            continue
        duration = row.get("duration_seconds")
        size = row.get("size_bytes")
        rows.append((name, duration if isinstance(duration, int) else None, size if isinstance(size, int) else None))
    return rows


def _by_key(items: Sequence[Any]) -> Dict[str, Any]:
    """Index the analysis's per-title items by their scan_local_key."""
    return {item.scan_local_key: item for item in items}


def _naming_settings_dict(settings: Optional["AppSettings"]) -> Optional[Dict[str, Any]]:
    """The naming configuration behind this record's names: the preset, plus only the knobs the
    user pinned — a None knob follows the preset, so it stays out of the record."""
    if settings is None:
        return None
    pinned = {
        field: getattr(settings, field) for field in _PINNED_FIELDS if getattr(settings, field) is not None
    }
    return {"style": settings.naming_style, **pinned}


def _pick_dict(pick: Optional[MatchSelection]) -> Optional[Dict[str, Any]]:
    """The user's re-match pick, or None when the scan never left the combined default."""
    if pick is None:
        return None
    return {
        "page_id": pick.page_id,
        "release": pick.release,
        "release_year": pick.release_year,
        "disc": pick.disc,
        "thediscdb": pick.thediscdb,
    }


def _match_dict(match: Any, precision: Optional["TheDiscDbMatch"]) -> Optional[Dict[str, Any]]:
    """The disc-level match outcome: which page, release and disc carried, and how many titles
    the match named and paired. None when the catalog could not be reached at all."""
    if match is None:
        return None
    selected = [title_match.selected for title_match in match.title_matches if title_match.selected is not None]
    film = match.film
    return {
        "confidence": match.confidence,
        "query": match.query,
        "page": (
            {"film_id": film.film_id, "title": film.title, "year": film.year} if film is not None else None
        ),
        "release": match.release.name if match.release is not None else None,
        "disc": match.disc.number if match.disc is not None else None,
        "precision": (
            {
                "found_by": precision.found_by,
                "item_title": precision.item.title,
                "item_year": precision.item.year,
                "exact_size_hits": precision.exact_size_hits,
            }
            if precision is not None
            else None
        ),
        "named": sum(1 for candidate in selected if candidate.named),
        "paired": len(selected),
        "titles": len(match.title_matches),
        "evidence": list(match.evidence),
    }


def _candidate_dict(candidate: MatchCandidate) -> Dict[str, Any]:
    """One match candidate as the record carries it: the source, the label, whether the catalog
    named it, and its runtime."""
    return {
        "source": candidate.source,
        "label": candidate.label,
        "named": candidate.named,
        "runtime_seconds": candidate.runtime_seconds,
    }


def _title_dict(
    row: RipRow,
    titles_by_number: Dict[int, "TitleFacts"],
    assessments: Dict[str, "TitleAssessment"],
    proposals: Dict[str, "NameProposal"],
    review: Optional["ReviewSession"],
    classification_overrides: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """One title's proposal against its final state: what the pipeline said and what the rip carries.
    Every choice the user could correct stands twice — the engine's and the user's: `classification`
    against `final_classification`, `match` against `resolved_match`, and each track row's
    `original_name` against its `final_name` and `kept`."""
    title = titles_by_number.get(row.number)
    assessment = assessments.get(row.scan_local_key) if row.scan_local_key is not None else None
    proposal = proposals.get(row.scan_local_key) if row.scan_local_key is not None else None
    decision = (
        review.decision(row.scan_local_key)
        if review is not None and row.scan_local_key is not None
        else None
    )
    selected = assessment.selected_match if assessment is not None else None
    resolved = decision.resolved_match if decision is not None else None
    classification = assessment.classification if assessment is not None else None
    final_classification = (
        classification_overrides.get(row.scan_local_key)
        if classification_overrides and row.scan_local_key is not None
        else None
    ) or classification
    return {
        "number": row.number,
        "original_name": title.original_name if title is not None else None,
        "duration_seconds": title.duration_seconds if title is not None else None,
        "size_bytes": title.size_bytes if title is not None else None,
        "chapters": title.chapter_count if title is not None else None,
        "classification": classification,
        "final_classification": final_classification,
        "recommendation": assessment.selection_recommendation if assessment is not None else None,
        "confidence": assessment.confidence if assessment is not None else None,
        "match": _candidate_dict(selected) if selected is not None else None,
        "evidence": list(assessment.evidence) if assessment is not None else [],
        "proposed_name": proposal.display_name if proposal is not None else None,
        "proposed_stem": proposal.filename_stem if proposal is not None else None,
        "kept": row.kept,
        "name_status": decision.name_status if decision is not None else None,
        "match_status": decision.match_status if decision is not None else None,
        "resolved_match": _candidate_dict(resolved) if resolved is not None else None,
        "final_name": row.final_name,
        "filename": row.filename,
        "folder": row.folder,
        "tracks": [
            {
                "number": track.number,
                "kind": track.kind,
                "original_name": track.original_name,
                "final_name": track.final_name,
                "kept": track.kept,
            }
            for track in row.tracks
        ],
    }
