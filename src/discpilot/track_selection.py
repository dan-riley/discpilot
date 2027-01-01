"""DiscPilot's default track selection: what the review tree pre-checks when a scan lands.

The engine's own selection only ever seeded the tree, and the rip sends every checkbox
explicitly — so past the minimum title length DiscPilot makes the choice itself, from the
track data the scan already carries (language, codec, channels, stream flags). The "default"
choices defer to the engine: a kind left on "default" keeps whatever MakeMKV selected for
it at the scan, and the other choices and the preferences are DiscPilot's.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set

from .engine.adapter import FLAG_CORE_AUDIO, FLAG_DERIVED_STREAM, FLAG_FORCED_SUBTITLES, ScannedTrack
from .soundtrack import ListedTrack, base_language

# The menu choices the selection is built from; "default" defers to MakeMKV's own selection.
AUDIO_LANGUAGES = ("default", "preferred", "all")
SUBTITLE_SELECTIONS = ("default", "preferred", "all", "none")
CORE_AUDIO_CHOICES = ("all", "required", "none")

# The codec short names the engine reports for lossless audio — "TrueHD", "MLP", "FLAC",
# "DTS-HD MA"/"DTS-HD HR" and the PCM families — matched as casefolded prefixes so the
# engine's own suffixes ride along; "DTS", "DD" and the rest are lossy.
_LOSSLESS_CODEC_PREFIXES = ("truehd", "mlp", "flac", "dts-hd", "pcm", "lpcm")

# The parent codec families whose core track players cannot decode on their own: the DD core
# under a TrueHD track is required. A DTS core under DTS-HD is not — players decode it
# directly.
_REQUIRED_CORE_PARENT_PREFIXES = ("truehd", "mlp")

# What counts as not-multichannel for the multichannel preference: mono and stereo.
_STEREO_CHANNEL_LIMIT = 2


@dataclass(frozen=True)
class TrackSelection:
    """The default-selection preferences the review tree's seed reads."""

    audio_language: str = "default"
    subtitle_selection: str = "default"
    # Which core audio tracks the seed keeps: "all", "required" (the cores players need as a
    # fallback) or "none". See CORE_AUDIO_CHOICES.
    core_audio: str = "all"
    prefer_multichannel: bool = False
    prefer_lossless: bool = False
    select_forced_subtitles: bool = False
    select_secondary_video: bool = False
    # Commentary renaming on (the Audio tab): the commentary tracks ride into the selection
    # whatever the language choices and the preferences weighed against.
    select_commentary: bool = False
    # The Audio tab's preferred language the language choices filter against; empty means
    # every language matches, the way the engine's favlang matches all with no favourite set.
    preferred_language: str = ""


def select_default_tracks(
    tracks: Sequence[ScannedTrack], selection: TrackSelection, fallback_language: Optional[str] = None
) -> Set[int]:
    """The track numbers the review tree pre-checks for one title under these preferences.
    `fallback_language` — the page's first listed language the disc carries — stands in for the
    preferred one when the preferred matches no audio track (see `_effective_audio_language`)."""
    preferred = selection.preferred_language.strip().casefold()
    # A lone language stands in for the preferred one for the audio: a title whose audio is
    # all in one language the preferred one is not selects that language anyway, and so does
    # the page-ordered fallback when the preferred one matches no track among several.
    audio_preferred = _effective_audio_language(tracks, selection, preferred, fallback_language)
    by_number = {track.number: track for track in tracks}
    selected: Set[int] = set()
    seen_video = False
    for track in tracks:
        if track.kind == "Video":
            # MakeMKV will not rip without a video track: the first is always in, and the
            # secondary ones (the 3D multi-view track, for example) follow the toggle.
            if not seen_video or selection.select_secondary_video:
                selected.add(track.number)
            seen_video = True
        elif track.kind == "Audio":
            if _kind_selected(track, selection.audio_language, audio_preferred):
                selected.add(track.number)
        elif track.kind == "Subtitles":
            if _subtitle_selected(track, selection, preferred):
                selected.add(track.number)
    if selection.core_audio != "all":
        selected = {number for number in selected
                    if _core_kept(by_number[number], tracks, selection)}
    if selection.prefer_multichannel or selection.prefer_lossless:
        # The quality preferences compare a track against its language's other audio tracks:
        # mono/stereo loses to a multichannel one, lossy to a lossless one.
        groups: Dict[str, List[ScannedTrack]] = {}
        for track in tracks:
            if track.kind == "Audio":
                groups.setdefault(track.language.strip().casefold(), []).append(track)
        kept: Set[int] = set()
        for number in selected:
            track = by_number[number]
            if track.kind != "Audio" or _quality_keeps(
                    track, groups.get(track.language.strip().casefold(), []), selection):
                kept.add(number)
        selected = kept
    if selection.select_commentary:
        # Commentary renaming on means the user wants the commentary in: it rides over whatever
        # the language choices and the preferences weighed against.
        for track in tracks:
            if track.kind == "Audio" and track.commentary:
                selected.add(track.number)
    return selected


