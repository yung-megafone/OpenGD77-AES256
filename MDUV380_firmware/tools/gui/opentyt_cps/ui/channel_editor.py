# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The channel editor beside the Channels table: every field the tab shows, checked as the radio would."""
import dataclasses

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..core import codeplug as cps
from . import theme

cpl = cps.cpl
KEY_OFF = 0xFF


def _combo(items):
    c = QComboBox()
    for text, data in items:
        c.addItem(text, data)
    return c


def _select(combo, data):
    i = combo.findData(data)
    if i < 0:                                   # a value the lists do not hold (e.g. a missing contact): show it
        combo.addItem("#%s (missing)" % data, data)
        i = combo.count() - 1
    combo.setCurrentIndex(i)


def parse_mhz(text):
    """'446.00625' -> 446006250 Hz, or None."""
    try:
        v = float(text.strip().replace(",", "."))
    except ValueError:
        return None
    return int(round(v * 1e6))


class ChannelEditor(QGroupBox):
    applied = Signal(object)        # the edited cpl.Channel

    def __init__(self, parent=None):
        super().__init__("Channel", parent)
        self.ch = None              # the Channel as loaded
        self.cp = None
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        gen = QFormLayout()
        gen.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.name = QLineEdit()
        self.name.setMaxLength(cpl.NAME_LEN)
        self.mode = _combo([("FM (analog)", False), ("DMR (digital)", True)])
        self.rx = QLineEdit()
        self.tx = QLineEdit()
        for e in (self.rx, self.tx):
            e.setFont(theme.mono_font())
            e.setPlaceholderText("MHz, e.g. 446.00625")
        self.offset = QLabel("")
        self.offset.setObjectName("Dim")
        txrow = QHBoxLayout()
        txrow.addWidget(self.tx, 1)
        txrow.addWidget(self.offset)
        self.power = _combo([("Master (the radio's setting)", 0)] +
                            [(n, i + 1) for i, n in enumerate(cpl.POWER_NAMES)])
        self.tot = _combo([("Off", 0)] + [("%d s" % (15 * i), i) for i in range(1, cpl.TOT_MAX + 1)])
        gen.addRow("Name:", self.name)
        gen.addRow("Mode:", self.mode)
        gen.addRow("RX MHz:", self.rx)
        gen.addRow("TX MHz:", txrow)
        gen.addRow("Power:", self.power)
        gen.addRow("TX timeout:", self.tot)
        lay.addLayout(gen)
        flags = QHBoxLayout()
        self.rx_only = QCheckBox("RX only")
        self.vox = QCheckBox("VOX")
        self.zone_skip = QCheckBox("Zone skip")
        self.all_skip = QCheckBox("All skip")
        self.zone_skip.setToolTip("Skipped when scanning a zone")
        self.all_skip.setToolTip("Skipped when scanning All Channels")
        for c in (self.rx_only, self.vox, self.zone_skip, self.all_skip):
            flags.addWidget(c)
        flags.addStretch(1)
        lay.addLayout(flags)

        self.fm = QGroupBox("FM")
        fml = QFormLayout(self.fm)
        fml.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        tones = [("None", "")] + [(t, t) for t in cpl.tone_choices()]
        self.rx_tone = _combo(tones)
        self.tx_tone = _combo(tones)
        for c in (self.rx_tone, self.tx_tone):
            c.setEditable(True)
            c.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            c.setToolTip("None, a CTCSS tone (88.5) or a DCS code (D023N normal, D023I inverted)")
        self.bw = _combo([("12.5 kHz", False), ("25 kHz", True)])
        fml.addRow("RX tone:", self.rx_tone)
        fml.addRow("TX tone:", self.tx_tone)
        fml.addRow("Bandwidth:", self.bw)
        lay.addWidget(self.fm)

        self.dmr = QGroupBox("DMR")
        dl = QFormLayout(self.dmr)
        dl.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.cc = QSpinBox()
        self.cc.setRange(0, cpl.COLOR_CODE_MAX)
        self.ts = _combo([("1", 1), ("2", 2)])
        self.contact = QComboBox()
        self.tg_list = QComboBox()
        self.key = _combo([("Inherit (the global TX key)", 0), ("Off (clear)", KEY_OFF)] +
                          [("Record %d" % i, i) for i in range(1, 65)])
        self.key.setToolTip("The key record this channel encrypts with (the Keys tab)")
        dl.addRow("Colour code:", self.cc)
        dl.addRow("Timeslot:", self.ts)
        dl.addRow("Contact:", self.contact)
        dl.addRow("TG list:", self.tg_list)
        dl.addRow("Key:", self.key)
        lay.addWidget(self.dmr)

        self.errors = QLabel("")
        self.errors.setObjectName("Hint")
        self.errors.setWordWrap(True)
        lay.addWidget(self.errors)
        brow = QHBoxLayout()
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setToolTip("Put these values in the codeplug shown (Write to Radio sends them)")
        self.apply_btn.clicked.connect(self.apply)
        self.revert_btn = QPushButton("Revert")
        self.revert_btn.clicked.connect(lambda: self.load(self.ch, self.cp))
        brow.addStretch(1)
        brow.addWidget(self.revert_btn)
        brow.addWidget(self.apply_btn)
        lay.addLayout(brow)
        lay.addStretch(1)

        for w in (self.name, self.rx, self.tx):
            w.textChanged.connect(self._changed)
        for w in (self.mode, self.power, self.tot, self.bw, self.ts, self.contact, self.tg_list, self.key):
            w.currentIndexChanged.connect(self._changed)
        for w in (self.rx_tone, self.tx_tone):
            w.currentTextChanged.connect(self._changed)
        self.cc.valueChanged.connect(self._changed)
        for w in (self.rx_only, self.vox, self.zone_skip, self.all_skip):
            w.toggled.connect(self._changed)
        self.load(None, None)

    # -- load / read back --------------------------------------------------------------------------
    def load(self, ch, cp):
        self.ch, self.cp = ch, cp
        self._loading = True
        self.setEnabled(ch is not None)
        self.setTitle("Channel %d" % ch.number if ch else "Channel")
        self.contact.clear()
        self.tg_list.clear()
        self.contact.addItem("None", 0)
        self.tg_list.addItem("None", 0)
        if cp:
            for c in cp.contacts.values():
                self.contact.addItem("%s  (%s %d)" % (c.name, c.call_type_text, c.dmr_id), c.number)
            for g in cp.tg_lists.values():
                self.tg_list.addItem(g.name, g.number)
        if ch:
            self.name.setText(ch.name)
            _select(self.mode, ch.digital)
            self.rx.setText(cpl.mhz(ch.rx_hz))
            self.tx.setText(cpl.mhz(ch.tx_hz))
            _select(self.power, ch.power)
            _select(self.tot, ch.tot)
            self.rx_only.setChecked(ch.rx_only)
            self.vox.setChecked(ch.vox)
            self.zone_skip.setChecked(ch.zone_skip)
            self.all_skip.setChecked(ch.all_skip)
            self.rx_tone.setCurrentText(ch.rx_tone or "None")
            self.tx_tone.setCurrentText(ch.tx_tone or "None")
            _select(self.bw, ch.bw_25k)
            self.cc.setValue(min(ch.color_code, cpl.COLOR_CODE_MAX))
            _select(self.ts, ch.timeslot)
            _select(self.contact, ch.contact)
            _select(self.tg_list, ch.tg_list)
            own = bool(ch.optional_dmr_id)
            self.key.setEnabled(not own)
            self.key.setToolTip("This channel uses its own DMR ID in the key bytes; the key cannot be set here"
                                if own else "The key record this channel encrypts with (the Keys tab)")
            if not own:
                _select(self.key, ch.key)
        self._loading = False
        self._changed()

    @staticmethod
    def _tone(combo):
        t = combo.currentText().strip()
        return "" if t.lower() in ("", "none") else t.upper() if t[:1].lower() == "d" else t

    def errors_list(self):
        errs = []
        name = self.name.text()
        if not name.strip():
            errs.append("Name: give the channel a name")
        if any(not 0x20 <= ord(c) < 0x7F for c in name):
            errs.append("Name: plain ASCII letters, digits and punctuation only")
        for what, e in (("RX", self.rx), ("TX", self.tx)):
            hz = parse_mhz(e.text())
            if hz is None:
                errs.append("%s: a frequency in MHz" % what)
            else:
                err = cpl.freq_error(hz)
                if err:
                    errs.append("%s: %s" % (what, err))
        if not self.mode.currentData():
            for what, c in (("RX tone", self.rx_tone), ("TX tone", self.tx_tone)):
                err = cpl.tone_error(self._tone(c))
                if err:
                    errs.append("%s: %s" % (what, err))
        return errs

    def edited(self):
        """The Channel with the editor's values (call only when errors_list() is empty)."""
        ch = self.ch
        new = dataclasses.replace(
            ch, name=self.name.text(), digital=self.mode.currentData(), rx_hz=parse_mhz(self.rx.text()),
            tx_hz=parse_mhz(self.tx.text()), power=self.power.currentData(), tot=self.tot.currentData(),
            rx_only=self.rx_only.isChecked(), vox=self.vox.isChecked(), zone_skip=self.zone_skip.isChecked(),
            all_skip=self.all_skip.isChecked(), bw_25k=self.bw.currentData(), color_code=self.cc.value(),
            timeslot=self.ts.currentData(), contact=self.contact.currentData(), tg_list=self.tg_list.currentData())
        if not new.digital:
            new = dataclasses.replace(new, rx_tone=self._tone(self.rx_tone), tx_tone=self._tone(self.tx_tone))
        if self.key.isEnabled():
            new = dataclasses.replace(new, key=self.key.currentData())
        return new

    def is_dirty(self):
        if self.ch is None or self.errors_list():
            return self.ch is not None and self._differs_text()
        return self.edited().encode() != self.ch.encode()

    def _differs_text(self):
        """With invalid input, any change from the loaded values counts as unapplied."""
        ch = self.ch
        return (self.name.text() != ch.name or self.rx.text() != cpl.mhz(ch.rx_hz) or
                self.tx.text() != cpl.mhz(ch.tx_hz) or self._tone(self.rx_tone) != ch.rx_tone or
                self._tone(self.tx_tone) != ch.tx_tone)

    # -- reactions ---------------------------------------------------------------------------------
    def _changed(self, *_):
        if self._loading:
            return
        digital = bool(self.mode.currentData())
        self.fm.setVisible(not digital)
        self.dmr.setVisible(digital)
        rx, tx = parse_mhz(self.rx.text()), parse_mhz(self.tx.text())
        self.offset.setText("" if rx is None or tx is None or rx == tx else "offset %+.4g MHz" % ((tx - rx) / 1e6))
        errs = self.errors_list() if self.ch else []
        self.errors.setText("\n".join(errs))
        self.errors.setStyleSheet("color: %s;" % theme.status_color("warn") if errs else "")
        dirty = self.ch is not None and self.is_dirty()
        self.apply_btn.setEnabled(dirty and not errs)
        self.revert_btn.setEnabled(dirty)

    def apply(self):
        if self.ch is None or self.errors_list():
            return
        new = self.edited()
        if new.encode() != self.ch.encode():
            self.applied.emit(new)
