"""The app's look: one light palette, the font families, and the row/checkbox colors painted from it.

DiscPilot applies this palette at startup instead of inheriting the system's, so the look is the same
on every machine. The tree delegate and painted checkbox take their colors from here rather than
literals. The font families are fixed here; their point size comes from the caller so it tracks the
system's display scaling.
"""

from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont, QPalette

# The light palette, toned rather than pure: no #000000 text and no #FFFFFF window.
_WINDOW = "#f3f3f3"
_BASE = "#ffffff"
_BUTTON = "#fdfdfd"
_TEXT = "#1f2023"
_DISABLED_TEXT = "#787b80"
_HIGHLIGHT = "#0078d4"
_HIGHLIGHTED_TEXT = "#ffffff"

_UI_FONT_FAMILY = "Segoe UI"
_LOG_FONT_FAMILY = "Consolas"

# How far a derived row color travels toward the tone it is mixed with: an alternate row sits most of
# the way to the window tone, a hover row a little of the way to the highlight.
_ALTERNATE_WEIGHT = 0.85
_HOVER_WEIGHT = 0.12

# The checkbox's border and mark are the text color toned toward the base; the disabled pair tones
# further, and its fill drops to the window tone so an inactive row still reads as inactive.
_BORDER_WEIGHT = 0.60
_DISABLED_BORDER_WEIGHT = 0.32
_DISABLED_MARK_WEIGHT = 0.40


def light_palette() -> QPalette:
    """The palette the application applies at startup."""
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(_WINDOW))
    palette.setColor(QPalette.ColorRole.Base, QColor(_BASE))
    palette.setColor(QPalette.ColorRole.Button, QColor(_BUTTON))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(_TEXT))
    palette.setColor(QPalette.ColorRole.Text, QColor(_TEXT))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(_TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(_HIGHLIGHT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(_HIGHLIGHTED_TEXT))
    disabled = QPalette.ColorGroup.Disabled
    palette.setColor(disabled, QPalette.ColorRole.WindowText, QColor(_DISABLED_TEXT))
    palette.setColor(disabled, QPalette.ColorRole.Text, QColor(_DISABLED_TEXT))
    palette.setColor(disabled, QPalette.ColorRole.ButtonText, QColor(_DISABLED_TEXT))
    return palette


def app_font(base: QFont) -> QFont:
    """The application's UI font: `base`'s point size with the UI family applied."""
    font = QFont(base)
    font.setFamily(_UI_FONT_FAMILY)
    return font


def log_font(base: QFont) -> QFont:
    """The log view's font: `base`'s point size with a monospace family applied."""
    font = QFont(base)
    font.setFamily(_LOG_FONT_FAMILY)
    return font


@dataclass(frozen=True)
class RowColors:
    """The title tree's row colors: its four row backgrounds and the two text colors a row can use."""

    base: QColor
    alternate: QColor
    hover: QColor
    selected: QColor
    text: QColor
    selected_text: QColor


def row_colors(palette: QPalette) -> RowColors:
    """The tree's row colors derived from `palette`, so no row color is a literal of its own."""
    base = palette.color(QPalette.ColorRole.Base)
    window = palette.color(QPalette.ColorRole.Window)
    highlight = palette.color(QPalette.ColorRole.Highlight)
    return RowColors(
        base=base,
        alternate=_mix(base, window, _ALTERNATE_WEIGHT),
        hover=_mix(base, highlight, _HOVER_WEIGHT),
        selected=highlight,
        text=palette.color(QPalette.ColorRole.WindowText),
        selected_text=palette.color(QPalette.ColorRole.HighlightedText),
    )


@dataclass(frozen=True)
class CheckboxInk:
    """The painted checkbox's three colors in one enabled state."""

    border: QColor
    fill: QColor
    mark: QColor


def checkbox_ink(palette: QPalette, enabled: bool) -> CheckboxInk:
    """The checkbox's colors for an enabled or a disabled row."""
    text = palette.color(QPalette.ColorRole.WindowText)
    base = palette.color(QPalette.ColorRole.Base)
    if enabled:
        return CheckboxInk(_mix(base, text, _BORDER_WEIGHT), base, text)
    return CheckboxInk(
        _mix(base, text, _DISABLED_BORDER_WEIGHT),
        palette.color(QPalette.ColorRole.Window),
        _mix(base, text, _DISABLED_MARK_WEIGHT),
    )


def _mix(first: QColor, second: QColor, weight: float) -> QColor:
    """`second` blended into `first`: weight 0 keeps `first`, 1 takes `second`."""
    return QColor(
        round(first.red() + (second.red() - first.red()) * weight),
        round(first.green() + (second.green() - first.green()) * weight),
        round(first.blue() + (second.blue() - first.blue()) * weight),
    )