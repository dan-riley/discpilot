"""Shared builders for the scan facts tests stand in for real discs with.

Each test file used to carry its own private TitleFacts/DiscFacts constructor and the copies
drifted apart (different defaults for chapters, video, disc type); the shape now lives here once.
The details-pane reader lives here too: every UI test that checks what the pane shows reads it
through the same walk of the stacked rows.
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


def pane_widgets(window):
    """Yield (object name, widget) for every widget the details pane lays out, in display order,
    descending into a one-line row's sub-layout. The pane is a stacked list of rows, not a tree."""
    from discpilot.ui.main_window import (
        _DETAIL_EDITOR_OBJECT,
        _DETAIL_FIELD_OBJECT,
        _DETAIL_NAME_OBJECT,
        _DETAIL_VALUE_OBJECT,
    )

    known = (_DETAIL_EDITOR_OBJECT, _DETAIL_FIELD_OBJECT, _DETAIL_NAME_OBJECT, _DETAIL_VALUE_OBJECT)

    def walk(layout):
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget()
            if widget is None:
                nested = item.layout()
                if nested is not None:
                    yield from walk(nested)
                continue
            if widget.objectName() in known:
                yield widget.objectName(), widget

    yield from walk(window.details_view.widget().layout())


def details_pairs(window):
    """The details pane's rows as (field, value) pairs, in display order: each bold field label
    followed by its value, read from a plain label or from the row's editor (a combo's current
    text, a line edit's text). A field may carry several values — the match list reads as one pair
    per match — and a one-line row nests its label and value in a sub-layout the walk descends
    into. The centred name heading carries no label and reads as the Name pair."""
    from PySide6.QtWidgets import QComboBox

    from discpilot.ui.main_window import _DETAIL_FIELD_OBJECT, _DETAIL_NAME_OBJECT

    pairs = []
    field = None
    for name, widget in pane_widgets(window):
        if name == _DETAIL_NAME_OBJECT:
            pairs.append(("Name", widget.text()))
        elif name == _DETAIL_FIELD_OBJECT:
            field = widget.text()
        elif field is not None:
            value = widget.currentText() if isinstance(widget, QComboBox) else widget.text()
            pairs.append((field, value))
    return pairs


def details_tooltips(window):
    """The pane's hover tips as (value, tip) pairs, for the values that carry one: each match line
    tips its source and the release a DVDCompare match came from."""
    from PySide6.QtWidgets import QComboBox

    from discpilot.ui.main_window import _DETAIL_EDITOR_OBJECT, _DETAIL_VALUE_OBJECT

    tips = []
    for name, widget in pane_widgets(window):
        if name not in (_DETAIL_VALUE_OBJECT, _DETAIL_EDITOR_OBJECT):
            continue
        tip = widget.toolTip()
        if not tip:
            continue
        value = widget.currentText() if isinstance(widget, QComboBox) else widget.text()
        tips.append((value, tip))
    return tips


def flag_checks(window):
    """The pane's MKV-flag checkboxes, in display order. The boxes carry their own object name, so
    the walk reads them straight from the stacked rows the way pane_widgets does."""
    from discpilot.ui.main_window import _DETAIL_FLAG_OBJECT

    def walk(layout):
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget()
            if widget is None:
                nested = item.layout()
                if nested is not None:
                    yield from walk(nested)
                continue
            if widget.objectName() == _DETAIL_FLAG_OBJECT:
                yield widget

    return list(walk(window.details_view.widget().layout()))