"""Turn the engine's formatted strings into values that can be compared.

MakeMKV reports several title facts as display strings rather than numbers: duration arrives as "0:50:25" and
size as "11.9 GB". Matching a disc against a catalog needs exact numbers, so this module parses them, and
it holds the facts model (DiscFacts/TitleFacts/TrackFacts) that the parsed values feed into, plus the
film-title derivation and tail-drop fallback both catalog clients search by.

Nothing here imports the engine or Qt at runtime: the parsing helpers are plain functions over strings, and
the facts builder only reads the app's own scan models (engine/adapter.py), so everything stays testable
without a disc or a session.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, List, Optional, Sequence, Tuple

if TYPE_CHECKING:
    from .engine.adapter import ScannedTitle, ScannedTrack

# MakeMKV reports durations as H:MM:SS. Longer playlists can exceed a day, and other tools write that as D.H:MM:SS
# (the dot separates the day count from the hours) or D:H:MM:SS, so accept those shapes too rather than assuming one.
_DAYS_DOT_RE = re.compile(r"^(\d+)[.,](\d+):(\d+):(\d+)$")
_DAYS_COLON_RE = re.compile(r"^(\d+):(\d+):(\d+):(\d+)$")
_CLOCK_RE = re.compile(r"^(\d+):(\d+):(\d+)$")
_MINUTES_RE = re.compile(r"^(\d+):(\d+)$")

# "11.9 GB", "500 MB", "12345". The IEC spellings (KiB, MiB, ...) are binary; the short ones are decimal, which is
# how MakeMKV reports disc sizes.
_SIZE_RE = re.compile(r"^\s*([\d.,]+)\s*([KMGT]?I?B?)\s*$", re.IGNORECASE)
_SIZE_UNITS = {
    "": 1,
    "B": 1,
    "KB": 1000,
    "MB": 1000 ** 2,
    "GB": 1000 ** 3,
    "TB": 1000 ** 4,
    "KIB": 1024,
    "MIB": 1024 ** 2,
    "GIB": 1024 ** 3,
    "TIB": 1024 ** 4,
}

# Disc volume labels use these as separators between words and a disc number.
_LABEL_SEPARATORS = re.compile(r"[_\-.]+")
# A word that introduces a disc/volume number, e.g. "DISC 2", "VOL 3", "DVD 1". Season markers are deliberately
# absent: they identify *which* season a disc belongs to, so stripping them would merge discs from different seasons.
_DISC_WORD_RE = re.compile(r"\b(?:D|DISC|DISKS?|DVD|V|VOL|VOLUMES?|CD)\s?\d{1,2}\b", re.IGNORECASE)
_TRAILING_NUMBER_RE = re.compile(r"\s\d{1,2}$")


def parse_duration_seconds(text: Optional[str]) -> Optional[int]:
    """Seconds from a MakeMKV duration string, or None if it is not one.

    Accepts M:SS, H:MM:SS, D.H:MM:SS and D:H:MM:SS. Returns None for blank or unparseable input rather than
    raising, because a title with an unreadable duration is a real case; the caller should treat it as unknown
    instead of guessing zero.
    """
    if not text:
        return None
    raw = text.strip()
    match = (
        _DAYS_DOT_RE.match(raw)
        or _DAYS_COLON_RE.match(raw)
        or _CLOCK_RE.match(raw)
        or _MINUTES_RE.match(raw)
    )
    if match is None:
        return None
    groups = [int(part) for part in match.groups()]
    if len(groups) == 4:
        days, hours, minutes, seconds = groups
    elif len(groups) == 3:
        days, hours, minutes, seconds = 0, *groups
    else:
        days, hours, minutes, seconds = 0, 0, *groups
    if minutes > 59 or seconds > 59:
        return None
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def parse_size_bytes(text: Optional[str]) -> Optional[int]:
    """Bytes from a MakeMKV size string, or None if it is not one.

    Only a fallback: the engine reports exact bytes through a separate attribute, and that is the value matching
    should use. This handles the human-readable form for display and for engines that omit the numeric one.
    """
    if not text:
        return None
    match = _SIZE_RE.match(text.strip())
    if not match:
        return None
    number, unit = match.group(1), match.group(2).upper()
    if unit not in _SIZE_UNITS:
        return None
    # "11.9" and "1,234" both mean a decimal point/space-separated magnitude.
    cleaned = number.replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")
    else:
        cleaned = cleaned.replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return int(value * _SIZE_UNITS[unit])


def label_key(label: Optional[str], keep_number: bool = False) -> str:
    """Normalize a disc volume label so discs of one set group together.

    "TEST_SHOW_G1_S2_D7" becomes "TEST SHOW G1 S2": separators collapse to spaces, and any disc/volume/season
    marker drops out so disc 2 and disc 3 of a set compare equal.

    A *trailing bare* number is also dropped unless keep_number is set, because on a film it is usually part of the
    title rather than a disc number. "TEST_MOVIE_2" must not be treated as disc 2 of "TEST_MOVIE", so
    callers matching a film pass keep_number.
    """
    if not label:
        return ""
    upper = _LABEL_SEPARATORS.sub(" ", label.upper()).strip()
    upper = _DISC_WORD_RE.sub(" ", upper)
    if not keep_number:
        upper = _TRAILING_NUMBER_RE.sub("", upper)
    return re.sub(r"\s+", " ", upper).strip()


# -- the facts model ------------------------------------------------------------
# The comparable shape of one scan, per docs/naming-integration.md. The engine's own values stay on the
# adapter's ScannedTitle/ScannedTrack for diagnostics; these are the normalized side that matching,
# classification, and naming consume.


@dataclass(frozen=True)
class TrackFacts:
    """One track, in comparable form."""

    number: int
    kind: str
    # The engine's track Name cell; commentary tracks are often identifiable by it alone.
    name: str = ""
    language: str = ""
    codec: str = ""
    # Channel count for audio tracks; None when the engine reported nothing parseable.
    channels: Optional[int] = None
    # The engine's channel-layout word for the track ("5.1(side)", "stereo", "7.1"); empty when it
    # reported nothing. Naming strips the parenthetical modifiers.
    channel_layout: str = ""
    # The DirectorsComments/AlternateDirectorsComments stream flags; the engine reports these per track.
    commentary: bool = False
    # The track is the core or derived copy of another one (a DTS core inside a DTS-HD track):
    # it belongs to its parent and never stands on its own.
    derived: bool = False


@dataclass(frozen=True)
class VideoFacts:
    """The title's video track. An empty string means the engine reported nothing for that field."""

    codec: str = ""
    resolution: str = ""
    aspect_ratio: str = ""
    frame_rate: str = ""