def auto_forced_tracks(
    tracks: Sequence[ScannedTrack], selection: TrackSelection, fallback_language: Optional[str] = None
) -> Set[int]:
    """The track numbers whose MKV forced flag the selection rules set: when the audio the seed
    selects stands in a language the preferred one is not — the lone-language rule, or the
    page-ordered fallback — the preferred language's own subtitle tracks the seed selects stand
    forced, so players show them over the foreign audio. The embedded (derived) forced variants
    never take it — they are usually empty, and the main track is the one that rides. A rule that
    does not fire flags nothing."""
    preferred = selection.preferred_language.strip().casefold()
    if _effective_audio_language(tracks, selection, preferred, fallback_language) == preferred:
        return set()
    flagged: Set[int] = set()
    for track in tracks:
        if track.kind != "Subtitles" or track.stream_flags & FLAG_DERIVED_STREAM:
            continue
        if track.language.strip().casefold() != preferred:
            continue
        if _subtitle_selected(track, selection, preferred):
            flagged.add(track.number)
    return flagged


def auto_default_tracks(
    tracks: Sequence[ScannedTrack], selection: TrackSelection, fallback_language: Optional[str] = None
) -> Set[int]:
    """The track numbers whose MKV default flag the selection rules set: when an audio stands in
    a language the preferred one is not — the lone-language rule or the page-ordered fallback —
    the stand-in language's selected audio tracks and the preferred language's selected main
    subtitle tracks stand default too, so players open the rip on the tracks DiscPilot chose
    whichever rule stood the audio in. Derived streams (a core audio track, an embedded subtitle
    variant) and a commentary never take it."""
    preferred = selection.preferred_language.strip().casefold()
    if _effective_audio_language(tracks, selection, preferred, fallback_language) == preferred:
        return set()
    selected = select_default_tracks(tracks, selection, fallback_language=fallback_language)
    flagged: Set[int] = set()
    for track in tracks:
        if track.number not in selected:
            continue
        if track.stream_flags & FLAG_DERIVED_STREAM or track.commentary:
            continue
        if track.kind == "Audio":
            flagged.add(track.number)
        elif track.kind == "Subtitles" and track.language.strip().casefold() == preferred:
            flagged.add(track.number)
    return flagged


def fallback_audio_language(
    tracks: Sequence[ScannedTrack], listed: Sequence[ListedTrack]
) -> Optional[str]:
    """The disc's audio language the page's ordering points at, casefolded as the engine spells
    it: the first language the Soundtrack(s) section lists that the disc's audio actually carries.
    The page leads with a release's primary language, so its first language the disc carries stands
    as the default when the preferred one matches no track. An audio-description line is not a
    default language and stands out; commentary lines never reach the list. None when the page
    lists no soundtrack, or none of its languages the disc carries."""
    if not listed:
        return None
    languages = _audio_languages(tracks)
    if not languages:
        return None
    bases = {base_language(language) for language in languages}
    for entry in listed:
        if entry.descriptive or not entry.language.strip():
            continue
        base = base_language(entry.language.strip().casefold())
        if base in bases:
            for language in sorted(languages):
                if base_language(language) == base:
                    return language
    return None


def _kind_selected(track: ScannedTrack, choice: str, preferred: str) -> bool:
    """Whether a track passes its kind's choice. "default" defers to MakeMKV: the track keeps
    whatever the engine selected for it at the scan; "none" takes nothing."""
    if choice == "default":
        return track.selected
    if choice == "none":
        return False
    return _language_matches(track.language, choice, preferred)


def _audio_languages(tracks: Sequence[ScannedTrack]) -> Set[str]:
    """The casefolded languages the title's real audio carries: commentary and empty names out."""
    languages = {track.language.strip().casefold() for track in tracks
                 if track.kind == "Audio" and not track.commentary}
    languages.discard("")
    return languages


