"""The page's Soundtrack(s) section as structured audio data, and the matching of a disc's tracks
against it: whether a listing's language, channel count and codec families account for a track the
engine found."""

import re
from dataclasses import dataclass
from typing import FrozenSet, List, Optional, Sequence, Tuple

from .catalog.base import Release
from .discinfo import TrackFacts


@dataclass(frozen=True)
class ListedTrack:
    """One audio track a Soundtrack(s) section line names: its language, channel count and codec
    family, each empty/None when the line says nothing about it."""

    language: str
    channels: Optional[int]
    families: FrozenSet[str]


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


def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _families_of(text: str) -> FrozenSet[str]:
    return frozenset(
        _CODEC_TOKEN_FAMILIES[token] for token in _tokens(text) if token in _CODEC_TOKEN_FAMILIES
    )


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


def listed_tracks(release: Optional[Release]) -> Optional[Tuple[ListedTrack, ...]]:
    """The audio tracks a release's Soundtrack(s) section names, or None when it carries no such
    section — no list, no deconfliction. Cut headings ("Theatrical Cut:") are not tracks, and a
    line saying "commentary" names the commentary rather than the feature's audio: neither
    explains a disc track."""
    if release is None:
        return None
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
    for line in lines:
        if line.endswith(":") or "commentary" in line.casefold():
            continue
        channels: Optional[int] = None
        spec = _CHANNEL_SPEC_RE.search(line)
        if spec:
            channels = int(spec.group(1)) + int(spec.group(2))
        elif "stereo" in line.casefold():
            channels = 2
        elif re.search(r"\bmono\b", line, re.IGNORECASE):
            channels = 1
        listed.append(
            ListedTrack(language=_language_of(line), channels=channels, families=_families_of(line))
        )
    return tuple(listed)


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