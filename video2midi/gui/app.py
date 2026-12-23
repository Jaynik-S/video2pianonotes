"""Qt application startup; imported only after command-line arguments are parsed."""

from PySide6.QtWidgets import QApplication

from .theme import APP_NAME, apply_app_theme
from .window import MainWindow


def run(source=None, config_path=None, output_path=None, *, octave_override=None):
    app = QApplication.instance() or QApplication([APP_NAME])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    apply_app_theme(app)
    window = MainWindow(source, config_path, output_path, octave_override=octave_override)
    screen = app.primaryScreen()
    if screen:
        available = screen.availableGeometry()
        window.resize(min(1440, int(available.width() * .9)), min(900, int(available.height() * .9)))
    window.show()
    app.exec()
    return window.exit_code
