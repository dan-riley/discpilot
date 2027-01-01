#!/usr/bin/env python3
"""Diagnostic: scan a source and print the name proposals for each layout preset.

Usage:

    python scripts/name_disc.py "disc:0"
    python scripts/name_disc.py --style kodi "disc:0"
    python scripts/name_disc.py "file:/path/to/movie.mkv"

This is the checkpoint entry point for the naming work (docs/auto-naming-plan.md): scan a real
disc, classify it, and see the proposals — library folder, per-title filename, extras placement —
for Jellyfin, Kodi and Plex without the UI. Catalog matching is not wired into this checkpoint
yet, so the names fall back to the disc's own label and title names and the extras file under
"Other" until the pipeline wiring (step 10a) carries matches through.
"""
import os
import sys
import uuid

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))
sys.path.insert(0, os.path.join(_ROOT, "makemkvcon-guiserver"))

from discpilot.classify import classify_disc
from discpilot.discinfo import disc_facts
from discpilot.engine.adapter import EngineAdapter
from discpilot.naming import STYLES, get_style, propose_names


def main(argv):
    args = list(argv[1:])
    style_key = None
    if args and args[0] == "--style":
        if len(args) < 2:
            print(__doc__)
            return 2
        style_key = args[1]
        args = args[2:]
    if len(args) != 1:
        print(__doc__)
        return 2
    try:
        style = get_style(style_key) if style_key else None
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    source = args[0]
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
    assessments = classify_disc(facts)
    styles = [style] if style is not None else [STYLES[key] for key in ("jellyfin", "kodi", "plex")]
    for style in styles:
        naming = propose_names(facts, assessments, style)
        print("== {:s} — {:s}".format(style.server, naming.folder or "(nothing to name)"))
        header = "{:<4} {:<38} {:<14} {}".format("#", "Name", "Category", "Output")
        print(header)
        print("-" * len(header))
        for title, proposal in zip(facts.titles, naming.proposals):
            location = proposal.filename_stem + ".mkv"
            if proposal.output_subfolder:
                location = proposal.output_subfolder + "/" + location
            print("{:<4d} {:<38.38} {:<14} {}".format(
                title.make_mkv_number,
                title.original_name,
                proposal.category,
                location,
            ))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))