@dataclass(frozen=True)
class TitleFacts:
    """One title of one scan.

    scan_local_key is this scan's identity for the title ("scan_id:title number"); the bare MakeMKV number is
    never a durable identity because numbering changes across scans and source types. duration_seconds,
    size_bytes and chapter_count are None when the engine reported nothing parseable — unknown, not zero.

    source_file is ap_iaSourceFileName: the playlist name for disc sources. segment_map travels with it
    even when sparsely populated, because TheDiscDB pairs titles on exactly these two fields,
    and they are the difference between exact identity and runtime guessing.
    """

    scan_local_key: str
    make_mkv_number: int
    original_name: str
    duration_seconds: Optional[int]
    size_bytes: Optional[int]
    chapter_count: Optional[int]
    source_file: str
    segment_map: str
    video: Optional[VideoFacts]
    audio_tracks: Tuple[TrackFacts, ...]
    subtitle_tracks: Tuple[TrackFacts, ...]


@dataclass(frozen=True)
class DiscFacts:
    """One scan, normalized: what matching and classification start from.

    scan_id is the caller's per-scan identity; together with the title number it forms the scan-local key
    (docs/architecture.md). disc_label and disc_type describe the disc for disc sources and stay empty
    otherwise or when the engine did not report them.
    """

    scan_id: str
    source_kind: str
    disc_label: str
    disc_type: str
    titles: Tuple[TitleFacts, ...]


