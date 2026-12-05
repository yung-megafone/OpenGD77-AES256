# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Codeplug tab and its service, driven headless against the simulated radio's sample codeplug."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from conftest import dispose  # noqa: E402
from opentyt_cps.core import codeplug as cps  # noqa: E402
from opentyt_cps.core import keys  # noqa: E402
from opentyt_cps.ui import app as A  # noqa: E402
from opentyt_cps.ui.codeplug_tab import CH_COLUMNS, CodeplugTab  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return A.make_app()


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(keys.kt.time, "sleep", lambda s: None)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    w = A.build_window(simulate=True, settings=settings)
    w.sim_radio.latency = 0
    w.show()
    pump(qapp, w)
    yield w
    pump(qapp, w)
    dispose(w)


def pump(qapp, win, rounds=30):
    for _ in range(rounds):
        win.jobs.wait(5000)
        qapp.processEvents()


def tab(win):
    return next(win.tabs.widget(i) for i in range(win.tabs.count()) if isinstance(win.tabs.widget(i), CodeplugTab))


def cell(table, row, col_name, columns=CH_COLUMNS):
    return table.item(row, columns.index(col_name)).text()


def read(qapp, win):
    t = tab(win)
    t.read_radio()
    pump(qapp, win)
    return t


# -- service ---------------------------------------------------------------------------------------
def test_service_reads_the_sample(radio, monkeypatch):
    monkeypatch.setattr(keys.kt.time, "sleep", lambda s: None)
    logged, steps = [], []
    svc = cps.CodeplugService(keys.Target.simulated_radio(radio), log=lambda d, t: logged.append((d, t)))
    img = svc.read(lambda d, t: steps.append((d, t)))
    cp = img.decode()
    assert (cp.callsign, cp.dmr_id) == ("N0CALL", 3141592)
    assert len(cp.channels) == 9 and [z.name for z in cp.zones] == ["Analog", "DMR"]
    assert steps[-1][0] == steps[-1][1] and len(steps) > 100
    assert len(logged) < 12, "the block reads are summarised, not logged one by one"
    assert any("read 128 KB" in t for d, t in logged)


def test_backup_helpers(tmp_path, radio):
    p = cps.save_backup(radio.codeplug, str(tmp_path / "x"))
    assert p.endswith(".otcp")
    assert cps.open_backup(p).decode().callsign == "N0CALL"
    with pytest.raises(cps.CodeplugError, match="cannot open"):
        cps.open_backup(str(tmp_path / "missing.otcp"))


# -- tab -------------------------------------------------------------------------------------------
def test_tab_is_first_and_starts_empty(qapp, win):
    t = tab(win)
    assert win.tabs.tabText(0) == "Codeplug"
    assert t.image is None and t.ch_table.rowCount() == 0
    assert not t.save_btn.isEnabled() and t.read_btn.isEnabled()


def test_read_fills_every_view(qapp, win):
    t = read(qapp, win)
    assert t.callsign.text() == "N0CALL" and t.dmr_id.text() == "3141592"
    assert "OpenTYT" in t.boot.text()
    assert t.ch_table.rowCount() == 9 and t.views.tabText(0) == "Channels (9)"
    assert [int(cell(t.ch_table, r, "#")) for r in range(9)] == [1, 2, 3, 4, 5, 6, 7, 130, 131]
    fm = next(r for r in range(9) if cell(t.ch_table, r, "Mode") == "FM" and cell(t.ch_table, r, "RX tone") != "None")
    assert cell(t.ch_table, fm, "CC") == "" and cell(t.ch_table, fm, "Key") == ""
    dmr = next(r for r in range(9) if cell(t.ch_table, r, "#") == "6")
    assert cell(t.ch_table, dmr, "Mode") == "DMR" and cell(t.ch_table, dmr, "Key") == "2"
    assert cell(t.ch_table, dmr, "Contact") not in ("", "None") and cell(t.ch_table, dmr, "RX tone") == ""
    assert t.zone_table.rowCount() == 2 and t.contact_table.rowCount() == 6 and t.tg_table.rowCount() == 2
    assert t.zone_members.rowCount() == 4                                  # zone 1 selected: 4 channels
    t.zone_table.selectRow(1)
    assert t.zone_members.item(t.zone_members.rowCount() - 1, 0).text() == "131"
    assert t.tg_members.rowCount() > 0 and "not saved" in t.source_label.text()
    assert t.save_btn.isEnabled()
    assert "Codeplug read" in win.status_text.text()


