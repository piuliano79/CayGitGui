# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Entry point: ``python3 -m caygitgui [repository-path ...]``."""
import os
import shutil
import sys

from PyQt6.QtCore import QLibraryInfo, QLocale, QSettings, QTranslator
from PyQt6.QtWidgets import QApplication, QMessageBox

from . import APP_ID, APP_NAME
from .i18n import DEFAULT_LANGUAGE, _, set_language


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setDesktopFileName(APP_ID)

    settings = QSettings(APP_NAME, APP_NAME)
    lang = settings.value("language", DEFAULT_LANGUAGE)
    set_language(lang)
    # Qt's own strings (OK/Cancel buttons, file dialogs) in the same language.
    qt_tr = QTranslator(app)
    if lang != "en" and qt_tr.load(QLocale(lang), "qtbase", "_",
                                   QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(qt_tr)

    from .ui.icons import app_icon
    app.setWindowIcon(app_icon())
    if shutil.which("git") is None:
        QMessageBox.critical(None, APP_NAME, _("The 'git' command is not installed."))
        return 1
    from .ui.main_window import MainWindow

    win = MainWindow()
    for arg in sys.argv[1:]:
        if os.path.isdir(arg):
            win.open_repo(arg)
    win.show()
    win.check_updates()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
