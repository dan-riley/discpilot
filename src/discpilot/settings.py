"""Persisted app settings: the values the settings dialog edits, plus the window's saved layout.

Settings live in one JSON file — `data/settings.json` next to the executable in a portable build,
the platform's config directory otherwise. The module stays Qt-free so tests exercise loading and
resolution without a QApplication, and a missing or corrupt file falls back to defaults — a bad
settings file must never keep the app from starting.
"""

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, Optional

from .classify import CUT_PREFERENCES, PLAY_ALL_MODES, SelectionPreferences
from .track_selection import AUDIO_LANGUAGES, CORE_AUDIO_CHOICES, SUBTITLE_SELECTIONS, TrackSelection
from .naming import (
    DESCRIPTIVE_NAME,
    AudioNameOptions,
    BOTH,
    FOLDERS,
    JELLYFIN,
    SUFFIX,
    STYLES,
    TAG_SEPARATORS,
    NamingStyle,
)

EXTRAS_STYLES = (FOLDERS, SUFFIX, BOTH)

# The naming knobs, in the order the settings dialog shows them: each is Optional on
# AppSettings, None following the selected preset's stock value.
NAMING_KNOBS = (
    "year_in_folder",
    "year_in_file",
    "edition_in_file",
    "include_id",
    "include_resolution",
    "include_audio",
)

# The output folder before the user picks one.
DEFAULT_OUTPUT_FOLDER = str(Path.home() / "Videos")

# The play-all threshold's bounds and default, shared by the persisted value and the dialog.
PLAY_ALL_MINUTES_RANGE = (1, 60)
DEFAULT_PLAY_ALL_MINUTES = 15

# The minimum title length's bounds and default: MakeMKV's GUI tops out at 9999 seconds, and
# a floor below the real titles' length would hide them from the scan entirely.
MIN_TITLE_LENGTH_RANGE = (0, 9999)
DEFAULT_MIN_TITLE_LENGTH = 10

# What the review tree arrives checked with when the analysis lands: the classifier's keeps alone,
# keeps plus the review titles the catalog named, every title, or none.
SEED_SELECTIONS = ("keeps", "named", "all", "none")


