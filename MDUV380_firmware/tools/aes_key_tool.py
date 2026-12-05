#!/usr/bin/env python3
"""Load, list and manage the keys in an OpenTYT radio over USB (the CPS serial protocol), and VERIFY every write.

The radio holds up to 64 key records. Each record has a kind, a key, the key ID it is known by on the air
(0..255, editable), and a name of up to 11 characters.

  python3 aes_key_tool.py --list                                   # every record: kind, key ID, name, check value
  python3 aes_key_tool.py --record 3 --key <64 hex>                # AES-256 key in record 3
  python3 aes_key_tool.py --record 3 --ep-key <10 hex>             # ARC4 (Motorola EP / DMRA ARC4, 40-bit) key
  python3 aes_key_tool.py --record 3 --tyt-ep-key <32 hex>         # TYT EP (stock TYT "Enhanced", 128-bit): scrambling
  python3 aes_key_tool.py --record 3 --bp-key <4 hex>              # TYT Basic Privacy (16-bit): scrambling
  python3 aes_key_tool.py --record 3 ... --key-id 200 --name Fire  # with its on-air key ID and a name
  python3 aes_key_tool.py --record 3 --key-id 9 --name Ops         # change the ID / name only; the key stays
  python3 aes_key_tool.py --record 3 --delete                      # empty record 3
  python3 aes_key_tool.py --tx-key 3                               # global TX key (0 = off), see below
  python3 aes_key_tool.py --reveal 3                               # print record 3's key (builds with DMR_KEY_VIEW)
  python3 aes_key_tool.py --wipe --yes                             # erase every key
  python3 aes_key_tool.py ... [--port COM4] [-v]

Key ID: what the radio sends in the PI header and the late-entry block when it TRANSMITS with this key, and
what it looks a received call's key up by. A new key gets its kind's usual ID unless --key-id says otherwise:
AES-256 0xF0|record and ARC4 the record number (records 1..15; above that the record number), TYT EP
0xF0|(record & 15), TYT BP 0 (it sends no ID). Receive also accepts the 0xF_ and plain forms of an ID below 16.

Global TX key (--tx-key): the record a channel transmits with when its Key setting (channel details) is
Inherit. A channel set to a key record always uses that record, and one set to Off always transmits in clear.

Every write is checked: the tool lists the records it wrote and compares their kind, key ID, name and key
check (16 bits of CRC-32 over the key bytes, never the key) with what it sent, and asks for the copy the
radio is using now (CPS 0x8D). It exits 1 when the radio refused the write or a copy differs.

Needs firmware with the key store commands (CPS 0xC0..0xC4, OpenTYT keys stage 3 onwards).

The module is also a library (the desktop CPS in tools/gui uses it): open a radio with `session(port)`, then
`info()`, `list_records()`, `put()`, `read_key()`, `wipe()`, or the checked helpers `write_records()`
and `set_tx_record()`. Pass `log=callable(direction, text)` to see every command and reply; key bytes are
masked in that text.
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
REFUSED = ord('-')                                 # 0x2d: the radio did nothing
BAUD = 115200

SUB_SHOW_CPS, SUB_CLOSE = 0, 5
SUB_KEY_CHECK = 0x8D                               # per-record check of the flash and RAM copies
SUB_INFO, SUB_LIST, SUB_PUT, SUB_READ_KEY, SUB_WIPE = 0xC0, 0xC1, 0xC2, 0xC3, 0xC4
# Older per-kind commands: not sent by this tool any more, listed so a log of an old tool's bytes is masked.
_OLD_KEY_SUBS = {0x80: 32, 0x87: 5, 0x8F: 16, 0x86: 32, 0x8C: 5}

KIND_EMPTY, KIND_AES, KIND_EP, KIND_TYT_EP, KIND_TYT_BP = 0, 1, 2, 3, 4
KIND_ARC4 = KIND_EP
KINDS = {KIND_EMPTY: "empty", KIND_AES: "AES-256", KIND_EP: "ARC4", KIND_TYT_EP: "TYT EP", KIND_TYT_BP: "TYT BP"}
KEY_LEN = {KIND_AES: 32, KIND_EP: 5, KIND_TYT_EP: 16, KIND_TYT_BP: 2}
KEY_FLAG = {KIND_AES: "--key", KIND_EP: "--ep-key", KIND_TYT_EP: "--tyt-ep-key", KIND_TYT_BP: "--bp-key"}
REC_MIN, REC_MAX = 1, 64
NAME_LEN = 11
PUT_MAX = 40                                        # records per PUT command (one flash write each)
ENTRY_LEN, LIST_ENTRY_LEN = 48, 18
STATES = {0: "loaded", 1: "empty", 2: "written by another radio (its keys cannot be read here)"}
STATE_LOADED, STATE_EMPTY, STATE_FOREIGN = 0, 1, 2
PUT_ERRORS = {
    1: "bad request",
    2: "bad record number (or the same record twice)",
    3: "unknown key kind",
    4: "wrong key length for its kind",
    5: "no key of that kind to keep in the record",
    6: "a TYT BP key of 0000 scrambles nothing",
    7: "the TX key must be a record that holds a key",
    8: "the radio's flash write failed: nothing changed",
}

StoreInfo = namedtuple("StoreInfo", "version state records tx used name_len can_read")
StoreInfo.__doc__ = "The radio's INFO reply: protocol version, store state, record count, TX record, records used."

Record = namedtuple("Record", "rec kind key_id flags length name check")
Record.__doc__ = "One record as LIST reports it (no key bytes): kind 0 = empty; check = 16 bits of CRC-32 of the key."

Entry = namedtuple("Entry", "rec kind key_id name key")
Entry.__doc__ = ("One record to write. kind KIND_EMPTY empties it; key None keeps the stored key (change the ID / "
                 "name only). key_id None = the kind's usual ID; name None = the record number.")

SlotCheck = namedtuple("SlotCheck", "kind_flash check_flash kind_ram check_ram style")
SlotCheck.__doc__ = "The radio's 0x8D reply for one record: kind and check of the flash and RAM copies."


class KeyToolError(RuntimeError):
    """The radio refused or did not answer; the message says why, in the CLI's words."""