def test_filter(qapp, win):
    t = read(qapp, win)
    t.ch_filter.setText("dmr")
    shown = [r for r in range(t.ch_table.rowCount()) if not t.ch_table.isRowHidden(r)]
    assert shown and all(cell(t.ch_table, r, "Mode") == "DMR" or "dmr" in cell(t.ch_table, r, "Name").lower()
                         for r in shown)
    t.ch_filter.setText("")
    assert not any(t.ch_table.isRowHidden(r) for r in range(t.ch_table.rowCount()))


def test_save_and_open_backup(qapp, win, tmp_path):
    t = read(qapp, win)
    path = t.save_backup(path=str(tmp_path / "cp"))
    assert path.endswith(".otcp") and os.path.exists(path) and t.saved
    assert "saved to" in t.source_label.text()
    win.sim_radio.codeplug = cps.Image.new()          # a different radio: the backup must not be affected
    t.open_backup(path=path)
    assert t.ch_table.rowCount() == 9 and "Backup:" in t.source_label.text()
    assert bytes(t.image.spans[0]) == bytes(cps.open_backup(path).spans[0])


def test_damaged_backup_is_refused(qapp, win, tmp_path, monkeypatch):
    t = read(qapp, win)
    t.save_backup(path=str(tmp_path / "cp.otcp"))
    data = bytearray((tmp_path / "cp.otcp").read_bytes())
    data[200] ^= 0xFF
    (tmp_path / "bad.otcp").write_bytes(bytes(data))
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    t.open_backup(path=str(tmp_path / "bad.otcp"))
    assert warned and "damaged" in warned[0]
    assert t.ch_table.rowCount() == 9, "the codeplug shown is kept"


def test_unsaved_read_asks_before_replacing(qapp, win, tmp_path, monkeypatch):
    t = read(qapp, win)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: asked.append(1) or QMessageBox.StandardButton.No)
    cps.save_backup(cps.Image.new(), str(tmp_path / "empty.otcp"))
    t.open_backup(path=str(tmp_path / "empty.otcp"))
    assert asked and t.ch_table.rowCount() == 9
    t.save_backup(path=str(tmp_path / "keep.otcp"))
    asked.clear()
    t.open_backup(path=str(tmp_path / "empty.otcp"))
    assert not asked and t.ch_table.rowCount() == 0


def test_silent_radio_reports_failure(qapp, win, monkeypatch):
    win.sim_radio.behaviour = "silent"
    monkeypatch.setattr(cps.cpl, "read_image", _short_read)
    t = read(qapp, win)
    assert t.image is None
    assert "failed" in win.status_text.text()


def _short_read(radio, progress=None):
    r = radio.xfer(b"R\x01\x00\x00\x00\x00\x04\x00", want=3 + 1024, timeout=0.05)
    raise cps.CodeplugError("the radio did not return flash 0x0 (+1024): got %d bytes" % len(r))


# -- writing ---------------------------------------------------------------------------------------
@pytest.fixture
def backups(win, tmp_path):
    d = tmp_path / "backups"
    win.settings.setValue("codeplug/backup_dir", str(d))
    return d


def answer(monkeypatch, yes=True):
    asked = []

    def q(parent, title, text, *a):
        asked.append(text)
        return QMessageBox.StandardButton.Yes if yes else QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, "question", q)
    return asked


def edit(t, callsign="AB1CDE", dmr="7654321", l1="Hello", l2="World"):
    t._edited(cps.set_identity(t.image, callsign, dmr, l1, l2), "the radio identity")


def write(qapp, win):
    t = tab(win)
    t.write_radio()
    pump(qapp, win)
    return t


