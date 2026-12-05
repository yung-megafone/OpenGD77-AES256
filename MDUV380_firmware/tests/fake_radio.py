# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""A simulated OpenTYT radio on the CPS serial protocol, for tests and the GUI's "Simulated radio" mode.

It answers the key store commands the way the firmware does (crypto/ks_cps.c, usb_com.c):

  0xC0 INFO     -> C0 ver state records tx used nameLen canRead
  0xC1 LIST     -> C1 n, n x [rec kind keyId flags len name[11] check(2)]
  0xC2 PUT      -> C2 status index   (every entry checked first; all or nothing)
  0xC3 READKEY  -> C3 kind len key[32]
  0xC4 WIPE     -> C4 status
  0x8D check    -> C 0 7 kindFlash chkFlash(2) kindRam chkRam(2) style

with the check being 16 bits of CRC-32 over the key bytes. `behaviour` picks a failure to reproduce:

  ok          a healthy radio
  refuse      every write fails in flash (PUT status 8): nothing is stored
  wrongbytes  writes are acknowledged but a different key is stored (the field failure the verify step catches)
  old         a firmware without the key store commands (no reply to 0xC0..0xC4)
  silent      the radio never answers

    radio = FakeRadio()
    serial_module = radio.serial_module()       # a stand-in for `import serial`, for aes_key_tool.session()
