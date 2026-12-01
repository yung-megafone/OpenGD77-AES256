#!/usr/bin/env python3
"""Load a key into an OpenGD77-AES radio over USB (the CPS serial protocol) and VERIFY it landed.

  python3 aes_key_tool.py --key <64 hex> [--keyid 1]       # DMRA AES-256 key
  python3 aes_key_tool.py --ep-key <10 hex> [--keyid 1]    # Motorola Enhanced Privacy (RC4, 40-bit) key
  python3 aes_key_tool.py --tyt-ep-key <32 hex> [--keyid 1]  # TYT EP (stock TYT "Enhanced", 128-bit key): scrambling,
                                                           # not encryption; not the same as --ep-key
  python3 aes_key_tool.py ... --style auto|plain|tyt       # how this key's ID is signalled on the air (see below)
  python3 aes_key_tool.py --keyid 3 --style plain          # change only the style of a slot that already holds a key
  python3 aes_key_tool.py --tx-key <id>                    # set the global TX key (0 = off), see below
  python3 aes_key_tool.py --show                           # kind + check value of every slot (no key bytes)
  python3 aes_key_tool.py ... [--port COM4] [-v]

Key-ID style (what the radio puts in the PI header / late-entry block when it TRANSMITS with this key; it always
ACCEPTS either form): auto = AES-256 keys send 0xF0|id (the TYT scheme), EP keys send the plain id (the default,
and what this fork is tuned for); plain = the bare id 1..15; tyt = 0xF0|id.

Global TX key (--tx-key): the key a channel transmits with when its Encrypt TX setting (channel details) is
Inherit. A channel set to Key 1..15 always uses that slot, and one set to Off always transmits in clear, whatever
the global TX key is. 0 turns the global TX key off, so Inherit channels transmit in clear.

After a write the tool asks the radio for a check of the slot (CPS 0x8D: 16 bits of CRC-32 over the key
bytes, for the copy in SPI flash and the copy in RAM) and compares it with the key it sent. It exits 1 when
the radio refused the write, when the flash copy differs, or when the RAM copy differs. A reply of '-' (0x2d)
means the radio stored nothing. Needs a firmware that has command 0x8D (this repo, keyloader-verify onwards).

The module is also a library (the desktop CPS extension in tools/gui uses it): open a radio with
`session(port)`, then `read_all()`, `write_key()`, `set_style_checked()`, `set_tx_key()` and `verify_slot()`.
Pass `log=callable(direction, text)` to see every command and reply; key bytes are masked in that text.
"""
import argparse, contextlib, sys, time, zlib
from collections import namedtuple
try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

AES_VID, AES_PID = 0x1FC9, 0x0094
CMD = ord('C')
REFUSED = ord('-')                                 # 0x2d: the radio stored nothing
SUB_SHOW_CPS, SUB_CLOSE = 0, 5
SUB_SET_AES_KEY, SUB_SET_TX_KEY, SUB_SET_EP_KEY, SUB_KEY_CHECK, SUB_SET_STYLE = 0x80, 0x81, 0x87, 0x8D, 0x8E
SUB_SET_TYT_EP_KEY = 0x8F
SUB_RAM_AES_KEY, SUB_RAM_EP_KEY = 0x86, 0x8C       # bench commands; only listed so their key bytes get masked
KIND_EMPTY, KIND_AES, KIND_EP, KIND_TYT_EP = 0, 1, 2, 3
KINDS = {KIND_EMPTY: "empty", KIND_AES: "AES-256", KIND_EP: "EP (RC4)", KIND_TYT_EP: "TYT EP"}
KEY_LEN = {KIND_AES: 32, KIND_EP: 5, KIND_TYT_EP: 16}
SET_KEY_SUB = {KIND_AES: SUB_SET_AES_KEY, KIND_EP: SUB_SET_EP_KEY, KIND_TYT_EP: SUB_SET_TYT_EP_KEY}
KEY_FLAG = {KIND_AES: "--key", KIND_EP: "--ep-key", KIND_TYT_EP: "--tyt-ep-key"}
STYLES = {"auto": 0, "plain": 1, "tyt": 2}
STYLE_NAMES = {0: "auto", 1: "plain", 2: "tyt (0xF_)"}
SLOT_MIN, SLOT_MAX = 1, 15
BAUD = 115200

# Where the key bytes start and how many there are, per key-carrying sub-command (payload = C, sub, id, key...).
_KEY_PAYLOADS = {SUB_SET_AES_KEY: 32, SUB_SET_EP_KEY: 5, SUB_RAM_AES_KEY: 32, SUB_RAM_EP_KEY: 5, SUB_SET_TYT_EP_KEY: 16}