def test_edit_then_write(qapp, win, backups, monkeypatch):
    t = read(qapp, win)
    original = win.sim_radio.codeplug.copy()
    edit(t)
    assert t.modified and "edited, not written" in t.source_label.text() and t.callsign.text() == "AB1CDE"
    assert win.sim_radio.codeplug.decode().callsign == "N0CALL", "editing alone writes nothing"
    asked = answer(monkeypatch)
    write(qapp, win)
    assert asked and "callsign: 'N0CALL' -> 'AB1CDE'" in asked[0] and "flash sector" in asked[0]
    radio = win.sim_radio.codeplug.decode()
    assert (radio.callsign, radio.dmr_id, radio.boot_line1, radio.boot_line2) == ("AB1CDE", 7654321, "Hello", "World")
    assert win.sim_radio.reboots == 1 and not win.sim_radio.calibration_written
    assert not t.modified and "Written to the radio" in t.source_label.text()
    saved = list(backups.glob("radio-before-write-*.otcp"))
    assert len(saved) == 1 and cps.open_backup(str(saved[0])).decode().callsign == "N0CALL"
    assert bytes(cps.open_backup(str(saved[0])).spans[0]) == bytes(original.spans[0])
    assert "Written and verified" in win.status_text.text()


def test_cancel_writes_nothing(qapp, win, backups, monkeypatch):
    t = read(qapp, win)
    edit(t)
    answer(monkeypatch, yes=False)
    write(qapp, win)
    assert win.sim_radio.codeplug.decode().callsign == "N0CALL" and win.sim_radio.reboots == 0
    assert t.modified and not backups.exists()


def test_nothing_to_write(qapp, win, backups, monkeypatch):
    read(qapp, win)
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    asked = answer(monkeypatch)
    write(qapp, win)
    assert told and "already holds" in told[0] and not asked
    assert win.sim_radio.reboots == 0 and not win.sim_radio.sectors_written


def test_restore_a_backup(qapp, win, backups, monkeypatch, tmp_path):
    t = read(qapp, win)
    path = t.save_backup(path=str(tmp_path / "keep.otcp"))
    answer(monkeypatch)
    edit(t)
    write(qapp, win)
    assert win.sim_radio.codeplug.decode().callsign == "AB1CDE"
    t.open_backup(path=path)
    write(qapp, win)
    assert win.sim_radio.codeplug.decode().callsign == "N0CALL" and win.sim_radio.reboots == 2


def test_bad_write_is_reported(qapp, win, backups, monkeypatch):
    t = read(qapp, win)
    edit(t)
    answer(monkeypatch)
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: shown.append(a[2]))
    win.sim_radio.behaviour = "wrongbytes"
    write(qapp, win)
    assert shown and "different bytes" in shown[0] and "radio-before-write" in shown[0]
    assert win.sim_radio.reboots == 0 and t.modified
    assert "failed" in win.status_text.text()


def test_unwritten_edits_ask_before_replacing(qapp, win, monkeypatch, tmp_path):
    t = read(qapp, win)
    t.save_backup(path=str(tmp_path / "a.otcp"))
    edit(t)
    asked = answer(monkeypatch, yes=False)
    t.open_backup(path=str(tmp_path / "a.otcp"))
    assert asked and "not written" in asked[0] and t.callsign.text() == "AB1CDE"


def test_identity_dialog_checks_values(qapp, win):
    from opentyt_cps.ui.codeplug_tab import IdentityDialog
    from PySide6.QtWidgets import QDialogButtonBox
    t = read(qapp, win)
    d = IdentityDialog(t, t.cp)
    ok = d.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert ok.isEnabled() and d.values() == ("N0CALL", "3141592", "OpenTYT", "Simulated")
    d.dmr_id.setText("")
    assert not ok.isEnabled() and "DMR ID" in d.errors.text()
    d.dmr_id.setText("1234")
    d.line1.setText("café")
    assert not ok.isEnabled() and "ASCII" in d.errors.text()
    d.line1.setText("cafe")
    assert ok.isEnabled()
    d.deleteLater()


# -- channel editing -------------------------------------------------------------------------------
def pick(t, n):
    t.select_channel(n)
    assert t.ch_editor.ch is not None and t.ch_editor.ch.number == n
    return t.ch_editor