def _track_facts(track: "ScannedTrack") -> TrackFacts:
    return TrackFacts(
        number=track.number,
        kind=track.kind,
        name=track.name,
        language=track.language,
        codec=track.codec,
        channels=track.channels,
        channel_layout=track.channel_layout,
        commentary=track.commentary,
        derived=track.derived,
    )


def title_facts(title: "ScannedTitle", scan_id: str) -> TitleFacts:
    """Normalize one scanned title into the facts the pipeline consumes.

    The numerics are already parsed on ScannedTitle; this reshapes them and splits the tracks by kind.
    The engine reports "Video"/"Audio"/"Subtitles" ("Subtitle" is accepted as an alias); a track of any
    other kind is left out of the facts, though it remains on ScannedTitle.tracks.
    """
    video: Optional[VideoFacts] = None
    audio: List[TrackFacts] = []
    subtitles: List[TrackFacts] = []
    for track in title.tracks:
        kind = track.kind.strip().casefold()
        if kind == "video":
            if video is None:
                video = VideoFacts(
                    codec=track.codec,
                    resolution=track.resolution,
                    aspect_ratio=track.aspect_ratio,
                    frame_rate=track.frame_rate,
                )
        elif kind == "audio":
            audio.append(_track_facts(track))
        elif kind.startswith("subtitle"):
            subtitles.append(_track_facts(track))
    return TitleFacts(
        scan_local_key="{}:{}".format(scan_id, title.number),
        make_mkv_number=title.number,
        original_name=title.name,
        duration_seconds=title.duration_seconds,
        size_bytes=title.size_bytes,
        chapter_count=title.chapter_count,
        source_file=title.source,
        segment_map=title.segment_map,
        video=video,
        audio_tracks=tuple(audio),
        subtitle_tracks=tuple(subtitles),
    )


def disc_facts(
    scan_id: str,
    source_kind: str,
    titles: Sequence["ScannedTitle"],
    disc_label: str = "",
    disc_type: str = "",
) -> DiscFacts:
    """Normalize a whole scan.

    scan_id is the caller's per-scan identity (a uuid, say); source_kind is the kind of the source string
    ("disc", "iso", "file", "dev"). disc_label and disc_type come from the drive report for the disc that
    is loaded, and stay empty for file sources.
    """
    return DiscFacts(
        scan_id=scan_id,
        source_kind=source_kind,
        disc_label=disc_label,
        disc_type=disc_type,
        titles=tuple(title_facts(title, scan_id) for title in titles),
    )


# -- from disc facts to search queries ---------------------------------------------------------
# Both catalog clients search by a film title derived from the scan — DVDCompare's page search and
# TheDiscDB's title search share the derivation and the tail-drop fallback — and this module is the
# layer below both of them.


# A search remainder made only of these words is no query: it would spend a request on whatever
# the catalog answers to an article ("The" off "The Dark Knight").
_ARTICLES = frozenset({"the", "a", "an"})

# A query carries letters, digits, spaces, and apostrophe-class characters: catalogs match
# titles on their words, and punctuation in the query breaks the match — no page answers to
# "TEST MOVIE:" and TheDiscDB's contains never matches an item whose title stops at "Test Movie".
# An apostrophe is part of a title's spelling and stays inside its word, folded to the ASCII
# form — dropping it invents a word no title carries and both catalogs answer nothing for it,
# and DVDCompare answers nothing for the typographic glyph either; the decorative double quote drops out;
# every other punctuation run and the underscore
# becomes one space, so "Test Movie: Special Edition" searches as clean words. Unicode letters survive —
# a foreign title keeps its accents.
# The apostrophe-class characters, spelled by code point since the glyphs are near-indistinguishable:
# the ASCII and typographic apostrophes and quotes, the acute accent, and the backtick.
_APOSTROPHE_CHARS = "\u0027\u2018\u2019\u02bc\u00b4`"
_PUNCT_RUN_RE = re.compile(r"[^\w\s" + _APOSTROPHE_CHARS + "]+")


