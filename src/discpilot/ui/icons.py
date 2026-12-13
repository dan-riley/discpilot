"""The title tree's small painted pieces: kind icons and checkboxes."""

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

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
    painter.drawRoundedRect(QRectF(2.5, 4, 11, 8), 1.5, 1.5)
    painter.drawLine(QLineF(5.5, 4, 5.5, 12))
    painter.drawLine(QLineF(10.5, 4, 10.5, 12))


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
    painter.drawArc(QRectF(11.5, 3.5, 4, 9), 60 * 16, 240 * 16)


def _draw_subtitles(painter: QPainter) -> None:
    painter.drawRoundedRect(QRectF(2.5, 4, 11, 8), 1.5, 1.5)
    painter.drawLine(QLineF(4.5, 8, 8.5, 8))
    painter.drawLine(QLineF(10, 8, 11.5, 8))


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


_KIND_ICON_DRAWERS = {
    "Video": _draw_video,
    "Audio": _draw_audio,
    "Subtitles": _draw_subtitles,
    "Attachments": _draw_attachments,
    "Playlist": _draw_playlist,
}


def kind_icon(kind: str) -> QIcon:
    """A small picture icon identifying the track kind"""
    color = _KIND_ICON_COLORS.get(kind, _FALLBACK_COLOR)
    draw = _KIND_ICON_DRAWERS.get(kind)
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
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


CHECKBOX_SIZE = 14


def paint_checkbox(
    painter: QPainter, rect: QRectF, state: Qt.CheckState, enabled: bool) -> None:
    """Draw a checkbox: the classic light look — white base, gray border, dark mark — to sit on the
    tree's light rows."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    border = QColor("#7a7f85") if enabled else QColor("#b0b5ba")
    painter.setPen(QPen(border, 1.2))
    painter.setBrush(QColor("#ffffff") if enabled else QColor("#f2f3f4"))
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
    if state == Qt.CheckState.Checked:
        painter.setPen(QPen(QColor("#202124") if enabled else QColor("#a0a5aa"), 1.8))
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