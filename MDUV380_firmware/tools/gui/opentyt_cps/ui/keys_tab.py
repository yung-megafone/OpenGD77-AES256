# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Keys tab: the radio's 64 key records (what `aes_key_tool.py --list` prints), and per record: write a key,
change its on-air key ID or name, verify, reveal, delete, and the global TX key.

Key text lives only in the masked field and is cleared after a verified write; the console and log get the
command with the key replaced by its length, and the radio's 16-bit check values.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import keys
from . import theme

COLUMNS = ["#", "Kind", "Key ID", "Name", "Check", "TX"]
C_REC, C_KIND, C_ID, C_NAME, C_CHECK, C_TX = range(len(COLUMNS))
KIND_LABELS = {
    keys.KIND_AES: "AES-256  (64 hex)",
    keys.KIND_EP: "ARC4  (10 hex)",
    keys.KIND_TYT_EP: "TYT EP  (32 hex, scrambling)",
    keys.KIND_TYT_BP: "TYT BP  (4 hex, scrambling)",
}
KIND_TIPS = {
    keys.KIND_AES: "DMRA AES-256: MotoTRBO AES, TYT Universal AES-256.",
    keys.KIND_EP: "ARC4: MotoTRBO Enhanced Privacy / DMRA ARC4, the same as the stock TYT firmware's Universal RC4. "
                  "Not TYT's own 'TYT EP' mode.",
    keys.KIND_TYT_EP: "TYT EP: the stock TYT firmware's own 'Privacy: Enhanced' mode. Scrambling, not encryption: "
                      "the key picks one fixed 49-bit mask for every frame.",
    keys.KIND_TYT_BP: "TYT Basic Privacy: a 16-bit key, scrambling. It sends no key ID on the air.",
}
WIPE_WORD = "WIPE"


def _check_text(r):
    return "%04x" % r.check if r.kind != keys.KIND_EMPTY else ""


class KeysTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.records = {}           # rec -> Record from the last read (absent = not read)
        self.info = None            # StoreInfo from the last read
        self.tx_key = None          # the global TX key record (None = not read)
        self._generated = None      # the last generated key, while it is still the field's text
        self._generated_seen = False

        lay = QHBoxLayout(self)
        m = theme.METRICS.margin
        lay.setContentsMargins(m, m, m, m)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        lay.addWidget(split)

        # -- left: the record table ---------------------------------------------------------------
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        top = QHBoxLayout()
        self.read_btn = QPushButton("Read Keys")
        self.read_btn.setToolTip("Ask the radio for every record's kind, key ID, name and check value "
                                 "(aes_key_tool.py --list). No key bytes are read.")
        self.read_btn.clicked.connect(self.read_all)
        self.show_empty = QCheckBox("Show empty")
        self.show_empty.setChecked(True)
        self.show_empty.setToolTip("Show the records that hold no key")
        self.show_empty.toggled.connect(lambda _: self._apply_filter())
        top.addWidget(self.read_btn)
        top.addWidget(self.show_empty)
        top.addStretch(1)
        ll.addLayout(top)
        self.read_note = QLabel("Not read yet.")
        self.read_note.setObjectName("Dim")
        self.read_note.setWordWrap(True)
        ll.addWidget(self.read_note)

        self.table = QTableWidget(keys.REC_MAX, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeaderItem(C_ID).setToolTip("The key ID the record is known by on the air (0..255)")
        self.table.horizontalHeaderItem(C_CHECK).setToolTip("16 bits of CRC-32 over the key: compares keys "
                                                            "without moving key bytes")
        self.table.horizontalHeaderItem(C_TX).setToolTip("The global TX key: the key channels set to "
                                                         "Key: Inherit transmit with")
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(theme.METRICS.row_h)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)   # every column can be dragged wider/narrower
        hh.setStretchLastSection(False)                                # spare width stays blank, after the last column
        hh.setMinimumSectionSize(32)
        self._default_widths()
        saved = self.win.settings.value("keys/columns2")
        if saved:
            hh.restoreState(saved)
        self._resetting = False
        hh.sectionResized.connect(self._save_columns)
        hh.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        reset = QAction("Reset Column Widths", hh)
        reset.triggered.connect(self.reset_columns)
        hh.addAction(reset)
        self.table.itemSelectionChanged.connect(self._record_selected)
        ll.addWidget(self.table, 1)
        bottom = QHBoxLayout()
        self.wipe_btn = QPushButton("Wipe All Keys...")
        self.wipe_btn.setToolTip("Erase every key in the radio (asks you to type %s first)" % WIPE_WORD)
        self.wipe_btn.clicked.connect(self.wipe_all)
        bottom.addStretch(1)
        bottom.addWidget(self.wipe_btn)
        ll.addLayout(bottom)
        split.addWidget(left)

        # -- right: the selected record ------------------------------------------------------------
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.group = QGroupBox("Record 1")
        form = QFormLayout(self.group)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)

        self.alg = QComboBox()
        for i, k in enumerate(keys.KEY_KINDS):
            self.alg.addItem(KIND_LABELS[k], k)
            self.alg.setItemData(i, KIND_TIPS[k], Qt.ItemDataRole.ToolTipRole)
        self.alg.currentIndexChanged.connect(self._alg_changed)
        form.addRow("Kind:", self.alg)

        krow = QHBoxLayout()
        krow.setSpacing(6)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setFont(theme.mono_font())
        self.key_edit.textChanged.connect(self._key_edited)
        self.reveal = QPushButton("Show")
        self.reveal.setCheckable(True)
        self.reveal.setToolTip("Show or hide the key you are typing")
        self.reveal.toggled.connect(self._reveal)
        self.gen_btn = QPushButton("Generate")
        self.gen_btn.setToolTip("Fill in a new random key for the chosen kind, from the operating system's secure "
                                "random source")
        self.gen_btn.clicked.connect(self.generate)
        krow.addWidget(self.key_edit, 1)
        krow.addWidget(self.gen_btn)
        krow.addWidget(self.reveal)
        form.addRow("Key:", krow)
        self.key_hint = QLabel("")
        self.key_hint.setObjectName("Hint")
        self.key_hint.setWordWrap(True)        # long hints wrap instead of widening the panel
        form.addRow("", self.key_hint)

        idrow = QHBoxLayout()
        idrow.setSpacing(6)
        self.key_id = QSpinBox()
        self.key_id.setRange(0, 255)
        self.key_id.setToolTip("The key ID this record sends on the air, and that received calls are matched by")
        self.key_id.valueChanged.connect(self._key_id_changed)
        self.key_id_hex = QLabel("")
        self.key_id_hex.setObjectName("Dim")
        self.default_id_btn = QPushButton("Default")
        self.default_id_btn.setToolTip("The usual key ID for this kind and record (AES-256 0xF0|record, "
                                       "ARC4 the record number, TYT EP 0xF0|record)")
        self.default_id_btn.clicked.connect(self._default_id)
        idrow.addWidget(self.key_id)
        idrow.addWidget(self.key_id_hex)
        idrow.addWidget(self.default_id_btn)
        idrow.addStretch(1)
        form.addRow("Key ID:", idrow)

        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(keys.NAME_LEN)
        self.name_edit.setPlaceholderText("up to %d characters" % keys.NAME_LEN)
        self.name_edit.textChanged.connect(lambda _: self._update_buttons())
        form.addRow("Name:", self.name_edit)

        b1 = QHBoxLayout()
        b1.setSpacing(6)
        self.write_btn = QPushButton("Write")
        self.write_btn.setDefault(True)
        self.write_btn.setToolTip("Write this record, then verify it. With the key field empty, only the key ID "
                                  "and name change and the stored key stays.")
        self.write_btn.clicked.connect(self.write_key)
        self.verify_btn = QPushButton("Verify")
        self.verify_btn.setToolTip("Compare the record with the key typed above, by check value (no write, "
                                   "no key read)")
        self.verify_btn.clicked.connect(self.verify)
        self.reveal_key_btn = QPushButton("Reveal Key")
        self.reveal_key_btn.setToolTip("Read this record's key from the radio and put it in the key field. Asks "
                                       "first; the key is never written to the console or log.")
        self.reveal_key_btn.clicked.connect(self.reveal_key)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setToolTip("Empty this record (asks first)")
        self.delete_btn.clicked.connect(self.delete_key)
        for b in (self.write_btn, self.verify_btn, self.reveal_key_btn, self.delete_btn):
            b1.addWidget(b)
        form.addRow(b1)

        b2 = QHBoxLayout()
        b2.setSpacing(6)
        self.tx_btn = QPushButton("Set as Global TX Key")
        self.tx_btn.setToolTip("Channels set to Key: Inherit transmit with this record (aes_key_tool.py --tx-key N). "
                               "Channels set to a key record or Off are not affected.")
        self.tx_btn.clicked.connect(lambda: self.set_tx(self.current_record()))
        self.tx_off_btn = QPushButton("Global TX Key Off")
        self.tx_off_btn.setToolTip("Channels set to Key: Inherit transmit in clear (aes_key_tool.py --tx-key 0). "
                                   "Channels set to a key record still encrypt.")
        self.tx_off_btn.clicked.connect(lambda: self.set_tx(0))
        b2.addWidget(self.tx_btn)
        b2.addWidget(self.tx_off_btn)
        form.addRow(b2)
        rl.addWidget(self.group)

        res = QGroupBox("Result")
        rlay = QVBoxLayout(res)
        self.result = QLabel("")
        self.result.setFont(theme.mono_font())
        self.result.setTextFormat(Qt.TextFormat.RichText)
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        rlay.addWidget(self.result, 1)
        rl.addWidget(res, 1)
        note = QLabel("A record holds one key, the key ID it is known by on the air, and a name. Check values "
                      "are 16 bits of CRC-32 over the key: comparing them never moves key bytes. The global TX key "
                      "is for channels whose Key is Inherit; a channel set to a key record or Off overrides it.")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        rl.addWidget(note)
        split.addWidget(right)
        self.split = split
        split.setStretchFactor(0, 0)                                    # a wider window widens the record panel
        split.setStretchFactor(1, 1)
        self._sized = False

        self._fill_table()
        self.table.selectRow(0)
        self._record_selected()
        win.target_changed.connect(self._target_changed)
        win.mode_changed.connect(lambda m: self._update_buttons())
        win.jobs.busy_changed.connect(lambda b: self._update_buttons())
        if win.simulated:
            self.read_all()

    # -- helpers -----------------------------------------------------------------------------------
    def current_record(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() + 1 if rows else 1

    def select_record(self, rec):
        self.table.selectRow(rec - 1)

    def current_kind(self):
        return self.alg.currentData()

    def stored(self, rec=None):
        """The Record last read for `rec` (the selected one by default), or None if not read."""
        return self.records.get(rec or self.current_record())

    def _holds_key(self, rec=None):
        r = self.stored(rec)
        return r is not None and r.kind != keys.KIND_EMPTY

    def _reveal(self, on):
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        self.reveal.setText("Hide" if on else "Show")
        if on and self._is_generated():
            self._generated_seen = True
            self._key_edited()

    def _is_generated(self):
        return bool(self._generated) and keys.clean_hex(self.key_edit.text()) == self._generated

    def generate(self, *_, quiet=False):
        """Put a new random key for the chosen kind in the (masked) key field."""
        kind = self.current_kind()
        text = self.key_edit.text().strip()
        if text and not self._is_generated() and not quiet:
            r = QMessageBox.question(self, "Replace the key?", "Replace the key in the field with a new random one?")
            if r != QMessageBox.StandardButton.Yes:
                return
        self._generated = keys.generate_key(kind)
        self._generated_seen = self.reveal.isChecked()
        self.key_edit.setText(self._generated)
        self.win.bus.log("info", "generated a new random %s key (%d hex chars; not shown here)"
                         % (keys.KINDS[kind], keys.KEY_HEX_LEN[kind]))

    def _alg_changed(self, *_):
        r = self.stored()
        if r is None or r.kind != self.current_kind():       # a new kind for this record: its usual key ID
            self.key_id.setValue(keys.default_key_id(self.current_kind(), self.current_record()))
        if self._is_generated():
            self.generate(quiet=True)       # a generated key follows the kind
        else:
            self._key_edited()

    def _key_id_changed(self, v):
        self.key_id_hex.setText("0x%02X" % v)
        self._update_buttons()

    def _default_id(self):
        self.key_id.setValue(keys.default_key_id(self.current_kind(), self.current_record()))

    def _key_edited(self, *_):
        text = keys.clean_hex(self.key_edit.text())
        need = keys.KEY_HEX_LEN[self.current_kind()]
        keep = self._can_keep_key()
        if not text:
            self.key_edit.setPlaceholderText("empty: keep the stored key" if keep else "key in hex")
            self.key_hint.setText("%d hex characters%s" % (need, "; leave empty to change only the key ID and name"
                                                           if keep else ""))
            self.key_hint.setStyleSheet("")
        elif self._is_generated():
            if self._generated_seen:
                self.key_hint.setText("New random key. Keep a copy for the other radios that need it.")
                self.key_hint.setStyleSheet("color: %s;" % theme.status_color("ok"))
            else:
                self.key_hint.setText("New random key. Press Show and keep a copy for the other radios that "
                                      "need it (Reveal Key can read it back later).")
                self.key_hint.setStyleSheet("color: %s;" % theme.status_color("warn"))
        else:
            err = keys.key_error(text, self.current_kind())
            self.key_hint.setText("%d of %d hex characters%s" % (len(text), need, "" if not err else "  —  " + err))
            self.key_hint.setStyleSheet("color: %s;" % theme.status_color("ok" if not err else "warn"))
        self._update_buttons()

    def _can_keep_key(self):
        """An empty key field means "keep the stored key": only when the record holds a key of this kind."""
        r = self.stored()
        return r is not None and r.kind == self.current_kind()

    def _write_ready(self):
        text = self.key_edit.text().strip()
        if keys.name_error(self.name_edit.text()):
            return False
        if not text:
            return self._can_keep_key()
        return keys.key_error(text, self.current_kind()) is None

    def _update_buttons(self):
        ready = not self.win.jobs.busy
        held = self._holds_key()
        self.read_btn.setEnabled(ready)
        self.write_btn.setEnabled(ready and self._write_ready())
        self.verify_btn.setEnabled(ready and bool(self.key_edit.text().strip()))
        self.gen_btn.setEnabled(ready)
        self.reveal_key_btn.setEnabled(ready and held and (self.info is None or self.info.can_read))
        self.reveal_key_btn.setToolTip(self.reveal_key_btn.toolTip() if self.info is None or self.info.can_read else
                                       "This firmware build does not read keys back (built without DMR_KEY_VIEW)")
        self.delete_btn.setEnabled(ready and held)
        self.tx_btn.setEnabled(ready and held)
        self.tx_off_btn.setEnabled(ready)
        self.wipe_btn.setEnabled(ready)
        bp = self.current_kind() == keys.KIND_TYT_BP
        self.key_id.setEnabled(not bp)
        self.default_id_btn.setEnabled(not bp)
        self.key_id.setToolTip("TYT BP sends no key ID on the air" if bp else
                               "The key ID this record sends on the air, and that received calls are matched by")

    def _show_result(self, lines, state):
        """Check rows green/red by their verdict; the last line (the conclusion) in the state's color."""
        p = theme.PALETTE
        out = []
        for i, line in enumerate(lines):
            if "MISMATCH" in line:
                c = p.error
            elif line.rstrip().endswith("OK"):
                c = p.ok
            elif i == len(lines) - 1 and state != "info":
                c = theme.status_color(state)
            else:
                c = p.text
            out.append("<span style='color:%s; white-space:pre;'>%s</span>" % (c, _html(line)))
        self.result.setText("<br>".join(out))

    def _fail(self, what, e):
        msg = str(e) or e.__class__.__name__
        self._show_result(["%s failed:" % what, msg], "error")
        self.win.bus.log("err", "%s: %s" % (what, msg))
        self.win.set_status("%s failed: %s" % (what, msg), "error")

    def _target(self):
        try:
            return keys.KeyService(self.win.target(), log=self.win.bus.log)
        except keys.KeyToolError as e:
            self._fail("Radio", e)
            return None

    # -- table -------------------------------------------------------------------------------------
    def _default_widths(self):
        """Each column as wide as its header or its widest usual value, whichever is wider."""
        fm = self.table.fontMetrics()
        samples = [["64"], ["AES-256", "TYT EP", "not read"], ["255 (0xFF)"], ["W" * 8], ["ffff"], ["●"]]
        for col, values in enumerate(samples):
            w = max(fm.horizontalAdvance(t) for t in values + [COLUMNS[col]])
            self.table.setColumnWidth(col, w + 24)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._sized:                                             # sizes only mean something once laid out
            self._sized = True
            tw = self._table_width()
            self.split.setSizes([tw, max(self.split.width() - tw, 300)])

    def _table_width(self):
        t = self.table
        cols = sum(t.columnWidth(c) for c in range(t.columnCount()))
        return cols + 2 * t.frameWidth() + t.verticalScrollBar().sizeHint().width() + 2

    def _save_columns(self, *_):
        if not self._resetting:
            self.win.settings.setValue("keys/columns2", self.table.horizontalHeader().saveState())

    def reset_columns(self):
        self._resetting = True
        try:
            self._default_widths()
        finally:
            self._resetting = False
        self.win.settings.remove("keys/columns2")

    def _fill_table(self):
        p = theme.PALETTE
        sel = self.current_record() if self.table.selectionModel() else 1
        for row in range(keys.REC_MAX):
            rec = row + 1
            r = self.records.get(rec)
            if r is None:
                vals = [str(rec), "not read", "", "", "", ""]
            elif r.kind == keys.KIND_EMPTY:
                vals = [str(rec), "empty", "", "", "", ""]
            else:
                kid = "—" if r.kind == keys.KIND_TYT_BP else keys.key_id_text(r.key_id)
                vals = [str(rec), keys.KINDS.get(r.kind, "?"), kid, r.name, _check_text(r), ""]
            if self.tx_key == rec:
                vals[C_TX] = "●"
            for col, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setTextAlignment((Qt.AlignmentFlag.AlignCenter if col in (C_REC, C_TX) else Qt.AlignmentFlag.AlignLeft)
                                    | Qt.AlignmentFlag.AlignVCenter)
                if r is None or r.kind == keys.KIND_EMPTY:
                    it.setForeground(QColor(p.text_disabled))
                if col == C_TX and vals[C_TX]:
                    it.setForeground(QColor(p.accent_strong))
                    it.setToolTip("The global TX key")
                self.table.setItem(row, col, it)
        self._apply_filter()
        self.select_record(sel)

    def _apply_filter(self):
        show = self.show_empty.isChecked()
        for row in range(keys.REC_MAX):
            r = self.records.get(row + 1)
            self.table.setRowHidden(row, not show and r is not None and r.kind == keys.KIND_EMPTY)

    def _record_selected(self):
        rec = self.current_record()
        self.group.setTitle("Record %d" % rec)
        r = self.stored(rec)
        self.alg.blockSignals(True)
        if r is not None and r.kind in keys.KEY_KINDS:
            self.alg.setCurrentIndex(self.alg.findData(r.kind))
        self.alg.blockSignals(False)
        self.name_edit.setText(r.name if r is not None and r.kind else "")
        self.key_id.setValue(r.key_id if r is not None and r.kind == self.current_kind()
                             else keys.default_key_id(self.current_kind(), rec))
        self._key_id_changed(self.key_id.value())
        self._key_edited()

    def _target_changed(self):
        self.records.clear()
        self.info = None
        self.tx_key = None
        self._fill_table()
        self.read_note.setText("Not read yet.")
        self.result.setText("")
        if self.win.simulated:
            self.read_all()

    def _note(self):
        i = self.info
        if i is None:
            return "Not read yet."
        text = "%d of %d records hold a key. Global TX key: %s." % (
            i.used, i.records, "record %d" % i.tx if i.tx else "off")
        if i.state == keys.STATE_FOREIGN:
            text += (" The radio's key store was written by another radio (its chip ID differs): its keys cannot "
                     "be read here. Writing a key starts the store afresh.")
        return text

    def _store_read(self, store):
        self.info = store.info
        self.tx_key = store.info.tx
        self.records = {r.rec: r for r in store.records}
        self._fill_table()
        self._record_selected()
        self.read_note.setText(self._note())
        self.read_note.setStyleSheet("color: %s;" % theme.status_color("warn")
                                     if store.info.state == keys.STATE_FOREIGN else "")

    def _refresh_after(self, svc, out):
        """Run inside a job: the store as it is now, read with the same service."""
        return out, svc.read_store()

    # -- actions -----------------------------------------------------------------------------------
    def read_all(self):
        svc = self._target()
        if not svc:
            return
        self.win.set_status("Reading the keys...")

        def done(store):
            self._store_read(store)
            for r in store.records:
                if r.kind:
                    self.win.bus.log("out", keys.kt.format_record(r, store.info.tx))
            self.win.set_status("Read %d records (%d hold a key)" % (len(store.records), store.info.used), "ok")

        self.win.jobs.radio(svc.read_store, on_done=done, on_error=lambda e: self._fail("Reading the keys", e))

    def reveal_key(self):
        rec = self.current_record()
        if not self._holds_key(rec):
            self._show_result(["record %d holds no key: nothing to reveal" % rec], "info")
            return
        r = QMessageBox.question(
            self, "Reveal record %d's key?" % rec,
            "This reads record %d's key from the radio over USB and puts it in the key field, in clear.\n\n"
            "The key is not written to the console or the log file. Anyone who can see this screen can read it."
            "\n\nReveal the key?" % rec)
        if r != QMessageBox.StandardButton.Yes:
            return
        svc = self._target()
        if not svc:
            return
        self.win.set_status("Reading record %d's key..." % rec)

        def done(out):
            kind, key = out
            if kind == keys.KIND_EMPTY:
                self._show_result(["record %d holds no key" % rec], "warn")
                return
            self.alg.blockSignals(True)
            self.alg.setCurrentIndex(self.alg.findData(kind))
            self.alg.blockSignals(False)
            self._generated = None
            self.key_edit.setText(key.hex())
            self.reveal.setChecked(True)
            lines = ["record %d: %s key read from the radio (%d hex chars)" % (rec, keys.KINDS[kind], len(key) * 2)]
            stored = self.stored(rec)
            if stored is not None and stored.check != keys.check16(key):
                lines.append("MISMATCH: it does not match the record's check %04x" % stored.check)
            self._show_result(lines, "info")
            self.win.bus.log("info", "record %d's key revealed in the window (not logged)" % rec)
            self.win.set_status("Record %d's key is in the key field" % rec, "ok")

        self.win.jobs.radio(svc.reveal, rec, on_done=done, on_error=lambda e: self._fail("Revealing record %d" % rec, e))

    def write_key(self):
        rec, kind = self.current_record(), self.current_kind()
        key_text = self.key_edit.text().strip() or None
        if key_text:
            err = keys.key_error(key_text, kind)
            if err:
                self._fail("Write", err)
                return
        elif not self._can_keep_key():
            self._fail("Write", "type a key: record %d holds no %s key to keep" % (rec, keys.KINDS[kind]))
            return
        err = keys.name_error(self.name_edit.text())
        if err:
            self._fail("Write", err)
            return
        r = self.stored(rec)
        if key_text and r is not None and r.kind != keys.KIND_EMPTY:
            q = QMessageBox.warning(
                self, "Replace record %d's key?" % rec,
                "Record %d already holds a key:\n\n    %s  key ID %s  \"%s\"  check %04x\n\n"
                "Writing replaces it. The old key cannot be recovered from the radio.\n\nReplace it?" % (
                    rec, keys.KINDS.get(r.kind, "?"), keys.key_id_text(r.key_id), r.name, r.check),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
            if q != QMessageBox.StandardButton.Yes:
                self.win.bus.log("info", "write to record %d cancelled: the record was not changed" % rec)
                self.win.set_status("Write cancelled")
                return
        self._check_duplicate_id(rec, kind)
        svc = self._target()
        if not svc:
            return
        key_id = None if kind == keys.KIND_TYT_BP else self.key_id.value()
        name = self.name_edit.text() or None
        what = "%s key" % keys.KINDS[kind] if key_text else "key ID and name"
        self.win.set_status("Writing record %d's %s..." % (rec, what))

        def job():
            return self._refresh_after(svc, svc.write(rec, kind, key_text, key_id, name))

        def done(out):
            res, store = out
            self._store_read(store)
            lines = ["writing record %d's %s ..." % (rec, what)] + res.lines()
            if res.ok:
                lines.append("VERIFIED: record %d holds what you sent (in flash and in use)." % rec)
                self._generated = None
                self.key_edit.clear()
                self.reveal.setChecked(False)
                self.win.bus.log("ok", lines[-1])
                self.win.set_status("Record %d written and verified" % rec, "ok")
            else:
                lines.append("FAILED: the radio's copy is not what you sent.")
                self.win.bus.log("err", "FAILED: record %d: the radio's copy is not what you sent." % rec)
                self.win.set_status("Record %d: the radio's copy is not what you sent" % rec, "error")
            for line in res.lines():
                self.win.bus.log("out", line)
            self._show_result(lines, "ok" if res.ok else "error")

        self.win.jobs.radio(job, on_done=done, on_error=lambda e: self._fail("Writing record %d" % rec, e))

    def _check_duplicate_id(self, rec, kind):
        """Two records of one kind with one key ID: receive uses the lower one. Say so (it is allowed)."""
        if kind == keys.KIND_TYT_BP:
            return
        kid = self.key_id.value()
        for r in self.records.values():
            if r.rec != rec and r.kind == kind and r.key_id == kid:
                self.win.bus.log("warn", "record %d also has %s key ID %s: a received call with that ID uses "
                                         "record %d" % (r.rec, keys.KINDS[kind], keys.key_id_text(kid), min(r.rec, rec)))

    def verify(self):
        rec, kind = self.current_record(), self.current_kind()
        text = self.key_edit.text().strip()
        err = keys.key_error(text, kind)
        if err:
            self._fail("Verify", err)
            return
        svc = self._target()
        if not svc:
            return
        self.win.set_status("Verifying record %d..." % rec)

        def done(res):
            lines = ["verifying record %d against the key typed above ..." % rec] + res.lines
            lines.append("MATCH: record %d holds this key." % rec if res.ok else
                         "DIFFERENT: record %d does not hold this key." % rec)
            for line in res.lines:
                self.win.bus.log("out", line)
            self.win.bus.log("ok" if res.ok else "err", lines[-1])
            self.win.set_status(lines[-1], "ok" if res.ok else "error")
            self._show_result(lines, "ok" if res.ok else "error")

        self.win.jobs.radio(svc.verify, rec, text, kind, on_done=done,
                            on_error=lambda e: self._fail("Verifying record %d" % rec, e))

    def delete_key(self):
        rec = self.current_record()
        r = self.stored(rec)
        if r is None or r.kind == keys.KIND_EMPTY:
            return
        q = QMessageBox.warning(
            self, "Delete record %d?" % rec,
            "Delete record %d (%s, key ID %s, \"%s\")?\n\nThe key cannot be recovered from the radio.%s" % (
                rec, keys.KINDS.get(r.kind, "?"), keys.key_id_text(r.key_id), r.name,
                "\n\nIt is the global TX key: channels set to Inherit will transmit in clear." if self.tx_key == rec else ""),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if q != QMessageBox.StandardButton.Yes:
            return
        svc = self._target()
        if not svc:
            return

        def done(out):
            res, store = out
            self._store_read(store)
            line = "Record %d deleted." % rec if res.ok else "FAILED: record %d still holds a key." % rec
            self._show_result(res.lines() + [line], "ok" if res.ok else "error")
            self.win.bus.log("ok" if res.ok else "err", line)
            self.win.set_status(line, "ok" if res.ok else "error")

        self.win.jobs.radio(lambda: self._refresh_after(svc, svc.delete(rec)), on_done=done,
                            on_error=lambda e: self._fail("Deleting record %d" % rec, e))

    def set_tx(self, rec):
        if rec and not self._holds_key(rec):
            self._show_result(["record %d holds no key: it cannot be the global TX key" % rec], "warn")
            return
        svc = self._target()
        if not svc:
            return

        def done(out):
            _, store = out
            self._store_read(store)
            line = ("Global TX key set to record %d." % rec if rec else
                    "Global TX key off: channels set to Inherit transmit in clear.")
            self._show_result([line], "ok")
            self.win.bus.log("ok", line)
            self.win.set_status(line, "ok")

        self.win.jobs.radio(lambda: self._refresh_after(svc, svc.set_tx_key(rec)), on_done=done,
                            on_error=lambda e: self._fail("Setting the global TX key", e))

    def wipe_all(self):
        word, ok = QInputDialog.getText(
            self, "Wipe every key?",
            "This erases all %d key records and the global TX key from the radio. They cannot be recovered.\n\n"
            "Type %s to confirm:" % (keys.REC_MAX, WIPE_WORD))
        if not ok or word.strip() != WIPE_WORD:
            if ok:
                self._show_result(["Wipe cancelled: the confirmation word was not %s." % WIPE_WORD], "info")
            return
        svc = self._target()
        if not svc:
            return

        def done(out):
            _, store = out
            self._store_read(store)
            self._show_result(["Every key erased."], "ok")
            self.win.bus.log("ok", "every key erased from the radio")
            self.win.set_status("Every key erased", "ok")

        self.win.jobs.radio(lambda: self._refresh_after(svc, svc.wipe()), on_done=done,
                            on_error=lambda e: self._fail("Wiping the keys", e))


def _html(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
