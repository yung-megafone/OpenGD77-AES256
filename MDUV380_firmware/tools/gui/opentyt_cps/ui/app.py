# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Start the window.

  python3 -m opentyt_cps [--simulate] [--screenshot out.png [--tab Codeplug|Keys|Firmware]]

--screenshot renders the window (offscreen works: QT_QPA_PLATFORM=offscreen) to a PNG and exits.
"""
import argparse
import sys

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication

from .. import APP_NAME
from . import theme


def build_window(simulate=False, settings=None):
    from .main_window import MainWindow
    win = MainWindow(simulate=simulate, settings=settings)
    _add_tabs(win)
    return win


def _add_tabs(win):
    try:
        from .codeplug_tab import CodeplugTab
        win.add_tab(CodeplugTab(win), "Codeplug")
    except ImportError:
        pass
    try:
        from .keys_tab import KeysTab
        win.add_tab(KeysTab(win), "Keys")
    except ImportError:
        pass
    try:
        from .firmware_tab import FirmwareTab
        win.add_tab(FirmwareTab(win), "Firmware")
    except ImportError:
        pass


def make_app(argv=None):
    app = QApplication.instance() or QApplication(argv or sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("OpenTYT")
    theme.apply(app)
    return app


def screenshot(win, path, tab=None, settle_ms=600):
    """Render `win` to `path` once pending work (port listing, simulated reads) has settled."""
    app = QApplication.instance()
    if tab:
        for i in range(win.tabs.count()):
            if win.tabs.tabText(i).lower() == tab.lower():
                win.tabs.setCurrentIndex(i)
    done = {"ok": False}

    def grab():
        win.jobs.wait(5000)
        app.processEvents()
        done["ok"] = win.grab().save(path)
        app.quit()

    QTimer.singleShot(settle_ms, grab)
    app.exec()
    return done["ok"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="opentyt_cps", description="OpenTYT CPS extension")
    ap.add_argument("--simulate", action="store_true", help="start with the simulated radio (no hardware)")
    ap.add_argument("--screenshot", metavar="PNG", help="render the window to a PNG and exit")
    ap.add_argument("--tab", default=None, help="tab to show for --screenshot")
    ap.add_argument("--fresh", action="store_true", help="ignore saved settings (port, donor, profile)")
    a = ap.parse_args(argv)

    app = make_app()
    settings = QSettings("OpenTYT", "CPS-screenshot") if (a.fresh or a.screenshot) else None
    if settings is not None:
        settings.clear()
    win = build_window(simulate=a.simulate, settings=settings)
    win.show()
    if a.screenshot:
        ok = screenshot(win, a.screenshot, a.tab)
        print(("saved %s" if ok else "could not save %s") % a.screenshot)
        code = 0 if ok else 1
    else:
        code = app.exec()
    dispose_all()
    return code


def dispose_all():
    """Delete every top-level window while QApplication still exists.

    Left to Python, the window and the QApplication are freed in no fixed order when main() returns; a widget
    destroyed after the application can crash the process on exit."""
    from PySide6.QtCore import QCoreApplication, QEvent
    app = QApplication.instance()
    if app is None:
        return
    for w in QApplication.topLevelWidgets():
        w.close()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
