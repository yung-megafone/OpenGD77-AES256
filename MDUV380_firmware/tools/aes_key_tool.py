#!/usr/bin/env python3
"""Load a key into an OpenGD77-AES radio over USB (the CPS serial protocol) and VERIFY it landed.

  python3 aes_key_tool.py --key <64 hex> [--keyid 1]       # DMRA AES-256 key
  python3 aes_key_tool.py --ep-key <10 hex> [--keyid 1]    # Motorola Enhanced Privacy (RC4, 40-bit) key
  python3 aes_key_tool.py ... --style auto|plain|tyt       # how this key's ID is signalled on the air (see below)
  python3 aes_key_tool.py --keyid 3 --style plain          # change only the style of a slot that already holds a key
  python3 aes_key_tool.py --tx-key <id>                    # select the key to transmit with (0 = enc TX off)
  python3 aes_key_tool.py --show                           # kind + check value of every slot (no key bytes)
  python3 aes_key_tool.py ... [--port COM4] [-v]

Key-ID style (what the radio puts in the PI header / late-entry block when it TRANSMITS with this key; it always
ACCEPTS either form): auto = AES-256 keys send 0xF0|id (the TYT scheme), EP keys send the plain id (the default,
and what this fork is tuned for); plain = the bare id 1..15; tyt = 0xF0|id.

After a write the tool asks the radio for a check of the slot (CPS 0x8D: 16 bits of CRC-32 over the key
bytes, for the copy in SPI flash and the copy in RAM) and compares it with the key it sent. It exits 1 when
the radio refused the write, when the flash copy differs, or when the RAM copy differs. A reply of '-' (0x2d)
means the radio stored nothing. Needs a firmware that has command 0x8D (this repo, keyloader-verify onwards).
"""
import argparse, sys, time, zlib
try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

AES_VID, AES_PID = 0x1FC9, 0x0094
CMD = ord('C')
SUB_SHOW_CPS, SUB_CLOSE = 0, 5
SUB_SET_AES_KEY, SUB_SET_TX_KEY, SUB_SET_EP_KEY, SUB_KEY_CHECK, SUB_SET_STYLE = 0x80, 0x81, 0x87, 0x8D, 0x8E
KINDS = {0: "empty", 1: "AES-256", 2: "EP (RC4)"}
STYLES = {"auto": 0, "plain": 1, "tyt": 2}
STYLE_NAMES = {0: "auto", 1: "plain", 2: "tyt (0xF_)"}


def check16(key):
    return zlib.crc32(key) & 0xFFFF


def find_port():
    for p in list_ports.comports():
        if p.vid == AES_VID and p.pid == AES_PID:
            return p.device
    return None


class Radio:
    def __init__(self, ser, verbose=False):
        self.ser, self.verbose = ser, verbose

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
        return buf

    def set_key(self, sub, keyid, key):
        r = self.xfer(bytes([CMD, sub, keyid]) + key)
        if not r:
            raise RuntimeError("no reply from the radio to the key write")
        if r[0] != CMD:   # success echoes the command byte 'C'; '-' (0x2d) means nothing was stored
            raise RuntimeError("the radio refused the write (reply 0x%02x '%s'): nothing was stored"
                               % (r[0], chr(r[0]) if 32 <= r[0] < 127 else "?"))

    def check(self, keyid):
        """-> (kindFlash, chkFlash, kindRam, chkRam, style)"""
        r = self.xfer(bytes([CMD, SUB_KEY_CHECK, keyid]), want=10)
        if len(r) < 10 or r[0] != CMD:
            raise RuntimeError("no key-check reply (got %s): firmware without command 0x8D?" % (r.hex() or "nothing"))
        return r[3], (r[4] << 8) | r[5], r[6], (r[7] << 8) | r[8], r[9]

    def set_style(self, keyid, style):
        r = self.xfer(bytes([CMD, SUB_SET_STYLE, keyid, style]))
        if not r:
            raise RuntimeError("no reply from the radio to the style change")
        if r[0] != CMD:
            probe = self.xfer(bytes([CMD, SUB_KEY_CHECK, keyid]), want=10)
            if len(probe) < 10:
                raise RuntimeError("this firmware has no key-ID style support (an older build): rebuild and flash the current firmware")
            raise RuntimeError("the radio could not store the style (reply 0x%02x): its flash write failed" % r[0])


