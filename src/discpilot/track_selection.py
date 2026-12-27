"""DiscPilot's default track selection: what the review tree pre-checks when a scan lands.

The engine's own selection only ever seeded the tree, and the rip sends every checkbox
explicitly — so past the minimum title length DiscPilot makes the choice itself, from the
track data the scan already carries (language, codec, channels, stream flags). The "default"
choices defer to the engine: a kind left on "default" keeps whatever MakeMKV selected for
it at the scan, and the other choices and the preferences are DiscPilot's.
"""

from dataclasses import dataclass
from typing import Dict, List, Sequence, Set

from .engine.adapter import FLAG_CORE_AUDIO, FLAG_FORCED_SUBTITLES, ScannedTrack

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


def select_default_tracks(tracks: Sequence[ScannedTrack], selection: TrackSelection) -> Set[int]:
    """The track numbers the review tree pre-checks for one title under these preferences."""
    preferred = selection.preferred_language.strip().casefold()
    # A lone language stands in for the preferred one for the audio: a title whose audio is
    # all in one language the preferred one is not selects that language anyway.
    audio_preferred = _lone_audio_language(tracks, selection.audio_language, preferred)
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


def _kind_selected(track: ScannedTrack, choice: str, preferred: str) -> bool:
    """Whether a track passes its kind's choice. "default" defers to MakeMKV: the track keeps
    whatever the engine selected for it at the scan; "none" takes nothing."""
    if choice == "default":
        return track.selected
    if choice == "none":
        return False
    return _language_matches(track.language, choice, preferred)


def _lone_audio_language(tracks: Sequence[ScannedTrack], choice: str, preferred: str) -> str:
    """The preferred language the audio choice weighs tracks against. A lone language stands
    in for the preferred one: when the title's audio carries exactly one language and it is
    not the preferred one, that language is selected anyway rather than the rip coming up
    without audio. Commentary does not count toward it — the rule exists for the title's real
    tracks. "default" defers to MakeMKV; "all" and an empty preferred language already match
    every track."""
    if choice != "preferred" or not preferred:
        return preferred
    languages = {track.language.strip().casefold() for track in tracks
                 if track.kind == "Audio" and not track.commentary}
    languages.discard("")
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