SlotCheck = namedtuple("SlotCheck", "kind_flash check_flash kind_ram check_ram style")
SlotCheck.__doc__ = "The radio's 0x8D reply for one slot: kind and 16-bit check of the flash and RAM copies, and the key-ID style."

CheckRow = namedtuple("CheckRow", "copy kind check ok want_kind want_check")


class KeyToolError(RuntimeError):
    """The radio refused or did not answer; the message says why, in the CLI's words."""


class KeyFormatError(ValueError):
    """A key, slot or style given by the user is not valid; the message is the CLI's."""


def check16(key):
    return zlib.crc32(key) & 0xFFFF


def find_port():
    if list_ports is None:
        return None
    for p in list_ports.comports():
        if p.vid == AES_VID and p.pid == AES_PID:
            return p.device
    return None


def parse_key(text, kind):
    """Hex text -> key bytes for `kind` (KIND_AES, KIND_EP or KIND_TYT_EP), or KeyFormatError with the CLI's message."""
    flag, chars = KEY_FLAG[kind], 2 * KEY_LEN[kind]
    try:
        key = bytes.fromhex(text.strip())
    except ValueError:
        raise KeyFormatError("the key is not valid hex")
    if len(key) != KEY_LEN[kind]:
        raise KeyFormatError("%s must be %d hex chars (%d bytes), got %d bytes" % (flag, chars, KEY_LEN[kind], len(key)))
    return key


def check_slot(keyid, flag="--keyid"):
    if not SLOT_MIN <= keyid <= SLOT_MAX:
        raise KeyFormatError("%s must be %d..%d" % (flag, SLOT_MIN, SLOT_MAX))


def mask_payload(payload):
    """Hex of a command for logs, with any key bytes replaced by a count."""
    if len(payload) >= 3 and payload[0] == CMD and payload[1] in _KEY_PAYLOADS:
        n = len(payload) - 3
        return "%s <%d key bytes hidden>" % (payload[:3].hex(" "), n)
    return payload.hex(" ")


def mask_reply(payload, reply):
    """Hex of a reply for logs. Flash reads ('R') may carry key-table bytes, so only their header is shown."""
    if payload[:1] == b"R" and len(reply) > 3:
        return "%s <%d bytes of flash data hidden>" % (reply[:3].hex(" "), len(reply) - 3)
    return reply.hex(" ") or "(nothing)"


def describe(payload):
    """A short name for a command, for logs."""
    if payload[:1] == b"R" and len(payload) >= 8:
        return "read %d bytes of flash area %d at 0x%X" % (int.from_bytes(payload[6:8], "big"), payload[1],
                                                           int.from_bytes(payload[2:6], "big"))
    if len(payload) < 2 or payload[0] != CMD:
        return "?"
    sub = payload[1]
    arg = payload[2] if len(payload) > 2 else None
    return {
        SUB_SHOW_CPS: "open CPS session",
        SUB_CLOSE: "close CPS session",
        SUB_SET_AES_KEY: "write AES-256 key, slot %s" % arg,
        SUB_SET_EP_KEY: "write EP key, slot %s" % arg,
        SUB_SET_TYT_EP_KEY: "write TYT EP key, slot %s" % arg,
        SUB_KEY_CHECK: "key check, slot %s" % arg,
        SUB_SET_STYLE: "set key-ID style, slot %s" % arg,
        SUB_SET_TX_KEY: "set global TX key %s" % arg,
    }.get(sub, "sub-command 0x%02x" % sub)


