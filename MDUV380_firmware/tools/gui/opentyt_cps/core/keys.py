# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Key-store operations on a radio, through tools/aes_key_tool.py used as a library.

Every operation opens its own CPS session (as one run of the CLI does) and reports each command and reply
through `log(direction, text)`. Key bytes never reach the log: commands that carry a key are masked by
aes_key_tool.mask_payload, and the equivalent command line shows only the key's length.
"""
from collections import namedtuple

from . import paths

kt = paths.key_tool()
skt = paths.stock_key_table()

KIND_EMPTY, KIND_AES, KIND_EP, KIND_TYT_EP = kt.KIND_EMPTY, kt.KIND_AES, kt.KIND_EP, kt.KIND_TYT_EP
KINDS = kt.KINDS
KEY_HEX_LEN = {KIND_AES: 64, KIND_EP: 10, KIND_TYT_EP: 32}
SLOT_MIN, SLOT_MAX = kt.SLOT_MIN, kt.SLOT_MAX
STYLE_AUTO, STYLE_PLAIN, STYLE_TYT = kt.STYLES["auto"], kt.STYLES["plain"], kt.STYLES["tyt"]
STYLE_LABELS = {STYLE_AUTO: "Auto", STYLE_PLAIN: "Plain", STYLE_TYT: "0xF_"}
STYLE_CLI = {v: k for k, v in kt.STYLES.items()}

SlotCheck = kt.SlotCheck
VerifyResult = kt.VerifyResult
KeyToolError = kt.KeyToolError
KeyFormatError = kt.KeyFormatError
TableError = skt.TableError
StoredKey = skt.StoredKey

PortInfo = namedtuple("PortInfo", "device description is_radio")


class Target:
    """Which radio to talk to: a serial port through pyserial, or the simulated radio."""

    def __init__(self, port, serial_module=None, simulated=False):
        self.port, self.serial_module, self.simulated = port, serial_module, simulated

    @classmethod
    def simulated_radio(cls, radio):
        return cls(paths.fake_radio().PORT_NAME, radio.serial_module(), simulated=True)

    def __repr__(self):
        return "Target(%r%s)" % (self.port, ", simulated" if self.simulated else "")


def list_ports():
    """Serial ports, the radio (USB 1fc9:0094) first."""
    if kt.list_ports is None:
        return []
    out = [PortInfo(p.device, p.description or "", p.vid == kt.AES_VID and p.pid == kt.AES_PID)
           for p in kt.list_ports.comports()]
    return sorted(out, key=lambda p: (not p.is_radio, p.device))


def find_port():
    return kt.find_port()


def clean_hex(text):
    return "".join(text.split()).lower().removeprefix("0x") if text else ""


def key_error(text, kind):
    """None when `text` is a valid key of `kind`, else the CLI's explanation."""
    try:
        kt.parse_key(clean_hex(text), kind)
        return None
    except KeyFormatError as e:
        return str(e)


def generate_key(kind):
    """A new random key for `kind`, as hex, from the operating system's CSPRNG (secrets)."""
    import secrets
    return secrets.token_bytes(kt.KEY_LEN[kind]).hex()


def mask_key(text):
    n = len(clean_hex(text))
    return "<%d hex chars hidden>" % n


def occupied(c):
    return c.kind_flash != KIND_EMPTY or c.kind_ram != KIND_EMPTY


def check_lines(slot, c):
    """What `--show` prints for one slot."""
    return kt.format_show_line(slot, c)


class KeyService:
    def __init__(self, target, log=None):
        self.target = target
        self.log = log or (lambda direction, text: None)

    def _cli(self, *args):
        port = "<simulated>" if self.target.simulated else self.target.port
        self.log("cmd", "aes_key_tool.py --port %s %s" % (port, " ".join(args)))

    def _session(self, open_cps=True):
        return kt.session(self.target.port, log=self.log, serial_module=self.target.serial_module, open_cps=open_cps)

    def read_all(self):
        """-> 15 SlotChecks (slots 1..15), as --show."""
        self._cli("--show")
        with self._session() as r:
            return r.read_all()

    def check_slot(self, slot):
        kt.check_slot(slot)
        with self._session() as r:
            return r.check(slot)

    def write_key(self, slot, key_text, kind, style=None):
        """Write and verify. Raises KeyFormatError before touching the radio when the input is bad."""
        key = kt.parse_key(clean_hex(key_text), kind)
        kt.check_slot(slot)
        args = [kt.KEY_FLAG[kind], mask_key(key_text), "--keyid", str(slot)]
        if style is not None:
            args += ["--style", STYLE_CLI[style]]
        self._cli(*args)
        with self._session() as r:
            return kt.write_key(r, slot, key, kind, style)

    def verify(self, slot, key_text=None, kind=None, style=None):
        """Compare a slot with a key the user typed (no write). With no key, return the slot's checks only."""
        kt.check_slot(slot)
        key = kt.parse_key(clean_hex(key_text), kind) if key_text else None
        with self._session() as r:
            if key is None:
                return r.check(slot)
            return kt.verify_slot(r, slot, key, kind, style)

    def set_style(self, slot, style):
        kt.check_slot(slot)
        self._cli("--keyid", str(slot), "--style", STYLE_CLI[style])
        with self._session() as r:
            return kt.set_style_checked(r, slot, style)

    def read_global_tx(self):
        """The slot flagged as the global TX key in the radio's key table (0 = none). Reads only the flag bytes."""
        self.log("cmd", "read the global TX flag of each key-table entry (no key bytes)")
        with self._session(open_cps=False) as r:
            return skt.read_global_tx(r)

    def reveal(self, slot):
        """Read the key table from the radio's SPI flash and return slot's StoredKey, key bytes included.

        The key bytes go only to the caller: the log shows the read command and a masked reply."""
        kt.check_slot(slot)
        consts = skt.wrap_constants()               # before touching the radio: fail early if unreadable
        self.log("cmd", "read the key table from SPI flash to reveal slot %d (key bytes not logged)" % slot)
        with self._session() as r:
            return skt.read_table(r, consts)[slot - SLOT_MIN]

    def set_tx_key(self, slot):
        if not 0 <= slot <= SLOT_MAX:
            raise KeyFormatError("--tx-key must be 0..15")
        self._cli("--tx-key", str(slot))
        with self._session() as r:
            r.set_tx_key(slot)
