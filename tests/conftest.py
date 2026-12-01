"""Keep all test sessions off the real user configuration."""

import os

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(autouse=True)
def isolated_localappdata(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))


@pytest.fixture(scope="session")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    application = QApplication.instance() or QApplication([])
    application.setQuitOnLastWindowClosed(False)
    return application
