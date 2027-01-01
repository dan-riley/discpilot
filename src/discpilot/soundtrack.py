"""The page's Soundtrack(s) section as structured audio data, and the matching of a disc's tracks
against it: whether a listing's language, channel count and codec families account for a track the
engine found."""

import re
from dataclasses import dataclass
from typing import AbstractSet, Dict, FrozenSet, List, Optional, Sequence, Tuple

from .catalog.base import Release
from .discinfo import TrackFacts
from .matcher import normalize_format


@dataclass(frozen=True)
class ListedTrack:
    """One audio track a Soundtrack(s) section line names: its language, channel count, codec
    family and named formats, each empty/None when the line says nothing about it."""

    language: str
    channels: Optional[int]
    families: FrozenSet[str]
    # The formats the line names beyond the codec family — "atmos", "dts_x". The page spells them
    # out ("Dolby Atmos", "DTS:X") where the engine reports only the base codec.
    formats: FrozenSet[str] = frozenset()
    # The line's text and whether it names the disc's audio-description track: a descriptive line
    # gives the track its fixed name, whatever the page's wording.
    text: str = ""
    descriptive: bool = False
    # The layer heading the line stands under on a combo page ("4k" / "blu-ray" / "dvd"), empty
    # when the section carries no layer headings: the line then names audio of every layer.
    layer: str = ""


# Codec token to family: the section spells codecs out ("Dolby Digital", "DTS-HD Master Audio")
# and the engine abbreviates ("DD", "DTS-HD MA"); both land on the same family token.
_CODEC_TOKEN_FAMILIES = {
    "dts": "dts",
    "truehd": "truehd",
    "dolby": "dolby",
    "dd": "dolby",
    "digital": "dolby",
    "atmos": "dolby",
    "aac": "aac",
    "flac": "flac",
    "pcm": "pcm",
    "linear": "pcm",
    "opus": "opus",
}

_CHANNEL_SPEC_RE = re.compile(r"\b(\d)\.(\d)\b")

# The format markers a line can carry beyond the codec families: Atmos and DTS:X name themselves
# where the engine's codec short reports only the base codec.
_FORMAT_PATTERNS = ((re.compile(r"\batmos\b", re.IGNORECASE), "atmos"),
                    (re.compile(r"\bdts\s*:\s*x\b|\bdts\s+x\b", re.IGNORECASE), "dts_x"))

# On a disc, Atmos rides TrueHD and DTS:X rides DTS-HD: the marker names the delivery codec, and
# the brand words around it ("Dolby Atmos") name the format's maker, not a codec the track
# carries. A "Dolby Atmos" line therefore stands for the disc's TrueHD track and never for its
# Dolby Digital ones — the dolby family leaves when the marker is present.
_FORMAT_DELIVERIES = {"atmos": "truehd", "dts_x": "dts"}
_BRAND_FAMILIES = {"atmos": frozenset({"dolby"})}

# The wording a line carries when it names the audio-description track: the page says "Audio
# Descriptive" or "Descriptive Audio", the track's name is the fixed phrase regardless.
_DESCRIPTIVE_RE = re.compile(r"\bdescriptive\b|\bdescribed\b|\bdescription\b", re.IGNORECASE)


def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _families_of(text: str) -> FrozenSet[str]:
    return frozenset(
        _CODEC_TOKEN_FAMILIES[token] for token in _tokens(text) if token in _CODEC_TOKEN_FAMILIES
    )


def _formats_of(text: str) -> FrozenSet[str]:
    """The format markers a soundtrack line names: Atmos and DTS:X."""
    return frozenset(marker for pattern, marker in _FORMAT_PATTERNS if pattern.search(text))


def _language_of(text: str) -> str:
    """The language a soundtrack line leads with: the words before its first codec token, numeric
    tokens (a channel spec) excluded."""
    words: List[str] = []
    for token in _tokens(text):
        if token in _CODEC_TOKEN_FAMILIES:
            break
        if not token.isdigit():
            words.append(token)
    return " ".join(words)


