#!/usr/bin/env python3
"""Diagnostic: fingerprint a disc and look it up on TheDiscDB through the catalog layer.

Usage:
    python scripts/thediscdb_lookup.py "D:\"
    python scripts/thediscdb_lookup.py --hash HEX

This is the checkpoint entry point for the fingerprint work (docs/auto-naming-plan.md): it exercises
the real integration path — the content-hash fingerprint over a disc's file layout, the TheDiscDB
GraphQL query, and the JSON cache — so a run on Windows confirms thediscdb.com is reachable, a real
disc's hash matches a record, and the cache directory is writable. The first form fingerprints the
disc at the given root (BDMV/STREAM or VIDEO_TS) and queries by its hash, falling back to the DVD
legacy hash when the new one finds nothing; the second queries a bare hash with no disc. Without a
scan there are no TitleFacts, so this prints the candidate discs and their title rows rather than
pairing them to ours.
"""
import os
import sys
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))

from discpilot.catalog.base import CatalogError
from discpilot.catalog.cache import FileCache, default_cache_dir
from discpilot.catalog.thediscdb import TheDiscDbCatalog
from discpilot.fingerprint import fingerprint_disc


def _format_duration(seconds):
    if seconds is None:
        return "?"
    return "{:d}:{:02d}:{:02d}".format(seconds // 3600, seconds % 3600 // 60, seconds % 60)


def _format_title(title, indent):
    parts = [
        "title {:d}".format(title.index),
        title.source_file or "-",
        _format_duration(title.duration_seconds),
        "{:,d}".format(title.size_bytes) if title.size_bytes is not None else "?",
        title.item_type or "-",
    ]
    if title.segment_map:
        parts.append("segments " + title.segment_map)
    if title.season is not None or title.episode is not None:
        season = title.season if title.season is not None else "?"
        episode = title.episode if title.episode is not None else "?"
        parts.append("S{}E{}".format(season, episode))
    print("{:s}{:s}".format(indent, "  ".join(parts)))
    if title.description:
        print("{:s}  {:s}".format(indent, title.description))


def _print_hits(hits):
    print("{:d} candidate disc(s)".format(len(hits)))
    for hit in hits:
        item = hit.item
        year = item.year if item.year is not None else "????"
        print("item: {} ({}) [{}] — tmdb {} imdb {} tvdb {}".format(
            item.title, year, item.item_type or "?",
            item.tmdb_id or "-", item.imdb_id or "-", item.tvdb_id or "-"))
        release = hit.release
        print("  release: {} [{}] ({:d} disc(s))".format(release.title, release.slug, len(release.discs)))
        disc = hit.disc
        print("  disc: {} ({}) hash {}".format(disc.name, disc.format, disc.content_hash))
        for title in disc.titles:
            _format_title(title, "    ")


def _lookup_by_fingerprint(catalog, fingerprint):
    """Candidate discs for the fingerprint's hashes: new first, DVD legacy only if the new misses."""
    hits = list(catalog.find_by_fingerprint(fingerprint.content_hash))
    if not hits and fingerprint.legacy_hash:
        print("new hash found nothing; trying the DVD legacy hash")
        hits = list(catalog.find_by_fingerprint(fingerprint.legacy_hash))
    return hits


def _diagnose_root(root):
    """Explain a 'no layout' result: is the folder readable, and does it hold a disc layout?"""
    path = Path(root)
    if not path.is_dir():
        print("  {:s} is not a directory".format(root), file=sys.stderr)
        return
    try:
        entries = sorted(path.iterdir(), key=lambda p: p.name)
    except OSError as error:
        print("  cannot read the folder", file=sys.stderr)
        _report_read_error(error)
        return
    subdirs = {p.name.upper(): p for p in entries if p.is_dir()}
    if "BDMV" in subdirs:
        _probe(subdirs["BDMV"] / "STREAM", "BDMV/STREAM")
    elif "VIDEO_TS" in subdirs:
        _probe(subdirs["VIDEO_TS"], "VIDEO_TS")
    else:
        names = ", ".join(sorted(p.name for p in subdirs.values())) or "(none)"
        print("  subdirectories: {:s}".format(names), file=sys.stderr)
        print("  no BDMV or VIDEO_TS folder here — it may be nested one level down,", file=sys.stderr)
        print("  or this is not the folder the ripper wrote the disc into", file=sys.stderr)


def _probe(folder, label):
    """Report whether the fingerprint's file folder is present and readable."""
    try:
        files = [p for p in folder.iterdir() if p.is_file()]
    except OSError as error:
        print("  {} is present but cannot be read".format(label), file=sys.stderr)
        _report_read_error(error)
        return
    print("  {} is present and readable with {:d} file(s)".format(label, len(files)), file=sys.stderr)
    print("  if the fingerprint still failed, a file inside may be unreadable or misnamed", file=sys.stderr)


def _report_read_error(error):
    print("  ({}: {})".format(type(error).__name__, error), file=sys.stderr)
    print("  a Windows long-path (260-char) limit or folder permissions are the usual causes", file=sys.stderr)


def _clean_root(root):
    """Strip trailing path separators so a pasted 'D:\\rips\\movie\\' fingerprints like 'D:\\rips\\movie'.

    A bare drive root ('D:\') is left intact: 'D:' means the current directory on D, not its root.
    """
    cleaned = root.rstrip("/\\")
    if len(cleaned) == 2 and cleaned[1] == ":":  # "D:" — keep the original "D:\"
        return root
    return cleaned or root


def main(argv):
    args = argv[1:]
    root = None
    content_hash = None
    if args and args[0] == "--hash":
        if len(args) != 2 or not args[1].strip():
            print(__doc__)
            return 2
        content_hash = args[1].strip()
    elif len(args) == 1:
        root = _clean_root(args[0])
    else:
        print(__doc__)
        return 2

    cache = FileCache(default_cache_dir())
    print("cache: {}".format(cache.root))
    catalog = TheDiscDbCatalog(cache=cache)
    try:
        if root is not None:
            fingerprint = fingerprint_disc(root)
            if fingerprint is None:
                print("no BDMV/STREAM or VIDEO_TS layout with content under {:s}".format(root), file=sys.stderr)
                _diagnose_root(root)
                return 1
            print("layout: {}".format(fingerprint.layout))
            print("files: {:d}".format(fingerprint.file_count))
            print("hash: {}".format(fingerprint.content_hash))
            if fingerprint.legacy_hash:
                print("legacy hash: {}".format(fingerprint.legacy_hash))
            hits = _lookup_by_fingerprint(catalog, fingerprint)
        else:
            hits = list(catalog.find_by_fingerprint(content_hash))
        _print_hits(hits)
    except CatalogError as error:
        print("lookup failed: {:s}".format(str(error)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))