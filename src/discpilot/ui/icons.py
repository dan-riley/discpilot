"""The title tree's small painted pieces: kind icons and checkboxes."""

import sys
from dataclasses import replace
from pathlib import Path
from typing import Optional, Tuple

from PySide6.QtCore import QLineF, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPen, QPixmap

from discpilot.ui.theme import checkbox_ink

# The rip button's glyph is a bundled PNG and trimmed to its opaque content and scaled to RIP_ICON_SIZE tall.
RIP_ICON_SIZE = 28
# The style's icon-to-text spacing on a button is fixed and reads tight beside this wide glyph, so
# the icon's own box carries this much transparent padding on its right edge.
RIP_ICON_GAP = 8

_RIP_CACHE: Optional[Tuple[QPixmap, QSize]] = None

# Simple, recognizable silhouettes stroked at 16x16: a film frame for video, a speaker for audio,
# a subtitle bar, a paperclip for attachments, and a stacked list with a note for playlists.
_KIND_ICON_COLORS = {
    "Video": "#4f8fd6",
    "Audio": "#4faf6a",
    "Subtitles": "#d6a54f",
    "Attachments": "#9a9a9a",
    "Playlist": "#8f6fd6",
}
_FALLBACK_COLOR = "#9a9a9a"


def _draw_video(painter: QPainter) -> None:
    # A film strip: the frame with sprocket perforations along the top and bottom edges.
    painter.drawRoundedRect(QRectF(2, 4.5, 12, 7), 1.2, 1.2)
    for x in (4.3, 7.3, 10.3):
        painter.drawLine(QLineF(x, 6.1, x + 1.4, 6.1))
        painter.drawLine(QLineF(x, 9.9, x + 1.4, 9.9))


def _draw_audio(painter: QPainter) -> None:
    painter.drawPolygon(
        [
            QPointF(3, 6.5),
            QPointF(5.5, 6.5),
            QPointF(9, 3.5),
            QPointF(9, 12.5),
            QPointF(5.5, 9.5),
            QPointF(3, 9.5),
        ]
    )
    painter.drawArc(QRectF(9.5, 5.5, 4, 5), 60 * 16, 240 * 16)
    painter.drawArc(QRectF(11, 4.5, 3.5, 7), 60 * 16, 240 * 16)


def _draw_subtitles(painter: QPainter) -> None:
    # A caption box: the frame with two text lines toward the bottom, so it reads as captions.
    painter.drawRoundedRect(QRectF(2, 3.5, 12, 9), 1.5, 1.5)
    painter.drawLine(QLineF(4.5, 8.6, 11.5, 8.6))
    painter.drawLine(QLineF(4.5, 10.6, 9, 10.6))


def _draw_attachments(painter: QPainter) -> None:
    # A paperclip: two nested U-turns.
    painter.drawLine(QLineF(5, 6, 5, 12))
    painter.drawArc(QRectF(5, 10.5, 5, 4), 0, -180 * 16)
    painter.drawLine(QLineF(10, 9, 10, 5))
    painter.drawArc(QRectF(6.5, 2.5, 3.5, 4), 0, 180 * 16)
    painter.drawLine(QLineF(6.5, 4.5, 6.5, 8))


def _draw_playlist(painter: QPainter) -> None:
    painter.drawLine(QLineF(3, 4.5, 10, 4.5))
    painter.drawLine(QLineF(3, 7.5, 10, 7.5))
    painter.drawLine(QLineF(3, 10.5, 7.5, 10.5))
    painter.drawEllipse(QRectF(9.5, 9.5, 3.5, 3.5))
    painter.drawLine(QLineF(13, 11, 13, 5))


def _rip_icon_path() -> Path:
    # PyInstaller's onedir bundle exposes datas under sys._MEIPASS; a source run reads from the
    # package's own assets folder. _MEIPASS only exists when frozen.
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass is not None:
        return Path(meipass) / "discpilot" / "assets" / "rip_icon.png"
    return Path(__file__).resolve().parent.parent / "assets" / "rip_icon.png"


