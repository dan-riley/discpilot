"""Theme tests: the light palette, the fonts, and the row and checkbox colors derived from the palette
rather than held as literals of their own."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QFont, QPalette

from discpilot.ui.theme import (
    app_font,
    checkbox_ink,
    light_palette,
    log_font,
    row_colors,
    semantic_ink,
    verdict_tint,
)


def _palette(window="#202020", base="#e8e8e8", text="#101010", highlight="#cc0000", selected_text="#ffffff"):
    """A palette with tones unlike the app's, so a derived color that ignored it would stand out."""
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(window))
    palette.setColor(QPalette.ColorRole.Base, QColor(base))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(highlight))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(selected_text))
    return palette


class LightPaletteTests(unittest.TestCase):
    def test_no_pure_black_text_and_no_pure_white_window(self):
        palette = light_palette()
        self.assertNotEqual(palette.color(QPalette.ColorRole.Window).name(), "#ffffff")
        self.assertNotEqual(palette.color(QPalette.ColorRole.WindowText).name(), "#000000")

    def test_disabled_text_is_lighter_than_enabled(self):
        palette = light_palette()
        enabled = palette.color(QPalette.ColorRole.WindowText)
        disabled = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText)
        self.assertGreater(disabled.lightness(), enabled.lightness())


class RowColorTests(unittest.TestCase):
    def setUp(self):
        self.palette = _palette()
        self.rows = row_colors(self.palette)

    def test_selected_and_text_roles_come_straight_from_the_palette(self):
        self.assertEqual(self.rows.selected, QColor("#cc0000"))
        self.assertEqual(self.rows.selected_text, QColor("#ffffff"))
        self.assertEqual(self.rows.text, QColor("#101010"))

    def test_alternate_moves_from_base_toward_window(self):
        self._assert_between(self.rows.alternate, "#e8e8e8", "#202020")

    def test_separator_sits_just_off_the_base_toward_the_text(self):
        self._assert_between(self.rows.separator, "#e8e8e8", "#101010")

    def test_selected_text_contrasts_with_the_selection(self):
        """A selected row paints its text in the highlight's own text color, so the two must differ."""
        self.assertNotEqual(self.rows.selected.name(), self.rows.selected_text.name())

    def _assert_between(self, color, first, second):
        low, high = sorted((QColor(first).lightness(), QColor(second).lightness()))
        self.assertGreater(color.lightness(), low)
        self.assertLess(color.lightness(), high)


class CheckboxInkTests(unittest.TestCase):
    def test_enabled_fill_is_the_palettes_base_and_mark_its_text(self):
        ink = checkbox_ink(_palette(), True)
        self.assertEqual(ink.fill, QColor("#e8e8e8"))
        self.assertEqual(ink.mark, QColor("#101010"))

    def test_disabled_inks_are_lighter_than_enabled(self):
        palette = _palette()
        enabled = checkbox_ink(palette, True)
        disabled = checkbox_ink(palette, False)
        self.assertGreater(disabled.border.lightness(), enabled.border.lightness())
        self.assertGreater(disabled.mark.lightness(), enabled.mark.lightness())


class SemanticInkTests(unittest.TestCase):
    def test_the_verdict_accents_are_the_apps_fixed_hues_on_any_palette(self):
        app_ink = semantic_ink(light_palette())
        other_ink = semantic_ink(_palette())
        self.assertEqual(app_ink.keep, other_ink.keep)
        self.assertEqual(app_ink.review, other_ink.review)
        self.assertNotEqual(app_ink.keep, app_ink.review)

    def test_dim_text_is_the_palettes_own_disabled_text(self):
        palette = light_palette()
        ink = semantic_ink(palette)
        self.assertEqual(ink.dim_text, palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text))
        # It reads as the app's inactive tone: lighter than the enabled text.
        enabled = palette.color(QPalette.ColorRole.WindowText)
        self.assertGreater(ink.dim_text.lightness(), enabled.lightness())


class VerdictTintTests(unittest.TestCase):
    def setUp(self):
        self.background = QColor("#ffffff")
        self.accent = QColor("#1a7f37")

    def test_the_checked_row_travels_further_than_the_unchecked_one(self):
        checked = verdict_tint(self.background, self.accent, True)
        unchecked = verdict_tint(self.background, self.accent, False)
        # Both washes sit between the background and the accent, the checked one further toward it.
        self._assert_between(checked, "#ffffff", "#1a7f37")
        self._assert_between(unchecked, "#ffffff", "#1a7f37")
        self.assertLess(checked.lightness(), unchecked.lightness())

    def test_no_accent_leaves_the_background_alone(self):
        self.assertEqual(verdict_tint(self.background, None, True), self.background)
        self.assertEqual(verdict_tint(self.background, None, False), self.background)

    def _assert_between(self, color, first, second):
        low, high = sorted((QColor(first).lightness(), QColor(second).lightness()))
        self.assertGreater(color.lightness(), low)
        self.assertLess(color.lightness(), high)


class FontTests(unittest.TestCase):
    def test_app_font_sets_the_ui_family_and_keeps_the_base_size(self):
        base = QFont()
        base.setPointSize(11)
        font = app_font(base)
        self.assertEqual(font.family(), "Segoe UI")
        self.assertEqual(font.pointSize(), 11)

    def test_log_font_sets_a_monospace_family_and_keeps_the_base_size(self):
        base = QFont()
        base.setPointSize(11)
        font = log_font(base)
        self.assertEqual(font.family(), "Consolas")
        self.assertEqual(font.pointSize(), 11)


if __name__ == "__main__":
    unittest.main()