"""Shared builders for the scan facts tests stand in for real discs with.

Each test file used to carry its own private TitleFacts/DiscFacts constructor and the copies
drifted apart (different defaults for chapters, video, disc type); the shape now lives here once.
"""

from discpilot.discinfo import DiscFacts, TitleFacts, VideoFacts


def make_title(number=0, name="Title", duration=7200, size=None, source="", video="1920x1080",
               chapters=10, segment_map="", audio_tracks=(), subtitle_tracks=(), scan_id="scan-1"):
    """A scanned title; `video` is a resolution string, None or "" means no video track."""
    return TitleFacts(
        scan_local_key="{}:{:d}".format(scan_id, number),
        make_mkv_number=number,
        original_name=name,
        duration_seconds=duration,
        size_bytes=size,
        chapter_count=chapters,
        source_file=source,
        segment_map=segment_map,
        video=VideoFacts(resolution=video) if video else None,
        audio_tracks=tuple(audio_tracks),
        subtitle_tracks=tuple(subtitle_tracks),
    )


def make_disc(titles, label="", disc_type="", scan_id="scan-1"):
    return DiscFacts(scan_id=scan_id, source_kind="disc", disc_label=label, disc_type=disc_type, titles=tuple(titles))