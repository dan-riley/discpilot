"""The forced-subtitles sheet: fetch, cache, the title lookups, and the Track#
resolution that says which of a disc's tracks a row means.

The sheet is a Google spreadsheet the community maintains: it lists releases whose subtitles
carry forced content and what to do about each. A "Forced" row wants the dedicated/derived forced
track flagged, a "Separate" row wants its dedicated track selected, and a "Hardcoded" row is
burned into the picture and ignored. A row's Track# cell — or, when that carries nothing usable,
its description — says which track the row means; `identify_row_track` resolves that against a
disc's scan, and a row it cannot resolve stays an alert with no track touched. DiscPilot answers
a resolved Forced or Separate row the same way: the track it names is selected for the rip and
carries the forced flag.

The CSV export is the canonical copy: the endpoint the browser's edit view serves corrupts the
data (non-numeric Track# cells arrive empty, some timestamps drop, a stray row merges into the
header), so the fetch reads the export and caches it a week like the other sources.
"""

import csv
import io
import re
import unicodedata
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import httpx

from .catalog.cache import FileCache
from .engine.adapter import ScannedTrack
from .soundtrack import base_language

# The sheet's CSV export; the gid pins the forced-subtitles tab.
SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/1nAMVVnmk3vSaUiuFXcN7D0R69FHIP4tfIkTdThTkXEk"
    "/export?format=csv&gid=139821986"
)
CACHE_NAMESPACE = "forced-sheet"
CACHE_TTL_DAYS = 7.0
_USER_AGENT = "DiscPilot/0.1"
_REQUEST_TIMEOUT_SECONDS = 30.0
# DiscPilot's serialization shape for the rows; a change invalidates the cache.
_CACHE_VERSION = "discpilot-forced-sheet-shape-v1"


class SheetError(Exception):
    """The sheet could not be fetched, or it answered with something that is not the CSV."""


@dataclass(frozen=True)
class SheetRow:
    """One sheet row as it stands — the messy Track# and all. `year` is parsed from the title's
    parenthetical when it carries one, so the lookups can gate a same-titled other-era row."""

    disc_type: str
    region: str
    title: str
    year: Optional[int]
    timestamp: str
    description: str
    classification: str
    track: str
    playlist: str
    imdb: str


def normalize_title(text: str) -> str:
    """A title reduced to the form lookups compare: accents and case folded, the year and any
    bracketed note dropped, punctuation flattened, "the" and the edition words canonical. The
    match rule is exact equality on the result — substring matching false-hits across sequels
    (one film's name inside its sequel's) and across franchises."""
    text = text.replace("&", " and ")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = text.lower()
    text = re.sub(r"\(\d{4}[^)]*\)", " ", text)
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\bthe\b", " ", text)
    text = re.sub(r"\bvol\b", "volume", text)
    text = re.sub(r"\bpt\b", "part", text)
    return " ".join(text.split()).strip()


def parse_rows(text: str) -> Tuple[SheetRow, ...]:
    """The sheet's CSV into rows: the header is skipped, rows too short to carry a classification
    are dropped, and everything else is kept as it stands — a stray or misspelled row is data the
    lookups filter, not something to guess at here."""
    rows: List[SheetRow] = []
    for index, row in enumerate(csv.reader(io.StringIO(text))):
        if index == 0 or len(row) < 6:
            continue
        title = row[2].strip()
        if not title:
            continue
        rows.append(
            SheetRow(
                disc_type=row[0].strip(),
                region=row[1].strip(),
                title=title,
                year=_year_of(title),
                timestamp=row[3].strip(),
                description=" ".join(row[4].split()),
                classification=row[5].strip(),
                track=row[6].strip() if len(row) > 6 else "",
                playlist=row[7].strip() if len(row) > 7 else "",
                imdb=row[8].strip() if len(row) > 8 else "",
            )
        )
    return tuple(rows)


def note_for(rows: Sequence[SheetRow]) -> str:
    """The sheet's note for a matched title before any track is resolved — the analysis's report
    line: what the sheet asks for, how many rows carry it, and the top row's description."""
    if not rows:
        return ""
    note = _sheet_label(rows)
    if rows[0].description:
        note += " — {:s}".format(_truncate(rows[0].description, 140))
    return note


