#!/usr/bin/env python3
"""Diagnostic: look a title up on dvdcompare.net through the catalog layer.

Usage:
    python scripts/dvdcompare_lookup.py "movie title"
    python scripts/dvdcompare_lookup.py --id 12345

This is the checkpoint entry point for the catalog work (docs/auto-naming-plan.md): it exercises
the real integration path — dvdcompare-scraper, request pacing, and the JSON cache — so a run on
Windows confirms the site is reachable from DiscPilot's environment, requests are paced, and the
cache directory is writable. Searching prints every candidate film page, then fetches the first
candidate (or --id) and prints its releases, discs, and features. Requests take at least 3 seconds
between them; box-set pointer resolution may fetch additional pages inside one lookup.
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))

from discpilot.catalog.base import CatalogError
from discpilot.catalog.cache import FileCache, default_cache_dir
from discpilot.catalog.dvdcompare import DvdCompareCatalog


def _format_duration(seconds):
    if seconds is None:
        return "?"
    return "{:d}:{:02d}:{:02d}".format(seconds // 3600, seconds % 3600 // 60, seconds % 60)


def _format_feature(feature, indent):
    flags = []
    if feature.is_play_all:
        flags.append("play-all")
    if feature.feature_type:
        flags.append(feature.feature_type)
    if feature.commentary:
        flags.append("commentary: {:s}".format(feature.commentary))
    if feature.pointer_fid:
        flags.append("-> fid {:d}".format(feature.pointer_fid))
    suffix = "  [{}]".format(", ".join(flags)) if flags else ""
    duration = _format_duration(feature.runtime_seconds)
    if feature.runtime_parts_seconds:
        duration = " + ".join(_format_duration(part) for part in feature.runtime_parts_seconds)
    print("{:s}{:s}  {:>9}{}".format(indent, feature.title, duration, suffix))
    for child in feature.children:
        _format_feature(child, indent + "    ")


def _print_film(film):
    header = "{} ({})".format(film.title, film.year if film.year is not None else "????")
    print("film {}: {} — {:d} release(s)".format(film.film_id, header, len(film.releases)))
    if film.imdb_id:
        print("  imdb: {}".format(film.imdb_id))
    for release in film.releases:
        print("  release: {} [{}]".format(release.name, release.year if release.year is not None else "????"))
        for commentary in release.commentaries:
            print("    commentary: {:s}".format(commentary.title))
        for label, text in release.sections:
            print("    {:s}: {:s}".format(label, text.replace("\n", " | ")))
        for disc in release.discs:
            film_marker = " [film]" if disc.is_film else ""
            print("    disc {} ({}){:s}".format(disc.number, disc.format, film_marker))
            for feature in disc.features:
                _format_feature(feature, "      ")
            for commentary in disc.commentaries:
                print("      commentary: {:s}".format(commentary.title))


def main(argv):
    args = argv[1:]
    film_id = None
    query = None
    if args and args[0] == "--id":
        if len(args) != 2 or not args[1].isdigit():
            print(__doc__)
            return 2
        film_id = int(args[1])
    elif len(args) == 1:
        query = args[0]
    else:
        print(__doc__)
        return 2

    cache = FileCache(default_cache_dir())
    print("cache: {}".format(cache.root))
    catalog = DvdCompareCatalog(cache=cache)
    try:
        if film_id is not None:
            _print_film(catalog.get_film(film_id))
            return 0
        results = catalog.search(query)
        print('search {!r}: {:d} result(s)'.format(query, len(results)))
        for result in results:
            year = result.year if result.year is not None else "????"
            disc_format = result.disc_format or ""
            print("  {:<8} {:<58.58} {:<6} {}".format(result.film_id if result.film_id is not None else "?",
                                                      result.title, year, disc_format))
        if not results:
            return 0
        first = results[0]
        if first.film_id is None:
            print("first result has no film id; nothing to fetch")
            return 0
        print()
        _print_film(catalog.get_film(first.film_id))
    except CatalogError as error:
        print("lookup failed: {:s}".format(str(error)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))