def _fallback_language_stands(
    tracks: Sequence[ScannedTrack], selection: TrackSelection, preferred: str,
    fallback_language: Optional[str],
) -> Optional[str]:
    """The casefolded fallback language when the page-ordered rule stands: the audio choice is
    "preferred", the preferred language matches no real audio track among several, the lone
    language did not answer first, and the page's ordering points at a language the disc
    carries. None otherwise."""
    if selection.audio_language != "preferred" or not preferred or not fallback_language:
        return None
    if _lone_audio_language(tracks, selection.audio_language, preferred) != preferred:
        # The lone-language rule answered first.
        return None
    languages = _audio_languages(tracks)
    fallback = fallback_language.strip().casefold()
    if preferred in languages or fallback not in languages:
        return None
    return fallback


def _effective_audio_language(
    tracks: Sequence[ScannedTrack], selection: TrackSelection, preferred: str,
    fallback_language: Optional[str],
) -> str:
    """The language the audio choice weighs tracks against: the preferred one, the lone language
    standing in for it, or — the preferred one matching no track among several — the fallback
    language, when the disc carries it. The fallback is the page's ordering's answer to a disc
    that does not match the page: its first listed language the disc carries stands as the
    release's default rather than the rip coming up without audio."""
    lone = _lone_audio_language(tracks, selection.audio_language, preferred)
    if lone != preferred:
        return lone
    return _fallback_language_stands(tracks, selection, preferred, fallback_language) or preferred


def _lone_audio_language(tracks: Sequence[ScannedTrack], choice: str, preferred: str) -> str:
    """The preferred language the audio choice weighs tracks against. A lone language stands
    in for the preferred one: when the title's audio carries exactly one language and it is
    not the preferred one, that language is selected anyway rather than the rip coming up
    without audio. Commentary does not count toward it — the rule exists for the title's real
    tracks. "default" defers to MakeMKV; "all" and an empty preferred language already match
    every track."""
    if choice != "preferred" or not preferred:
        return preferred
    languages = _audio_languages(tracks)
    if len(languages) == 1:
        lone = next(iter(languages))
        if lone != preferred:
            return lone
    return preferred


def _subtitle_selected(track: ScannedTrack, selection: TrackSelection, preferred: str) -> bool:
    """Whether a subtitle track is pre-checked. The language choices weigh the non-forced
    tracks of their range and "default" stands as the engine made it; the forced toggle adds
    the forced tracks inside that same range — the preferred language's, or every language's
    under "all" — and nothing under "none", whose range is empty. A preferred-language
    selection therefore never pulls in another language's forced tracks."""
    choice = selection.subtitle_selection
    if choice == "default":
        return track.selected
    if choice == "none":
        return False
    if track.stream_flags & FLAG_FORCED_SUBTITLES:
        return selection.select_forced_subtitles and _language_matches(track.language, choice, preferred)
    return _language_matches(track.language, choice, preferred)


def _language_matches(language: str, choice: str, preferred: str) -> bool:
    """Whether a track's language passes an explicit language choice. An empty preferred
    language matches every track — the engine's favlang matches all when no favourite
    language is set."""
    if choice == "all" or not preferred:
        return True
    return language.strip().casefold() == preferred


def _core_kept(track: ScannedTrack, tracks: Sequence[ScannedTrack],
               selection: TrackSelection) -> bool:
    """Whether a core audio track survives the core-audio choice: "none" drops every core,
    "required" keeps only the cores players need as a fallback — the DD core under a
    TrueHD-family track. The parent is the index of the track the core sits under."""
    if not track.stream_flags & FLAG_CORE_AUDIO:
        return True
    if selection.core_audio == "none":
        return False
    if track.parent is None:
        return False
    parent_codec = tracks[track.parent].codec.strip().casefold()
    return any(parent_codec.startswith(prefix) for prefix in _REQUIRED_CORE_PARENT_PREFIXES)


def _quality_keeps(track: ScannedTrack, siblings: Sequence[ScannedTrack],
                   selection: TrackSelection) -> bool:
    """Whether a selected audio track survives the quality preferences: each drops a track that
    loses to its language's siblings on that axis — multichannel over mono/stereo, lossless
    over lossy — and with both on, lossless decides first, so a language always keeps
    something: its lossless tracks when it has any, its multichannel ones when it does not."""
    if selection.prefer_lossless and any(_is_lossless(other.codec) for other in siblings):
        return _is_lossless(track.codec)
    if selection.prefer_multichannel and any(
            other.channels is not None and other.channels > _STEREO_CHANNEL_LIMIT
            for other in siblings):
        return track.channels is None or track.channels > _STEREO_CHANNEL_LIMIT
    return True


def _is_lossless(codec: str) -> bool:
    folded = codec.strip().casefold()
    return any(folded.startswith(prefix) for prefix in _LOSSLESS_CODEC_PREFIXES)