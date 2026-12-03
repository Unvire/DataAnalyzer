import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope='session')
def qtApp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture(scope='session')
def qtCoreApp(qtApp):
    return qtApp