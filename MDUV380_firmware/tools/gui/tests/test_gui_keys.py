# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Keys tab, driven headless against the simulated radio."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from opentyt_cps.core import keys  # noqa: E402
from conftest import dispose  # noqa: E402
from opentyt_cps.ui import app as A  # noqa: E402
from opentyt_cps.ui.keys_tab import KeysTab  # noqa: E402

AES = "3c" * 32
EP = "a1b2c3d4e5"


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
    return next(win.tabs.widget(i) for i in range(win.tabs.count()) if isinstance(win.tabs.widget(i), KeysTab))


def test_reads_all_15_slots_on_start(qapp, win):
    t = tab(win)
    assert len(t.slots) == 15
    assert t.table.item(0, 1).text() == "empty"
    assert "0 of 15" in t.read_note.text()


def test_write_verify_and_mask(qapp, win):
    t = tab(win)
    t.table.selectRow(1)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.key_edit.setText(AES)
    t.style_group.button(keys.STYLE_PLAIN).setChecked(True)
    assert t.write_btn.isEnabled()
    t.write_key()
    pump(qapp, win)
    assert win.sim_radio.flash[2] == (keys.KIND_AES, bytes.fromhex(AES))
    assert win.sim_radio.style[2] == keys.STYLE_PLAIN
    assert "VERIFIED" in t.result.text()
    assert t.key_edit.text() == ""                       # cleared after a verified write
    assert t.table.item(1, 1).text() == "AES-256"
    assert t.table.item(1, 4).text() == "Plain"
    console = win.console.text().lower().replace(" ", "")
    assert AES not in console and "3c3c3c3c" not in console
    assert "<64hexcharshidden>" in console


def test_overwrite_needs_confirmation(qapp, win, monkeypatch):
    t = tab(win)
    t.table.selectRow(2)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_EP))
    t.key_edit.setText(EP)
    t.write_key()
    pump(qapp, win)
    first = win.sim_radio.flash[3]
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a) or QMessageBox.StandardButton.Cancel)
    t.key_edit.setText("0102030405")
    t.write_key()
    pump(qapp, win)
    assert asked and "Overwrite slot 3" in asked[0][1]
    assert win.sim_radio.flash[3] == first              # cancelled: unchanged
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    t.write_key()
    pump(qapp, win)
    assert win.sim_radio.flash[3] == (keys.KIND_EP, bytes.fromhex("0102030405"))


def test_refused_write_shows_the_tools_message(qapp, win):
    t = tab(win)
    win.sim_radio.behaviour = "refuse"
    t.table.selectRow(4)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.key_edit.setText(AES)
    t.write_key()
    pump(qapp, win)
    assert "nothing was stored" in t.result.text()
    assert "nothing was stored" in win.console.text()


def test_wrong_bytes_reported_as_mismatch(qapp, win):
    t = tab(win)
    win.sim_radio.behaviour = "wrongbytes"
    t.table.selectRow(5)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.key_edit.setText(AES)
    t.write_key()
    pump(qapp, win)
    assert "MISMATCH" in t.result.text() and "FAILED" in t.result.text()
    assert t.key_edit.text() == AES                      # kept so the user can retry


def test_verify_with_and_without_key(qapp, win):
    t = tab(win)
    win.sim_radio.handle(bytes([0x43, 0x80, 7]) + bytes.fromhex(AES))
    t.table.selectRow(6)
    t.verify()
    pump(qapp, win)
    assert "check values only" in t.result.text() and "AES-256" in t.result.text()
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.key_edit.setText(AES)
    t.style_group.button(keys.STYLE_AUTO).setChecked(True)
    t.verify()
    pump(qapp, win)
    assert "MATCH: slot 7" in t.result.text()
    t.key_edit.setText("00" * 32)
    t.verify()
    pump(qapp, win)
    assert "DIFFERENT" in t.result.text()


def test_tx_key_and_style_only(qapp, win, monkeypatch):
    t = tab(win)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    t.table.selectRow(8)
    t.style_group.button(keys.STYLE_TYT).setChecked(True)
    t.set_style()
    pump(qapp, win)
    assert win.sim_radio.style[9] == keys.STYLE_TYT
    t.set_tx(9)
    pump(qapp, win)
    assert win.sim_radio.tx_key == 9 and t.table.item(8, 5).text() == "●"
    t.set_tx(0)
    pump(qapp, win)
    assert win.sim_radio.tx_key == 0 and t.table.item(8, 5).text() == ""


def test_old_firmware_explained(qapp, win):
    t = tab(win)
    win.sim_radio.behaviour = "nocheck"
    t.read_all()
    pump(qapp, win)
    assert "0x8D" in t.result.text()


def test_invalid_key_disables_write(qapp, win):
    t = tab(win)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_EP))
    t.key_edit.setText("abc")
    assert not t.write_btn.isEnabled()
    assert "3 of 10" in t.key_hint.text()


def test_columns_resizable_and_remembered(qapp, win):
    from PySide6.QtWidgets import QHeaderView
    t = tab(win)
    hh = t.table.horizontalHeader()
    assert all(hh.sectionResizeMode(c) == QHeaderView.ResizeMode.Interactive for c in range(hh.count()))
    assert not hh.stretchLastSection()
    assert t.table.columnWidth(1) < 160                  # Algorithm starts at its content width
    t.table.setColumnWidth(1, 222)
    assert win.settings.value("keys/columns") is not None
    again = KeysTab(win)                                 # a new tab restores the saved widths
    assert again.table.columnWidth(1) == 222
    again.reset_columns()
    assert again.table.columnWidth(1) < 160
    assert KeysTab(win).table.columnWidth(1) < 160         # and the reset sticks for the next start


