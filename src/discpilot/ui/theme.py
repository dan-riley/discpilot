"""The app's look: one light palette, the font families, and the row/checkbox colors painted from it.

DiscPilot applies this palette at startup instead of inheriting the system's, so the look is the same
on every machine. The tree delegate and painted checkbox take their colors from here rather than
literals. The font families are fixed here; their point size comes from the caller so it tracks the
system's display scaling.
"""

from dataclasses import dataclass
from typing import Optional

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
# the way to the window tone, a separator just off the base toward the text.
_ALTERNATE_WEIGHT = 0.85
_SEPARATOR_WEIGHT = 0.14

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
    """The title tree's row colors: its row backgrounds, the separator line between title rows, and
    the two text colors a row can use."""

    base: QColor
    alternate: QColor
    selected: QColor
    separator: QColor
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
        selected=highlight,
        separator=_mix(base, palette.color(QPalette.ColorRole.WindowText), _SEPARATOR_WEIGHT),
        text=palette.color(QPalette.ColorRole.WindowText),
        selected_text=palette.color(QPalette.ColorRole.HighlightedText),
    )


@dataclass(frozen=True)
class CheckboxInk:
    """The painted checkbox's three colors in one enabled state."""

    border: QColor
    fill: QColor
    mark: QColor


# The semantic accents: hues that carry a meaning no palette role does — a keep's check and a
# review's check, told apart at a glance. Fixed literals like the base palette's own tones and the
# kind icons' hues: the app owns its colors, and these two say something the palette cannot.
_KEEP_ACCENT = "#1a7f37"
_REVIEW_ACCENT = "#d66c08"

# How far a row's background travels toward its verdict accent: a checked row carries the hue at
# full strength, an unchecked one at a lighter wash, so a keep still reads as an identified keep
# after the user drops its check. The weights run high enough that the wash stays visible on both
# the base and the alternate stripe — amber in particular sits close to white at low weights.
_TINT_WEIGHT = 0.32
_UNCHECKED_TINT_WEIGHT = 0.16


@dataclass(frozen=True)
class SemanticInk:
    """The colors that qualify a title row beyond its selection state: the accents a checked
    keep's and review's checkbox paints, and the dimmed text a title the catalog named nothing for wears."""

    keep: QColor
    review: QColor
    dim_text: QColor


def semantic_ink(palette: QPalette) -> SemanticInk:
    """The verdict accents as the app's fixed hues; the dim text is the palette's own disabled text,
    so an unmatched row reads in the app's inactive tone rather than a new one."""
    return SemanticInk(
        keep=QColor(_KEEP_ACCENT),
        review=QColor(_REVIEW_ACCENT),
        dim_text=palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text),
    )


def verdict_tint(background: QColor, accent: Optional[QColor], checked: bool) -> QColor:
    """The row background under a verdict accent: `accent` blended into `background` at the checked
    or the unchecked weight. No accent, the background stands as it was."""
    if accent is None:
        return background
    return _mix(background, accent, _TINT_WEIGHT if checked else _UNCHECKED_TINT_WEIGHT)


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