def _rip_trimmed() -> Tuple[QPixmap, QSize]:
    """The glyph trimmed to its opaque content, cached; the transparent margins would otherwise make
    the mark read small inside the button. The box is found on a small probe, not the full image."""
    global _RIP_CACHE
    if _RIP_CACHE is None:
        source = QPixmap(str(_rip_icon_path()))
        probe = source.scaledToWidth(128, Qt.TransformationMode.SmoothTransformation)
        image = probe.toImage()
        left, top, right, bottom = image.width(), image.height(), -1, -1
        for y in range(image.height()):
            for x in range(image.width()):
                if image.pixelColor(x, y).alpha() > 8:
                    left, top = min(left, x), min(top, y)
                    right, bottom = max(right, x), max(bottom, y)
        sx = source.width() / probe.width()
        sy = source.height() / probe.height()
        box = QRect(int(left * sx), int(top * sy), int((right - left + 1) * sx), int((bottom - top + 1) * sy))
        _RIP_CACHE = (source.copy(box), QSize(box.width(), box.height()))
    return _RIP_CACHE


_KIND_ICON_DRAWERS = {
    "Video": _draw_video,
    "Audio": _draw_audio,
    "Subtitles": _draw_subtitles,
    "Attachments": _draw_attachments,
    "Playlist": _draw_playlist,
}


def _device_pixel_ratio() -> float:
    """The primary screen's device pixel ratio, so a painted icon stays crisp at high scaling."""
    if QGuiApplication.instance() is None:
        return 1.0
    screen = QGuiApplication.primaryScreen()
    return screen.devicePixelRatio() if screen is not None else 1.0


def kind_icon(kind: str) -> QIcon:
    """A small picture icon identifying the track kind"""
    color = _KIND_ICON_COLORS.get(kind, _FALLBACK_COLOR)
    draw = _KIND_ICON_DRAWERS.get(kind)
    # Render at the screen's pixel ratio so strokes land on real device pixels instead of being
    # upscaled. Don't tag the pixmap with the ratio: QIcon::paint then scales by it a second time and
    # crops the icon once scaling is above 100%.
    dpr = _device_pixel_ratio()
    pixmap = QPixmap(int(16 * dpr), int(16 * dpr))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(dpr, dpr)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(QColor(color), 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if draw is not None:
            draw(painter)
        else:
            painter.drawEllipse(4, 4, 8, 8)
    finally:
        painter.end()
    return QIcon(pixmap)


def rip_icon() -> QIcon:
    """The rip button's glyph with the gap padding on its right so the label does not crowd it."""
    trimmed, _ = _rip_trimmed()
    dpr = _device_pixel_ratio()
    height = int(RIP_ICON_SIZE * dpr)
    scaled = trimmed.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation)
    gap = round(RIP_ICON_GAP * dpr)
    padded = QPixmap(scaled.width() + gap, height)
    padded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(padded)
    try:
        painter.drawPixmap(0, 0, scaled)
    finally:
        painter.end()
    return QIcon(padded)


def rip_icon_size() -> QSize:
    """The glyph's logical display size at RIP_ICON_SIZE, preserving its trimmed aspect plus the gap."""
    trimmed, _ = _rip_trimmed()
    width = round(RIP_ICON_SIZE * trimmed.width() / trimmed.height()) + RIP_ICON_GAP
    return QSize(width, RIP_ICON_SIZE)


CHECKBOX_SIZE = 14


def paint_checkbox(
    painter: QPainter,
    rect: QRectF,
    state: Qt.CheckState,
    enabled: bool,
    palette: QPalette,
    accent: Optional[QColor] = None,
) -> None:
    """Draw a checkbox in the palette's colors, so it follows the app's look rather than literals.
    `accent` paints a checked box's border and mark in a semantic hue — the keep/review color
    coding; an unchecked box keeps the palette's own ink."""
    ink = checkbox_ink(palette, enabled)
    if accent is not None and state == Qt.CheckState.Checked:
        ink = replace(ink, border=accent, mark=accent)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(ink.border, 1.2))
    painter.setBrush(ink.fill)
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
    if state == Qt.CheckState.Checked:
        painter.setPen(QPen(ink.mark, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        left = rect.left() + rect.width() * 0.22
        top = rect.top() + rect.height() * 0.52
        painter.drawPolyline(
            [
                QPointF(left, top),
                QPointF(left + rect.width() * 0.2, top + rect.height() * 0.2),
                QPointF(rect.right() - rect.width() * 0.18, rect.top() + rect.height() * 0.28),
            ]
        )
    painter.restore()