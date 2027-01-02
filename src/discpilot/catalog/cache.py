"""A small JSON cache for catalog responses: TTL per read, namespace versions, hash keys.

Catalog data changes rarely and dvdcompare.net asks to be respected, so fetched pages are kept
for a TTL (30 days for DVDCompare, per docs/auto-naming-plan.md). A namespace version marker lets
a source-library upgrade that changes the serialized shape wipe the namespace instead of serving
stale parses. The root directory is injected so tests never touch the real cache;
default_cache_dir() picks `data/cache` next to the executable in a portable build and OS
conventions otherwise, without importing Qt.
"""

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from ..paths import portable_data_dir


def default_cache_dir() -> Path:
    """DiscPilot's cache directory: `data/cache` next to the executable in a portable build,
    by OS convention otherwise (Qt is deliberately not imported here)."""
    portable = portable_data_dir()
    if portable is not None:
        return portable / "cache"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "DiscPilot" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "DiscPilot"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "discpilot"


class FileCache:
    """JSON files under one root: get/set with a TTL, plus namespace versioning."""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    @property
    def root(self) -> Path:
        return self._root

    def get(self, namespace: str, key: str, ttl_days: float) -> Optional[Dict[str, Any]]:
        """The stored value, or None when absent, expired, or unreadable."""
        path = self._path(namespace, key)
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            fetched = datetime.fromisoformat(raw["fetched_at"])
            age_days = (datetime.now(timezone.utc) - fetched).total_seconds() / 86400
            if age_days > ttl_days:
                self._remove(path)
                return None
            return raw["data"]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError):
            self._remove(path)
            return None

    def set(self, namespace: str, key: str, data: Dict[str, Any]) -> None:
        """Store `data` with the current time as its fetch stamp. Best-effort: a write that fails
        — a full disk, or a `clear()` racing a fetch in flight — only means re-fetching next time."""
        path = self._path(namespace, key)
        payload = {"fetched_at": datetime.now(timezone.utc).isoformat(), "data": data}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def clear(self) -> int:
        """Drop every cached entry and return how many stood. The version markers go with them:
        each namespace's `ensure_version` rewrites its marker on the next use, and every source
        re-fetches what it needs."""
        if not self._root.exists():
            return 0
        entries = list(self._root.rglob("*.json"))
        shutil.rmtree(self._root, ignore_errors=True)
        return len(entries)

    def ensure_version(self, namespace: str, version: str) -> None:
        """Wipe `namespace` when the recorded version differs from `version`.

        Callers pass the version of whatever produced the payloads (a source library's version plus
        DiscPilot's own serialization shape), so a change there invalidates the cache without the
        user having to clear it by hand.
        """
        ns_dir = self._root / namespace
        marker = ns_dir / "_version.txt"
        recorded: Optional[str] = None
        if marker.exists():
            try:
                recorded = marker.read_text(encoding="utf-8").strip()
            except OSError:
                recorded = None
        if recorded == version:
            return
        if ns_dir.exists():
            shutil.rmtree(ns_dir, ignore_errors=True)
        ns_dir.mkdir(parents=True, exist_ok=True)
        try:
            marker.write_text(version, encoding="utf-8")
        except OSError:
            pass  # a marker that cannot be written only means the next run wipes again

    @staticmethod
    def hash_key(value: str) -> str:
        """A filesystem-safe SHA1 key for arbitrary strings."""
        return hashlib.sha1(value.encode("utf-8")).hexdigest()

    def _path(self, namespace: str, key: str) -> Path:
        return self._root / namespace / "{}.json".format(key)

    @staticmethod
    def _remove(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass