# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
import os
import sys

import pytest

GUI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if GUI_DIR not in sys.path:
    sys.path.insert(0, GUI_DIR)

from opentyt_cps.core import keys, paths  # noqa: E402

FakeRadio = paths.fake_radio().FakeRadio


@pytest.fixture
def radio():
    return FakeRadio()


@pytest.fixture
def logged():
    return []


@pytest.fixture
def service(radio, logged, monkeypatch):
    monkeypatch.setattr(keys.kt.time, "sleep", lambda s: None)   # skip the CPS screen settle delay
    return keys.KeyService(keys.Target.simulated_radio(radio), log=lambda d, t: logged.append((d, t)))


@pytest.fixture(scope="session", autouse=True)
def _qt_session_teardown():
    """At the end of the run, delete every top-level widget the tests left (a KeysTab made on its own, a dialog)
    while QApplication is alive, so interpreter shutdown never destroys a widget after the application."""
    yield
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    if QApplication.instance() is not None:
        import gc
        from opentyt_cps.ui.app import dispose_all
        dispose_all()
        gc.collect()


def dispose(win):
    """Close a window and delete its Qt objects now, while QApplication is alive.

    A failing test's traceback keeps Python wrappers of the window's widgets until pytest exits; if the C++
    objects were still alive then, Qt would destroy them after QApplication and the process would segfault,
    hiding the failure report. Deleted here, those wrappers just point at nothing."""
    from PySide6.QtCore import QCoreApplication, QEvent
    win.close()
    win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()