class Radio:
    def __init__(self, ser, verbose=False, log=None):
        self.ser, self.verbose, self.log = ser, verbose, log

    def xfer(self, payload, want=1, timeout=1.5):
        """Send one command, return the reply bytes (waits up to `timeout` for `want` bytes)."""
        self.ser.reset_input_buffer()
        self.ser.write(payload)
        self.ser.flush()
        buf, end = b"", time.time() + timeout
        while len(buf) < want and time.time() < end:
            buf += self.ser.read(want - len(buf))
        if self.verbose:
            print("  >> %s\n  << %s" % (payload[:3].hex() + ("..." if len(payload) > 3 else ""), buf.hex() or "(nothing)"))
        if self.log:
            self.log(">>", "%s   (%s)" % (mask_payload(payload), describe(payload)))
            self.log("<<", mask_reply(payload, buf))
        return buf

    def open_cps(self):
        """Put the radio on its CPS screen; it is busy drawing it for a moment afterwards."""
        self.xfer(bytes([CMD, SUB_SHOW_CPS]), want=1)
        time.sleep(0.3)

    def close_cps(self):
        try: self.xfer(bytes([CMD, SUB_CLOSE]), want=1, timeout=0.5)
        except Exception: pass

    def set_key(self, sub, keyid, key):
        r = self.xfer(bytes([CMD, sub, keyid]) + key)
        if not r:
            raise KeyToolError("no reply from the radio to the key write")
        if r[0] != CMD:   # success echoes the command byte 'C'; '-' (0x2d) means nothing was stored
            raise KeyToolError("the radio refused the write (reply 0x%02x '%s'): nothing was stored"
                               % (r[0], chr(r[0]) if 32 <= r[0] < 127 else "?"))

    def check(self, keyid):
        """-> SlotCheck(kind_flash, check_flash, kind_ram, check_ram, style); unpacks like a 5-tuple."""
        r = self.xfer(bytes([CMD, SUB_KEY_CHECK, keyid]), want=10)
        if len(r) < 10 or r[0] != CMD:
            raise KeyToolError("no key-check reply (got %s): firmware without command 0x8D?" % (r.hex() or "nothing"))
        return SlotCheck(r[3], (r[4] << 8) | r[5], r[6], (r[7] << 8) | r[8], r[9])

    def set_style(self, keyid, style):
        r = self.xfer(bytes([CMD, SUB_SET_STYLE, keyid, style]))
        if not r:
            raise KeyToolError("no reply from the radio to the style change")
        if r[0] != CMD:
            probe = self.xfer(bytes([CMD, SUB_KEY_CHECK, keyid]), want=10)
            if len(probe) < 10:
                raise KeyToolError("this firmware has no key-ID style support (an older build): rebuild and flash the current firmware")
            raise KeyToolError("the radio could not store the style (reply 0x%02x): its flash write failed" % r[0])

    def set_tx_key(self, keyid):
        """Set the global TX key: the slot channels set to Encrypt TX: Inherit use (0 = off)."""
        rr = self.xfer(bytes([CMD, SUB_SET_TX_KEY, keyid]), want=1)
        if rr[:1] != bytes([CMD]):
            raise KeyToolError("the radio refused the TX key change (reply %s)" % (rr.hex() or "nothing"))

    def read_all(self):
        """SlotCheck for every slot 1..15, in order (what --show prints)."""
        return [self.check(k) for k in range(SLOT_MIN, SLOT_MAX + 1)]


class VerifyResult:
    """The outcome of comparing a slot's check values with the key that was sent."""

    def __init__(self, keyid, rows, style=None, want_style=None):
        self.keyid, self.rows, self.style, self.want_style = keyid, rows, style, want_style

    @property
    def style_ok(self):
        return self.want_style is None or self.style == self.want_style

    @property
    def ok(self):
        return all(r.ok for r in self.rows) and self.style_ok

    def lines(self):
        """The lines the CLI prints for this check."""
        out = []
        for r in self.rows:
            out.append("  %-5s: %-9s check %04x  %s" % (r.copy, KINDS.get(r.kind, "?"), r.check,
                       "OK" if r.ok else "MISMATCH (expected %s %04x)" % (KINDS[r.want_kind], r.want_check)))
        if self.want_style is not None:
            out.append("  style: %-10s %s" % (STYLE_NAMES.get(self.style, "?"),
                       "OK" if self.style_ok else "MISMATCH (expected %s)" % STYLE_NAMES[self.want_style]))
        return out


def verify_slot(radio, keyid, key, kind, style=None):
    """Ask the radio for the slot's check values and compare them with `key`; never reads key bytes back."""
    kf, cf, kr, cr, st = radio.check(keyid)
    want = check16(key)
    rows = [CheckRow(name, k, c, k == kind and c == want, kind, want) for name, k, c in (("flash", kf, cf), ("RAM", kr, cr))]
    return VerifyResult(keyid, rows, st, style)


def verify(radio, keyid, key, kind, style=None):
    """Print the check and return True when both copies (and the style, if given) match."""
    res = verify_slot(radio, keyid, key, kind, style)
    for line in res.lines():
        print(line)
    return res.ok


def write_key(radio, keyid, key, kind, style=None):
    """Write `key` (KIND_AES, KIND_EP or KIND_TYT_EP) to `keyid`, optionally set its style, then verify. -> VerifyResult."""
    radio.set_key(SET_KEY_SUB[kind], keyid, key)
    if style is not None:
        radio.set_style(keyid, style)
    return verify_slot(radio, keyid, key, kind, style)


def set_style_checked(radio, keyid, style):
    """Change only a slot's key-ID style and read it back. -> (style now on the radio, matches)."""
    radio.set_style(keyid, style)
    st = radio.check(keyid).style
    return st, st == style


