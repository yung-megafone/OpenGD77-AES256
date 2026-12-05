# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Keys tab, driven headless against the simulated radio."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QInputDialog, QMessageBox  # noqa: E402

from opentyt_cps.core import keys  # noqa: E402
from conftest import dispose  # noqa: E402
from opentyt_cps.ui import app as A  # noqa: E402
from opentyt_cps.ui.keys_tab import C_CHECK, C_ID, C_KIND, C_NAME, C_TX, KeysTab  # noqa: E402

AES = "3c" * 32
EP = "a1b2c3d4e5"
YES, CANCEL, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.No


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


def reread(qapp, win):
    t = tab(win)
    t.read_all()
    pump(qapp, win)
    return t


def write(qapp, win, rec, kind, key=None, key_id=None, name=None):
    t = tab(win)
    t.select_record(rec)
    t.alg.setCurrentIndex(t.alg.findData(kind))
    if key is not None:
        t.key_edit.setText(key)
    if key_id is not None:
        t.key_id.setValue(key_id)
    if name is not None:
        t.name_edit.setText(name)
    t.write_key()
    pump(qapp, win)
    return t


def test_reads_all_64_records_on_start(qapp, win):
    t = tab(win)
    assert len(t.records) == 64 and t.table.rowCount() == 64
    assert t.table.item(0, C_KIND).text() == "empty"
    assert "0 of 64" in t.read_note.text()


def test_write_with_id_and_name_verifies_and_masks(qapp, win):
    t = write(qapp, win, 40, keys.KIND_AES, AES, key_id=200, name="Fire")
    r = win.sim_radio.records[40]
    assert (r.kind, r.key, r.key_id, r.name) == (keys.KIND_AES, bytes.fromhex(AES), 200, "Fire")
    assert "VERIFIED" in t.result.text()
    assert t.key_edit.text() == ""                       # cleared after a verified write
    assert t.table.item(39, C_KIND).text() == "AES-256" and t.table.item(39, C_ID).text() == "200 (0xC8)"
    assert t.table.item(39, C_NAME).text() == "Fire" and t.table.item(39, C_CHECK).text()
    console = win.console.text().lower().replace(" ", "")
    assert AES not in console and "3c3c3c3c" not in console
    assert "<64hexcharshidden>" in console


def test_new_record_gets_its_kinds_default_id(qapp, win):
    t = tab(win)
    t.select_record(3)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    assert t.key_id.value() == 0xF3
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_EP))
    assert t.key_id.value() == 3
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_TYT_BP))
    assert not t.key_id.isEnabled()


def test_change_id_and_name_without_the_key(qapp, win):
    win.sim_radio.store(5, keys.KIND_EP, bytes.fromhex(EP), key_id=5, name="Old")
    t = reread(qapp, win)
    t.select_record(5)
    assert t.current_kind() == keys.KIND_EP and t.key_id.value() == 5 and t.name_edit.text() == "Old"
    assert "keep the stored key" in t.key_edit.placeholderText()
    assert t.write_btn.isEnabled()
    t.key_id.setValue(77)
    t.name_edit.setText("New")
    t.write_key()
    pump(qapp, win)
    r = win.sim_radio.records[5]
    assert (r.key, r.key_id, r.name) == (bytes.fromhex(EP), 77, "New") and "VERIFIED" in t.result.text()
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))            # another kind: a key is needed
    assert not t.write_btn.isEnabled()


def test_replacing_a_key_needs_confirmation(qapp, win, monkeypatch):
    write(qapp, win, 3, keys.KIND_EP, EP)
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[1]) or CANCEL)
    t = write(qapp, win, 3, keys.KIND_EP, "0102030405")
    assert asked == ["Replace record 3's key?"] and win.sim_radio.records[3].key == bytes.fromhex(EP)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: YES)
    t.write_key()
    pump(qapp, win)
    assert win.sim_radio.records[3].key == bytes.fromhex("0102030405")


def test_failed_write_shows_the_tools_message(qapp, win):
    win.sim_radio.behaviour = "refuse"
    t = write(qapp, win, 4, keys.KIND_AES, AES)
    assert "flash write failed" in t.result.text() and "flash write failed" in win.console.text()


def test_wrong_bytes_reported_as_mismatch(qapp, win):
    win.sim_radio.behaviour = "wrongbytes"
    t = write(qapp, win, 6, keys.KIND_AES, AES)
    assert "MISMATCH" in t.result.text() and "FAILED" in t.result.text()
    assert t.key_edit.text() == AES                      # kept so the user can retry


def test_verify(qapp, win):
    win.sim_radio.store(7, keys.KIND_AES, bytes.fromhex(AES))
    t = reread(qapp, win)
    t.select_record(7)
    t.key_edit.setText(AES)
    t.verify()
    pump(qapp, win)
    assert "MATCH: record 7" in t.result.text()
    t.key_edit.setText("00" * 32)
    t.verify()
    pump(qapp, win)
    assert "DIFFERENT" in t.result.text()


def test_global_tx_key(qapp, win):
    win.sim_radio.store(9, keys.KIND_AES, bytes.fromhex(AES))
    t = reread(qapp, win)
    t.select_record(10)
    assert not t.tx_btn.isEnabled()                     # empty record
    t.set_tx(9)
    pump(qapp, win)
    assert win.sim_radio.tx_key == 9 and t.table.item(8, C_TX).text() == "●"
    assert "Global TX key: record 9" in t.read_note.text()
    t.set_tx(0)
    pump(qapp, win)
    assert win.sim_radio.tx_key == 0 and t.table.item(8, C_TX).text() == ""


