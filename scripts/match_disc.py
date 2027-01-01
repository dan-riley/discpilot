#!/usr/bin/env python3
"""Diagnostic: scan a source and print how it matches against DVDCompare.

Usage:
    python scripts/match_disc.py "disc:0"
    python scripts/match_disc.py "disc:0" "American Pie"
    python scripts/match_disc.py "disc:0" --fingerprint "D:\"
    python scripts/match_disc.py "file:/path/to/movie/folder" "Movie Name"

This is the checkpoint entry point for the matching work (docs/auto-naming-plan.md): scan a real disc,
run the matching funnel, and see which film page, release and disc it chose and how each scanned title
paired to the catalog's features — without the UI. Give the film title as the second argument for a
reliable search; without one the query is derived from the disc's label (or, failing that, its longest
title's name). Requests to dvdcompare.net are paced at 3+ seconds and film pages are cached, so a run
on Windows confirms the site is reachable, the funnel narrows to the right page, and runtime pairing
looks right on a real disc.

The classification's commentary identification runs alongside the match, and the run ends with the
identifications it landed: which audio track of which title is a commentary, with the catalog's
label when it has one, and the signal each identification rests on.

The TheDiscDB precision layer runs alongside, and fingerprinting is its primary identification path:
a 'file:' source carries its own folder and fingerprints it, while any other source fingerprints the
folder given with --fingerprint ROOT (the disc's mount point on Linux, the drive-letter path on
Windows) — a scan string like "disc:0" does not say where the disc's files live. With no folder to
walk, or a folder without a fingerprintable layout, the lookup falls back to the title-size probe,
which the scan alone supports. A precision hit shows as the selected evidence for the titles it
paired exactly, and lifts the disc confidence when it pairs all of them. A TheDiscDB failure never
sinks the run — it is reported and the DVDCompare match proceeds without it.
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
from discpilot.catalog.thediscdb import PAIRED_BY_SIZE, TheDiscDbCatalog
from discpilot.classify import classify_disc
from discpilot.commentary import identify_commentaries
from discpilot.discinfo import disc_facts
from discpilot.engine.adapter import EngineAdapter
from discpilot.fingerprint import fingerprint_disc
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
        if tm.precision is not None:
            row = tm.precision.discdb_title
            how = "size" if tm.precision.matched_by == PAIRED_BY_SIZE else "dur+m2ts"
            discdb = "{} ({:d}) via {:s}".format(row.item_type or "?", row.index, how)
        else:
            discdb = "-"
        rows.append((title.make_mkv_number, title.original_name, feature,
                     _format_duration(title.duration_seconds), delta, confidence, discdb))
    return rows


def _precision_lookup(source, facts, cache, fingerprint_root=None):
    """Trusted TheDiscDB candidates for the disc, best-first; () on a miss or a failure.

    Fingerprinting is the primary identification path — TheDiscDbCatalog.lookup tries it first and
    falls back to the title-size probe only when it is absent or finds nothing. A 'file:' source
    carries its own folder, so it fingerprints itself; any other source fingerprints the folder
    given with --fingerprint ROOT, since a scan string like "disc:0" does not say where the disc's
    files live. With no folder to walk, the lookup runs on title sizes alone — the scan already
    carries them. A failure here is reported and never fatal: the precision layer upgrades the
    match when it hits, and its absence must not sink the DVDCompare result.
    """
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


def _print_precision(match):
    winner = match.precision
    if winner is None:
        print("TheDiscDB: no candidate disc")
        print()
        return
    item = winner.item
    year = str(item.year) if item.year is not None else "????"
    print("TheDiscDB: {:s} ({:s}) [{:s}] found by {:s}".format(item.title, year, item.item_type or "?", winner.found_by))
    print("  tmdb {:s} imdb {:s} tvdb {:s}".format(item.tmdb_id or "-", item.imdb_id or "-", item.tvdb_id or "-"))
    print("  release: {:s} — disc: {:s} ({:s})".format(winner.release.title, winner.disc.name, winner.disc.format))
    print("  {:d} exact size hit(s), {:d} title pairing(s)".format(winner.exact_size_hits, len(winner.pairings)))
    print()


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
    query = args[1] if len(args) > 1 else None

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
    print("scan: {:s} — {:d} title(s)".format(source, len(facts.titles)))

    cache = FileCache(default_cache_dir())
    print("cache: {}".format(cache.root))
    catalog = DvdCompareCatalog(cache=cache)
    precision = _precision_lookup(source, facts, cache, fingerprint_root)

    try:
        match = match_disc(facts, catalog, query=query, precision=precision)
    except CatalogError as error:
        print("match failed: {:s}".format(str(error)), file=sys.stderr)
        return 1

    print("query: {:s}".format(match.query or "(none derived)"))
    print("confidence: {:s}".format(match.confidence))
    print()
    _print_precision(match)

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

    header = "{:<4} {:<30} {:<30} {:>9} {:>6} {:>5} {:<20}".format(
        "#", "Scanned title", "Matched feature", "Runtime", "Delta", "Conf", "TheDiscDB")
    print(header)
    print("-" * len(header))
    for number, original, feature, runtime, delta, confidence, discdb in _match_rows(facts, match):
        print("{:<4d} {:<30.30} {:<30.30} {:>9} {:>6} {:>5} {:<20.20}".format(
            number, original, feature, runtime, delta, confidence, discdb))
    print()

    if match.evidence:
        print("evidence:")
        for line in match.evidence:
            print("  - {:s}".format(line))

    identifications = identify_commentaries(facts, match, classify_disc(facts, match))
    if identifications:
        print()
        print("commentary identifications:")
        for title in facts.titles:
            for item in identifications.get(title.scan_local_key, ()):
                print("  title {:d} ({:s}): track {:d} — {:s} [{:s}]".format(
                    title.make_mkv_number, title.original_name, item.track_number,
                    item.label or "(unlabelled)", item.basis))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))