def resolution_note(rows: Sequence[SheetRow], targets: Sequence[Optional[ScannedTrack]]) -> str:
    """The title row's note once the rows have been matched against the disc's tracks: the tracks
    DiscPilot selected and flagged, and — the case the user must catch — the rows the sheet could
    not be matched to a track, which stand for the user to review by hand."""
    if not rows:
        return ""
    resolved: List[ScannedTrack] = []
    seen: Set[int] = set()
    for track in targets:
        if track is not None and track.number not in seen:
            seen.add(track.number)
            resolved.append(track)
    missing = sum(1 for track in targets if track is None)
    parts: List[str] = []
    if resolved:
        parts.append("selected and flagged {:s}".format(_track_list(resolved)))
    if missing:
        review = "review the subtitle tracks manually"
        if resolved:
            parts.append("could not match {:d} of {:d} rows — {:s}".format(missing, len(rows), review))
        else:
            parts.append("no row matched a track — {:s}".format(review))
    note = "{} — {:s}".format(_sheet_label(rows), "; ".join(parts))
    if rows[0].description:
        note += " — {:s}".format(_truncate(rows[0].description, 140))
    return note


def _sheet_label(rows: Sequence[SheetRow]) -> str:
    """What the sheet asks for and how many rows carry it, without the description's words."""
    forced = any("forced" in row.classification.lower() for row in rows)
    separate = any(
        "separate" in row.classification.lower() or "seperate" in row.classification.lower() for row in rows
    )
    if forced and separate:
        label = "Forced and separate"
    elif forced:
        label = "Forced"
    elif separate:
        label = "Separate"
    else:
        label = "Subtitles"
    note = "{} subtitles noted on the forced subs sheet".format(label)
    if len(rows) > 1:
        note += " ({:d} rows)".format(len(rows))
    region = rows[0].region
    if region and region.upper() != "US":
        note += " ({} row)".format(region)
    return note


def _track_list(tracks: Sequence[ScannedTrack]) -> str:
    """The matched tracks the way the tree labels them: "track 4", "tracks 4 and 6"."""
    numbers = [str(track.number + 1) for track in tracks]
    if len(numbers) == 1:
        return "track {:s}".format(numbers[0])
    return "tracks {:s} and {:s}".format(", ".join(numbers[:-1]), numbers[-1])


def identify_row_track(row: SheetRow, tracks: Sequence[ScannedTrack]) -> Optional[ScannedTrack]:
    """The disc track the row points at, or None when the row does not resolve against this disc.

    The Track# cell leads; a description's language ordinal is tried when the cell carries nothing
    usable. A position counts 1-based through the title's whole track list in the engine's order —
    the list the MakeMKV GUI shows — and an ordinal counts that language's subtitle tracks in the
    same order, so both read the disc the way its ripper saw it. A position-identified track must be
    a subtitle track, and when a cell gives both (an "8(6th Eng)" style) they must agree: a disc
    whose tracks do not line up with what the sheet's author saw resolves to nothing and the alert
    stands."""
    hint = _hint_of(row.track, row.region)
    if hint.ordinal is None and hint.position is None:
        match = _ORDINAL_RE.search(row.description)
        if match:
            language = _HINT_LANGUAGES.get(match.group(2).lower())
            if language is not None:
                hint = _TrackHint(ordinal=(int(match.group(1)), language))
    if hint.ordinal is None and hint.position is None:
        return None
    ordered = sorted(tracks, key=lambda track: track.number)
    target: Optional[ScannedTrack] = None
    if hint.ordinal is not None:
        count, language = hint.ordinal
        same_language = [
            track for track in ordered
            if track.kind == "Subtitles" and base_language(track.language).casefold() == language
        ]
        if len(same_language) < count:
            return None
        target = same_language[count - 1]
    if hint.position is not None:
        if len(ordered) < hint.position:
            return None
        candidate = ordered[hint.position - 1]
        if candidate.kind != "Subtitles":
            return None
        if target is not None and target.number != candidate.number:
            return None
        target = candidate
    return target


