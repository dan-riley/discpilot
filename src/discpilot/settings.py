"""Persisted app settings: the values the settings dialog edits.

Settings live in one JSON file — `data/settings.json` next to the executable in a portable build,
the platform's config directory otherwise. The module stays Qt-free so tests exercise loading and
resolution without a QApplication, and a missing or corrupt file falls back to defaults — a bad
settings file must never keep the app from starting.
"""

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Optional

from .naming import FOLDERS, JELLYFIN, SUFFIX, STYLES, NamingStyle

EXTRAS_STYLES = (FOLDERS, SUFFIX)

# The output folder before the user picks one.
DEFAULT_OUTPUT_FOLDER = str(Path.home() / "Videos")


@dataclass(frozen=True)
class AppSettings:
    """The settings dialog's values in their persisted form.

    `extras_style` None follows the server preset; a set value overrides it. `output_folder` empty
    means the default ~/Videos. The TMDb key is optional — the app is fully usable without one.
    """

    tmdb_api_key: str = ""
    naming_style: str = JELLYFIN.key
    extras_style: Optional[str] = None
    output_folder: str = ""

    def resolved_style(self) -> NamingStyle:
        """The naming preset these settings resolve to, with the extras override applied."""
        style = STYLES.get(self.naming_style, JELLYFIN)
        if self.extras_style in EXTRAS_STYLES:
            style = replace(style, extras_style=self.extras_style)
        return style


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
    return AppSettings(
        tmdb_api_key=_text(raw.get("tmdb_api_key")),
        naming_style=style if isinstance(style, str) and style in STYLES else JELLYFIN.key,
        extras_style=extras if extras in EXTRAS_STYLES else None,
        output_folder=_text(raw.get("output_folder")),
    )


def save_settings(path: Path, settings: AppSettings) -> None:
    """Write `settings` to `path`, creating the config directory when needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), indent=2) + "\n", encoding="utf-8")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""