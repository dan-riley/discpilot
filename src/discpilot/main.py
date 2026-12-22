"""DiscPilot desktop entry point."""

import sys

from PySide6.QtWidgets import QApplication

from discpilot.ui.main_window import MainWindow
from discpilot.ui.theme import app_font, light_palette


def main() -> int:
    app = QApplication(sys.argv)
    # These must be set before any widget exists; later the style renders inconsistently and the
    # palette and font never reach the widgets that were already built.
    app.setStyle("Fusion")
    app.setPalette(light_palette())
    app.setFont(app_font(app.font()))
    app.setApplicationName("DiscPilot")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
