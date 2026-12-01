# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Keys tab: the 15 key slots (what `aes_key_tool.py --show` prints) and per-slot write / verify / style, and the global TX key.

Key text lives only in the masked field and is cleared after a verified write; the console and log get the
command with the key replaced by its length, and the radio's 16-bit check values.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import keys
from . import theme

COLUMNS = ["Slot", "Algorithm", "Flash check", "RAM check", "Key-ID style", "Global TX"]
STYLE_TIPS = {
    keys.STYLE_AUTO: "AES-256 keys send 0xF0|id (the TYT scheme), EP keys send the plain id (the default)",
    keys.STYLE_PLAIN: "send the bare id 1..15",
    keys.STYLE_TYT: "send 0xF0|id",
}


def _check_text(kind, chk):
    return "%04x" % chk if kind != keys.KIND_EMPTY else "----"


class KeysTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.slots = {}             # slot -> SlotCheck from the last read
        self.tx_key = None          # the slot flagged as global TX key in the radio's key table (None = not read)
        self.busy = False
        self._generated = None      # the last generated key, while it is still the field's text
        self._generated_seen = False

        lay = QHBoxLayout(self)
        m = theme.METRICS.margin
        lay.setContentsMargins(m, m, m, m)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        lay.addWidget(split)

        # -- left: the slot table ----------------------------------------------------------------
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        top = QHBoxLayout()
        self.read_btn = QPushButton("Read All Slots")
        self.read_btn.setToolTip("Ask the radio for every slot's kind and check value (aes_key_tool.py --show). "
                                 "No key bytes are read.")
        self.read_btn.clicked.connect(self.read_all)
        self.read_note = QLabel("Not read yet.")
        self.read_note.setObjectName("Dim")
        top.addWidget(self.read_btn)
        top.addWidget(self.read_note, 1)
        ll.addLayout(top)

        self.table = QTableWidget(keys.SLOT_MAX, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeaderItem(5).setToolTip("The global TX key: the key channels set to Encrypt TX: Inherit "
                                                      "transmit with. Read from the TX flag in the radio's key table.")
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
        saved = self.win.settings.value("keys/columns")
        if saved:
            hh.restoreState(saved)
        self._resetting = False
        hh.sectionResized.connect(self._save_columns)
        hh.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        reset = QAction("Reset Column Widths", hh)
        reset.triggered.connect(self.reset_columns)
        hh.addAction(reset)
        self.table.itemSelectionChanged.connect(self._slot_selected)
        ll.addWidget(self.table, 1)
        note = QLabel("Check values are 16 bits of CRC-32 over the key, for the copy in flash and the copy in use "
                      "(RAM): comparing them never moves key bytes. Global TX is the key for channels whose "
                      "Encrypt TX is Inherit; a channel set to a key slot or Off overrides it. Reveal Key reads "
                      "a slot's key back from the radio's flash.")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        ll.addWidget(note)
        split.addWidget(left)

        # -- right: the selected slot ------------------------------------------------------------
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.group = QGroupBox("Slot 1")
        form = QFormLayout(self.group)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)

        self.alg = QComboBox()
        self.alg.addItem("AES-256  (64 hex)", keys.KIND_AES)
        self.alg.addItem("EP / RC4  (10 hex)", keys.KIND_EP)
        self.alg.addItem("TYT EP  (32 hex, scrambling)", keys.KIND_TYT_EP)
        self.alg.setItemData(1, "Enhanced Privacy: MotoTRBO EP, the same as the stock TYT firmware's Universal RC4. "
                                "Not TYT's own 'TYT EP' mode, which is the next choice.",
                             Qt.ItemDataRole.ToolTipRole)
        self.alg.setItemData(2, "TYT EP: the stock TYT firmware's own 'Privacy: Enhanced' mode. Scrambling, not "
                                "encryption: the key picks one fixed 49-bit mask for every frame, so anyone who "
                                "recovers the mask hears every call. A channel using it descrambles all its calls.",
                             Qt.ItemDataRole.ToolTipRole)
        self.alg.setToolTip("AES-256: DMRA AES, TYT Universal AES-256.\n"
                            "EP / RC4: MotoTRBO Enhanced Privacy = TYT Universal RC4.\n"
                            "TYT EP: the stock TYT 'Enhanced' mode (scrambling, not encryption).")
        self.alg.currentIndexChanged.connect(self._alg_changed)
        form.addRow("Algorithm:", self.alg)

        krow = QHBoxLayout()
        krow.setSpacing(6)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("key in hex")
        self.key_edit.setFont(theme.mono_font())
        self.key_edit.textChanged.connect(self._key_edited)
        self.reveal = QPushButton("Show")
        self.reveal.setCheckable(True)
        self.reveal.setToolTip("Show or hide the key you are typing")
        self.reveal.toggled.connect(self._reveal)
        self.gen_btn = QPushButton("Generate")
        self.gen_btn.setToolTip("Fill in a new random key for the chosen algorithm (64 hex for AES-256, 10 hex for EP), "
                                "from the operating system's secure random source")
        self.gen_btn.clicked.connect(self.generate)
        krow.addWidget(self.key_edit, 1)
        krow.addWidget(self.gen_btn)
        krow.addWidget(self.reveal)
        form.addRow("Key:", krow)
        self.key_hint = QLabel("")
        self.key_hint.setObjectName("Hint")
        self.key_hint.setWordWrap(True)        # long hints wrap instead of widening the panel
        form.addRow("", self.key_hint)

        srow = QHBoxLayout()
        srow.setSpacing(16)
        self.style_group = QButtonGroup(self)
        for sid in (keys.STYLE_AUTO, keys.STYLE_PLAIN, keys.STYLE_TYT):
            rb = QRadioButton(keys.STYLE_LABELS[sid])
            rb.setToolTip(STYLE_TIPS[sid])
            self.style_group.addButton(rb, sid)
            srow.addWidget(rb)
        self.style_group.button(keys.STYLE_AUTO).setChecked(True)
        srow.addStretch(1)
        form.addRow("Key-ID style:", srow)

        b1 = QHBoxLayout()
        b1.setSpacing(6)
        self.write_btn = QPushButton("Write Key")
        self.write_btn.setDefault(True)
        self.write_btn.setToolTip("Write the key and the chosen style to this slot, then verify it")
        self.write_btn.clicked.connect(self.write_key)
        self.verify_btn = QPushButton("Verify")
        self.verify_btn.setToolTip("Compare the slot with the key typed above (no write). "
                                   "With no key typed, show the slot's check values.")
        self.verify_btn.clicked.connect(self.verify)
        self.style_btn = QPushButton("Set Style Only")
        self.style_btn.setToolTip("Change only this slot's key-ID style")
        self.style_btn.clicked.connect(self.set_style)
        b1.addWidget(self.write_btn)
        b1.addWidget(self.verify_btn)
        b1.addWidget(self.style_btn)
        self.reveal_key_btn = QPushButton("Reveal Key")
        self.reveal_key_btn.setToolTip("Read this slot's key back from the radio's SPI flash and put it in the key "
                                       "field. Asks first; the key is never written to the console or log.")
        self.reveal_key_btn.clicked.connect(self.reveal_key)
        b1.addWidget(self.reveal_key_btn)
        form.addRow(b1)

        b2 = QHBoxLayout()
        b2.setSpacing(6)
        self.tx_btn = QPushButton("Set as Global TX Key")
        self.tx_btn.setToolTip("Channels set to Encrypt TX: Inherit transmit with this slot (aes_key_tool.py --tx-key N). "
                               "Channels set to a key slot or Off are not affected.")
        self.tx_btn.clicked.connect(lambda: self.set_tx(self.current_slot()))
        self.tx_off_btn = QPushButton("Global TX Key Off")
        self.tx_off_btn.setToolTip("Channels set to Encrypt TX: Inherit transmit in clear (aes_key_tool.py --tx-key 0). "
                                   "Channels set to a key slot still encrypt.")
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
        split.addWidget(right)
        self.split = split
        split.setStretchFactor(0, 0)                                    # a wider window widens the slot panel
        split.setStretchFactor(1, 1)
        self._sized = False

        self._fill_table()
        self.table.selectRow(0)
        self._key_edited()
        win.target_changed.connect(self._target_changed)
        win.mode_changed.connect(lambda m: self._update_buttons())
        win.jobs.busy_changed.connect(lambda b: self._update_buttons())
        if win.simulated:
            self.read_all()

    # -- helpers -----------------------------------------------------------------------------------
    def current_slot(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() + 1 if rows else 1

    def current_style(self):
        return self.style_group.checkedId()

    def current_kind(self):
        return self.alg.currentData()

    def _reveal(self, on):
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        self.reveal.setText("Hide" if on else "Show")
        if on and self._is_generated():
            self._generated_seen = True
            self._key_edited()

    def _is_generated(self):
        return bool(self._generated) and keys.clean_hex(self.key_edit.text()) == self._generated

    def generate(self, *_, quiet=False):
        """Put a new random key for the chosen algorithm in the (masked) key field."""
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
        if self._is_generated():
            self.generate(quiet=True)       # a generated key follows the algorithm: 64 hex <-> 10 hex
        else:
            self._key_edited()

    def _key_edited(self, *_):
        text = keys.clean_hex(self.key_edit.text())
        need = keys.KEY_HEX_LEN[self.current_kind()]
        if not text:
            self.key_hint.setText("%d hex characters" % need)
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

    def _update_buttons(self):
        ready = not self.win.jobs.busy
        valid = keys.key_error(self.key_edit.text(), self.current_kind()) is None
        tyt = self.current_kind() == keys.KIND_TYT_EP
        self.read_btn.setEnabled(ready)
        self.write_btn.setEnabled(ready and valid)
        for b in (self.verify_btn, self.tx_btn, self.tx_off_btn, self.gen_btn, self.reveal_key_btn):
            b.setEnabled(ready)
        # A TYT EP call always announces 0xF0|slot: the key-ID style does not apply to it.
        self.style_btn.setEnabled(ready and not tyt)
        for b in self.style_group.buttons():
            b.setEnabled(not tyt)
            b.setToolTip("Not used by TYT EP: it always sends 0xF0|slot" if tyt else STYLE_TIPS[self.style_group.id(b)])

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
        samples = [["15"], ["AES-256", "EP (RC4)", "not read"], ["ffff", "----"], ["ffff", "----"],
                   [keys.STYLE_LABELS[s] for s in keys.STYLE_LABELS], ["\u25cf"]]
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
            self.win.settings.setValue("keys/columns", self.table.horizontalHeader().saveState())

    def reset_columns(self):
        self._resetting = True
        try:
            self._default_widths()
        finally:
            self._resetting = False
        self.win.settings.remove("keys/columns")

    def _fill_table(self):
        p = theme.PALETTE
        for row in range(keys.SLOT_MAX):
            slot = row + 1
            c = self.slots.get(slot)
            if c is None:
                vals = [str(slot), "not read", "", "", "", ""]
            else:
                vals = [str(slot), keys.KINDS.get(c.kind_flash, "?"), _check_text(c.kind_flash, c.check_flash),
                        _check_text(c.kind_ram, c.check_ram), keys.STYLE_LABELS.get(c.style, "?"), ""]
                if c.kind_flash == keys.KIND_TYT_EP:
                    vals[4] = "0xF_ (fixed)"      # TYT EP always announces 0xF0|slot
                if c.kind_ram != c.kind_flash:
                    vals[1] += "  (in use: %s)" % keys.KINDS.get(c.kind_ram, "?")
            if self.tx_key == slot:
                vals[5] = "●"
            for col, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setTextAlignment((Qt.AlignmentFlag.AlignCenter if col in (0, 5) else Qt.AlignmentFlag.AlignLeft)
                                    | Qt.AlignmentFlag.AlignVCenter)
                if c is None or (col in (1, 2, 3) and not keys.occupied(c)):
                    it.setForeground(QColor(p.text_disabled))
                if c is not None and col == 3 and (c.kind_ram, c.check_ram) != (c.kind_flash, c.check_flash):
                    it.setForeground(QColor(p.error))
                    it.setToolTip("The copy in use differs from the copy in flash")
                if col == 5 and vals[5]:
                    it.setForeground(QColor(p.accent_strong))
                    it.setToolTip("Selected as the global TX key from this tool")
                self.table.setItem(row, col, it)

    def _slot_selected(self):
        slot = self.current_slot()
        self.group.setTitle("Slot %d" % slot)
        c = self.slots.get(slot)
        if c is not None:
            if c.kind_flash in (keys.KIND_AES, keys.KIND_EP, keys.KIND_TYT_EP):
                self.alg.setCurrentIndex(self.alg.findData(c.kind_flash))
            btn = self.style_group.button(c.style)
            if btn:
                btn.setChecked(True)

    def _target_changed(self):
        self.slots.clear()
        self.tx_key = None
        self._fill_table()
        self.read_note.setText("Not read yet.")
        self.result.setText("")
        if self.win.simulated:
            self.read_all()

    def _update_slot(self, slot, c):
        self.slots[slot] = c
        sel = self.current_slot()
        self._fill_table()
        self.table.selectRow(sel - 1)

    # -- actions -----------------------------------------------------------------------------------
    def read_all(self):
        svc = self._target()
        if not svc:
            return
        self.win.set_status("Reading all slots...")

        def job():
            checks = svc.read_all()
            try:
                tx = svc.read_global_tx()
            except (keys.TableError, keys.KeyToolError) as e:
                self.win.bus.log("warn", "could not read the global TX flag: %s" % e)
                tx = None
            return checks, tx

        def done(out):
            checks, tx = out
            self.tx_key = tx
            self.slots = {i + 1: c for i, c in enumerate(checks)}
            sel = self.current_slot()
            self._fill_table()
            self.table.selectRow(sel - 1)
            used = sum(1 for c in checks if keys.occupied(c))
            self.read_note.setText("%d of %d slots hold a key. Global TX key: %s." % (
                used, len(checks), "unknown" if tx is None else ("slot %d" % tx if tx else "none")))
            for i, c in enumerate(checks, 1):
                self.win.bus.log("out", keys.check_lines(i, c))
            self.win.set_status("Read %d slots" % len(checks), "ok")

        self.win.jobs.radio(job, on_done=done, on_error=lambda e: self._fail("Reading the slots", e))

    def reveal_key(self):
        slot = self.current_slot()
        c = self.slots.get(slot)
        if c is not None and not keys.occupied(c):
            self._show_result(["slot %d holds no key: nothing to reveal" % slot], "info")
            return
        r = QMessageBox.question(
            self, "Reveal slot %d's key?" % slot,
            "This reads the radio's key table from its SPI flash over USB and puts slot %d's key in the key "
            "field, in clear when you press Show.\n\nThe key is not written to the console or the log file. "
            "Anyone who can see this screen can read it.\n\nReveal the key?" % slot)
        if r != QMessageBox.StandardButton.Yes:
            return
        svc = self._target()
        if not svc:
            return
        self.win.set_status("Reading slot %d's key from flash..." % slot)

        def done(k):
            if k.kind == keys.KIND_EMPTY:
                self._show_result(["slot %d: the key table holds no key for this slot" % slot], "warn")
                self.win.set_status("Slot %d holds no key" % slot)
                return
            self.alg.blockSignals(True)
            self.alg.setCurrentIndex(self.alg.findData(k.kind))
            self.alg.blockSignals(False)
            self._generated = None
            self.key_edit.setText(k.key.hex())
            self.reveal.setChecked(True)
            btn = self.style_group.button(k.style)
            if btn:
                btn.setChecked(True)
            c = self.slots.get(slot)
            lines = ["slot %d: %s key read from flash (%d hex chars), style %s%s"
                     % (slot, keys.KINDS[k.kind], len(k.key) * 2, keys.STYLE_LABELS.get(k.style, "?"),
                        ", global TX key" if k.tx else "")]
            if c is not None and c.check_flash != keys.kt.check16(k.key):
                lines.append("MISMATCH: it does not match the slot's flash check %04x" % c.check_flash)
            self._show_result(lines, "info")
            self.win.bus.log("info", "slot %d's key revealed in the window (not logged)" % slot)
            self.win.set_status("Slot %d's key is in the key field" % slot, "ok")

        self.win.jobs.radio(svc.reveal, slot, on_done=done, on_error=lambda e: self._fail("Revealing slot %d" % slot, e))

    def write_key(self):
        slot, kind, style = self.current_slot(), self.current_kind(), self.current_style()
        if kind == keys.KIND_TYT_EP:
            style = None                 # TYT EP has no key-ID style
        err = keys.key_error(self.key_edit.text(), kind)
        if err:
            self._fail("Write", err)
            return
        svc = self._target()
        if not svc:
            return
        self.win.set_status("Checking slot %d before writing..." % slot)

        def checked(c):
            self._update_slot(slot, c)
            if keys.occupied(c):
                r = QMessageBox.warning(
                    self, "Overwrite slot %d?" % slot,
                    "Slot %d already holds a key:\n\n    flash: %s  check %s\n    in use: %s  check %s\n\n"
                    "Writing replaces it. The old key cannot be recovered from the radio.\n\nOverwrite slot %d?" % (
                        slot, keys.KINDS.get(c.kind_flash, "?"), _check_text(c.kind_flash, c.check_flash),
                        keys.KINDS.get(c.kind_ram, "?"), _check_text(c.kind_ram, c.check_ram), slot),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel)
                if r != QMessageBox.StandardButton.Yes:
                    self.win.bus.log("info", "write to slot %d cancelled: the slot was not changed" % slot)
                    self.win.set_status("Write cancelled")
                    return
            self._do_write(svc, slot, kind, style)

        self.win.jobs.radio(svc.check_slot, slot, on_done=checked,
                            on_error=lambda e: self._fail("Checking slot %d" % slot, e))

    def _do_write(self, svc, slot, kind, style):
        key_text = self.key_edit.text()
        self.win.set_status("Writing %s key to slot %d..." % (keys.KINDS[kind], slot))

        def job():
            res = svc.write_key(slot, key_text, kind, style)
            return res, svc.check_slot(slot)

        def done(out):
            res, c = out
            self._update_slot(slot, c)
            lines = ["writing %s key to slot %d ..." % (keys.KINDS[kind], slot)] + res.lines()
            if res.ok:
                lines.append("VERIFIED: slot %d holds the key you sent (in flash and in use)." % slot)
                self._generated = None
                self.key_edit.clear()
                self.reveal.setChecked(False)
                self.win.bus.log("ok", "VERIFIED: slot %d holds the key you sent (in flash and in use)." % slot)
                self.win.set_status("Slot %d written and verified" % slot, "ok")
            else:
                lines.append("FAILED: the radio's copy is not the key you sent.")
                self.win.bus.log("err", "FAILED: slot %d: the radio's copy is not the key you sent." % slot)
                self.win.set_status("Slot %d: the radio's copy is not the key you sent" % slot, "error")
            for line in res.lines():
                self.win.bus.log("out", line)
            self._show_result(lines, "ok" if res.ok else "error")

        self.win.jobs.radio(job, on_done=done, on_error=lambda e: self._fail("Writing slot %d" % slot, e))

    def verify(self):
        slot, kind, style = self.current_slot(), self.current_kind(), self.current_style()
        if kind == keys.KIND_TYT_EP:
            style = None
        text = self.key_edit.text().strip()
        if text:
            err = keys.key_error(text, kind)
            if err:
                self._fail("Verify", err)
                return
        svc = self._target()
        if not svc:
            return
        self.win.set_status("Verifying slot %d..." % slot)

        def job():
            return svc.verify(slot, text or None, kind, style if text else None), svc.check_slot(slot)

        def done(out):
            res, c = out
            self._update_slot(slot, c)
            if not text:
                line = keys.check_lines(slot, c)
                self._show_result(["slot %d (no key typed: check values only)" % slot, line], "info")
                self.win.bus.log("out", line)
                self.win.set_status("Slot %d checked" % slot)
                return
            lines = ["verifying slot %d against the key typed above ..." % slot] + res.lines()
            lines.append("MATCH: slot %d holds this key, with this style." % slot if res.ok else
                         "DIFFERENT: slot %d does not hold this key (or its style differs)." % slot)
            for line in res.lines():
                self.win.bus.log("out", line)
            self.win.bus.log("ok" if res.ok else "err", lines[-1])
            self.win.set_status(lines[-1], "ok" if res.ok else "error")
            self._show_result(lines, "ok" if res.ok else "error")

        self.win.jobs.radio(job, on_done=done, on_error=lambda e: self._fail("Verifying slot %d" % slot, e))

    def set_style(self):
        slot, style = self.current_slot(), self.current_style()
        svc = self._target()
        if not svc:
            return

        def job():
            st, ok = svc.set_style(slot, style)
            return st, ok, svc.check_slot(slot)

        def done(out):
            st, ok, c = out
            self._update_slot(slot, c)
            line = "slot %d key-ID style: %s  %s" % (slot, keys.kt.STYLE_NAMES.get(st, "?"), "OK" if ok else "MISMATCH")
            self._show_result([line], "ok" if ok else "error")
            self.win.bus.log("ok" if ok else "err", line)
            self.win.set_status(line, "ok" if ok else "error")

        self.win.jobs.radio(job, on_done=done, on_error=lambda e: self._fail("Setting the style of slot %d" % slot, e))

    def set_tx(self, slot):
        if slot:
            c = self.slots.get(slot)
            if c is not None and not keys.occupied(c):
                r = QMessageBox.question(self, "Empty slot", "Slot %d holds no key. Channels set to Inherit would transmit in clear. Make it the global TX key anyway?" % slot)
                if r != QMessageBox.StandardButton.Yes:
                    return
        svc = self._target()
        if not svc:
            return

        def done(_):
            self.tx_key = slot
            sel = self.current_slot()
            self._fill_table()
            self.table.selectRow(sel - 1)
            line = ("Global TX key set to %d." % slot if slot else
                    "Global TX key off: channels set to Inherit transmit in clear.")
            self._show_result([line], "ok")
            self.win.bus.log("ok", line)
            self.win.set_status(line, "ok")

        self.win.jobs.radio(svc.set_tx_key, slot, on_done=done, on_error=lambda e: self._fail("Setting the global TX key", e))


def _html(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
