# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Key-store operations on a radio, through tools/aes_key_tool.py used as a library.

Every operation opens its own CPS session (as one run of the CLI does) and reports each command and reply
through `log(direction, text)`. Key bytes never reach the log: commands and replies that carry a key are
masked by aes_key_tool, and the equivalent command line shows only the key's length.
"""
from collections import namedtuple

from . import paths

kt = paths.key_tool()

KIND_EMPTY, KIND_AES, KIND_EP, KIND_TYT_EP, KIND_TYT_BP = (kt.KIND_EMPTY, kt.KIND_AES, kt.KIND_EP, kt.KIND_TYT_EP,
                                                           kt.KIND_TYT_BP)
KINDS = kt.KINDS
KEY_KINDS = (KIND_AES, KIND_EP, KIND_TYT_EP, KIND_TYT_BP)
KEY_HEX_LEN = {k: 2 * n for k, n in kt.KEY_LEN.items()}
REC_MIN, REC_MAX = kt.REC_MIN, kt.REC_MAX
NAME_LEN = kt.NAME_LEN
STATE_LOADED, STATE_EMPTY, STATE_FOREIGN = kt.STATE_LOADED, kt.STATE_EMPTY, kt.STATE_FOREIGN

Record = kt.Record
StoreInfo = kt.StoreInfo
Entry = kt.Entry
WriteResult = kt.WriteResult
SlotCheck = kt.SlotCheck
KeyToolError = kt.KeyToolError
KeyFormatError = kt.KeyFormatError
default_key_id = kt.default_key_id
key_id_text = kt.key_id_text
check16 = kt.check16

PortInfo = namedtuple("PortInfo", "device description is_radio")
Store = namedtuple("Store", "info records")
Store.__doc__ = "What Read All returns: the radio's StoreInfo and its 64 Records, in order."
VerifyResult = namedtuple("VerifyResult", "rec ok lines")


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


def name_error(name):
    try:
        kt.check_name(name)
        return None
    except KeyFormatError as e:
        return str(e)


def generate_key(kind):
    """A new random key for `kind`, as hex, from the operating system's CSPRNG (secrets)."""
    import secrets
    while True:
        k = secrets.token_bytes(kt.KEY_LEN[kind])
        if kind != KIND_TYT_BP or k != b"\0\0":
            return k.hex()


def mask_key(text):
    return "<%d hex chars hidden>" % len(clean_hex(text))


class KeyService:
    def __init__(self, target, log=None):
        self.target = target
        self.log = log or (lambda direction, text: None)

    def _cli(self, *args):
        port = "<simulated>" if self.target.simulated else self.target.port
        self.log("cmd", "aes_key_tool.py --port %s %s" % (port, " ".join(args)))

    def _session(self):
        return kt.session(self.target.port, log=self.log, serial_module=self.target.serial_module)

    def read_store(self):
        """-> Store(info, [64 Records]), as --list."""
        self._cli("--list")
        with self._session() as r:
            return Store(r.info(), r.list_records())

    def write(self, rec, kind, key_text=None, key_id=None, name=None, tx=None):
        """Write one record (key_text None: keep the stored key, change ID / name only) and verify it.

        Raises KeyFormatError before touching the radio when the input is bad. -> WriteResult."""
        kt.check_record(rec)
        key = kt.parse_key(clean_hex(key_text), kind) if key_text else None
        if key_id is not None:
            kt.check_key_id(key_id)
        if name is not None:
            kt.check_name(name)
        args = ["--record", str(rec)]
        if key is not None:
            args += [kt.KEY_FLAG[kind], mask_key(key_text)]
        if key_id is not None:
            args += ["--key-id", str(key_id)]
        if name is not None:
            args += ["--name", repr(name)]
        if tx is not None:
            args += ["--tx-key", str(tx)]
        self._cli(*args)
        with self._session() as r:
            r.info()                                    # a clear message on firmware without the key store
            return kt.write_records(r, [Entry(rec, kind, key_id, name, key)], tx)

    def delete(self, rec):
        kt.check_record(rec)
        self._cli("--record", str(rec), "--delete")
        with self._session() as r:
            r.info()
            return kt.write_records(r, [Entry(rec, KIND_EMPTY, None, None, None)])

    def verify(self, rec, key_text, kind):
        """Compare a record with a key the user typed, by check value (no write, no key read). -> VerifyResult."""
        kt.check_record(rec)
        key = kt.parse_key(clean_hex(key_text), kind)
        with self._session() as r:
            now = r.list_records(rec, 1)[0]
            chk = r.check(rec)
        want = check16(key)
        lines, ok = [], True
        for copy, k, c in (("flash", now.kind, now.check), ("in use", chk.kind_ram, chk.check_ram)):
            good = k == kind and c == want
            ok &= good
            lines.append("  %-6s: %-7s check %04x  %s" % (copy, KINDS.get(k, "?"), c,
                         "OK" if good else "MISMATCH (expected %s %04x)" % (KINDS[kind], want)))
        return VerifyResult(rec, ok, lines)

    def check(self, rec):
        """The flash and in-use copies of one record. -> SlotCheck."""
        kt.check_record(rec)
        with self._session() as r:
            return r.check(rec)

    def reveal(self, rec):
        """-> (kind, key bytes). The key bytes go only to the caller: the log shows a masked reply."""
        kt.check_record(rec)
        self._cli("--reveal", str(rec), "  (key not logged)")
        with self._session() as r:
            return r.read_key(rec)

    def set_tx_key(self, rec):
        if not 0 <= rec <= REC_MAX:
            raise KeyFormatError("--tx-key must be 0..%d" % REC_MAX)
        self._cli("--tx-key", str(rec))
        with self._session() as r:
            return kt.set_tx_record(r, rec)

    def wipe(self):
        self._cli("--wipe", "--yes")
        with self._session() as r:
            r.wipe()
            return r.info()
