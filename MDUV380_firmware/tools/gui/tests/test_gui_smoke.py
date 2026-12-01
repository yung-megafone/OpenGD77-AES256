# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Launch the window headless (QT_QPA_PLATFORM=offscreen) against the simulated radio."""
import os
import subprocess
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from conftest import dispose  # noqa: E402
from opentyt_cps.ui import app as A  # noqa: E402

GUI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(scope="module")
def qapp():
    return A.make_app()


@pytest.fixture
def win(qapp, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    w = A.build_window(simulate=True, settings=settings)
    w.show()
    yield w
    pump(QApplication.instance(), w)     # deliver the jobs' finished signals, or close() asks "quit anyway?"
    dispose(w)


def pump(qapp, win, rounds=20):
    for _ in range(rounds):
        win.jobs.wait(5000)
        qapp.processEvents()


def test_window_starts_simulated(qapp, win):
    pump(qapp, win)
    assert win.simulated
    assert win.mode.mode == "normal"
    assert "Simulated" in win.status_mode.text.text()
    assert win.findChild(type(win.console_dock), "ConsoleDock") is win.console_dock
    assert "never written" in win.console.text()


def test_console_copy_clear_and_log_file(qapp, win, tmp_path):
    win.bus.log("cmd", "echo hello")
    pump(qapp, win)
    assert "$ echo hello" in win.console.text()
    log = tmp_path / "console.log"
    assert win.console.start_log(str(log))
    win.bus.log("ok", "written to file")
    pump(qapp, win)
    win.console.stop_log()
    assert "written to file" in log.read_text()
    win.console.copy()
    assert "echo hello" in qapp.clipboard().text()
    win.console.clear()
    assert win.console.text() == ""


def test_simulated_dfu_toggle(qapp, win):
    win.act_sim_dfu.setChecked(True)
    pump(qapp, win)
    assert win.mode.mode == "dfu"
    with pytest.raises(Exception, match="DFU"):
        win.target()
    win.act_sim_dfu.setChecked(False)
    pump(qapp, win)
    assert win.mode.mode == "normal"


def test_credits_dialog_builds(qapp, win):
    from opentyt_cps.ui.credits_dialog import CreditsDialog, credits_html
    html = credits_html()
    for name in ("dondch", "yung-megafone", "VK3KYY", "PySide6", "pyserial", "PyUSB", "LGPL-3.0"):
        assert name in html
    CreditsDialog(win).close()


def test_screenshot_subprocess(tmp_path):
    """The real entry point, in its own process, renders a PNG and exits 0."""
    out = tmp_path / "shot.png"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    r = subprocess.run([sys.executable, os.path.join(GUI_DIR, "run_gui.py"), "--simulate", "--screenshot", str(out)],
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert out.stat().st_size > 10000