@dataclass(frozen=True)
class AppSettings:
    """The settings dialog's values in their persisted form.

    `extras_style` None follows the server preset; a set value overrides it. `extras_folder` None
    follows the preset's choice, "" forces category folders even for a preset that names one
    (Kodi), and a name forces every extra into that single folder. The naming knobs are
    Optional for the same reason: None follows the selected preset's stock value, and a set value
    pins the customization — so an untouched settings file resolves to the bare preset whichever
    server it names. `tag_separator` follows the same pattern (None: the preset's hyphen default).
    `output_folder` empty means the default ~/Videos. The TMDb key is optional —
    the app is fully usable without one. The grouping knobs are app behaviour, not preset
    values, so they carry their defaults outright: grouped features are named under their
    heading, and trailers under "Trailers - ". The selection preferences are app behaviour the
    same way: which cut is preferred when a disc carries several, how a play-all and its parts
    are selected together, the length under which a play-all counts as short, and which titles
    arrive checked when the review opens.
    `track_codec_names` maps the codec the engine reports to the display name an audio track's
    derived name uses; empty means the engine's own text stands. The audio-track naming settings
    are app behaviour the same way: `rename_audio_tracks` gates the derived name on every track,
    `rename_commentary` gates running the commentary identification at all and pre-checking the
    commentary tracks in the review tree, the three part toggles
    choose what the derived name carries (codec, channels, language), `preferred_language`
    with `language_only_for_non_preferred` decide when the language tag rides along, and
    `descriptive_audio_name` renames the audio-description track's label. `use_forced_subs_sheet`
    gates the forced-subtitles sheet, off by default so the sheet is never fetched and its use
    never a surprise. The track-selection preferences are app behaviour the same way: the
    minimum title length every scan asks the
    engine for — the one setting sent to MakeMKV — and the menu choices the review tree's
    default selection is built from: "default" defers to MakeMKV's own selection, the rest
    DiscPilot applies itself. `window_geometry` and `splitter_state` are the values no dialog
    edits: the main window saves its size, position and tree/details split there on close —
    base64-encoded Qt data — and restores them at startup, falling back to the default size and
    split when nothing usable was saved.
    """

    tmdb_api_key: str = ""
    naming_style: str = JELLYFIN.key
    extras_style: Optional[str] = None
    extras_folder: Optional[str] = None
    year_in_folder: Optional[bool] = None
    year_in_file: Optional[bool] = None
    edition_in_file: Optional[bool] = None
    include_id: Optional[bool] = None
    include_resolution: Optional[bool] = None
    include_audio: Optional[bool] = None
    tag_separator: Optional[str] = None
    group_features: bool = True
    group_trailers: bool = True
    cut_preference: str = "all"
    play_all_mode: str = "auto"
    play_all_minutes: int = DEFAULT_PLAY_ALL_MINUTES
    seed_selection: str = "keeps"
    track_codec_names: Dict[str, str] = field(default_factory=dict)
    rename_audio_tracks: bool = True
    rename_commentary: bool = True
    use_forced_subs_sheet: bool = False
    audio_name_codec: bool = True
    audio_name_channels: bool = True
    audio_name_language: bool = False
    language_only_for_non_preferred: bool = True
    preferred_language: str = ""
    descriptive_audio_name: str = DESCRIPTIVE_NAME
    min_title_length: int = DEFAULT_MIN_TITLE_LENGTH
    audio_language: str = "default"
    subtitle_selection: str = "default"
    core_audio: str = "all"
    prefer_multichannel: bool = False
    prefer_lossless: bool = False
    select_forced_subtitles: bool = False
    select_secondary_video: bool = False
    output_folder: str = ""
    window_geometry: str = ""
    splitter_state: str = ""

    def selection_preferences(self) -> SelectionPreferences:
        """The selection preferences classification reads, from the persisted values."""
        return SelectionPreferences(
            cut_preference=self.cut_preference,
            play_all_mode=self.play_all_mode,
            play_all_minutes=self.play_all_minutes,
        )

    def audio_name_options(self) -> AudioNameOptions:
        """The audio-track naming options naming reads, from the persisted Audio-tab values."""
        return AudioNameOptions(
            codec_names=self.track_codec_names,
            include_codec=self.audio_name_codec,
            include_channels=self.audio_name_channels,
            include_language=self.audio_name_language,
            language_only_for_non_preferred=self.language_only_for_non_preferred,
            preferred_language=self.preferred_language,
            descriptive_name=self.descriptive_audio_name,
        )

    def track_selection(self) -> TrackSelection:
        """The default track selection the review tree seeds with, from the persisted values."""
        return TrackSelection(
            audio_language=self.audio_language,
            subtitle_selection=self.subtitle_selection,
            core_audio=self.core_audio,
            prefer_multichannel=self.prefer_multichannel,
            prefer_lossless=self.prefer_lossless,
            select_forced_subtitles=self.select_forced_subtitles,
            select_secondary_video=self.select_secondary_video,
            select_commentary=self.rename_commentary,
            preferred_language=self.preferred_language,
        )

    def resolved_style(self) -> NamingStyle:
        """The naming preset these settings resolve to, with every pinned override applied."""
        style = STYLES.get(self.naming_style, JELLYFIN)
        changes: Dict[str, Any] = {}
        for field in NAMING_KNOBS:
            value = getattr(self, field)
            if value is not None:
                changes[field] = value
        if self.extras_style in EXTRAS_STYLES:
            changes["extras_style"] = self.extras_style
        if self.extras_folder is not None:
            changes["extras_folder_name"] = self.extras_folder or None
        if self.tag_separator in TAG_SEPARATORS:
            changes["tag_separator"] = self.tag_separator
        changes["group_features"] = self.group_features
        changes["group_trailers"] = self.group_trailers
        return replace(style, **changes)


