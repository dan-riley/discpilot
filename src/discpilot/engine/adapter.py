"""Translate the public guiserver API into app-owned values."""

import shutil
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Protocol, Set, Tuple

from discpilot.discinfo import parse_duration_seconds, parse_size_bytes


ATTR_TYPE = 1
ATTR_NAME = 2
ATTR_CODEC_SHORT = 6
ATTR_LANGUAGE = 4
ATTR_TREE_INFO = 30
# apdefs.h: 11 is ap_iaDiskSizeBytes (exact bytes; preferred over the human-readable size),
# 26 is ap_iaSegmentsMap, which TheDiscDB pairs titles on together with the source file.
ATTR_DISK_SIZE_BYTES = 11
ATTR_SEGMENTS_MAP = 26
# apdefs.h AP_ItemAttributeId: 49 is ap_iaComment, a name the disc's own tooling authors for a
# title; FPL_MainFeature marks the main feature. Empty when the disc authors none.
ATTR_COMMENT = 49
# The comment marking the main feature — a family, suffixed per edition ("FPL_MainFeature_EXT").
# That title keeps the disc's name; every other comment becomes the title's working name until
# catalog matching overwrites it. A marker is no title: searching one finds no page.
MAIN_FEATURE_COMMENT = "FPL_MainFeature"
# apdefs.h AP_ItemAttributeId: 22 is ap_iaStreamFlags, a bitmask whose
# AP_AVStreamFlag_* values the stock GUI uses to nest and annotate tracks.
ATTR_STREAM_FLAGS = 22
# Details the stock GUI shows in its track info pane (viteminfo.cpp
# AppendCommonAttributes); we surface the same ones for our info panel.
ATTR_CODEC_ID = 5
ATTR_CODEC_LONG = 7
ATTR_BITRATE = 13
ATTR_AUDIO_CHANNELS = 14
ATTR_AUDIO_SAMPLE_RATE = 17
ATTR_AUDIO_SAMPLE_SIZE = 18
ATTR_VIDEO_SIZE = 19
ATTR_VIDEO_ASPECT_RATIO = 20
ATTR_VIDEO_FRAME_RATE = 21
ATTR_MKV_FLAGS_TEXT = 39
ATTR_AUDIO_CHANNEL_LAYOUT = 40
ATTR_OUTPUT_CONVERSION = 42

# (attribute, label) pairs in the order the stock info pane shows them.
# Empty values are skipped by the info panel.
TRACK_DETAIL_ATTRIBUTES = (
    (ATTR_TYPE, "Type"),
    (ATTR_STREAM_FLAGS, "Flags"),
    (ATTR_NAME, "Name"),
    (ATTR_LANGUAGE, "Language"),
    (ATTR_CODEC_LONG, "Codec"),
    (ATTR_AUDIO_CHANNELS, "Channels"),
    (ATTR_AUDIO_CHANNEL_LAYOUT, "Channel layout"),
    (ATTR_AUDIO_SAMPLE_RATE, "Sample rate"),
    (ATTR_AUDIO_SAMPLE_SIZE, "Sample size"),
    (ATTR_BITRATE, "Bitrate"),
    (ATTR_VIDEO_SIZE, "Resolution"),
    (ATTR_VIDEO_ASPECT_RATIO, "Aspect ratio"),
    (ATTR_VIDEO_FRAME_RATE, "Frame rate"),
    (ATTR_MKV_FLAGS_TEXT, "MKV flags"),
    (ATTR_OUTPUT_CONVERSION, "Conversion"),
)

# apdefs.h AP_AVStreamFlag_* values used for the track tree.
FLAG_CORE_AUDIO = 256
FLAG_SECONDARY_AUDIO = 512
FLAG_HAS_CORE_AUDIO = 1024
FLAG_DERIVED_STREAM = 2048
FLAG_FORCED_SUBTITLES = 4096
FLAG_PROFILE_SECONDARY_STREAM = 16384
# The commentary flags, for the facts model (discinfo.TrackFacts); the stock GUI shows
# these in its info pane, not as tree annotations, so they join the info pane's Flags row
# (COMMENTARY_FLAGS, ahead of the stock-GUI words) and stay out of FLAG_LABELS.
FLAG_DIRECTORS_COMMENTS = 1
FLAG_ALTERNATE_DIRECTORS_COMMENTS = 2

