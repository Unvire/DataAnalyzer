import faulthandler
import multiprocessing
import os
import sys
import tempfile
import threading
import traceback

from PySide6.QtWidgets import QApplication

from src.ui.mainWindow import DataAnalyzerWindow
from src.ui.themeManager import ThemeManager

VERSION = '2.1.0'
_CRASH_LOG_HANDLE = None


def _installCrashLogging():
    global _CRASH_LOG_HANDLE
    logPath = os.path.join(tempfile.gettempdir(), 'data_analyzer_crash.log')
    try:
        _CRASH_LOG_HANDLE = open(logPath, 'w', encoding='utf-8')
        faulthandler.enable(file=_CRASH_LOG_HANDLE, all_threads=True)
    except OSError:
        return

    def _logException(excType, excValue, excTb):
        try:
            traceback.print_exception(excType, excValue, excTb, file=_CRASH_LOG_HANDLE)
            _CRASH_LOG_HANDLE.flush()
        except Exception:
            pass
        sys.__excepthook__(excType, excValue, excTb)

    sys.excepthook = _logException
    threading.excepthook = lambda args: _logException(args.exc_type, args.exc_value, args.exc_traceback)


def main():
    multiprocessing.freeze_support()
    _installCrashLogging()

    app = QApplication(sys.argv)
    ThemeManager.instance().applyToApp(app)

    window = DataAnalyzerWindow(VERSION)
    window.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()