class KeyFormatError(ValueError):
    """A key, record, key ID or name given by the user is not valid; the message is the CLI's."""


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
    """Hex text -> key bytes for `kind`, or KeyFormatError with the CLI's message."""
    flag, chars = KEY_FLAG[kind], 2 * KEY_LEN[kind]
    try:
        key = bytes.fromhex(text.strip())
    except ValueError:
        raise KeyFormatError("the key is not valid hex")
    if len(key) != KEY_LEN[kind]:
        raise KeyFormatError("%s must be %d hex chars (%d bytes), got %d bytes" % (flag, chars, KEY_LEN[kind], len(key)))
    if kind == KIND_TYT_BP and key == b"\0\0":
        raise KeyFormatError("a TYT BP key of 0000 scrambles nothing")
    return key


def check_record(rec, flag="--record"):
    if not REC_MIN <= rec <= REC_MAX:
        raise KeyFormatError("%s must be %d..%d" % (flag, REC_MIN, REC_MAX))


def check_key_id(key_id):
    if not 0 <= key_id <= 255:
        raise KeyFormatError("--key-id must be 0..255")


def check_name(name):
    if len(name) > NAME_LEN:
        raise KeyFormatError("--name is at most %d characters" % NAME_LEN)
    if any(not 0x20 <= ord(ch) < 0x7F for ch in name):
        raise KeyFormatError("--name takes plain ASCII characters only")


def default_key_id(kind, rec):
    """The ID a new key goes out with, as the radio picks it."""
    if kind == KIND_TYT_EP:
        return 0xF0 | (rec & 15)
    if kind == KIND_TYT_BP:
        return 0
    if rec > 15:
        return rec
    return (0xF0 | rec) if kind == KIND_AES else rec


def default_name(rec):
    return str(rec)


def key_id_text(key_id):
    return "%d (0x%02X)" % (key_id, key_id)


# ---- logging: never show key bytes ----------------------------------------------------------------------