# Flag annotations the stock GUI shows for a track (viteminfo.cpp); we use the
# same words so the UI matches what users see in MakeMKV.
FLAG_LABELS = (
    (FLAG_CORE_AUDIO, "Core audio"),
    (FLAG_SECONDARY_AUDIO, "Secondary audio"),
    (FLAG_FORCED_SUBTITLES, "Forced"),
)

# The commentary flags' words for the info pane's Flags row. The stock GUI's own strings live in
# its compiled translation table; these say what the flags mean in DiscPilot's terms.
COMMENTARY_FLAGS = (
    (FLAG_DIRECTORS_COMMENTS, "Commentary"),
    (FLAG_ALTERNATE_DIRECTORS_COMMENTS, "Alternate commentary"),
)


def track_label(codec: str, language: str) -> str:
    """Describe a track the way the engine's TreeInfo does, minus the Name.

    The engine composes TreeInfo as "<codec short> <Name> <language>" (for
    example "DTS-HD MA DTS-HD MA 7.1 English"), which duplicates the track's
    Name column in the UI. This keeps the same shape but leaves the Name slot
    empty, so the label reads "DTS-HD MA English" instead.
    """
    parts = [part for part in (codec, language) if part]
    return " ".join(parts)


def track_type(kind: str, flags: int) -> str:
    """The track's Type cell: its kind plus any stock-GUI flag annotations."""
    notes = [label for bit, label in FLAG_LABELS if flags & bit]
    if not kind:
        return ", ".join(notes)
    if not notes:
        return kind
    return "{} ({})".format(kind, ", ".join(notes))


def title_display_name(engine_name: str, comment: str) -> str:
    """The title's working name: the comment the disc authors for it, except for the main
    feature, which keeps the disc's own name. Catalog matching overwrites these later; until
    then a comment beats a name that is just the disc label repeated. The main feature's marker
    is a family — every variant of it is the marker, no title — so the playlist's own name
    stands for all of them."""
    if not comment or comment.startswith(MAIN_FEATURE_COMMENT):
        return engine_name
    return comment


def filename_from_title_name(name: str) -> str:
    """Create a filesystem-safe MKV filename while preserving the metadata name."""
    invalid = '<>:"/\\|?*'
    stem = "".join(
        "-" if char in invalid or ord(char) < 32 else char for char in name
    ).strip(" .")
    if not stem:
        raise ValueError("the title name does not produce a valid output filename")
    return stem if stem.lower().endswith(".mkv") else stem + ".mkv"


@dataclass(frozen=True)
class ScannedTrack:
    number: int
    kind: str
    name: str
    selected: bool
    tree_info: str
    label: str
    type: str
    stream_flags: int
    # Index into the title's track list of the track this one nests under,
    # or None for a top-level track. Derived streams (a DTS core inside a
    # DTS-HD track) nest under their parent like the stock GUI does.
    parent: Optional[int] = None
    # (label, value) pairs for the info panel, in stock-GUI order; the UI skips empty values.
    details: Tuple[Tuple[str, str], ...] = ()
    # Structured counterparts of the detail rows, for the naming pipeline's facts model;
    # `details` keeps the engine's own strings for diagnostics.
    language: str = ""
    codec: str = ""
    channels: Optional[int] = None
    # The engine's channel-layout word ("5.1(side)", "stereo") — the same string the details pane
    # shows; naming reads it for the track's layout part.
    channel_layout: str = ""
    commentary: bool = False
    # The CoreAudio/DerivedStream bits: this track is the core or derived copy of another one (a
    # DTS core inside a DTS-HD track), so it belongs to its parent, never stands on its own.
    derived: bool = False
    # The MKV flag names the engine reports for the track ("default", "forced"). A rip writes
    # reviewed values back through the rip plan's track_flags map, replacing the whole set.
    mkv_flags: FrozenSet[str] = frozenset()
    # Video-track only, like the facts they feed (discinfo.VideoFacts).
    resolution: str = ""
    aspect_ratio: str = ""
    frame_rate: str = ""


