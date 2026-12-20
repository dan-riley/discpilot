"""Persisted app settings: the values the settings dialog edits.

Settings live in one JSON file — `data/settings.json` next to the executable in a portable build,
the platform's config directory otherwise. The module stays Qt-free so tests exercise loading and
resolution without a QApplication, and a missing or corrupt file falls back to defaults — a bad
settings file must never keep the app from starting.
"""

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Dict, Optional

from .naming import BOTH, FOLDERS, JELLYFIN, SUFFIX, STYLES, TAG_SEPARATORS, NamingStyle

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
    heading, and trailers under "Trailers - ".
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
    output_folder: str = ""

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
    return AppSettings(
        tmdb_api_key=_text(raw.get("tmdb_api_key")),
        naming_style=style if isinstance(style, str) and style in STYLES else JELLYFIN.key,
        extras_style=extras if extras in EXTRAS_STYLES else None,
        extras_folder=_text(extras_folder) if isinstance(extras_folder, str) else None,
        tag_separator=separator if separator in TAG_SEPARATORS else None,
        group_features=_checked(raw.get("group_features")),
        group_trailers=_checked(raw.get("group_trailers")),
        **{field: _flag(raw.get(field)) for field in NAMING_KNOBS},
        output_folder=_text(raw.get("output_folder")),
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


def _checked(value: object) -> bool:
    """A persisted app-behaviour toggle: its bool when it is one, the default otherwise."""
    return value if isinstance(value, bool) else True