def load_settings(path: Path) -> AppSettings:
    """The settings stored at `path`, with defaults for anything missing or invalid."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    extras = raw.get("extras_style")
    style = raw.get("naming_style")
    extras_folder = raw.get("extras_folder")
    separator = raw.get("tag_separator")
    cut = raw.get("cut_preference")
    mode = raw.get("play_all_mode")
    seed = raw.get("seed_selection")
    audio_language = raw.get("audio_language")
    subtitle_selection = raw.get("subtitle_selection")
    core_audio = raw.get("core_audio")
    return AppSettings(
        tmdb_api_key=_text(raw.get("tmdb_api_key")),
        naming_style=style if isinstance(style, str) and style in STYLES else JELLYFIN.key,
        extras_style=extras if extras in EXTRAS_STYLES else None,
        extras_folder=_text(extras_folder) if isinstance(extras_folder, str) else None,
        tag_separator=separator if separator in TAG_SEPARATORS else None,
        group_features=_checked(raw.get("group_features")),
        group_trailers=_checked(raw.get("group_trailers")),
        cut_preference=cut if isinstance(cut, str) and cut in CUT_PREFERENCES else "all",
        play_all_mode=mode if isinstance(mode, str) and mode in PLAY_ALL_MODES else "auto",
        play_all_minutes=_minutes(raw.get("play_all_minutes")),
        seed_selection=seed if isinstance(seed, str) and seed in SEED_SELECTIONS else "keeps",
        track_codec_names=_codec_map(raw.get("track_codec_names")),
        rename_audio_tracks=_checked(raw.get("rename_audio_tracks")),
        rename_commentary=_checked(raw.get("rename_commentary")),
        use_forced_subs_sheet=_checked(raw.get("use_forced_subs_sheet"), default=False),
        audio_name_codec=_checked(raw.get("audio_name_codec")),
        audio_name_channels=_checked(raw.get("audio_name_channels")),
        audio_name_language=_checked(raw.get("audio_name_language"), default=False),
        language_only_for_non_preferred=_checked(raw.get("language_only_for_non_preferred")),
        preferred_language=_text(raw.get("preferred_language")),
        # An emptied label falls back to the default: the name always has one.
        descriptive_audio_name=_text(raw.get("descriptive_audio_name")) or DESCRIPTIVE_NAME,
        min_title_length=_seconds(raw.get("min_title_length")),
        audio_language=(audio_language if isinstance(audio_language, str)
                        and audio_language in AUDIO_LANGUAGES else "default"),
        subtitle_selection=(subtitle_selection if isinstance(subtitle_selection, str)
                            and subtitle_selection in SUBTITLE_SELECTIONS else "default"),
        core_audio=(core_audio if isinstance(core_audio, str)
                    and core_audio in CORE_AUDIO_CHOICES else "all"),
        prefer_multichannel=_checked(raw.get("prefer_multichannel"), default=False),
        prefer_lossless=_checked(raw.get("prefer_lossless"), default=False),
        select_forced_subtitles=_checked(raw.get("select_forced_subtitles"), default=False),
        select_secondary_video=_checked(raw.get("select_secondary_video"), default=False),
        **{knob: _flag(raw.get(knob)) for knob in NAMING_KNOBS},
        output_folder=_text(raw.get("output_folder")),
        window_geometry=_text(raw.get("window_geometry")),
        splitter_state=_text(raw.get("splitter_state")),
    )


def save_settings(path: Path, settings: AppSettings) -> None:
    """Write `settings` to `path`, creating the config directory when needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), indent=2) + "\n", encoding="utf-8")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _flag(value: object) -> Optional[bool]:
    """A persisted knob: its bool when it is one, None (follow the preset) otherwise."""
    return value if isinstance(value, bool) else None


def _checked(value: object, default: bool = True) -> bool:
    """A persisted app-behaviour toggle: its bool when it is one, `default` otherwise."""
    return value if isinstance(value, bool) else default


def _minutes(value: object) -> int:
    """A persisted play-all threshold: an int within the range when it is one, the default otherwise."""
    low, high = PLAY_ALL_MINUTES_RANGE
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return DEFAULT_PLAY_ALL_MINUTES


def _seconds(value: object) -> int:
    """A persisted minimum title length: an int within the range when it is one, the default otherwise."""
    low, high = MIN_TITLE_LENGTH_RANGE
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return DEFAULT_MIN_TITLE_LENGTH


def _codec_map(value: object) -> Dict[str, str]:
    """A persisted codec-name mapping: the non-empty string pairs it carries, {} otherwise — a
    corrupt row is dropped, not the whole mapping."""
    if not isinstance(value, dict):
        return {}
    cleaned: Dict[str, str] = {}
    for key, name in value.items():
        if isinstance(key, str) and isinstance(name, str) and key.strip() and name.strip():
            cleaned[key.strip()] = name.strip()
    return cleaned