"""
import threading
import time
import types
import zlib

CMD = 0x43
REC_MIN, REC_MAX = 1, 64
KEY_LEN = {1: 32, 2: 5, 3: 16, 4: 2}
PUT_MAX, ENTRY_LEN = 40, 48
BEHAVIOURS = ("ok", "refuse", "wrongbytes", "old", "silent")
PORT_NAME = "SIM:radio"


class Rec:
    __slots__ = ("kind", "key_id", "name", "key")

    def __init__(self, kind, key_id, name, key):
        self.kind, self.key_id, self.name, self.key = kind, key_id, name, key


class FakeRadio:
    def __init__(self, behaviour="ok", latency=0.0, can_read=True):
        self.behaviour = behaviour
        self.latency = latency          # seconds per reply, to make a simulated GUI feel like hardware
        self.can_read = can_read        # a build with DMR_KEY_VIEW (answers READKEY)
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.records = {}           # rec -> Rec (flash)
            self.ram = {}               # rec -> (kind, key): what the radio uses now
            self.tx_key = 0
            self.state = 1              # KS_INIT_EMPTY
            self.commands = []          # every payload received, for tests

    # ---- helpers for tests -------------------------------------------------------------------------------
    def store(self, rec, kind, key, key_id=None, name=None):
        """Put a record straight into the simulated store (as if written earlier)."""
        with self.lock:
            self.records[rec] = Rec(kind, rec if key_id is None else key_id, str(rec) if name is None else name, bytes(key))
            self.ram[rec] = (kind, bytes(key))
            self.state = 0

    # ---- the protocol ------------------------------------------------------------------------------------
    def handle(self, p):
        """One command payload -> the reply bytes."""
        with self.lock:
            self.commands.append(bytes(p))
            mode = self.behaviour
            if mode == "silent":
                return b""
            if len(p) < 2 or p[0] != CMD:
                return b"-"
            sub = p[1]
            if 0xC0 <= sub <= 0xC4:
                if mode == "old":
                    return b""
                return {0xC0: self._info, 0xC1: self._list, 0xC2: self._put, 0xC3: self._read_key,
                        0xC4: self._wipe}[sub](p, mode)
            if sub == 0x8D:
                return self._check(p[2] if len(p) > 2 else 0)
            return b"-"

    def _info(self, p, mode):
        used = sum(1 for r in self.records.values() if r.kind)
        return bytes([0xC0, 1, self.state, REC_MAX, self.tx_key, used, 11, 1 if self.can_read else 0])

    def _list(self, p, mode):
        first, count = max(p[2], 1), p[3]
        out = bytearray()
        n = 0
        rec = first
        while rec <= REC_MAX and n < count:
            r = self.records.get(rec)
            if r and r.kind:
                out += bytes([rec, r.kind, r.key_id, 0, len(r.key)]) + r.name.encode()[:11].ljust(11, b"\0")
                c = zlib.crc32(r.key) & 0xFFFF
                out += bytes([c >> 8, c & 255])
            else:
                out += bytes([rec]) + bytes(17)
            rec += 1
            n += 1
        return bytes([0xC1, n]) + bytes(out)

    def _put(self, p, mode):
        n, tx = p[2], p[3]
        entries = [p[4 + ENTRY_LEN * i: 4 + ENTRY_LEN * (i + 1)] for i in range(n)]
        if n > PUT_MAX or (n == 0 and tx == 0xFF) or any(len(e) < ENTRY_LEN for e in entries):
            return bytes([0xC2, 1, 0xFF])
        seen = set()
        for i, e in enumerate(entries):
            rec, kind, ln = e[0], e[1], e[4]
            if not REC_MIN <= rec <= REC_MAX or rec in seen:
                return bytes([0xC2, 2, i])
            seen.add(rec)
            if kind == 0:
                continue
            if kind not in KEY_LEN:
                return bytes([0xC2, 3, i])
            if ln == 0:
                cur = self.records.get(rec)
                if not cur or cur.kind != kind:
                    return bytes([0xC2, 5, i])
                continue
            if ln != KEY_LEN[kind]:
                return bytes([0xC2, 4, i])
            if kind == 4 and e[16:18] == b"\0\0":
                return bytes([0xC2, 6, i])
        by_rec = {e[0]: e for e in entries}
        if tx != 0xFF:
            if tx > REC_MAX:
                return bytes([0xC2, 7, 0xFF])
            if tx:
                e = by_rec.get(tx)
                if (e[1] == 0) if e is not None else not (self.records.get(tx) and self.records[tx].kind):
                    return bytes([0xC2, 7, 0xFF])
        if mode == "refuse":
            return bytes([0xC2, 8, 0xFF])
        for rec, e in by_rec.items():
            kind, ln = e[1], e[4]
            if kind == 0:
                self.records.pop(rec, None)
                self.ram.pop(rec, None)
                if tx == 0xFF and self.tx_key == rec:
                    tx = 0
                continue
            name = bytes(e[5:16]).split(b"\0", 1)[0].decode("ascii", "replace")
            key = bytes(e[16:16 + ln]) if ln else self.records[rec].key
            if ln and mode == "wrongbytes":
                key = bytes([key[0] ^ 0xFF]) + key[1:]
            self.records[rec] = Rec(kind, e[2], name, key)
            self.ram[rec] = (kind, key)
        if tx != 0xFF:
            self.tx_key = tx
        self.state = 0
        return bytes([0xC2, 0, 0xFF])

    def _read_key(self, p, mode):
        if not self.can_read:
            return b"-"
        r = self.records.get(p[2])
        if not r or not r.kind:
            return bytes([0xC3, 0, 0]) + bytes(32)
        return bytes([0xC3, r.kind, len(r.key)]) + r.key.ljust(32, b"\0")

    def _wipe(self, p, mode):
        if bytes(p[2:6]) != b"WIPE":
            return bytes([0xC4, 1])
        if mode == "refuse":
            return bytes([0xC4, 8])
        self.records.clear()
        self.ram.clear()
        self.tx_key = 0
        self.state = 1
        return bytes([0xC4, 0])

    def _check(self, rec):
        r = self.records.get(rec)
        kf, cf = (r.kind, zlib.crc32(r.key) & 0xFFFF) if r and r.kind else (0, 0)
        ram = self.ram.get(rec)
        kr, cr = (ram[0], zlib.crc32(ram[1]) & 0xFFFF) if ram else (0, 0)
        return bytes([CMD, 0, 7, kf, cf >> 8, cf & 255, kr, cr >> 8, cr & 255, 0])

    def serial_module(self):
        """A module that stands in for pyserial: Serial(...) talks to this radio; comports() lists it."""
        radio = self

        class Serial:
            def __init__(self, *a, **k):
                self.out = b""
                self.is_open = True

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.close()
                return False

            def close(self):
                self.is_open = False

            def reset_input_buffer(self):
                self.out = b""

            def flush(self):
                pass

            def read(self, n):
                d, self.out = self.out[:n], self.out[n:]
                return d

            def write(self, p):
                if radio.latency:
                    time.sleep(radio.latency)
                self.out = radio.handle(p)
                return len(p)

        port = types.SimpleNamespace(device=PORT_NAME, vid=0x1FC9, pid=0x0094, description="Simulated OpenTYT radio")
        lp = types.ModuleType("serial.tools.list_ports")
        lp.comports = lambda: [port]
        tools = types.ModuleType("serial.tools")
        tools.list_ports = lp
        mod = types.ModuleType("serial")
        mod.Serial = Serial
        mod.SerialException = OSError
        mod.tools = tools
        return mod