def verify(radio, keyid, key, kind, style=None):
    kf, cf, kr, cr, st = radio.check(keyid)
    want = check16(key)
    ok = True
    for name, k, c in (("flash", kf, cf), ("RAM", kr, cr)):
        good = (k == kind and c == want)
        ok &= good
        print("  %-5s: %-9s check %04x  %s" % (name, KINDS.get(k, "?"), c, "OK" if good else "MISMATCH (expected %s %04x)" % (KINDS[kind], want)))
    if style is not None:
        good = (st == style)
        ok &= good
        print("  style: %-10s %s" % (STYLE_NAMES.get(st, "?"), "OK" if good else "MISMATCH (expected %s)" % STYLE_NAMES[style]))
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", help="AES-256 key, 64 hex chars")
    ap.add_argument("--ep-key", dest="epkey", help="Enhanced Privacy (RC4) key, 10 hex chars")
    ap.add_argument("--keyid", type=int, default=1, help="key slot 1..15 (default 1)")
    ap.add_argument("--style", choices=sorted(STYLES), default=None, help="how the key ID is signalled when transmitting with this key (default: leave unchanged)")
    ap.add_argument("--tx-key", dest="txkey", type=int, default=None, help="key slot to transmit with (0 = encrypted TX off)")
    ap.add_argument("--show", action="store_true", help="list every slot's kind and check value")
    ap.add_argument("--port", default=None, help="serial port (auto-detects USB 1fc9:0094)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the raw bytes exchanged")
    a = ap.parse_args()

    if a.key is None and a.epkey is None and a.txkey is None and not a.show and a.style is None:
        sys.exit("nothing to do: pass --key, --ep-key, --style, --tx-key or --show")
    if a.key is not None and a.epkey is not None:
        sys.exit("--key and --ep-key set the same slot: use one per run")
    key = kind = None
    try:
        if a.key is not None:
            key, kind = bytes.fromhex(a.key.strip()), 1
            if len(key) != 32: sys.exit("--key must be 64 hex chars (32 bytes), got %d bytes" % len(key))
        if a.epkey is not None:
            key, kind = bytes.fromhex(a.epkey.strip()), 2
            if len(key) != 5: sys.exit("--ep-key must be 10 hex chars (5 bytes), got %d bytes" % len(key))
    except ValueError:
        sys.exit("the key is not valid hex")
    if (key is not None or a.style is not None) and not 1 <= a.keyid <= 15: sys.exit("--keyid must be 1..15")
    style = STYLES[a.style] if a.style is not None else None
    if a.txkey is not None and not 0 <= a.txkey <= 15: sys.exit("--tx-key must be 0..15")
    if serial is None:
        sys.exit("pyserial required: pip install pyserial")

    port = a.port or find_port()
    if not port:
        sys.exit("radio not found (USB 1fc9:0094). Pass --port. Is it on, connected and running OpenGD77?")
    print("port:", port)
    status = 0
    with serial.Serial(port, 115200, timeout=0.3) as ser:
        r = Radio(ser, a.verbose)
        try:
            r.xfer(bytes([CMD, SUB_SHOW_CPS]), want=1)
            time.sleep(0.3)                       # the radio is busy drawing the CPS screen
            if key is not None:
                print("writing %s key to slot %d ..." % (KINDS[kind], a.keyid))
                r.set_key(SUB_SET_AES_KEY if kind == 1 else SUB_SET_EP_KEY, a.keyid, key)
                if style is not None:
                    r.set_style(a.keyid, style)
                if verify(r, a.keyid, key, kind, style):
                    print("VERIFIED: slot %d holds the key you sent (in flash and in use)." % a.keyid)
                else:
                    print("FAILED: the radio's copy is not the key you sent."); status = 1
            if key is None and style is not None:
                r.set_style(a.keyid, style)
                st = r.check(a.keyid)[4]
                print("slot %d key-ID style: %s  %s" % (a.keyid, STYLE_NAMES.get(st, "?"), "OK" if st == style else "MISMATCH"))
                status = 0 if st == style else 1
            if a.txkey is not None and status == 0:
                rr = r.xfer(bytes([CMD, SUB_SET_TX_KEY, a.txkey]), want=1)
                if rr[:1] != bytes([CMD]):
                    raise RuntimeError("the radio refused the TX key change (reply %s)" % (rr.hex() or "nothing"))
                print("TX key set to %d (%s)." % (a.txkey, "encrypted TX off" if a.txkey == 0 else "encrypted TX on"))
            if a.show:
                for k in range(1, 16):
                    kf, cf, kr, cr, st = r.check(k)
                    print("  slot %2d  flash %-9s %s  ram %-9s %s  id %s" % (k, KINDS.get(kf, "?"), "%04x" % cf if kf else "----", KINDS.get(kr, "?"), "%04x" % cr if kr else "----", STYLE_NAMES.get(st, "?").split()[0]))
        except RuntimeError as e:
            print("ERROR:", e); status = 1
        finally:
            try: r.xfer(bytes([CMD, SUB_CLOSE]), want=1, timeout=0.5)
            except Exception: pass
    sys.exit(status)


if __name__ == "__main__":
    main()
