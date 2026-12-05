# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Codeplug tab: read the radio's codeplug, open and save backups, browse its channels, zones, contacts and
TG lists, edit the radio's identity, and write the codeplug back to the radio (only what differs, after an
automatic backup, verified by reading it back)."""
import dataclasses
import os
import time

from PySide6.QtCore import QObject, QStandardPaths, Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from ..core import codeplug as cps
from ..core import keys
from . import theme
from .channel_editor import ChannelEditor

CH_COLUMNS = ["#", "Name", "Mode", "RX MHz", "TX MHz", "Power", "RX tone", "TX tone", "CC", "TS", "Contact",
              "TG list", "Key", "BW", "TOT", "Flags"]
CONTACT_COLUMNS = ["#", "Name", "ID", "Type", "TS override"]
ZONE_COLUMNS = ["#", "Name", "Channels"]
TG_COLUMNS = ["#", "Name", "Contacts"]
MEMBER_CH_COLUMNS = ["Ch", "Name", "Mode", "RX MHz"]
MEMBER_CT_COLUMNS = ["Contact", "Name", "ID", "Type"]


class _Progress(QObject):
    step = Signal(str, int, int)    # phase, done, total: emitted from the radio thread, delivered on the UI thread


def _item(value, align_right=False):
    """A read-only cell; ints sort as numbers."""
    it = QTableWidgetItem()
    if isinstance(value, int) and not isinstance(value, bool):
        it.setData(Qt.ItemDataRole.DisplayRole, value)
    else:
        it.setText("" if value is None else str(value))
    if align_right:
        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return it


def _table(columns, sortable=False, stretch=True):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(theme.METRICS.row_h)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    hh = t.horizontalHeader()
    hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    hh.setStretchLastSection(stretch)
    hh.setMinimumSectionSize(28)
    t.setSortingEnabled(sortable)
    return t


def _fill(table, rows, right_cols=()):
    """Replace a table's rows; `rows` are lists of cell values."""
    sorting = table.isSortingEnabled()
    table.setSortingEnabled(False)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            table.setItem(r, c, _item(v, c in right_cols))
    table.setSortingEnabled(sorting)


class CodeplugTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.image = None           # the codeplug's bytes (cps.Image), from the radio or a backup
        self.cp = None              # its decoded form (cps.Codeplug)
        self.source = None          # where it came from, for the label
        self.saved = True           # False after a radio read until it is saved
        self.modified = False       # edits not yet written to the radio
        self._progress = _Progress()
        self._progress.step.connect(self._show_progress)

        lay = QVBoxLayout(self)
        m = theme.METRICS.margin
        lay.setContentsMargins(m, m, m, m)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.read_btn = QPushButton("Read from Radio")
        self.read_btn.setToolTip("Read the codeplug from the radio (about 128 KB of its SPI flash; "
                                 "the calibration data is not touched)")
        self.read_btn.clicked.connect(self.read_radio)
        self.open_btn = QPushButton("Open Backup...")
        self.open_btn.setToolTip("Open a codeplug backup (.otcp) saved earlier")
        self.open_btn.clicked.connect(self.open_backup)
        self.save_btn = QPushButton("Save Backup...")
        self.save_btn.setToolTip("Save the codeplug shown here to a backup file (.otcp): every byte read, "
                                 "including the parts this tab does not show")
        self.save_btn.clicked.connect(self.save_backup)
        self.write_btn = QPushButton("Write to Radio...")
        self.write_btn.setToolTip("Make the radio hold the codeplug shown here. Shows what will change first, saves "
                                  "the radio's codeplug to an automatic backup, writes only what differs, reads it "
                                  "back, then reboots the radio. Open a backup and write it to restore it.")
        self.write_btn.clicked.connect(self.write_radio)
        for b in (self.read_btn, self.write_btn, self.open_btn, self.save_btn):
            top.addWidget(b)
        top.addSpacing(10)
        self.source_label = QLabel("No codeplug loaded. Read one from the radio or open a backup.")
        self.source_label.setObjectName("Dim")
        top.addWidget(self.source_label, 1)
        lay.addLayout(top)

        info = QGroupBox("Radio")
        il = QHBoxLayout(info)
        il.setContentsMargins(10, 4, 10, 6)
        il.setSpacing(6)
        self.callsign = QLabel("-")
        self.dmr_id = QLabel("-")
        self.boot = QLabel("-")
        self.counts = QLabel("-")
        for lbl in (self.callsign, self.dmr_id, self.boot, self.counts):
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.callsign.setFont(theme.mono_font())
        self.dmr_id.setFont(theme.mono_font())
        for i, (name, value) in enumerate((("Callsign:", self.callsign), ("DMR ID:", self.dmr_id),
                                           ("Boot text:", self.boot), ("Contents:", self.counts))):
            if i:
                il.addSpacing(18)
            head = QLabel(name)
            head.setObjectName("Dim")
            il.addWidget(head)
            il.addWidget(value)
        il.addStretch(1)
        self.identity_btn = QPushButton("Edit...")
        self.identity_btn.setToolTip("Change the callsign, DMR ID and boot text (written with Write to Radio)")
        self.identity_btn.clicked.connect(self.edit_identity)
        il.addWidget(self.identity_btn)
        lay.addWidget(info)

        self.views = QTabWidget()
        lay.addWidget(self.views, 1)

        # channels
        chw = QWidget()
        cl = QVBoxLayout(chw)
        cl.setContentsMargins(0, 6, 0, 0)
        frow = QHBoxLayout()
        self.ch_filter = QLineEdit()
        self.ch_filter.setPlaceholderText("Filter by name, frequency or mode")
        self.ch_filter.setClearButtonEnabled(True)
        self.ch_filter.textChanged.connect(self._filter_channels)
        frow.addWidget(QLabel("Filter:"))
        frow.addWidget(self.ch_filter, 1)
        self.new_ch_btn = QPushButton("New")
        self.new_ch_btn.setToolTip("Add a channel in the first free number, like the selected one")
        self.new_ch_btn.clicked.connect(self.new_channel)
        self.dup_ch_btn = QPushButton("Duplicate")
        self.dup_ch_btn.setToolTip("Copy the selected channel to the first free number")
        self.dup_ch_btn.clicked.connect(self.duplicate_channel)
        self.del_ch_btn = QPushButton("Delete")
        self.del_ch_btn.setToolTip("Delete the selected channel (and take it out of its zones)")
        self.del_ch_btn.clicked.connect(self.delete_channel)
        for b in (self.new_ch_btn, self.dup_ch_btn, self.del_ch_btn):
            frow.addWidget(b)
        cl.addLayout(frow)
        self.ch_table = _table(CH_COLUMNS, sortable=True)
        self.ch_table.horizontalHeaderItem(CH_COLUMNS.index("Key")).setToolTip(
            "The channel's key record: Inherit (the global TX key), Off, or a record 1..64 on the Keys tab")
        self.ch_table.horizontalHeaderItem(CH_COLUMNS.index("Power")).setToolTip(
            "Master: the radio's power setting. Levels as on the MD-UV390 Plus 10 W")
        self.ch_editor = ChannelEditor()
        self.ch_editor.applied.connect(self.apply_channel)
        self.ch_table.itemSelectionChanged.connect(self._channel_selected)
        ch_split = QSplitter(Qt.Orientation.Horizontal)
        ch_split.setChildrenCollapsible(False)
        ch_split.setHandleWidth(10)
        ch_split.addWidget(self.ch_table)
        ch_split.addWidget(self.ch_editor)
        ch_split.setStretchFactor(0, 1)
        ch_split.setStretchFactor(1, 0)
        cl.addWidget(ch_split, 1)
        self.views.addTab(chw, "Channels")

        # zones
        self.zone_table = _table(ZONE_COLUMNS)
        self.zone_members = _table(MEMBER_CH_COLUMNS, stretch=False)
        self.zone_table.itemSelectionChanged.connect(self._zone_selected)
        self.views.addTab(self._pair(self.zone_table, self.zone_members), "Zones")

        # contacts
        self.contact_table = _table(CONTACT_COLUMNS, sortable=True)
        self.views.addTab(self.contact_table, "Contacts")

        # TG lists
        self.tg_table = _table(TG_COLUMNS)
        self.tg_members = _table(MEMBER_CT_COLUMNS, stretch=False)
        self.tg_table.itemSelectionChanged.connect(self._tg_selected)
        self.views.addTab(self._pair(self.tg_table, self.tg_members), "TG Lists")

        note = QLabel("A backup holds every byte read, so it restores what this tab does not show yet. Writing "
                      "never touches the calibration data, the radio's settings, QuickKeys or VFOs. Zone, contact "
                      "and TG list editing come next.")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        lay.addWidget(note)

        self._set_widths()
        win.jobs.busy_changed.connect(lambda b: self._update_buttons())
        self._update_buttons()

    # -- layout helpers ----------------------------------------------------------------------------
    @staticmethod
    def _pair(left, right):
        s = QSplitter(Qt.Orientation.Horizontal)
        s.setChildrenCollapsible(False)
        s.setHandleWidth(10)
        s.addWidget(left)
        s.addWidget(right)
        s.setStretchFactor(0, 0)
        s.setStretchFactor(1, 1)
        s.setSizes([300, 600])
        return s

    def _set_widths(self):
        fm = self.fontMetrics()
        samples = {"#": "1024", "Name": "W" * 12, "Mode": "DMR", "RX MHz": "000.00000", "TX MHz": "000.00000",
                   "Power": "Master", "RX tone": "D023N", "TX tone": "D023N", "CC": "15", "TS": "2",
                   "Contact": "W" * 9, "TG list": "W" * 8, "Key": "Inherit", "BW": "12.5", "TOT": "Off"}
        for i, col in enumerate(CH_COLUMNS):
            text = samples.get(col, col)
            self.ch_table.setColumnWidth(i, max(fm.horizontalAdvance(text), fm.horizontalAdvance(col)) + 22)
        for t, widths in ((self.contact_table, ("1024", "W" * 12, "16777215", "Private", "TS override")),
                          (self.zone_table, ("99", "W" * 12, "Channels")), (self.tg_table, ("99", "W" * 12, "Contacts")),
                          (self.zone_members, ("1024", "W" * 12, "DMR", "000.00000")),
                          (self.tg_members, ("Contact", "W" * 12, "16777215", "Private"))):
            for i, text in enumerate(widths):
                t.setColumnWidth(i, fm.horizontalAdvance(text) + 22)

    def _update_buttons(self):
        ready = not self.win.jobs.busy
        self.read_btn.setEnabled(ready)
        self.open_btn.setEnabled(ready)
        self.save_btn.setEnabled(ready and self.image is not None)
        self.write_btn.setEnabled(ready and self.image is not None)
        self.identity_btn.setEnabled(ready and self.image is not None)
        has_ch = self.cp is not None and self.selected_channel() is not None
        self.new_ch_btn.setEnabled(ready and self.image is not None)
        self.dup_ch_btn.setEnabled(ready and has_ch)
        self.del_ch_btn.setEnabled(ready and has_ch)

    def _fail(self, what, e):
        msg = str(e) or e.__class__.__name__
        self.win.bus.log("err", "%s: %s" % (what, msg))
        self.win.set_status("%s failed: %s" % (what, msg), "error")

    # -- actions -----------------------------------------------------------------------------------
    def read_radio(self):
        if not self._may_discard():
            return
        try:
            svc = cps.CodeplugService(self.win.target(), log=self.win.bus.log)
        except keys.KeyToolError as e:
            self._fail("Radio", e)
            return
        self.win.set_status("Reading the codeplug...")

        def work():
            img = svc.read(lambda d, t: self._progress.step.emit("read", d, t))
            return img, img.decode()

        def done(result):
            img, cp = result
            self.modified = False
            self.show_codeplug(img, cp, "Read from the radio at %s" % time.strftime("%H:%M:%S"), saved=False)
            self.win.set_status("Codeplug read: %s" % cps.summary(cp), "ok")

        self.win.jobs.radio(work, on_done=done, on_error=lambda e: self._fail("Reading the codeplug", e))
        self._update_buttons()

    PHASES = {"read": "Reading the codeplug", "write": "Writing to the radio", "verify": "Checking the write"}

    def _show_progress(self, phase, done, total):
        self.win.set_status("%s... %d%%" % (self.PHASES.get(phase, phase), 100 * done // max(total, 1)))

    def open_backup(self, *_, path=None):
        if not self._may_discard():
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Open Codeplug Backup", self._last_dir(), cps.BACKUP_FILTER)
            if not path:
                return
        try:
            img = cps.open_backup(path)
            cp = img.decode()
        except cps.CodeplugError as e:
            self._fail("Opening the backup", e)
            QMessageBox.warning(self, "Open Backup", str(e))
            return
        self.win.settings.setValue("codeplug/dir", os.path.dirname(path))
        self.modified = False
        self.show_codeplug(img, cp, "Backup: %s" % path, saved=True)
        self.win.bus.log("info", "opened codeplug backup %s: %s" % (path, cps.summary(cp)))
        self.win.set_status("Opened %s" % os.path.basename(path), "ok")

    def save_backup(self, *_, path=None):
        if self.image is None:
            return
        if path is None:
            default = os.path.join(self._last_dir(), "codeplug-%s%s" % (time.strftime("%Y%m%d-%H%M"),
                                                                        cps.BACKUP_SUFFIX))
            path, _ = QFileDialog.getSaveFileName(self, "Save Codeplug Backup", default, cps.BACKUP_FILTER)
            if not path:
                return
        try:
            path = cps.save_backup(self.image, path)
        except cps.CodeplugError as e:
            self._fail("Saving the backup", e)
            QMessageBox.warning(self, "Save Backup", str(e))
            return
        self.win.settings.setValue("codeplug/dir", os.path.dirname(path))
        self.saved = True
        self.source_label.setText("%s  ·  saved to %s" % (self.source.split("  ·  ")[0], path))
        self.win.bus.log("info", "saved codeplug backup %s" % path)
        self.win.set_status("Saved %s" % os.path.basename(path), "ok")
        return path

    def _last_dir(self):
        return self.win.settings.value("codeplug/dir", os.path.expanduser("~"))

    def _may_discard(self):
        """Edits not written, or a radio read not saved: ask before replacing the codeplug shown."""
        if self.image is None or (self.saved and not self.modified):
            return True
        why = ("It has edits that are not written to the radio." if self.modified else
               "The codeplug read from the radio has not been saved to a backup.")
        r = QMessageBox.question(self, "Replace the codeplug?", why + " Replace it anyway?")
        return r == QMessageBox.StandardButton.Yes

    def backup_dir(self):
        d = self.win.settings.value("codeplug/backup_dir", "", str)
        if not d:
            base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation) or \
                os.path.expanduser("~/.opentyt-cps")
            d = os.path.join(base, "backups")
        return d

    # -- editing and writing -----------------------------------------------------------------------
    def _edited(self, image, what):
        self.image, self.cp, self.modified = image, image.decode(), True
        base = self.source.split("  ·  ")[0] if self.source else "Codeplug"
        self.show_codeplug(self.image, self.cp, base, saved=self.saved)
        self.win.bus.log("info", "edited %s (not written to the radio yet)" % what)
        self.win.set_status("Edited %s. Write to Radio sends it." % what, "warn")

    # -- channels ----------------------------------------------------------------------------------
    def selected_channel(self):
        n = self._selected_number(self.ch_table)
        return self.cp.channels.get(n) if self.cp and n else None

    def select_channel(self, number):
        for r in range(self.ch_table.rowCount()):
            if self.ch_table.item(r, 0).data(Qt.ItemDataRole.DisplayRole) == number:
                self.ch_table.setRowHidden(r, False)
                self.ch_table.selectRow(r)
                self.ch_table.scrollToItem(self.ch_table.item(r, 0))
                self._channel_selected()
                return

    def _channel_selected(self):
        ed = self.ch_editor
        if ed.ch is not None and self.cp is not None and ed.ch.number in self.cp.channels and ed.is_dirty() \
                and not ed.errors_list():
            r = QMessageBox.question(self, "Apply changes?", "Apply your changes to channel %d (%s)?" % (
                ed.ch.number, ed.ch.name))
            if r == QMessageBox.StandardButton.Yes:
                keep = self.selected_channel()
                ed.apply()
                if keep:
                    self.select_channel(keep.number)
                return
        ed.load(self.selected_channel(), self.cp)
        self._update_buttons()

    def apply_channel(self, ch):
        img = self.image.copy()
        img.put_channel(ch)
        self._edited(img, "channel %d (%s)" % (ch.number, ch.name))
        self.select_channel(ch.number)

    def _free_or_warn(self):
        n = self.image.free_channel()
        if n is None:
            QMessageBox.warning(self, "No free channel", "All %d channels are in use." % cps.cpl.CHANNELS_MAX)
        return n

    def new_channel(self):
        n = self._free_or_warn()
        if n is None:
            return
        like = self.selected_channel()
        rx = like.rx_hz if like else 446_006_250
        ch = cps.Channel(n, "Channel %d" % n, rx, rx, digital=like.digital if like else False,
                         color_code=like.color_code if like else 1)
        self.apply_channel(ch)

    def duplicate_channel(self):
        src = self.selected_channel()
        n = self._free_or_warn() if src else None
        if n is None:
            return
        name = (src.name[:cps.cpl.NAME_LEN - 5] + " copy").strip()
        self.apply_channel(dataclasses.replace(src, number=n, name=name))

    def delete_channel(self):
        ch = self.selected_channel()
        if ch is None:
            return
        zones = [z for z in self.cp.zones if ch.number in z.channels]
        text = "Delete channel %d (%s)?" % (ch.number, ch.name)
        if zones:
            text += "\n\nIt is also taken out of %s: %s." % ("zone" if len(zones) == 1 else "%d zones" % len(zones),
                                                         ", ".join(z.name for z in zones))
        if QMessageBox.question(self, "Delete Channel", text) != QMessageBox.StandardButton.Yes:
            return
        img = self.image.copy()
        img.delete_channel(ch.number)
        if zones:
            img.put_zones([dataclasses.replace(z, channels=[c for c in z.channels if c != ch.number])
                           for z in self.cp.zones], self.cp.channels_per_zone)
        row = self.ch_table.currentRow()
        self._edited(img, "channel %d (%s, deleted)" % (ch.number, ch.name))
        if self.ch_table.rowCount():
            self.ch_table.selectRow(min(max(row, 0), self.ch_table.rowCount() - 1))

    def edit_identity(self):
        if self.cp is None:
            return
        dlg = IdentityDialog(self, self.cp)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        if v == (self.cp.callsign, str(self.cp.dmr_id), self.cp.boot_line1, self.cp.boot_line2):
            return
        self._edited(cps.set_identity(self.image, *v), "the radio identity")

    def write_radio(self):
        if self.image is None:
            return
        try:
            svc = cps.CodeplugService(self.win.target(), log=self.win.bus.log)
        except keys.KeyToolError as e:
            self._fail("Radio", e)
            return
        new = self.image
        self.win.set_status("Comparing with the radio...")
        self.win.jobs.radio(svc.preview, new, on_done=lambda pv: self._confirm_write(svc, new, pv),
                            on_error=lambda e: self._fail("Reading the radio", e))
        self._update_buttons()

    def _confirm_write(self, svc, new, pv):
        if not pv.nbytes:
            self.win.set_status("The radio already holds this codeplug: nothing to write.", "ok")
            QMessageBox.information(self, "Write to Radio", "The radio already holds this codeplug. Nothing to write.")
            return
        backup = cps.backup_name(self.backup_dir())
        lines = pv.lines or ["(only bytes this tab does not show)"]
        text = ("%d bytes in %d flash sector(s) will change:\n\n%s\n\nThe radio's codeplug is saved to\n%s\n"
                "first. After the write it is read back and checked, then the radio reboots.\n\nWrite to the radio?"
                % (pv.nbytes, pv.nsectors, "\n".join("  • " + l for l in lines), backup))
        r = QMessageBox.question(self, "Write to Radio", text)
        if r != QMessageBox.StandardButton.Yes:
            self.win.set_status("Nothing written.")
            return

        def done(res):
            self.modified = False
            when = time.strftime("%H:%M:%S")
            self.show_codeplug(new, new.decode(), "Written to the radio at %s" % when, saved=True)
            self.win.set_status("Written and verified (%d bytes). The radio is rebooting." % res.plan.nbytes, "ok")

        def failed(e):
            self._fail("Writing to the radio", e)
            QMessageBox.critical(self, "Write to Radio", "%s\n\nThe radio's codeplug before the write: %s" % (e, backup))

        self.win.set_status("Writing to the radio...")
        self.win.jobs.radio(svc.write, new, backup, lambda ph, d, t: self._progress.step.emit(ph, d, t),
                            on_done=done, on_error=failed)
        self._update_buttons()

    # -- display -----------------------------------------------------------------------------------
    def show_codeplug(self, image, cp, source, saved):
        self.image, self.cp, self.source, self.saved = image, cp, source, saved
        notes = []
        if self.modified:
            notes.append("edited, not written to the radio")
        elif not saved:
            notes.append("not saved to a backup yet")
        self.source_label.setText("  ·  ".join([source] + notes))
        self.callsign.setText(cp.callsign or "-")
        self.dmr_id.setText(str(cp.dmr_id) if cp.dmr_id else "-")
        self.boot.setText(" / ".join(t for t in (cp.boot_line1, cp.boot_line2) if t) or "-")
        self.counts.setText("%s  ·  %d channels per zone" % (cps.summary(cp), cp.channels_per_zone))

        rows = []
        for ch in cp.channels.values():
            dmr = ch.digital
            rows.append([ch.number, ch.name, ch.mode, cps.mhz(ch.rx_hz), cps.mhz(ch.tx_hz), ch.power_text,
                         "" if dmr else ch.rx_tone or "None", "" if dmr else ch.tx_tone or "None",
                         ch.color_code if dmr else "", ch.timeslot if dmr else "",
                         cps.contact_text(cp, ch.contact) if dmr else "", cps.tg_list_text(cp, ch.tg_list) if dmr else "",
                         ch.key_text, "" if dmr else ("25" if ch.bw_25k else "12.5"), ch.tot_text,
                         cps.channel_flags(ch)])
        self.ch_editor.load(None, cp)
        self.ch_table.blockSignals(True)
        _fill(self.ch_table, rows, right_cols=(0, 3, 4))
        self.ch_table.sortItems(0)
        self._filter_channels()
        self.ch_table.blockSignals(False)

        _fill(self.zone_table, [[z.number, z.name, len(z.channels)] for z in cp.zones], right_cols=(0, 2))
        _fill(self.contact_table, [[c.number, c.name, c.dmr_id, c.call_type_text, cps.ts_override_text(c)]
                                   for c in cp.contacts.values()], right_cols=(0, 2))
        self.contact_table.sortItems(0)
        _fill(self.tg_table, [[g.number, g.name, len(g.contacts)] for g in cp.tg_lists.values()], right_cols=(0, 2))
        for t in (self.zone_table, self.tg_table):
            if t.rowCount():
                t.selectRow(0)
        self._zone_selected()
        self._tg_selected()
        self.views.setTabText(0, "Channels (%d)" % len(cp.channels))
        self.views.setTabText(1, "Zones (%d)" % len(cp.zones))
        self.views.setTabText(2, "Contacts (%d)" % len(cp.contacts))
        self.views.setTabText(3, "TG Lists (%d)" % len(cp.tg_lists))
        self._update_buttons()

    def _filter_channels(self, *_):
        words = self.ch_filter.text().lower().split()
        cols = (1, 2, 3, 4)
        for r in range(self.ch_table.rowCount()):
            text = " ".join(self.ch_table.item(r, c).text().lower() for c in cols)
            self.ch_table.setRowHidden(r, not all(w in text for w in words))

    def _selected_number(self, table):
        rows = table.selectionModel().selectedRows()
        item = table.item(rows[0].row(), 0) if rows else None
        return item.data(Qt.ItemDataRole.DisplayRole) if item else None

    def _zone_selected(self):
        n = self._selected_number(self.zone_table)
        z = self.cp.zones[n - 1] if self.cp and n else None
        rows = []
        for c in (z.channels if z else []):
            ch = self.cp.channels.get(c)
            rows.append([c, cps.channel_text(self.cp, c), ch.mode if ch else "", cps.mhz(ch.rx_hz) if ch else ""])
        _fill(self.zone_members, rows, right_cols=(0, 3))

    def _tg_selected(self):
        n = self._selected_number(self.tg_table)
        g = self.cp.tg_lists.get(n) if self.cp and n else None
        rows = []
        for c in (g.contacts if g else []):
            ct = self.cp.contacts.get(c)
            rows.append([c, cps.contact_text(self.cp, c), ct.dmr_id if ct else "", ct.call_type_text if ct else ""])
        _fill(self.tg_members, rows, right_cols=(0, 2))


class IdentityDialog(QDialog):
    """Callsign, DMR ID and the two boot text lines."""

    def __init__(self, parent, cp):
        super().__init__(parent)
        self.setWindowTitle("Radio Identity")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.callsign = QLineEdit(cp.callsign)
        self.callsign.setMaxLength(cps.CALLSIGN_LEN)
        self.dmr_id = QLineEdit(str(cp.dmr_id) if cp.dmr_id else "")
        self.dmr_id.setValidator(QIntValidator(1, cps.DMR_ID_MAX, self))
        self.line1 = QLineEdit(cp.boot_line1)
        self.line2 = QLineEdit(cp.boot_line2)
        for e in (self.line1, self.line2):
            e.setMaxLength(cps.BOOT_LEN)
        form.addRow("Callsign:", self.callsign)
        form.addRow("DMR ID:", self.dmr_id)
        form.addRow("Boot text line 1:", self.line1)
        form.addRow("Boot text line 2:", self.line2)
        lay.addLayout(form)
        self.errors = QLabel("")
        self.errors.setObjectName("Hint")
        self.errors.setWordWrap(True)
        lay.addWidget(self.errors)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        for e in (self.callsign, self.dmr_id, self.line1, self.line2):
            e.textChanged.connect(self._check)
        self._check()

    def values(self):
        return (self.callsign.text(), self.dmr_id.text().strip(), self.line1.text(), self.line2.text())

    def _check(self, *_):
        errs = cps.identity_errors(*self.values())
        self.errors.setText("\n".join(errs))
        self.errors.setStyleSheet("color: %s;" % theme.status_color("warn") if errs else "")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not errs)