def mask_payload(payload):
    """Hex of a command for logs, with any key bytes replaced by a count."""
    if len(payload) >= 4 and payload[0] == CMD and payload[1] == SUB_PUT:
        parts = [payload[:4].hex(" ")]
        for i in range(payload[2]):
            e = payload[4 + ENTRY_LEN * i: 4 + ENTRY_LEN * (i + 1)]
            if len(e) < 16:
                break
            parts.append("[%s <%d key bytes hidden>]" % (e[:16].hex(" "), e[4]))
        return " ".join(parts)
    if len(payload) >= 3 and payload[0] == CMD and payload[1] in _OLD_KEY_SUBS:
        return "%s <%d key bytes hidden>" % (payload[:3].hex(" "), len(payload) - 3)
    return payload.hex(" ")


def mask_reply(payload, reply):
    """Hex of a reply for logs. A key read and flash reads ('R') may carry keys: only their header is shown."""
    if payload[:1] == b"R" and len(reply) > 3:
        return "%s <%d bytes of flash data hidden>" % (reply[:3].hex(" "), len(reply) - 3)
    if payload[:2] == bytes([CMD, SUB_READ_KEY]) and len(reply) > 3:
        return "%s <%d key bytes hidden>" % (reply[:3].hex(" "), len(reply) - 3)
    if len(reply) > 48:
        return "%s ... (%d bytes)" % (reply[:20].hex(" "), len(reply))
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
    if sub == SUB_PUT and len(payload) >= 4:
        recs = [payload[4 + ENTRY_LEN * i] for i in range(payload[2]) if 4 + ENTRY_LEN * i < len(payload)]
        tx = "" if payload[3] == 0xFF else ", TX key %d" % payload[3]
        return "write record%s %s%s" % ("s" if len(recs) != 1 else "", ",".join(map(str, recs)) or "-", tx)
    return {
        SUB_SHOW_CPS: "open CPS session",
        SUB_CLOSE: "close CPS session",
        SUB_KEY_CHECK: "key check, record %s" % arg,
        SUB_INFO: "key store info",
        SUB_LIST: "list records %s.." % arg,
        SUB_READ_KEY: "read the key of record %s" % arg,
        SUB_WIPE: "wipe every key",
    }.get(sub, "sub-command 0x%02x" % sub)


# ---- the radio -----------------------------------------------------------------------------------------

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
            print("  >> %s\n  << %s" % (payload[:4].hex() + ("..." if len(payload) > 4 else ""),
                                        mask_reply(payload, buf).replace(" ", "")))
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

    def info(self):
        """-> StoreInfo. KeyToolError on a firmware without the key store commands."""
        r = self.xfer(bytes([CMD, SUB_INFO]), want=8)
        if len(r) < 8 or r[0] != SUB_INFO:
            raise KeyToolError("no key store reply (got %s): this firmware predates the key store commands "
                               "(0xC0..0xC4); flash the current OpenTYT firmware" % (r.hex() or "nothing"))
        return StoreInfo(r[1], r[2], r[3], r[4], r[5], r[6], bool(r[7]))

    def list_records(self, first=REC_MIN, count=REC_MAX):
        """-> [Record] for records first..first+count-1."""
        want = 2 + LIST_ENTRY_LEN * count
        r = self.xfer(bytes([CMD, SUB_LIST, first, count]), want=want, timeout=3.0)
        if len(r) < 2 or r[0] != SUB_LIST or len(r) < 2 + LIST_ENTRY_LEN * r[1]:
            raise KeyToolError("no record list from the radio (got %d bytes)" % len(r))
        out = []
        for i in range(r[1]):
            e = r[2 + LIST_ENTRY_LEN * i: 2 + LIST_ENTRY_LEN * (i + 1)]
            name = e[5:16].split(b"\0", 1)[0].decode("ascii", "replace")
            out.append(Record(e[0], e[1], e[2], e[3], e[4], name, (e[16] << 8) | e[17]))
        return out

    def put(self, entries, tx=None):
        """Write up to PUT_MAX entries (encoded with encode_entry) in one flash write; tx = TX record or None."""
        if not 0 <= len(entries) <= PUT_MAX or (not entries and tx is None):
            raise ValueError("0..%d entries per PUT (0 only to set the TX key)" % PUT_MAX)
        payload = bytes([CMD, SUB_PUT, len(entries), 0xFF if tx is None else tx]) + b"".join(entries)
        r = self.xfer(payload, want=3, timeout=4.0)
        if len(r) < 3 or r[0] != SUB_PUT:
            raise KeyToolError("no reply to the key write (got %s): nothing may have been stored"
                               % (r.hex() or "nothing"))
        if r[1] != 0:
            where = "" if r[2] >= len(entries) else " (record %d)" % entries[r[2]][0]
            raise KeyToolError("the radio refused the write%s: %s" % (where, PUT_ERRORS.get(r[1], "error %d" % r[1])))

    def read_key(self, rec):
        """-> (kind, key bytes). KeyToolError when the build does not read keys back."""
        r = self.xfer(bytes([CMD, SUB_READ_KEY, rec]), want=35)
        if len(r) < 35 or r[0] != SUB_READ_KEY:
            raise KeyToolError("the radio does not read keys back (a build without DMR_KEY_VIEW)")
        return r[1], bytes(r[3:3 + r[2]])

    def wipe(self):
        r = self.xfer(bytes([CMD, SUB_WIPE]) + b"WIPE", want=2, timeout=4.0)
        if len(r) < 2 or r[0] != SUB_WIPE or r[1] != 0:
            raise KeyToolError("the radio could not wipe its keys (reply %s)" % (r.hex() or "nothing"))

    def check(self, rec):
        """-> SlotCheck of the flash copy and the copy in use (RAM)."""
        r = self.xfer(bytes([CMD, SUB_KEY_CHECK, rec]), want=10)
        if len(r) < 10 or r[0] != CMD:
            raise KeyToolError("no key-check reply (got %s)" % (r.hex() or "nothing"))
        return SlotCheck(r[3], (r[4] << 8) | r[5], r[6], (r[7] << 8) | r[8], r[9])