def listed_tracks(
    release: Optional[Release], layer: Optional[str] = None
) -> Optional[Tuple[ListedTrack, ...]]:
    """The audio tracks a release's Soundtrack(s) section names, or None when it carries no such
    section — no list, no deconfliction. Cut headings ("Theatrical Cut:") are not tracks, and a
    line saying "commentary" names the commentary rather than the feature's audio: neither
    explains a disc track. A combo page lists each layer's audio under its own heading ("4K:",
    "Blu-ray:"); `layer` — the disc's, "4k" / "blu-ray" / "dvd" — drops the other layers' lines,
    which explain no track of this disc. Lines under no layer heading stand on every layer."""
    if release is None:
        return None
    wanted = normalize_format(layer) if layer else None
    lines: List[str] = []
    found = False
    for label, text in release.sections:
        if "soundtrack" not in label.casefold():
            continue
        found = True
        lines.extend(line.strip() for line in text.split("\n") if line.strip())
    if not found:
        return None
    listed: List[ListedTrack] = []
    current = ""
    for line in lines:
        if line.endswith(":"):
            heading = normalize_format(line[:-1])
            if heading is not None:
                # A layer heading switches the layer the lines below belong to; any other heading
                # ("Theatrical Cut:") leaves the standing layer as it is.
                current = heading
            continue
        if "commentary" in line.casefold():
            continue
        if wanted is not None and current and current != wanted:
            continue
        channels: Optional[int] = None
        spec = _CHANNEL_SPEC_RE.search(line)
        if spec:
            channels = int(spec.group(1)) + int(spec.group(2))
        elif "stereo" in line.casefold():
            channels = 2
        elif re.search(r"\bmono\b", line, re.IGNORECASE):
            channels = 1
        formats = _formats_of(line)
        families = _families_of(line)
        for marker in formats:
            delivery = _FORMAT_DELIVERIES.get(marker)
            if delivery is not None:
                families = (families - _BRAND_FAMILIES.get(marker, frozenset())) | {delivery}
        listed.append(
            ListedTrack(
                language=_language_of(line),
                channels=channels,
                families=families,
                formats=formats,
                text=line,
                descriptive=bool(_DESCRIPTIVE_RE.search(line)),
                layer=current,
            )
        )
    return tuple(listed)


def pair_audio_lines(
    tracks: Sequence[TrackFacts], listed: Sequence[ListedTrack], skip: AbstractSet[int] = frozenset()
) -> Dict[int, ListedTrack]:
    """Pair the page's soundtrack lines to the disc's audio tracks in order, keyed by track
    number: each line takes the first track from the cursor onward that it explains, and a line
    that takes nothing leaves the cursor where it was. The page lists the feature's audio in the
    disc's track order minus the commentaries, so order plus shape lands each line on its track —
    the only way two same-shaped tracks (a main 5.1 and the audio-description 5.1, say) tell
    apart which line is which. Derived cores are out: they take the name their own facts give.
    `skip` carries the track numbers the caller knows are commentaries.

    The descriptive lines pair last, against the tracks still unpaired: the forward cursor can
    pass the track a description names when an earlier line takes a later one — a Spanish line
    reaching past the disc's English description track to its own, say — and the page lists the
    description wherever it pleases, often last, however early the track sits on the disc."""
    paired: Dict[int, ListedTrack] = {}
    candidates = [track for track in tracks if not track.derived and track.number not in skip]
    cursor = 0
    for entry in listed:
        if entry.descriptive:
            continue
        start = cursor
        found = False
        while cursor < len(candidates) and not found:
            track = candidates[cursor]
            cursor += 1
            if explained(track, (entry,)):
                paired[track.number] = entry
                found = True
        if not found:
            # The line took nothing: the cursor stands where it was for the next line.
            cursor = start
    remaining = [track for track in candidates if track.number not in paired]
    for entry in listed:
        if not entry.descriptive:
            continue
        for track in remaining:
            if track.number in paired:
                continue
            if explained(track, (entry,)):
                paired[track.number] = entry
                break
    return paired


def base_language(language: str) -> str:
    """The language's base word: the page qualifies regional variants ("Spanish (Latin)", "French
    (Parisian)") that the engine reports as the bare language ("Spanish", "French")."""
    return language.split(" ", 1)[0]


def explained(track: TrackFacts, listed: Sequence[ListedTrack]) -> bool:
    """Whether one listed soundtrack accounts for a disc track: the same base language when both
    name one, the same channel count when both give one, and overlapping codec families when both
    name one. A DTS track and a DTS-HD listing share the dts family — the listing covers the core.
    A stereo track stands apart: only a listing that states stereo accounts for one, since a
    listing silent on channels — an "Atmos" line, say — would otherwise swallow the disc's stereo
    commentaries, and a page that means stereo says so ("Dolby Digital 2.0")."""
    language = track.language.strip().casefold()
    families = _families_of(track.codec)
    for entry in listed:
        if entry.language and language and base_language(entry.language) != base_language(language):
            continue
        if track.channels == 2 and entry.channels != 2:
            continue
        if entry.channels is not None and track.channels is not None and entry.channels != track.channels:
            continue
        if entry.families and families and not entry.families & families:
            continue
        return True
    return False