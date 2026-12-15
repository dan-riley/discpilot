#!/usr/bin/env python3
"""Diagnostic: scan a source and print how it matches against DVDCompare.

Usage:
    python scripts/match_disc.py "disc:0"
    python scripts/match_disc.py "disc:0" "American Pie"
    python scripts/match_disc.py "file:/path/to/movie/folder" "Movie Name"

This is the checkpoint entry point for the matching work (docs/auto-naming-plan.md): scan a real disc,
run the matching funnel, and see which film page, release and disc it chose and how each scanned title
paired to the catalog's features — without the UI. Give the film title as the second argument for a
reliable search; without one the query is derived from the disc's label (or, failing that, its longest
title's name). Requests to dvdcompare.net are paced at 3+ seconds and film pages are cached, so a run
on Windows confirms the site is reachable, the funnel narrows to the right page, and runtime pairing
looks right on a real disc.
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
from discpilot.discinfo import disc_facts
from discpilot.engine.adapter import EngineAdapter
from discpilot.matcher import match_disc


def _format_duration(seconds):
    if seconds is None:
        return "?"
    return "{:d}:{:02d}:{:02d}".format(seconds // 3600, seconds % 3600 // 60, seconds % 60)


def _print_candidates(match):
    print("candidate pages: {:d}".format(len(match.candidates)))
    chosen_id = match.film.film_id if match.film is not None else None
    for rank, result in enumerate(match.candidates):
        marker = "  <- chosen" if chosen_id is not None and result.film_id == chosen_id else ""
        year = result.year if result.year is not None else "????"
        print("  {:d}. {:<8} {:<48.48} {:<6} {:<12}{}".format(
            rank + 1,
            result.film_id if result.film_id is not None else "?",
            result.title,
            year,
            result.disc_format or "-",
            marker,
        ))


def _match_rows(disc, match):
    rows = []
    for title, tm in zip(disc.titles, match.title_matches):
        feature = tm.feature.title if tm.feature is not None else "-"
        if tm.selected is None and tm.candidates:
            if tm.runtime_delta is None:
                feature = "(all close features taken)"
            else:
                feature = "(ambiguous: {} option{})".format(len(tm.candidates), "" if len(tm.candidates) == 1 else "s")
        delta = "{:d}s".format(tm.runtime_delta) if tm.runtime_delta is not None else "-"
        confidence = "{:.2f}".format(tm.selected.confidence) if tm.selected is not None and tm.selected.confidence is not None else "-"
        rows.append((title.make_mkv_number, title.original_name, feature,
                     _format_duration(title.duration_seconds), delta, confidence))
    return rows


def main(argv):
    args = argv[1:]
    if not args or len(args) > 2:
        print(__doc__)
        return 2
    source = args[0]
    query = args[1] if len(args) > 1 else None

    source_kind = source.split(":", 1)[0] if ":" in source else "disc"
    adapter = EngineAdapter(on_message=lambda message: None, on_progress=lambda progress: None)
    try:
        titles = adapter.scan(source)
    except Exception as error:  # diagnostics should report, not traceback
        print("scan failed: {:s}".format(str(error)), file=sys.stderr)
        return 1
    finally:
        adapter.close()

    facts = disc_facts(str(uuid.uuid4()), source_kind, titles)
    print("scan: {:s} — {:d} title(s)".format(source, len(facts.titles)))

    cache = FileCache(default_cache_dir())
    print("cache: {}".format(cache.root))
    catalog = DvdCompareCatalog(cache=cache)

    try:
        match = match_disc(facts, catalog, query=query)
    except CatalogError as error:
        print("match failed: {:s}".format(str(error)), file=sys.stderr)
        return 1

    print("query: {:s}".format(match.query or "(none derived)"))
    print("confidence: {:s}".format(match.confidence))
    print()

    if match.film is not None:
        _print_candidates(match)
        print()
        year = str(match.film.year) if match.film.year is not None else "????"
        film_id = str(match.film.film_id) if match.film.film_id is not None else "?"
        print("matched film: {:s} ({:s}) — film {:s}".format(match.film.title, year, film_id))
        if match.release is not None:
            print("  release: {:s}".format(match.release.name))
        if match.disc is not None:
            print("  disc: {:d} ({:s})".format(match.disc.number, match.disc.format))
        print()

    header = "{:<4} {:<30} {:<30} {:>9} {:>6} {:>5}".format("#", "Scanned title", "Matched feature", "Runtime", "Delta", "Conf")
    print(header)
    print("-" * len(header))
    for number, original, feature, runtime, delta, confidence in _match_rows(facts, match):
        print("{:<4d} {:<30.30} {:<30.30} {:>9} {:>6} {:>5}".format(
            number, original, feature, runtime, delta, confidence))
    print()

    if match.evidence:
        print("evidence:")
        for line in match.evidence:
            print("  - {:s}".format(line))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))