def test_generate_follows_algorithm_and_is_never_logged(qapp, win):
    t = tab(win)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.generate()
    aes = t.key_edit.text()
    assert len(aes) == 64 and t.write_btn.isEnabled()
    assert t.key_edit.echoMode() == t.key_edit.EchoMode.Password       # still masked
    assert "Press Show" in t.key_hint.text()
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_EP))                 # an untouched generated key follows the algorithm
    assert len(t.key_edit.text()) == 10
    pump(qapp, win)
    assert aes not in win.console.text() and t.key_edit.text() not in win.console.text()
    assert "generated a new random EP (RC4) key" in win.console.text()


def test_typed_key_is_kept_on_algorithm_change(qapp, win, monkeypatch):
    t = tab(win)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.key_edit.setText("ab" * 32)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_EP))
    assert t.key_edit.text() == "ab" * 32 and not t.write_btn.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    t.generate()                                                        # declining keeps the typed key
    assert t.key_edit.text() == "ab" * 32


def test_generated_key_writes_without_a_dialog(qapp, win, monkeypatch):
    t = tab(win)
    t.table.selectRow(10)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.generate()
    key = t.key_edit.text()
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[1]) or QMessageBox.StandardButton.Cancel)
    t.write_key()
    pump(qapp, win)
    assert asked == []                                                  # empty slot, no questions
    assert win.sim_radio.flash[11] == (keys.KIND_AES, bytes.fromhex(key))
    assert "Reveal Key" in t.key_hint.text() or t.key_edit.text() == ""


def test_read_all_shows_the_radios_global_tx_key(qapp, win):
    t = tab(win)
    win.sim_radio.handle(bytes([0x43, 0x80, 4]) + bytes.fromhex(AES))
    win.sim_radio.handle(bytes([0x43, 0x81, 4]))                       # set behind the GUI's back
    t.read_all()
    pump(qapp, win)
    assert t.tx_key == 4 and t.table.item(3, 5).text() == "\u25cf"
    assert "Global TX key: slot 4" in t.read_note.text()


def test_reveal_key_asks_then_fills_the_field_and_never_logs(qapp, win, monkeypatch):
    t = tab(win)
    win.sim_radio.handle(bytes([0x43, 0x87, 6]) + bytes.fromhex(EP))
    win.sim_radio.handle(bytes([0x43, 0x8E, 6, 1]))
    t.read_all()
    pump(qapp, win)
    t.table.selectRow(5)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    t.reveal_key()
    pump(qapp, win)
    big_reads = [p for p in win.sim_radio.commands if p[:1] == b"R" and int.from_bytes(p[6:8], "big") > 1]
    assert t.key_edit.text() == "" and big_reads == []          # declined: only the 1-byte TX flags were read
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    t.reveal_key()
    pump(qapp, win)
    assert t.key_edit.text() == EP and t.current_kind() == keys.KIND_EP
    assert t.style_group.checkedId() == keys.STYLE_PLAIN
    assert t.key_edit.echoMode() == t.key_edit.EchoMode.Normal
    assert "read from flash" in t.result.text() and "MISMATCH" not in t.result.text()
    console = win.console.text().lower().replace(" ", "")
    assert EP not in console and "flashdatahidden" in console


def test_reveal_shows_a_corrupted_store(qapp, win, monkeypatch):
    t = tab(win)
    win.sim_radio.behaviour = "wrongbytes"
    win.sim_radio.handle(bytes([0x43, 0x80, 8]) + bytes.fromhex(AES))
    win.sim_radio.behaviour = "ok"
    t.read_all()
    pump(qapp, win)
    t.table.selectRow(7)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    t.reveal_key()
    pump(qapp, win)
    assert t.key_edit.text() != AES and len(t.key_edit.text()) == 64     # what the radio really holds


def test_reveal_empty_slot_reads_nothing(qapp, win):
    t = tab(win)
    t.table.selectRow(13)
    t.reveal_key()
    pump(qapp, win)
    assert "holds no key" in t.result.text()
    assert not any(p[:1] == b"R" and len(p) > 7 and int.from_bytes(p[6:8], "big") > 1 for p in win.sim_radio.commands)


def test_tyt_ep_write_reveal_and_style(qapp, win, monkeypatch):
    t = tab(win)
    key = "00112233445566778899aabbccddeeff"
    t.table.selectRow(11)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_TYT_EP))
    assert not t.style_btn.isEnabled() and not t.style_group.button(keys.STYLE_PLAIN).isEnabled()
    t.generate()
    assert len(t.key_edit.text()) == 32                       # Generate follows the algorithm: 16 bytes
    t.key_edit.setText(key)
    t.write_key()
    pump(qapp, win)
    assert win.sim_radio.flash[12] == (keys.KIND_TYT_EP, bytes.fromhex(key))
    assert 12 not in win.sim_radio.style                      # no style command for TYT EP
    assert "VERIFIED" in t.result.text()
    assert t.table.item(11, 1).text() == "TYT EP" and t.table.item(11, 4).text() == "0xF_ (fixed)"
    assert key not in win.console.text().lower().replace(" ", "")
    assert "--tyt-ep-key <32 hex chars hidden>" in win.console.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.reveal_key()
    pump(qapp, win)
    assert t.key_edit.text() == key and t.current_kind() == keys.KIND_TYT_EP
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    assert t.style_btn.isEnabled()