def test_edit_a_channel(qapp, win, backups, monkeypatch):
    t = read(qapp, win)
    ed = pick(t, 2)
    assert ed.name.text() == "Rptr W1AW" and ed.fm.isVisibleTo(ed) and not ed.dmr.isVisibleTo(ed)
    assert not ed.apply_btn.isEnabled()
    ed.name.setText("Club Rptr")
    ed.rx.setText("147.36")
    ed.tx.setText("147.96")
    ed.tx_tone.setCurrentText("100.0")
    assert "+0.6 MHz" in ed.offset.text() and ed.apply_btn.isEnabled()
    ed.apply()
    ch = t.cp.channels[2]
    assert (ch.name, ch.rx_hz, ch.tx_hz, ch.tx_tone) == ("Club Rptr", 147_360_000, 147_960_000, "100.0")
    assert t.modified and t.ch_editor.ch.number == 2 and not t.ch_editor.apply_btn.isEnabled()
    row = next(r for r in range(t.ch_table.rowCount()) if t.ch_table.item(r, 0).text() == "2")
    assert t.ch_table.item(row, 1).text() == "Club Rptr"
    answer(monkeypatch)
    write(qapp, win)
    assert win.sim_radio.codeplug.decode().channels[2].name == "Club Rptr"
    assert win.sim_radio.codeplug.decode().channels[1] == t.cp.channels[1]


def test_editor_refuses_bad_values(qapp, win):
    t = read(qapp, win)
    ed = pick(t, 1)
    ed.rx.setText("300")
    assert not ed.apply_btn.isEnabled() and "outside the radio's bands" in ed.errors.text()
    ed.rx.setText("446.00625")
    ed.rx_tone.setCurrentText("88.0")
    assert not ed.apply_btn.isEnabled() and "not one the radio offers" in ed.errors.text()
    ed.rx_tone.setCurrentText("D023I")
    assert ed.apply_btn.isEnabled()
    ed.name.setText("")
    assert not ed.apply_btn.isEnabled() and "Name" in ed.errors.text()


def test_switch_mode(qapp, win):
    t = read(qapp, win)
    ed = pick(t, 1)
    ed.mode.setCurrentIndex(ed.mode.findData(True))
    assert ed.dmr.isVisibleTo(ed) and not ed.fm.isVisibleTo(ed)
    ed.cc.setValue(5)
    ed.contact.setCurrentIndex(ed.contact.findData(4))
    ed.key.setCurrentIndex(ed.key.findData(7))
    ed.apply()
    ch = t.cp.channels[1]
    assert ch.digital and ch.color_code == 5 and ch.contact == 4 and ch.key == 7


def test_new_duplicate_delete(qapp, win, backups, monkeypatch):
    t = read(qapp, win)
    pick(t, 6)
    t.duplicate_channel()
    dup = t.cp.channels[8]
    assert dup.name == "DMR Enc copy" and dup.key == 2 and dup.rx_hz == t.cp.channels[6].rx_hz
    assert t.ch_editor.ch.number == 8
    t.new_channel()
    assert 9 in t.cp.channels and t.ch_editor.ch.number == 9 and t.cp.channels[9].digital
    answer(monkeypatch)
    pick(t, 131)
    t.delete_channel()
    assert 131 not in t.cp.channels and all(131 not in z.channels for z in t.cp.zones)
    assert [len(z.channels) for z in t.cp.zones] == [4, 4]
    write(qapp, win)
    radio = win.sim_radio.codeplug.decode()
    assert sorted(radio.channels) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 130] and radio.zones[1].channels[-1] != 131


def test_switching_rows_asks_about_unapplied_edits(qapp, win, monkeypatch):
    t = read(qapp, win)
    ed = pick(t, 1)
    ed.name.setText("Changed")
    asked = answer(monkeypatch, yes=False)
    t.select_channel(2)
    assert asked and "channel 1" in asked[0]
    assert t.cp.channels[1].name == "Simplex 446" and t.ch_editor.ch.number == 2
    ed = t.ch_editor
    ed.name.setText("Kept")
    answer(monkeypatch, yes=True)
    t.select_channel(3)
    assert t.cp.channels[2].name == "Kept"
