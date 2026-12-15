#!/usr/bin/env python3
"""Diagnostic: scan a source and print the classification of every title.

Usage:

    python scripts/classify_disc.py "disc:0"
    python scripts/classify_disc.py "iso:/path/to/movie.iso"
    python scripts/classify_disc.py "file:/path/to/movie.mkv"

This is the checkpoint entry point for the classification work (docs/auto-naming-plan.md): scan a
real disc and see the assessments — category, selection recommendation, evidence — without the UI.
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


def _format_duration(seconds):
    if seconds is None:
        return "?"
    return "{:d}:{:02d}:{:02d}".format(seconds // 3600, seconds % 3600 // 60, seconds % 60)


def _format_size(size_bytes):
    if size_bytes is None:
        return "?"
    return "{:.1f} GB".format(size_bytes / 1000 ** 3)


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    source = argv[1]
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
    assessments = {assessment.scan_local_key: assessment for assessment in classify_disc(facts)}
    header = "{:<4} {:<38} {:<12} {:<10} {:<10} {:<14} {:<7} {}".format(
        "#", "Name", "Source", "Duration", "Size", "Classification", "Select", "Evidence"
    )
    print(header)
    print("-" * len(header))
    for title in facts.titles:
        assessment = assessments[title.scan_local_key]
        print("{:<4d} {:<38.38} {:<12} {:<10} {:<10} {:<14} {:<7} {}".format(
            title.make_mkv_number,
            title.original_name,
            title.source_file,
            _format_duration(title.duration_seconds),
            _format_size(title.size_bytes),
            assessment.classification,
            assessment.selection_recommendation,
            "; ".join(assessment.evidence),
        ))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))