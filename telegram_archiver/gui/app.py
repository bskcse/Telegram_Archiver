"""Uruchomienie QApplication."""

from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication

from .. import APP_NAME
from ..logging_setup import configure_logging
from ..paths import AppPaths
from .main_window import MainWindow


def run() -> int:
    paths = AppPaths.default().ensure()
    configure_logging(paths)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setStyle("Fusion")
    window = MainWindow(paths)
    window.show()
    try:
        return app.exec()
    except Exception:
        logging.getLogger(__name__).exception("Nieoczekiwany błąd pętli GUI")
        window.close()
        return 1
