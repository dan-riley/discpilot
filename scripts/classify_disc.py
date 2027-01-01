#!/usr/bin/env python3
"""Diagnostic: scan a source and print the classification of every title.

Usage:

    python scripts/classify_disc.py "disc:0"
    python scripts/classify_disc.py "file:/path/to/movie/folder" "Movie Name"
    python scripts/classify_disc.py "disc:0" "Movie Name" --fingerprint "D:\"

With a film title as the second argument the scan is also matched against DVDCompare, and the
TheDiscDB precision layer runs alongside (a 'file:' source fingerprints its own folder; any other
source fingerprints the folder given with --fingerprint ROOT, or falls back to title sizes). The
assessments consume the match — extras take their feature's category, competing cuts cite what
they matched, clutter exempts identified titles — and the Match column shows what each title
paired to. Without a query the classification runs on the scan alone.

This is the checkpoint entry point for the classification work (docs/auto-naming-plan.md): scan a
real disc and see the assessments — category, selection recommendation, evidence — without the UI.
"""
import os
import sys
import uuid

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))
sys.path.insert(0, os.path.join(_ROOT, "makemkvcon-guiserver"))

from discpilot.catalog.base import CatalogError
from discpilot.catalog.cache import FileCache, default_cache_dir
from discpilot.catalog.dvdcompare import DvdCompareCatalog
from discpilot.catalog.thediscdb import TheDiscDbCatalog
from discpilot.classify import classify_disc
from discpilot.discinfo import disc_facts
from discpilot.engine.adapter import EngineAdapter
from discpilot.fingerprint import fingerprint_disc
from discpilot.matcher import match_disc


def _format_duration(seconds):
    if seconds is None:
        return "?"
    return "{:d}:{:02d}:{:02d}".format(seconds // 3600, seconds % 3600 // 60, seconds % 60)


def _format_size(size_bytes):
    if size_bytes is None:
        return "?"
    return "{:.1f} GB".format(size_bytes / 1000 ** 3)


def _precision_lookup(source, facts, cache, fingerprint_root=None):
    """Trusted TheDiscDB candidates for the disc, best-first; () on a miss or a failure."""
    source_kind, _, remainder = source.partition(":")
    root = fingerprint_root or (remainder if source_kind == "file" else "")
    fingerprint = None
    if root:
        fingerprint = fingerprint_disc(root)
        if fingerprint is None:
            print("TheDiscDB: no fingerprintable layout under {:s}; falling back to title sizes".format(root),
                  file=sys.stderr)
    else:
        print("TheDiscDB: no folder to fingerprint ({:s} source; pass --fingerprint ROOT for a disc); "
              "looking up by title sizes".format(source_kind), file=sys.stderr)
    catalog = TheDiscDbCatalog(cache=cache)
    try:
        return catalog.lookup(facts, fingerprint=fingerprint)
    except CatalogError as error:
        print("TheDiscDB lookup failed: {:s} — continuing without the precision layer".format(error),
              file=sys.stderr)
        return ()


def _match_summary(match):
    paired = sum(1 for tm in match.title_matches if tm.selected is not None)
    return "match: confidence {:s}; {:d}/{:d} title(s) paired".format(match.confidence, paired, len(match.title_matches))


def main(argv):
    args = argv[1:]
    fingerprint_root = None
    if "--fingerprint" in args:
        index = args.index("--fingerprint")
        if index + 1 >= len(args):
            print(__doc__)
            return 2
        fingerprint_root = args[index + 1]
        args = args[:index] + args[index + 2:]
    if not args or len(args) > 2:
        print(__doc__)
        return 2
    source = args[0]
    query = args[1] if len(args) == 2 else None
    source_kind = source.split(":", 1)[0] if ":" in source else "disc"
    adapter = EngineAdapter(on_message=lambda message: None, on_progress=lambda progress: None)
    try:
        titles, disc_label = adapter.scan(source)
    except Exception as error:  # diagnostics should report, not traceback
        print("scan failed: {:s}".format(str(error)), file=sys.stderr)
        return 1
    finally:
        adapter.close()
    facts = disc_facts(str(uuid.uuid4()), source_kind, titles, disc_label=disc_label)

    match = None
    if query is not None:
        cache = FileCache(default_cache_dir())
        catalog = DvdCompareCatalog(cache=cache)
        precision = _precision_lookup(source, facts, cache, fingerprint_root)
        try:
            match = match_disc(facts, catalog, query=query, precision=precision)
        except CatalogError as error:
            print("match failed: {:s} — classifying without the match".format(str(error)), file=sys.stderr)
        else:
            print(_match_summary(match))

    matches_by_key = {tm.scan_local_key: tm for tm in match.title_matches} if match is not None else {}
    assessments = {assessment.scan_local_key: assessment for assessment in classify_disc(facts, match)}
    header = "{:<4} {:<38} {:<12} {:<10} {:<10} {:<14} {:<7} {:<30} {}".format(
        "#", "Name", "Source", "Duration", "Size", "Classification", "Select", "Match", "Evidence"
    )
    print(header)
    print("-" * len(header))
    for title in facts.titles:
        assessment = assessments[title.scan_local_key]
        tm = matches_by_key.get(title.scan_local_key)
        matched = tm.selected.label if tm is not None and tm.selected is not None else "-"
        print("{:<4d} {:<38.38} {:<12} {:<10} {:<10} {:<14} {:<7} {:<30.30} {}".format(
            title.make_mkv_number,
            title.original_name,
            title.source_file,
            _format_duration(title.duration_seconds),
            _format_size(title.size_bytes),
            assessment.classification,
            assessment.selection_recommendation,
            matched,
            "; ".join(assessment.evidence),
        ))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))