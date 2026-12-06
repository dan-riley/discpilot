"""DiscPilot desktop entry point."""

import sys

from PySide6.QtWidgets import QApplication

from discpilot.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("DiscPilot")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