@dataclass(frozen=True)
class ScannedTitle:
    number: int
    name: str
    duration: str
    size: str
    chapters: str
    source: str
    output_name: str
    selected: bool
    tracks: List[ScannedTrack]
    tree_info: str
    # Parsed numerics alongside the engine's display strings, which stay for
    # diagnostics; matching and hashing use these. None means the engine
    # reported nothing parseable, not zero.
    duration_seconds: Optional[int] = None
    size_bytes: Optional[int] = None
    chapter_count: Optional[int] = None
    # ap_iaSegmentsMap verbatim, carried even when sparsely populated:
    # TheDiscDB pairs titles on the source file and the segment map.
    segment_map: str = ""
    # ap_iaComment verbatim ("" when the disc authors none), for the details pane;
    # `name` is the working name derived from it via title_display_name.
    comment: str = ""


# The engine's rip-progress layout rows (cmd 197 names). The UI folds them into compact lines:
# the source/output file pair and the source/output size pair under the current bar, the source
# disc and the output-disk free space under the total bar, and the read rate on the status line.
PROGRESS_ROW_SOURCE = 5026
PROGRESS_ROW_SOURCE_FILE = 5027
PROGRESS_ROW_SOURCE_SIZE = 5028
PROGRESS_ROW_READ_RATE = 5029
PROGRESS_ROW_OUTPUT_FILE = 5030
PROGRESS_ROW_OUTPUT_SIZE = 5031
# This row's value is the output folder rather than a readable value: the stock GUI computes the
# folder's free space client-side, and we format it the same way.
PROGRESS_ROW_FREE_SPACE = 5033


@dataclass(frozen=True)
class EngineProgress:
    current: int
    total: int
    maximum: int
    current_name: str
    total_name: str
    # The engine's layout info rows as (name code, label, value); no_time marks a layout
    # whose stage says nothing about time, so the stock GUI stops its elapsed/ETA labels.
    info: Tuple[Tuple[int, str, str], ...] = ()
    no_time: bool = False


@dataclass(frozen=True)
class DiscDrive:
    """One drive reported by the engine during a drive scan."""

    number: int
    description: str
    has_disc: bool
    # The volume label the engine reported for the disc, "" when it reported none
    # (an empty drive, or a disc without a label).
    label: str = ""


class _EngineTitle(Protocol):
    number: int
    name: str
    duration: str
    size: str
    chapters: str
    source_file: str
    output_name: str
    selected: bool
    tracks: Dict[int, "_EngineTrack"]

    def info(self, attribute: int) -> str: ...


class _EngineTrack(Protocol):
    selected: bool
    name: str
    # The MKV flag names the track carries ("default", "forced"); assignable as a whole set.
    mkv_flags: Set[str]

    def info(self, attribute: int) -> str: ...


@dataclass(frozen=True)
class _SessionDrive:
    """One drive as reported by the engine session's list_drives()."""

    number: int
    description: str
    state: int
    has_disc: bool
    disk_type: Optional[int]
    label: str


class _EngineSession(Protocol):
    # What the engine's last drive event reported per drive index — name, label, device and
    # disk_type, each empty/None when the event carried none. Fresh for the disc just opened.
    drive_info: Dict[int, Dict[str, Any]]

    def list_drives(self) -> List[_SessionDrive]: ...

    def open(self, source: str, min_length: Optional[int] = None) -> Dict[int, _EngineTitle]: ...

    def rip(
        self,
        title_numbers: List[int],
        output_folder: str,
        names: Optional[Dict[int, str]] = None,
        titles: Optional[Dict[int, str]] = None,
        track_selections: Optional[Dict[Tuple[int, int], bool]] = None,
        track_names: Optional[Dict[Tuple[int, int], str]] = None,
        track_flags: Optional[Dict[Tuple[int, int], FrozenSet[str]]] = None,
    ) -> List[str]: ...

    def cancel(self) -> None: ...

    def close(self) -> None: ...


class _EngineMessage(Protocol):
    code: int
    text: str


class _EngineProgress(Protocol):
    current: int
    total: int
    maximum: int
    current_name: str
    total_name: str
    info: Tuple[Tuple[int, str, str], ...]
    no_time: bool


SessionFactory = Callable[..., _EngineSession]


def _stream_flags(track: "_EngineTrack") -> int:
    """The engine's ap_iaStreamFlags bitmask for a track, as an integer."""
    raw = track.info(ATTR_STREAM_FLAGS)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _count(text: str) -> Optional[int]:
    """A numeric engine field (chapters, audio channels) as an int; None if not one."""
    try:
        return int(text.strip())
    except (TypeError, ValueError):
        return None


