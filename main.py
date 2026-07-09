"""
main.py — Entry point for Steel Sheet Dimension Measurement System.

Loads QSS stylesheet, instantiates the main window, and starts the Qt event loop.
All application logic lives in gui/main_window.py.
"""

import sys
import os

# Ensure project root is on the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication

from gui.main_window import DimensionWorkstation
from config.constants import STYLE_QSS_PATH


def main():
    """Application entry point."""
    app = QApplication(sys.argv)

    # Load stylesheet
    try:
        with open(STYLE_QSS_PATH, "r", encoding="utf-8") as f:
            app.setStyleSheet(f.read())
    except FileNotFoundError:
        print(f"CSS Style Sheet resource missing: {STYLE_QSS_PATH}")

    window = DimensionWorkstation()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()