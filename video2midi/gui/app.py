"""Qt application startup; imported only after command-line arguments are parsed."""

import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from .window import MainWindow


def run(source=None, config_path=None, output_path=None):
    app = QApplication.instance() or QApplication(['video2midi'])
    app.setApplicationName('Video to MIDI')
    app.setOrganizationName('VideoToPianoNotes')
    if sys.platform == 'win32':
        app.setFont(QFont('Segoe UI', 10))
    window = MainWindow(source, config_path, output_path)
    screen = app.primaryScreen()
    if screen:
        available = screen.availableGeometry()
        window.resize(min(1280, int(available.width()*.9)), min(800, int(available.height()*.9)))
    window.show()
    app.exec()
    return window.exit_code