def _size_bytes(title: "_EngineTitle") -> Optional[int]:
    """Exact bytes from ap_iaDiskSizeBytes when the engine reports them, else the
    parsed human-readable size string. None only when neither yields a number."""
    exact = _count(title.info(ATTR_DISK_SIZE_BYTES))
    if exact is not None:
        return exact
    return parse_size_bytes(title.size)


def _track_details(track: "_EngineTrack", flags: int) -> Tuple[Tuple[str, str], ...]:
    """The (label, value) pairs for the info panel, in stock-GUI order.

    The flags row uses the same annotation words as the Type column so the
    panel and the tree agree. Empty values are dropped by the UI.
    """
    details: List[Tuple[str, str]] = []
    for attribute, label in TRACK_DETAIL_ATTRIBUTES:
        if attribute == ATTR_STREAM_FLAGS:
            value = ", ".join(
                text for bit, text in COMMENTARY_FLAGS + FLAG_LABELS if flags & bit
            )
        else:
            value = track.info(attribute)
        if value:
            details.append((label, value))
    return tuple(details)


def _scanned_tracks(tracks: Dict[int, "_EngineTrack"]) -> List[ScannedTrack]:
    """Normalize engine tracks, nesting derived streams under their parent.

    This mirrors the stock GUI (makemkv-oss uisync.cpp): a track carrying
    AP_AVStreamFlag_DerivedStream (a DTS core embedded in a DTS-HD track, for
    example) becomes a child of the previous track that has core audio, and a
    ProfileSecondaryStream nests under the previous track as well. Other
    tracks are top-level.
    """
    result: List[ScannedTrack] = []
    parent_index: Optional[int] = None
    for number, track in tracks.items():
        flags = _stream_flags(track)
        kind = track.info(ATTR_TYPE)
        parent: Optional[int] = None
        if flags & (FLAG_DERIVED_STREAM | FLAG_PROFILE_SECONDARY_STREAM):
            parent = parent_index
        result.append(
            ScannedTrack(
                number=number,
                kind=kind,
                name=track.name,
                selected=track.selected,
                tree_info=track.info(ATTR_TREE_INFO),
                label=track_label(track.info(ATTR_CODEC_SHORT), track.info(ATTR_LANGUAGE)),
                type=track_type(kind, flags),
                stream_flags=flags,
                parent=parent,
                details=_track_details(track, flags),
                language=track.info(ATTR_LANGUAGE),
                codec=track.info(ATTR_CODEC_SHORT),
                channels=_count(track.info(ATTR_AUDIO_CHANNELS)),
                channel_layout=track.info(ATTR_AUDIO_CHANNEL_LAYOUT),
                commentary=bool(flags & (FLAG_DIRECTORS_COMMENTS | FLAG_ALTERNATE_DIRECTORS_COMMENTS)),
                derived=bool(flags & (FLAG_CORE_AUDIO | FLAG_DERIVED_STREAM)),
                mkv_flags=frozenset(track.mkv_flags),
                resolution=track.info(ATTR_VIDEO_SIZE),
                aspect_ratio=track.info(ATTR_VIDEO_ASPECT_RATIO),
                frame_rate=track.info(ATTR_VIDEO_FRAME_RATE),
            )
        )
        if not (flags & FLAG_DERIVED_STREAM):
            # The stock GUI only re-parents derived streams; a profile
            # secondary stream does not become a parent of later tracks.
            parent_index = len(result) - 1
    return result


