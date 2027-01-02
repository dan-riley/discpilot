"""Where the app writes its own files.

A portable build keeps everything in `data/` next to the executable — the settings file and the
catalog cache together — so the folder is the whole app: move it, copy it, or delete it and
nothing is left behind. Runs from source get None and keep each consumer's platform convention,
so a conda env or a dev checkout never gains data files.
"""

import os
import sys
from pathlib import Path
from typing import Optional


def normalize_output_folder(text: str) -> str:
    """The folder text in one separator style — the platform's own: runs collapse, a trailing
    separator drops (a bare root keeps it), and dots resolve. On Windows a pasted "/"-style path
    joins the rest in backslashes; on POSIX a backslash is a legal filename character and stays.
    Empty text stays empty."""
    text = text.strip()
    if not text:
        return ""
    return os.path.normpath(text)


def portable_data_dir() -> Optional[Path]:
    """The portable build's data directory, created on the way; None for source runs and for a
    portable build whose executable folder is not writable (Program Files, a read-only share),
    where consumers fall back to their platform location."""
    # PyInstaller marks a built app with sys.frozen; a source run carries no such marker.
    if not getattr(sys, "frozen", False):
        return None
    candidate = Path(sys.executable).parent / "data"
    try:
        candidate.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return candidate