def test_delete_asks_and_turns_tx_off(qapp, win, monkeypatch):
    win.sim_radio.store(12, keys.KIND_AES, bytes.fromhex(AES))
    win.sim_radio.tx_key = 12
    t = reread(qapp, win)
    t.select_record(12)
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or CANCEL)
    t.delete_key()
    pump(qapp, win)
    assert 12 in win.sim_radio.records and "global TX key" in asked[0]
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: YES)
    t.delete_key()
    pump(qapp, win)
    assert 12 not in win.sim_radio.records and win.sim_radio.tx_key == 0
    assert t.table.item(11, C_KIND).text() == "empty"


def test_wipe_needs_the_word(qapp, win, monkeypatch):
    win.sim_radio.store(1, keys.KIND_AES, bytes.fromhex(AES))
    t = reread(qapp, win)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("wipe it", True))
    t.wipe_all()
    pump(qapp, win)
    assert win.sim_radio.records and "cancelled" in t.result.text()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("WIPE", True))
    t.wipe_all()
    pump(qapp, win)
    assert not win.sim_radio.records and "0 of 64" in t.read_note.text()


def test_old_firmware_explained(qapp, win):
    win.sim_radio.behaviour = "old"
    t = reread(qapp, win)
    assert "predates the key store" in t.result.text()


def test_foreign_store_explained(qapp, win):
    win.sim_radio.state = keys.STATE_FOREIGN
    t = reread(qapp, win)
    assert "another radio" in t.read_note.text()


def test_invalid_input_disables_write(qapp, win):
    t = tab(win)
    t.select_record(20)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_EP))
    t.key_edit.setText("abc")
    assert not t.write_btn.isEnabled() and "3 of 10" in t.key_hint.text()
    t.key_edit.setText(EP)
    assert t.write_btn.isEnabled()
    t.key_edit.setText("")
    assert not t.write_btn.isEnabled()                  # empty record: nothing to keep


def test_show_empty_filter(qapp, win):
    win.sim_radio.store(2, keys.KIND_AES, bytes.fromhex(AES))
    t = reread(qapp, win)
    t.show_empty.setChecked(False)
    assert t.table.isRowHidden(0) and not t.table.isRowHidden(1)
    t.show_empty.setChecked(True)
    assert not t.table.isRowHidden(0)


def test_columns_resizable_and_remembered(qapp, win):
    from PySide6.QtWidgets import QHeaderView
    t = tab(win)
    hh = t.table.horizontalHeader()
    assert all(hh.sectionResizeMode(c) == QHeaderView.ResizeMode.Interactive for c in range(hh.count()))
    assert t.table.columnWidth(C_NAME) < 200
    t.table.setColumnWidth(C_NAME, 222)
    again = KeysTab(win)                                 # a new tab restores the saved widths
    assert again.table.columnWidth(C_NAME) == 222
    again.reset_columns()
    assert KeysTab(win).table.columnWidth(C_NAME) < 200


def test_generate_follows_kind_and_is_never_logged(qapp, win):
    t = tab(win)
    t.select_record(30)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.generate()
    aes = t.key_edit.text()
    assert len(aes) == 64 and t.write_btn.isEnabled()
    assert t.key_edit.echoMode() == t.key_edit.EchoMode.Password       # still masked
    assert "Press Show" in t.key_hint.text()
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_TYT_BP))             # an untouched generated key follows the kind
    assert len(t.key_edit.text()) == 4
    pump(qapp, win)
    assert aes not in win.console.text() and t.key_edit.text() not in win.console.text()
    assert "generated a new random TYT BP key" in win.console.text()


def test_typed_key_is_kept_on_kind_change(qapp, win, monkeypatch):
    t = tab(win)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.key_edit.setText("ab" * 32)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_EP))
    assert t.key_edit.text() == "ab" * 32 and not t.write_btn.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: NO)
    t.generate()                                                        # declining keeps the typed key
    assert t.key_edit.text() == "ab" * 32


def test_reveal_asks_then_fills_the_field_and_never_logs(qapp, win, monkeypatch):
    win.sim_radio.store(6, keys.KIND_EP, bytes.fromhex(EP))
    t = reread(qapp, win)
    t.select_record(6)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: NO)
    t.reveal_key()
    pump(qapp, win)
    assert t.key_edit.text() == "" and not any(p[1:2] == b"\xc3" for p in win.sim_radio.commands)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: YES)
    t.alg.setCurrentIndex(t.alg.findData(keys.KIND_AES))
    t.reveal_key()
    pump(qapp, win)
    assert t.key_edit.text() == EP and t.current_kind() == keys.KIND_EP
    assert t.key_edit.echoMode() == t.key_edit.EchoMode.Normal
    assert "read from the radio" in t.result.text() and "MISMATCH" not in t.result.text()
    console = win.console.text().lower().replace(" ", "")
    assert EP not in console and "keybyteshidden" in console


def test_reveal_disabled_without_key_view(qapp, win):
    win.sim_radio.store(6, keys.KIND_EP, bytes.fromhex(EP))
    win.sim_radio.can_read = False
    t = reread(qapp, win)
    t.select_record(6)
    assert not t.reveal_key_btn.isEnabled() and "DMR_KEY_VIEW" in t.reveal_key_btn.toolTip()


def test_tyt_bp_write(qapp, win):
    t = write(qapp, win, 64, keys.KIND_TYT_BP, "1234", name="Scram")
    r = win.sim_radio.records[64]
    assert (r.kind, r.key, r.name) == (keys.KIND_TYT_BP, b"\x12\x34", "Scram") and "VERIFIED" in t.result.text()
    assert t.table.item(63, C_KIND).text() == "TYT BP" and t.table.item(63, C_ID).text() == "—"