def _clean_query(query: str) -> str:
    """The query as clean words: apostrophe-class glyphs fold to the ASCII apostrophe inside
    their word, the decorative quote drops out, and the underscore and other punctuation runs
    collapse to single spaces."""
    cleaned = query.replace("_", " ").replace('"', "")
    for glyph in _APOSTROPHE_CHARS[1:]:  # the ASCII apostrophe is already the fold target
        cleaned = cleaned.replace(glyph, "'")
    cleaned = _PUNCT_RUN_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def search_attempts(query: str) -> Tuple[str, ...]:
    """The queries to try for `query`, in order: cleaned of punctuation, then with the tail
    dropped one word at a time — down to a single word — so an edition-laden label reaches the
    film's bare title.

    Disc labels carry edition words — "Remastered", "Extended Cut" — that catalog titles often do
    not, and a search carrying them finds nothing at all. The full query is tried first, so a
    listing that does carry the edition still wins; only a miss drops the last word. A remainder
    that is nothing but an article is not searched. An empty query — or one that is nothing but
    punctuation — yields no attempts.
    """
    cleaned = _clean_query(query)
    if not cleaned:
        return ()
    attempts = [cleaned]
    words = cleaned.split()
    while len(words) > 1:
        words = words[:-1]
        attempt = " ".join(words)
        if attempt and not all(word in _ARTICLES for word in attempt.lower().split()):
            attempts.append(attempt)
    return tuple(attempts)


# Authoring scaffolding: a playlist name built from these words names the playlist's job — the main
# feature, a menu, an intro, a loop, a dub — not the film. The engine's listings carry such names
# ("SEG_MainFeature", "FPL_MainFeature_EXT", "TMPL Main Menu") beside titles carrying the film's
# own authored name, and a search for the scaffolding finds no page.
_STRUCTURAL_NAME_WORDS = frozenset({
    "seg", "fpl", "tmpl", "template", "dub", "intro", "loop", "main", "feature", "mainfeature",
    "menu", "disclaimer", "warning", "wrn", "logo", "mpaa", "lang", "resume", "hdr", "sus", "bkg",
})
# A name's words: letter runs, so the underscore separates the words it joins and digits split them.
_NAME_WORD_RE = re.compile(r"[a-z]+")


def _is_structural_name(name: str) -> bool:
    """Whether a playlist name is authoring scaffolding: one of its words is a job the disc's own
    machinery does, not a word of the film's title."""
    return not _STRUCTURAL_NAME_WORDS.isdisjoint(_NAME_WORD_RE.findall(name.casefold()))


def derive_query(disc: DiscFacts) -> str:
    """The film title to search: the longest title's authored name, else the disc's label.

    The playlist name is the disc's authored title — what the engine itself shows as the disc's
    title — while a movie's volume label is often an abbreviation of it, so the name leads and the
    label stands by. A name that is authoring scaffolding ("SEG_MainFeature", "FPL_MainFeature_EXT")
    names the playlist's job, not the film, and is passed over for the longest title that carries
    an authored name: the disc's listings carry the film's name beside its scaffolding. The label
    is normalized so discs of one set search alike; a trailing disc marker drops but a sequel
    number is kept, because "TEST_MOVIE_2" is the film, not disc 2 of another.
    """
    longest = max(
        (
            title for title in disc.titles
            if title.original_name and not _is_structural_name(title.original_name)
        ),
        key=lambda title: title.duration_seconds or 0,
        default=None,
    )
    if longest is not None:
        return longest.original_name
    if disc.disc_label:
        key = label_key(disc.disc_label, keep_number=True)
        if key:
            return key
    return ""
