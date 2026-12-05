# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Firmware tab, headless: donor verdict, the mode gate on Flash, simulated flash, build and cancel."""
import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from opentyt_cps.core import donor, firmware  # noqa: E402
from conftest import dispose  # noqa: E402
from opentyt_cps.ui import app as A  # noqa: E402
from opentyt_cps.ui.firmware_tab import FirmwareTab  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return A.make_app()


def pump(qapp, win, rounds=30):
    for _ in range(rounds):
        win.jobs.wait(10000)
        qapp.processEvents()


@pytest.fixture
def win(qapp, tmp_path):
    w = A.build_window(simulate=True, settings=QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    w.show()
    pump(qapp, w)
    yield w
    pump(qapp, w)
    dispose(w)


def tab(win):
    return next(win.tabs.widget(i) for i in range(win.tabs.count()) if isinstance(win.tabs.widget(i), FirmwareTab))


def ok_report(path="/x/donor.bin"):
    return donor.DonorReport(path, [donor.Check("sha256", True, "matches", True)])


def test_bad_donor_says_not_compatible(qapp, win, tmp_path):
    t = tab(win)
    p = tmp_path / "bad.bin"
    p.write_bytes(b"nope")
    t.donor_edit.setText(str(p))
    t.set_donor(str(p))
    pump(qapp, win)
    assert t.verdict.text().startswith("Not compatible")
    assert "too small" in t.verdict.text()
    assert not t.flash_btn.isEnabled()


def test_flash_needs_dfu_mode(qapp, win):
    t = tab(win)
    t.donor_edit.setText("/x/donor.bin")
    t._donor_checked(ok_report())
    assert t.verdict.text().startswith("Compatible")
    assert win.mode.mode == "normal" and not t.flash_btn.isEnabled()
    assert "DFU" in t.flash_reason.text()
    win.act_sim_dfu.setChecked(True)
    pump(qapp, win)
    assert "DFU mode" in t.mode_title.text()
    assert t.flash_btn.isEnabled()


def test_simulated_flash_runs_nothing(qapp, win, monkeypatch):
    t = tab(win)
    t.donor_edit.setText("/x/donor.bin")
    t._donor_checked(ok_report())
    win.act_sim_dfu.setChecked(True)
    pump(qapp, win)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    t.flash()
    pump(qapp, win)
    text = win.console.text()
    assert "flash.sh /x/donor.bin" in text and "was not run" in text


def test_flash_confirmation_can_cancel(qapp, win, monkeypatch):
    t = tab(win)
    t.donor_edit.setText("/x/donor.bin")
    t._donor_checked(ok_report())
    win.act_sim_dfu.setChecked(True)
    pump(qapp, win)
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.Cancel)
    t.flash()
    pump(qapp, win)
    assert "5W" in asked[0] and "flash.sh" not in win.console.text()


def test_build_streams_and_cancels(qapp, win, tmp_path, monkeypatch):
    t = tab(win)
    script = tmp_path / "fake_build.py"
    script.write_text("import time\nprint('>> Building firmware', flush=True)\ntime.sleep(30)\n")
    monkeypatch.setattr(firmware, "build_argv", lambda profile: [sys.executable, str(script)])
    t.missing = []
    t._update()
    t.build()
    for _ in range(200):
        qapp.processEvents()
        if ">> Building firmware" in win.console.text():
            break
        import time
        time.sleep(0.02)
    assert t.cancel_btn.isEnabled() and not t.build_btn.isEnabled()
    t.cancel()
    pump(qapp, win)
    assert "cancelled" in win.console.text()
    assert t.build_btn.isEnabled()


def test_donor_path_only_in_settings(qapp, win, tmp_path):
    t = tab(win)
    p = tmp_path / "d.bin"
    p.write_bytes(b"x")
    t.set_donor(str(p))
    pump(qapp, win)
    assert win.settings.value("donor") == str(p)
    assert sorted(os.listdir(tmp_path)) == ["d.bin", "s.ini"]   # nothing copied next to it


def test_two_progress_bars(qapp, win):
    t = tab(win)
    t._progress(37, 80, 0x08020000)
    assert t.bars.isVisibleTo(t) and t.block_bar.value() == 80 and t.total_bar.value() == 37
    assert t.block_label.text() == "Block 0x08020000:"
    t._progress(-1, 10, 0x0800C000)                  # no total known: only the block bar
    assert not t.total_bar.isVisibleTo(t) and t.block_bar.value() == 10


def test_buttons_name_the_selected_profile(qapp, win):
    t = tab(win)
    pump(qapp, win)
    for name in ("ym", "release"):
        if t.profile.findText(name) < 0:
            t.profile.addItem(name)
        t.profile.setCurrentIndex(t.profile.findText(name))
        assert t.flash_btn.text() == "Flash %s" % name and t.build_btn.text() == "Build %s" % name
        assert win.settings.value("profile") == name