def encode_entry(rec, kind, key_id=0, name="", key=None):
    """48 bytes: rec kind keyId flags len name[11] key[32]. key None (with a kind): keep the stored key."""
    nb = name.encode("ascii")[:NAME_LEN]
    k = key or b""
    return bytes([rec, kind, key_id & 0xFF, 0, len(k)]) + nb.ljust(NAME_LEN, b"\0") + k.ljust(32, b"\0")


# ---- checked operations ----------------------------------------------------------------------------------

class WriteResult:
    """What the radio holds after a write, compared with what was sent."""

    def __init__(self, rows):
        self.rows = rows            # [(Entry resolved, Record now, SlotCheck now, [problems])]

    @property
    def ok(self):
        return all(not p for _, _, _, p in self.rows)

    def lines(self):
        out = []
        for e, rec, chk, problems in self.rows:
            if e.kind == KIND_EMPTY:
                what = "empty"
            else:
                what = "%-7s id %-10s %-11s check %04x" % (KINDS[rec.kind] if rec else "?", key_id_text(rec.key_id) if rec else "?",
                                                            '"%s"' % rec.name if rec else "", rec.check if rec else 0)
            out.append("  record %2d: %s  %s" % (e.rec, what, "OK" if not problems else "MISMATCH: " + "; ".join(problems)))
        return out


def resolve(entries, current):
    """Fill in defaults (key ID, name) from the kind and what the radio holds now ({rec: Record})."""
    out = []
    for e in entries:
        if e.kind == KIND_EMPTY:
            out.append(Entry(e.rec, KIND_EMPTY, 0, "", None))
            continue
        cur = current.get(e.rec)
        same = cur is not None and cur.kind == e.kind
        key_id = e.key_id if e.key_id is not None else (cur.key_id if same else default_key_id(e.kind, e.rec))
        name = e.name if e.name is not None else (cur.name if cur is not None and cur.kind else default_name(e.rec))
        out.append(Entry(e.rec, e.kind, key_id, name, e.key))
    return out


