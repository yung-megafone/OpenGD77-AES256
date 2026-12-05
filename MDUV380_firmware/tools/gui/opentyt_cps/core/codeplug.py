# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The radio's codeplug (channels, zones, contacts, TG lists), through tools/codeplug.py used as a library.

Reading needs only the CPS 'R' command on SPI flash, so it works on any OpenGD77-based firmware. A read is
about 128 KB in 1 KB blocks: the console gets one line per command, not one per block.
"""
import time

from . import keys, paths

cpl = paths.codeplug()

Codeplug = cpl.Codeplug
Image = cpl.Image
Channel = cpl.Channel
CodeplugError = cpl.CodeplugError
BACKUP_SUFFIX = ".otcp"
BACKUP_FILTER = "OpenTYT codeplug backup (*.otcp);;All files (*)"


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
