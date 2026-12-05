# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The radio's codeplug (channels, zones, contacts, TG lists), through tools/codeplug.py used as a library.

Reading needs only the CPS 'R' command on SPI flash, so it works on any OpenGD77-based firmware. A read is
about 128 KB in 1 KB blocks: the console gets one line per command, not one per block.

Writing (codeplug.write_to_radio) reads the radio again, saves that as an automatic backup, sends only the bytes
that differ ('X' sector writes), reads every written sector back, and reboots the radio.
"""
import os
import time
from collections import namedtuple

from . import keys, paths

cpl = paths.codeplug()

Codeplug = cpl.Codeplug
Image = cpl.Image
Channel = cpl.Channel
CodeplugError = cpl.CodeplugError
BACKUP_SUFFIX = ".otcp"
BACKUP_FILTER = "OpenTYT codeplug backup (*.otcp);;All files (*)"
CALLSIGN_LEN = cpl.CALLSIGN_LEN
BOOT_LEN = 16
DMR_ID_MAX = 16777215

Preview = namedtuple("Preview", "lines nbytes nsectors")
Preview.__doc__ = "What a write would change: words, and how many bytes in how many flash sectors."


class CodeplugService:
    def __init__(self, target, log=None):
        self.target = target
        self.log = log or (lambda direction, text: None)

    def read(self, progress=None):
        """Read the codeplug from the radio. progress(done, total) per block. -> Image."""
        port = "<simulated>" if self.target.simulated else self.target.port
        self.log("cmd", "codeplug.py read --port %s" % port)
        t0 = time.time()
        with keys.kt.session(self.target.port, log=self.log, serial_module=self.target.serial_module) as r:
            r.log = None                            # 128 block reads: summarised below instead
            try:
                img = cpl.read_image(r, progress)
            finally:
                r.log = self.log
        total = sum(len(b) for b in img.spans.values())
        self.log("info", "read %d KB of codeplug in %.1f s (flash 0x%05X..0x%05X and 0x%05X..0x%05X)" % (
            total // 1024, time.time() - t0, cpl.EEPROM_SPAN[0], cpl.EEPROM_SPAN[1] - 1,
            cpl.FLASH_SPAN[0], cpl.FLASH_SPAN[1] - 1))
        return img

    def _session(self):
        r = keys.kt.session(self.target.port, log=self.log, serial_module=self.target.serial_module)
        return r

    def preview(self, new):
        """Read the radio and compare it with `new`. Nothing is written. -> Preview."""
        port = "<simulated>" if self.target.simulated else self.target.port
        self.log("cmd", "codeplug.py write --dry-run --port %s" % port)
        with self._session() as r:
            r.log = None
            try:
                base = cpl.read_image(r)
            finally:
                r.log = self.log
        plan = cpl.plan_write(base, new)
        return Preview(cpl.change_lines(base.decode(), new.decode()), plan.nbytes, len(plan.sectors))

    def write(self, new, backup_path, progress=None):
        """Write `new` to the radio (see the module notes). progress(phase, done, total). -> codeplug.WriteResult."""
        port = "<simulated>" if self.target.simulated else self.target.port
        self.log("cmd", "codeplug.py write --port %s --backup %s" % (port, backup_path))
        os.makedirs(os.path.dirname(backup_path) or ".", exist_ok=True)
        t0 = time.time()
        with self._session() as r:
            r.log = None                            # hundreds of block reads and writes: summarised below
            try:
                res = cpl.write_to_radio(r, new, backup_path, progress)
            finally:
                r.log = self.log
        if res.plan.runs:
            self.log("info", "saved the radio's codeplug before the write: %s" % backup_path)
            self.log("info", "wrote %d bytes in %d flash sector(s) (%s), read them back: identical. %.1f s" % (
                res.plan.nbytes, len(res.plan.sectors), ", ".join("0x%05X" % (x * cpl.SECTOR) for x in
                                                                  res.plan.sectors), time.time() - t0))
            self.log("info", "the radio is rebooting to load the new codeplug")
        else:
            self.log("info", "the radio already holds this codeplug: nothing written")
        return res


def backup_name(directory):
    return os.path.join(directory, time.strftime("radio-before-write-%Y%m%d-%H%M%S") + BACKUP_SUFFIX)


def identity_errors(callsign, dmr_id_text, line1, line2):
    """-> [str], empty when the values can be written."""
    errs = []
    for what, text, n in (("Callsign", callsign, CALLSIGN_LEN), ("Boot line 1", line1, BOOT_LEN),
                          ("Boot line 2", line2, BOOT_LEN)):
        if len(text) > n:
            errs.append("%s: at most %d characters" % (what, n))
        if any(not 0x20 <= ord(ch) < 0x7F for ch in text):
            errs.append("%s: plain ASCII letters, digits and punctuation only" % what)
    t = dmr_id_text.strip()
    if not t.isdigit() or not 1 <= int(t) <= DMR_ID_MAX:
        errs.append("DMR ID: a number from 1 to %d" % DMR_ID_MAX)
    return errs


def set_identity(image, callsign, dmr_id, line1, line2):
    """A copy of `image` with the identity changed."""
    out = image.copy()
    out.put_identity(callsign, int(dmr_id))
    out.put_boot_text(line1, line2)
    return out


def open_backup(path):
    """-> Image. CodeplugError when the file is not a backup or is damaged."""
    try:
        return cpl.load_backup(path)
    except OSError as e:
        raise CodeplugError("cannot open %s: %s" % (path, e.strerror or e)) from e


def save_backup(image, path):
    if not path.lower().endswith(BACKUP_SUFFIX):
        path += BACKUP_SUFFIX
    try:
        cpl.save_backup(image, path)
    except OSError as e:
        raise CodeplugError("cannot save %s: %s" % (path, e.strerror or e)) from e
    return path


# ---- text for the tables ----------------------------------------------------------------------------------

def mhz(hz):
    return "%.5f" % (hz / 1e6) if hz else ""


def offset_text(ch):
    if ch.tx_hz == ch.rx_hz or not ch.tx_hz:
        return ""
    d = (ch.tx_hz - ch.rx_hz) / 1e6
    return "%+.4g" % d


def contact_text(cp, n):
    if not n:
        return "None"
    c = cp.contacts.get(n)
    return c.name if c else "#%d (missing)" % n


def tg_list_text(cp, n):
    if not n:
        return "None"
    g = cp.tg_lists.get(n)
    return g.name if g else "#%d (missing)" % n


def channel_text(cp, n):
    ch = cp.channels.get(n)
    return ch.name if ch else "#%d (missing)" % n


def ts_override_text(c):
    return "TS%d" % c.ts_override if c.ts_override else ""


def channel_flags(ch):
    out = []
    if ch.rx_only:
        out.append("RX only")
    if ch.vox:
        out.append("VOX")
    if ch.zone_skip:
        out.append("Zone skip")
    if ch.all_skip:
        out.append("All skip")
    return ", ".join(out)


def summary(cp):
    return "%d channels  ·  %d zones  ·  %d contacts  ·  %d TG lists" % (
        len(cp.channels), len(cp.zones), len(cp.contacts), len(cp.tg_lists))