def verify_records(radio, entries):
    """List the records just written and compare them with `entries` (resolved). -> WriteResult."""
    now = {r.rec: r for r in radio.list_records()}
    rows = []
    for e in entries:
        rec, problems, chk = now.get(e.rec), [], None
        if rec is None:
            problems.append("not listed")
        elif e.kind == KIND_EMPTY:
            if rec.kind != KIND_EMPTY:
                problems.append("still holds a %s key" % KINDS.get(rec.kind, "?"))
        else:
            if rec.kind != e.kind:
                problems.append("kind %s, expected %s" % (KINDS.get(rec.kind, "?"), KINDS[e.kind]))
            if rec.key_id != e.key_id:
                problems.append("key ID %d, expected %d" % (rec.key_id, e.key_id))
            if rec.name != e.name[:NAME_LEN]:
                problems.append("name %r, expected %r" % (rec.name, e.name[:NAME_LEN]))
            if e.key is not None and rec.check != check16(e.key):
                problems.append("flash check %04x, expected %04x" % (rec.check, check16(e.key)))
            chk = radio.check(e.rec)
            if chk.kind_ram != e.kind or chk.check_ram != rec.check:
                problems.append("the copy in use differs (RAM %s %04x)" % (KINDS.get(chk.kind_ram, "?"), chk.check_ram))
        rows.append((e, rec, chk, problems))
    return WriteResult(rows)


def write_records(radio, entries, tx=None):
    """Write any number of Entries (several PUTs of up to PUT_MAX), then verify. -> WriteResult.

    tx (a record, 0 = off) is sent with the last PUT, so it may name a record written in this call."""
    if not entries:
        raise ValueError("nothing to write")
    current = {r.rec: r for r in radio.list_records()}
    resolved = resolve(entries, current)
    chunks = [resolved[i:i + PUT_MAX] for i in range(0, len(resolved), PUT_MAX)]
    for i, chunk in enumerate(chunks):
        radio.put([encode_entry(e.rec, e.kind, e.key_id, e.name, e.key) for e in chunk],
                  tx if i == len(chunks) - 1 else None)
    return verify_records(radio, resolved)


def set_tx_record(radio, rec):
    """Set the global TX key record (0 = off) and read it back. -> StoreInfo."""
    radio.put([], rec)
    info = radio.info()
    if info.tx != rec:
        raise KeyToolError("the TX key reads back as %d, not %d" % (info.tx, rec))
    return info