def _format_free_space(folder: str) -> str:
    """The stock GUI's FormatDiskFreeSpace: K below 2 MB, M below 20 GB, G above;
    the decimal digit comes from the eight bits below the printed one."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return ""
    if not free:
        return ""
    size = free >> 2
    if size < 2 * 1024 * 256:
        unit = "K"
    else:
        size >>= 10
        unit = "M"
        if size > 20 * 1024 * 256:
            size >>= 10
            unit = "G"
    return "%d.%d %s" % (size >> 8, ((size & 0xFF) * 10) >> 8, unit)


def _progress_row(row: Tuple[int, str, str]) -> Tuple[int, str, str]:
    code, label, value = row
    if code == PROGRESS_ROW_FREE_SPACE and value:
        value = _format_free_space(value)
    return code, label, value


class EngineAdapter:
    """Owns the engine session and keeps its item handles out of the UI."""

    def __init__(
        self,
        on_message: Callable[[str], None],
        on_progress: Callable[[EngineProgress], None],
        session_factory: Optional[SessionFactory] = None,
    ) -> None:
        if session_factory is None:
            from makemkvcon_guiserver import Session

            session_factory = Session
        self._session_factory: SessionFactory = session_factory
        self._on_message = on_message
        self._on_progress = on_progress
        self._session: Optional[_EngineSession] = None

    def list_drives(self) -> List[DiscDrive]:
        """Scan the engine for available drives, reporting which hold a disc."""
        if self._session is None:
            self._session = self._session_factory(
                on_message=self._engine_message,
                on_progress=self._engine_progress,
            )
        drives = []
        for drive in self._session.list_drives():
            drives.append(
                DiscDrive(
                    number=drive.number,
                    description=drive.description or "Drive {}".format(drive.number),
                    has_disc=bool(drive.has_disc),
                    label=drive.label or "",
                )
            )
        return drives

    def scan(self, source: str, min_title_length: Optional[int] = None) -> Tuple[List[ScannedTitle], str]:
        """Scan `source`, returning its titles and the volume label the engine reported for the
        disc it opened ("" for file sources, or when the engine reported none)."""
        self.close()
        self._session = self._session_factory(
            on_message=self._engine_message,
            on_progress=self._engine_progress,
        )
        try:
            # The minimum title length is the one setting DiscPilot sends to the engine; the
            # track selection it makes itself once the scan lands (track_selection.py).
            titles = self._session.open(source, min_length=min_title_length)
            disc_label = self._scanned_disc_label(source)
            scanned = [
                ScannedTitle(
                    number=title.number,
                    name=title_display_name(title.name, title.info(ATTR_COMMENT)),
                    duration=title.duration,
                    size=title.size,
                    chapters=title.chapters,
                    source=title.source_file,
                    output_name=title.output_name,
                    selected=title.selected,
                    tree_info=title.info(ATTR_TREE_INFO),
                    tracks=_scanned_tracks(title.tracks),
                    duration_seconds=parse_duration_seconds(title.duration),
                    size_bytes=_size_bytes(title),
                    chapter_count=_count(title.chapters),
                    segment_map=title.info(ATTR_SEGMENTS_MAP),
                    comment=title.info(ATTR_COMMENT),
                )
                for title in titles.values()
            ]
            return scanned, disc_label
        except Exception:
            self.close()
            raise

    def _scanned_disc_label(self, source: str) -> str:
        """The volume label for the disc `source` names, read from the session that just opened it:
        its drive report describes the disc actually loaded, so it is never a previous scan's
        label — a cached drive list can be."""
        if self._session is None:
            return ""
        kind, _, rest = source.partition(":")
        if kind != "disc" or not rest.isdigit():
            return ""
        info = self._session.drive_info.get(int(rest)) or {}
        return str(info.get("label") or "")

    def rip(
        self,
        title_numbers: List[int],
        output_folder: str,
        track_selections: Optional[Dict[Tuple[int, int], bool]] = None,
        title_names: Optional[Dict[int, str]] = None,
        track_names: Optional[Dict[Tuple[int, int], str]] = None,
        output_names: Optional[Dict[int, str]] = None,
        track_flags: Optional[Dict[Tuple[int, int], FrozenSet[str]]] = None,
    ) -> List[str]:
        if self._session is None:
            raise RuntimeError("scan a source before starting a rip")
        return self._session.rip(
            title_numbers,
            output_folder,
            names=output_names or {},
            titles=title_names or {},
            track_selections=track_selections or {},
            track_names=track_names or {},
            track_flags=track_flags or {},
        )

    def cancel(self) -> None:
        if self._session is not None:
            self._session.cancel()

    def close(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            session.close()

    def _engine_message(self, message: _EngineMessage) -> None:
        if message.text.strip():
            self._on_message(message.text)

    def _engine_progress(self, progress: _EngineProgress) -> None:
        self._on_progress(
            EngineProgress(
                current=progress.current,
                total=progress.total,
                maximum=progress.maximum,
                current_name=progress.current_name,
                total_name=progress.total_name,
                info=tuple(_progress_row(row) for row in progress.info),
                no_time=progress.no_time,
            )
        )