def fetch_csv() -> str:
    """The sheet's CSV export, following the export host's redirect. Raises SheetError on an
    unreachable sheet or an answer that is not the CSV (Google serves an HTML page for errors)."""
    try:
        response = httpx.get(
            SHEET_URL,
            timeout=_REQUEST_TIMEOUT_SECONDS,
            headers={"User-Agent": _USER_AGENT},
            follow_redirects=True,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code if exc.response is not None else "?"
        raise SheetError("the forced-subtitles sheet returned HTTP {}".format(status)) from exc
    except httpx.RequestError as exc:
        raise SheetError(
            "the forced-subtitles sheet could not be fetched: {}: {}".format(type(exc).__name__, exc)
        ) from exc
    text = response.text
    if text.lstrip()[:1] == "<":
        raise SheetError("the forced-subtitles sheet answered with something that is not the CSV")
    return text


class ForcedSheet:
    """The sheet behind the title-row alerts: rows fetched once and cached a week like the other
    sources, looked up by exact normalized title. `fetch` exists for tests, which inject canned
    CSV; production leaves it None and the export URL is fetched."""

    def __init__(self, cache: Optional[FileCache] = None, fetch: Optional[Callable[[], str]] = None):
        self._cache = cache
        self._fetch = fetch if fetch is not None else fetch_csv
        self._rows: Optional[Tuple[SheetRow, ...]] = None
        self._by_title: Optional[Dict[str, List[SheetRow]]] = None

    def rows(self) -> Tuple[SheetRow, ...]:
        """Every row the sheet carries, from memory, then the cache, then the fetch. Raises
        SheetError when the sheet cannot be reached — the caller degrades, the alerts simply do
        not stand."""
        if self._rows is not None:
            return self._rows
        if self._cache is not None:
            self._cache.ensure_version(CACHE_NAMESPACE, _CACHE_VERSION)
            cached = self._cache.get(CACHE_NAMESPACE, "rows", ttl_days=CACHE_TTL_DAYS)
            parsed = _rows_from_cache(cached)
            if parsed is not None:
                self._rows = parsed
                return self._rows
        self._rows = parse_rows(self._fetch())
        if self._cache is not None:
            self._cache.set(CACHE_NAMESPACE, "rows", {"rows": [asdict(row) for row in self._rows]})
        return self._rows

    def lookup(self, title: str, year: Optional[int] = None) -> Tuple[SheetRow, ...]:
        """The sheet rows a title matches, US first: the exact normalized title only, "Hardcoded"
        rows dropped, and a row whose parenthetical year disagrees with the disc's skipped — a
        same-titled earlier film must not pick up the later row's note. A None year skips the
        gate: with the disc's work unknown the alert stands rather than stays silent."""
        key = normalize_title(title)
        if not key:
            return ()
        if self._by_title is None:
            self._by_title = {}
            for row in self.rows():
                self._by_title.setdefault(normalize_title(row.title), []).append(row)
        matches = [row for row in self._by_title.get(key, ()) if _actionable(row.classification)]
        if year is not None:
            matches = [row for row in matches if row.year is None or row.year == year]
        return tuple(sorted(matches, key=lambda row: _region_rank(row.region)))


def _year_of(title: str) -> Optional[int]:
    match = re.search(r"\((\d{4})", title)
    return int(match.group(1)) if match else None


# What a Track# cell or description can say about which track a row means: a language ordinal
# ("4th EN"), a position in the track list ("TRACK 5"), numbers split by "or" or "/" (several
# pressings, no single answer), and region-paired positions ("1 (US) 8 (UK)").
_ORDINAL_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b\.?\s*([A-Za-z]+)", re.IGNORECASE)
_COMPOSITE_RE = re.compile(r"\d\s*(?:\bor\b|/)\s*\d", re.IGNORECASE)
_REGIONED_RE = re.compile(r"\b(\d{1,3})\s*\(\s*([A-Za-z]{2,4})\s*\)")
_NUMBER_RE = re.compile(r"\d+")
# The language abbreviations the sheet's authors write, mapped to the words the engine reports.
_HINT_LANGUAGES = {
    "en": "english", "eng": "english", "english": "english",
    "es": "spanish", "spa": "spanish", "esp": "spanish", "spanish": "spanish",
    "fr": "french", "fre": "french", "fra": "french", "french": "french",
    "de": "german", "ger": "german", "deu": "german", "german": "german",
    "it": "italian", "ita": "italian", "italian": "italian",
    "ja": "japanese", "jpn": "japanese", "japanese": "japanese",
    "zh": "chinese", "chi": "chinese", "chinese": "chinese",
    "ko": "korean", "kor": "korean", "korean": "korean",
    "pt": "portuguese", "por": "portuguese", "portuguese": "portuguese",
    "ru": "russian", "rus": "russian", "russian": "russian",
}
# Region markers paired with a track number, and the spellings each also answers to.
_REGION_ALIASES = {"us": frozenset({"us", "usa"}), "uk": frozenset({"uk", "gb"})}


@dataclass(frozen=True)
class _TrackHint:
    """What a row's sheet words resolve to: the Nth subtitle track of a language, a 1-based
    position in the title's track list, or neither — nothing to act on."""

    ordinal: Optional[Tuple[int, str]] = None
    position: Optional[int] = None


def _hint_of(cell: str, region: str) -> _TrackHint:
    """The Track# cell's own words. A cell offering several candidates — "5 or 3", a region pair
    the row's region does not pick — is ambiguous and resolves to nothing."""
    text = cell.strip()
    if not text or _COMPOSITE_RE.search(text):
        return _TrackHint()
    ordinal: Optional[Tuple[int, str]] = None
    match = _ORDINAL_RE.search(text)
    if match:
        language = _HINT_LANGUAGES.get(match.group(2).lower())
        if language is None:
            return _TrackHint()
        ordinal = (int(match.group(1)), language)
    position: Optional[int] = None
    regioned = _REGIONED_RE.findall(text)
    if regioned:
        chosen = {number for number, marker in regioned if _region_matches(marker, region)}
        if len(chosen) != 1:
            return _TrackHint()
        position = int(chosen.pop())
    else:
        numbers = _NUMBER_RE.findall(_ORDINAL_RE.sub(" ", text))
        if len(numbers) > 1:
            return _TrackHint()
        if numbers:
            position = int(numbers[0])
    return _TrackHint(ordinal=ordinal, position=position)


def _region_matches(marker: str, region: str) -> bool:
    """Whether a region marker paired with a track number is the row's region; the row's region
    cell can list several ("USA/Canada"), so markers match against those tokens."""
    tokens = {token.strip().casefold() for token in region.split("/") if token.strip()}
    marker_key = marker.casefold()
    if marker_key in tokens:
        return True
    aliases = _REGION_ALIASES.get(marker_key)
    return aliases is not None and bool(aliases & tokens)


def _actionable(classification: str) -> bool:
    """Whether a row's classification asks for something: "Forced" and "Separate" rows do,
    "Hardcoded" rows are burned in and ignored. The sheet's own typos ("Seperate") and mixed
    cells ("Forced/Hardcoded on some US") are matched by substring; a cell naming neither
    ("?", "None", "N/A") asks for nothing."""
    text = classification.lower()
    return "forced" in text or "separate" in text or "seperate" in text


def _region_rank(region: str) -> int:
    """US first, then the combos carrying the US, then everything else — the library rips US
    discs, and the matching defaults to the American page the same way."""
    tokens = [token.strip().upper() for token in region.split("/") if token.strip()]
    if tokens == ["US"]:
        return 0
    if "US" in tokens:
        return 1
    return 2


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _rows_from_cache(cached: Optional[Dict[str, Any]]) -> Optional[Tuple[SheetRow, ...]]:
    """The cached rows, or None when the cache holds nothing usable — a shape change is a miss,
    not a crash."""
    if cached is None:
        return None
    entries = cached.get("rows")
    if not isinstance(entries, list):
        return None
    try:
        # A malformed entry raises here — a corrupt cache is a miss, not an empty sheet.
        return tuple(SheetRow(**entry) for entry in entries)
    except TypeError:
        return None