def format_record(r, tx=None):
    if r.kind == KIND_EMPTY:
        return "  record %2d  empty" % r.rec
    return "  record %2d  %-7s id %-10s %-13s check %04x%s" % (r.rec, KINDS.get(r.kind, "kind %d" % r.kind),
                                                               key_id_text(r.key_id), '"%s"' % r.name, r.check,
                                                               "  [TX]" if tx == r.rec else "")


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
    ap.add_argument("--record", "--keyid", dest="record", type=int, default=None, help="key record 1..64")
    ap.add_argument("--key", help="AES-256 key, 64 hex chars")
    ap.add_argument("--ep-key", dest="epkey", help="ARC4 (Motorola EP / DMRA ARC4) key, 10 hex chars")
    ap.add_argument("--tyt-ep-key", dest="tytkey", help="TYT EP key (the stock TYT 'Enhanced' mode), 32 hex chars")
    ap.add_argument("--bp-key", dest="bpkey", help="TYT Basic Privacy key, 4 hex chars")
    ap.add_argument("--key-id", dest="keyid", type=lambda s: int(s, 0), default=None,
                    help="on-air key ID 0..255 (decimal or 0x..); default: the kind's usual ID, or the record's current one")
    ap.add_argument("--name", default=None, help="record name, up to %d characters" % NAME_LEN)
    ap.add_argument("--delete", action="store_true", help="empty the record")
    ap.add_argument("--tx-key", dest="txkey", type=int, default=None, help="global TX key record (0 = off)")
    ap.add_argument("--list", "--show", dest="list", action="store_true", help="list every record (no key bytes)")
    ap.add_argument("--reveal", type=int, default=None, help="print a record's key (firmware built with DMR_KEY_VIEW)")
    ap.add_argument("--wipe", action="store_true", help="erase every key in the radio (needs --yes)")
    ap.add_argument("--yes", action="store_true", help="confirm --wipe")
    ap.add_argument("--port", default=None, help="serial port (auto-detects USB 1fc9:0094)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the raw bytes exchanged (keys masked)")
    a = ap.parse_args()

    keys = [(k, t) for k, t in ((KIND_AES, a.key), (KIND_EP, a.epkey), (KIND_TYT_EP, a.tytkey), (KIND_TYT_BP, a.bpkey))
            if t is not None]
    edit = bool(keys) or a.keyid is not None or a.name is not None or a.delete
    if not (edit or a.txkey is not None or a.list or a.reveal is not None or a.wipe):
        sys.exit("nothing to do: pass a key, --key-id, --name, --delete, --tx-key, --list, --reveal or --wipe")
    if len(keys) > 1:
        sys.exit("--key, --ep-key, --tyt-ep-key and --bp-key set the same record: use one per run")
    if a.wipe and not a.yes:
        sys.exit("--wipe erases every key in the radio: add --yes to confirm")
    entry = None
    try:
        if edit:
            if a.record is None:
                raise KeyFormatError("--record is needed to change a record")
            check_record(a.record)
            if a.keyid is not None:
                check_key_id(a.keyid)
            if a.name is not None:
                check_name(a.name)
            if a.delete:
                if keys or a.keyid is not None or a.name is not None:
                    raise KeyFormatError("--delete takes no key, --key-id or --name")
                entry = Entry(a.record, KIND_EMPTY, None, None, None)
            elif keys:
                kind, text = keys[0]
                entry = Entry(a.record, kind, a.keyid, a.name, parse_key(text, kind))
            else:
                entry = Entry(a.record, None, a.keyid, a.name, None)     # kind from the radio: keep the key
        if a.txkey is not None and not 0 <= a.txkey <= REC_MAX:
            raise KeyFormatError("--tx-key must be 0..%d" % REC_MAX)
        if a.reveal is not None:
            check_record(a.reveal, "--reveal")
    except KeyFormatError as e:
        sys.exit(str(e))
    if serial is None:
        sys.exit("pyserial required: pip install pyserial")

    port = a.port or find_port()
    if not port:
        sys.exit("radio not found (USB 1fc9:0094). Pass --port. Is it on, connected and running OpenTYT?")
    print("port:", port)
    status = 0
    with session(port, a.verbose) as r:
        try:
            info = r.info()
            if info.state == STATE_FOREIGN:
                print("note: the key store was %s; a write starts it afresh." % STATES[STATE_FOREIGN])
            if a.wipe:
                r.wipe()
                print("every key erased.")
            if entry is not None:
                if entry.kind is None:
                    cur = {x.rec: x for x in r.list_records(entry.rec, 1)}.get(entry.rec)
                    if cur is None or cur.kind == KIND_EMPTY:
                        raise KeyToolError("record %d holds no key: give one to change its ID or name" % entry.rec)
                    entry = entry._replace(kind=cur.kind)
                verb = {KIND_EMPTY: "emptying"}.get(entry.kind, "writing %s key to" % KINDS[entry.kind]
                                                     if entry.key else "updating")
                print("%s record %d ..." % (verb, entry.rec))
                res = write_records(r, [entry], a.txkey)
                for line in res.lines():
                    print(line)
                if res.ok:
                    print("VERIFIED: the radio holds what you sent (in flash and in use).")
                else:
                    print("FAILED: the radio's copy is not what you sent."); status = 1
            elif a.txkey is not None:
                set_tx_record(r, a.txkey)
            if a.txkey is not None and status == 0:
                print("TX key set to %d (%s)." % (a.txkey, "encrypted TX off" if a.txkey == 0 else "encrypted TX on"))
            if a.reveal is not None:
                kind, key = r.read_key(a.reveal)
                print("record %d: %s" % (a.reveal, "empty" if not kind else "%s %s" % (KINDS.get(kind, "?"), key.hex().upper())))
            if a.list:
                info = r.info()
                print("key store: %s, %d of %d records used, TX key %s" % (
                    STATES.get(info.state, "?"), info.used, info.records, info.tx or "off"))
                for rec in r.list_records():
                    if rec.kind:
                        print(format_record(rec, info.tx))
        except KeyToolError as e:
            print("ERROR:", e); status = 1
    sys.exit(status)


if __name__ == "__main__":
    main()
