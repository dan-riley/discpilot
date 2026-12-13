"""TheDiscDB content hashes: a disc's identity from its file layout, before it is ripped.

TheDiscDB identifies discs by a "content hash": MD5 over each file's size as an 8-byte little-endian
integer, files sorted by name — BDMV/STREAM/*.m2ts for Blu-ray/4K, and the .IFO/.BUP/.VOB files
directly in VIDEO_TS for DVD (the recipe from TheDiscDB's optical-disc-manifest spec). Only file
metadata is read, so sizes are unaffected by AACS encryption and an encrypted disc still fingerprints.

The recipe is ported from ShelfRip (discdb.py, MIT — see THIRD_PARTY_NOTICES.md). DVDs also carry a
legacy_hash over *all* files in VIDEO_TS when it differs, for discs cataloged under the old
all-files recipe; lookups try the new hash first (ShelfRip/docs/dvd-fingerprints.md).
"""

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple, Union

# The standard disc folders, and the file selection within each, per TheDiscDB's fingerprint spec.
_BD_DIR = "BDMV"
_BD_STREAM = "STREAM"
_BD_EXT = (".m2ts",)
_DVD_DIR = "VIDEO_TS"
_DVD_EXT = (".ifo", ".bup", ".vob")


@dataclass(frozen=True)
class DiscFingerprint:
    """One disc's TheDiscDB identity.

    `content_hash` is the upper-case hex MD5 the catalog matches on; `layout` is "bluray" or "dvd";
    `file_count` is how many files the hash covers. `legacy_hash` is set only for DVDs whose
    all-files hash differs from the current recipe's — older catalog records may carry that one.
    """

    content_hash: str
    layout: str
    file_count: int
    legacy_hash: Optional[str] = None


def fingerprint_disc(root: Union[str, Path]) -> Optional[DiscFingerprint]:
    """Fingerprint the disc mounted at `root` (e.g. "D:\\" or a mount point), or None.

    None means the root has neither a BDMV/STREAM nor a VIDEO_TS layout with the expected files —
    the caller falls through to the title-size lookup rather than failing. File metadata only:
    nothing here reads file contents, so encryption does not matter.
    """
    base = Path(root)
    for directory, extensions, layout in (
        ((_BD_DIR, _BD_STREAM), _BD_EXT, "bluray"),
        ((_DVD_DIR,), _DVD_EXT, "dvd"),
    ):
        try:
            found = _disc_directory(base, *directory)
            if found is None:
                continue
            names = _fingerprint_files(found, extensions)
            if not names:
                continue
            sizes = {name: _size_of(found / name) for name in names}
            content = _hash_sizes(sizes, names)
            fingerprint = DiscFingerprint(content_hash=content, layout=layout, file_count=len(names))
            if layout == "dvd":
                # The legacy recipe hashed every file in VIDEO_TS; keep it as a lookup hint.
                legacy_names = _all_file_names(found)
                legacy = _hash_sizes({name: _size_of(found / name) for name in legacy_names}, legacy_names)
                if legacy != content:
                    fingerprint = DiscFingerprint(
                        content_hash=content, layout=layout, file_count=len(names), legacy_hash=legacy
                    )
            return fingerprint
        except OSError:
            return None
    return None


def _disc_directory(root: Path, *parts: str) -> Optional[Path]:
    """Find standard disc folders even on case-sensitive mounts with lower-case names.

    Returns None when a part is missing or ambiguous (several case-insensitive matches), because
    guessing which folder is the disc's would fingerprint the wrong files.
    """
    current = root
    for part in parts:
        exact = current / part
        if exact.is_dir():
            current = exact
            continue
        try:
            matches = [p for p in current.iterdir() if p.name.upper() == part.upper() and p.is_dir()]
        except OSError:
            return None
        if len(matches) != 1:
            return None
        current = matches[0]
    return current


def _fingerprint_files(directory: Path, extensions: Tuple[str, ...]) -> Tuple[str, ...]:
    """The files a fingerprint covers, sorted by name: `extensions` matches, case-insensitive."""
    return tuple(
        sorted(name for name in _all_file_names(directory) if name.lower().endswith(extensions))
    )


def _all_file_names(directory: Path) -> Tuple[str, ...]:
    return tuple(sorted(p.name for p in directory.iterdir() if p.is_file()))


def _size_of(path: Path) -> int:
    return path.stat().st_size


def _hash_sizes(sizes: Dict[str, int], names: Sequence[str]) -> str:
    """MD5 over each file's size as an 8-byte little-endian integer, files in the given order."""
    payload = b"".join(struct.pack("<Q", sizes[name]) for name in names)
    return hashlib.md5(payload, usedforsecurity=False).hexdigest().upper()