def format_show_line(keyid, c):
    kf, cf, kr, cr, st = c
    return "  slot %2d  flash %-9s %s  ram %-9s %s  id %s" % (keyid, KINDS.get(kf, "?"), "%04x" % cf if kf else "----",
                                                            KINDS.get(kr, "?"), "%04x" % cr if kr else "----",
                                                            STYLE_NAMES.get(st, "?").split()[0])


@contextlib.contextmanager
def session(port, verbose=False, log=None, serial_module=None, open_cps=True):
    """Open `port`, put the radio in its CPS session, yield a Radio, and always close the session.

    `serial_module` replaces pyserial (the GUI's simulated radio passes one)."""
    mod = serial_module or serial
    if mod is None:
        raise KeyToolError("pyserial required: pip install pyserial")
    with mod.Serial(port, BAUD, timeout=0.3) as ser:
        r = Radio(ser, verbose, log)
        try:
            if open_cps:
                r.open_cps()
            yield r
        finally:
            r.close_cps()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", help="AES-256 key, 64 hex chars")
    ap.add_argument("--ep-key", dest="epkey", help="Enhanced Privacy (RC4) key, 10 hex chars")
    ap.add_argument("--tyt-ep-key", dest="tytkey", help="TYT EP key (the stock TYT 'Enhanced' mode), 32 hex chars; "
                    "scrambling with a fixed 49-bit mask, not encryption")
    ap.add_argument("--keyid", type=int, default=1, help="key slot 1..15 (default 1)")
    ap.add_argument("--style", choices=sorted(STYLES), default=None, help="how the key ID is signalled when transmitting with this key (default: leave unchanged)")
    ap.add_argument("--tx-key", dest="txkey", type=int, default=None, help="global TX key: the slot channels set to Encrypt TX: Inherit transmit with (0 = off)")
    ap.add_argument("--show", action="store_true", help="list every slot's kind and check value")
    ap.add_argument("--port", default=None, help="serial port (auto-detects USB 1fc9:0094)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the raw bytes exchanged")
    a = ap.parse_args()

    if a.key is None and a.epkey is None and a.tytkey is None and a.txkey is None and not a.show and a.style is None:
        sys.exit("nothing to do: pass --key, --ep-key, --tyt-ep-key, --style, --tx-key or --show")
    if sum(x is not None for x in (a.key, a.epkey, a.tytkey)) > 1:
        sys.exit("--key, --ep-key and --tyt-ep-key set the same slot: use one per run")
    key = kind = None
    try:
        if a.key is not None:
            key, kind = parse_key(a.key, KIND_AES), KIND_AES
        if a.epkey is not None:
            key, kind = parse_key(a.epkey, KIND_EP), KIND_EP
        if a.tytkey is not None:
            key, kind = parse_key(a.tytkey, KIND_TYT_EP), KIND_TYT_EP
        if key is not None or a.style is not None:
            check_slot(a.keyid)
    except KeyFormatError as e:
        sys.exit(str(e))
    style = STYLES[a.style] if a.style is not None else None
    if a.txkey is not None and not 0 <= a.txkey <= SLOT_MAX: sys.exit("--tx-key must be 0..15")
    if serial is None:
        sys.exit("pyserial required: pip install pyserial")

    port = a.port or find_port()
    if not port:
        sys.exit("radio not found (USB 1fc9:0094). Pass --port. Is it on, connected and running OpenGD77?")
    print("port:", port)
    status = 0
    with session(port, a.verbose) as r:
        try:
            if key is not None:
                print("writing %s key to slot %d ..." % (KINDS[kind], a.keyid))
                res = write_key(r, a.keyid, key, kind, style)
                for line in res.lines():
                    print(line)
                if res.ok:
                    print("VERIFIED: slot %d holds the key you sent (in flash and in use)." % a.keyid)
                else:
                    print("FAILED: the radio's copy is not the key you sent."); status = 1
            if key is None and style is not None:
                st, good = set_style_checked(r, a.keyid, style)
                print("slot %d key-ID style: %s  %s" % (a.keyid, STYLE_NAMES.get(st, "?"), "OK" if good else "MISMATCH"))
                status = 0 if good else 1
            if a.txkey is not None and status == 0:
                r.set_tx_key(a.txkey)
                print("TX key set to %d (%s)." % (a.txkey, "encrypted TX off" if a.txkey == 0 else "encrypted TX on"))
            if a.show:
                for k in range(SLOT_MIN, SLOT_MAX + 1):
                    print(format_show_line(k, r.check(k)))
        except KeyToolError as e:
            print("ERROR:", e); status = 1
    sys.exit(status)


if __name__ == "__main__":
    main()
