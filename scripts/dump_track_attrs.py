#!/usr/bin/env python3
"""Diagnostic: dump every attribute the engine reports for each track.

Usage:

    python scripts/dump_track_attrs.py "file:/path/to/movie.mkv"
    python scripts/dump_track_attrs.py "iso:/path/to/movie.iso"
    python scripts/dump_track_attrs.py "disc:0"

Prints, for every title and track, the ap_iaStreamFlags bitmask decoded against
the AP_AVStreamFlag_* values, plus every non-empty AP_ItemAttributeId (1-50).
This is what we need to see how the engine represents a DTS core inside a
DTS-HD / TrueHD track when the source is a plain .mkv file.
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "makemkvcon-guiserver"))
from makemkvcon_guiserver import Session  # noqa: E402

# apdefs.h AP_AVStreamFlag_* values.
STREAM_FLAGS = (
    (1, "DirectorsComments"),
    (2, "AlternateDirectorsComments"),
    (4, "ForVisuallyImpaired"),
    (256, "CoreAudio"),
    (512, "SecondaryAudio"),
    (1024, "HasCoreAudio"),
    (2048, "DerivedStream"),
    (4096, "ForcedSubtitles"),
    (16384, "ProfileSecondaryStream"),
    (32768, "OffsetSequenceIdPresent"),
)

# apdefs.h AP_ItemAttributeId names for the ones we print.
ATTR_NAMES = {
    1: "Type", 2: "Name", 3: "LangCode", 4: "LangName", 5: "CodecId",
    6: "CodecShort", 7: "CodecLong", 12: "StreamTypeExtension", 13: "Bitrate",
    14: "AudioChannels", 15: "AngleInfo", 16: "SourceFileName",
    17: "AudioSampleRate", 18: "AudioSampleSize", 19: "VideoSize",
    20: "AspectRatio", 21: "FrameRate", 22: "StreamFlags", 23: "DateTime",
    24: "OriginalTitleId", 25: "SegmentsCount", 26: "SegmentsMap",
    27: "OutputFileName", 28: "MetadataLangCode", 29: "MetadataLangName",
    30: "TreeInfo", 31: "PanelTitle", 32: "VolumeName", 33: "OrderWeight",
    34: "OutputFormat", 35: "OutputFormatDesc", 36: "SeamlessInfo",
    37: "PanelText", 38: "MkvFlags", 39: "MkvFlagsText",
    40: "AudioChannelLayout", 41: "OutputCodecShort", 42: "OutputConversion",
    43: "OutSampleRate", 44: "OutSampleSize", 45: "OutChannels",
    46: "OutChannelLayoutName", 47: "OutChannelLayout", 48: "OutMixDesc",
    49: "Comment", 50: "OffsetSequenceId",
}


def decode_flags(value):
    try:
        flags = int(value)
    except (TypeError, ValueError):
        return "  <unparseable %r>" % (value,)
    names = [name for bit, name in STREAM_FLAGS if flags & bit]
    return "%d [%s]" % (flags, ", ".join(names) if names else "none")


def dump_track(number, track):
    print("  track %d:" % number)
    for attribute in sorted(ATTR_NAMES):
        try:
            value = track.info(attribute)
        except Exception as error:  # an attribute the engine rejects for tracks
            print("    %-20s <error: %s>" % (ATTR_NAMES[attribute], error))
            continue
        if attribute == 22:
            print("    %-20s %s" % (ATTR_NAMES[attribute], decode_flags(value)))
        elif value:
            print("    %-20s %r" % (ATTR_NAMES[attribute], value))


def dump_title(number, title):
    """Every non-empty title attribute — chapters, duration, size, exact size bytes,
    source file, segments count/map: the facts model's title-level inputs."""
    print("title %d:" % number)
    for attribute in sorted(ATTR_NAMES):
        try:
            value = title.info(attribute)
        except Exception as error:  # an attribute the engine rejects for titles
            print("    %-20s <error: %s>" % (ATTR_NAMES[attribute], error))
            continue
        if value:
            print("    %-20s %r" % (ATTR_NAMES[attribute], value))


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    source = argv[1]
    with Session() as session:
        titles = session.open(source)
        print("%d title(s) in %s" % (len(titles), source))
        for number, title in titles.items():
            print("title %d: name=%r source=%r output=%r"
                  % (number, title.name, title.source_file, title.output_name))
            dump_title(number, title)
            for track_number, track in title.tracks.items():
                dump_track(track_number, track)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))