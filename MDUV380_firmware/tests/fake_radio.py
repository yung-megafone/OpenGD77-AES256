# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""A simulated OpenGD77-AES radio on the CPS serial protocol, for tests and the GUI's "Simulated radio" mode.

It answers the key commands the way the firmware's cpsHandleCommand does (usb_com.c): 0x80/0x87/0x8F store a key
and echo 'C' (or '-' when nothing was stored), 0x8E sets a slot's key-ID style, 0x81 selects the TX key,
0x8D returns [C, 0, 7, kindFlash, chkFlash(2), kindRam, chkRam(2), style] with the check being 16 bits of
CRC-32 over the key bytes. 'R' area 1 reads SPI flash, where the key table is laid out as the firmware stores
it (tools/stock_key_table.py; needs the cryptography package). `behaviour` picks a failure to reproduce:

  ok          a healthy radio
  refuse      every write is refused ('-'): nothing is stored
  wrongbytes  writes are acknowledged but a different key is stored (the field failure the verify step catches)
  nocheck     a firmware without command 0x8D (no key-check reply)
  silent      the radio never answers

    radio = FakeRadio()
    serial_module = radio.serial_module()       # a stand-in for `import serial`, for aes_key_tool.session()
"""
import os
import sys
import threading
import time
import types
import zlib

CMD = 0x43
SLOT_MIN, SLOT_MAX = 1, 15
BEHAVIOURS = ("ok", "refuse", "wrongbytes", "nocheck", "silent")
PORT_NAME = "SIM:radio"


class FakeRadio:
    def __init__(self, behaviour="ok", latency=0.0):
        self.behaviour = behaviour
        self.latency = latency          # seconds per reply, to make a simulated GUI feel like hardware
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.flash, self.ram, self.style = {}, {}, {}
            self.tx_key = 0
            self.commands = []          # every payload received, for tests

    @staticmethod
    def _chk(entry):
        return (0, 0) if entry is None else (entry[0], zlib.crc32(entry[1]) & 0xFFFF)

    def handle(self, p):
        """One command payload -> the reply bytes."""
        with self.lock:
            self.commands.append(bytes(p))
            mode = self.behaviour
            if mode == "silent":
                return b""
            if p[:1] == b"R" and len(p) >= 8:
                return self._read(p[1], int.from_bytes(p[2:6], "big"), int.from_bytes(p[6:8], "big"))
            if len(p) < 2 or p[0] != CMD:
                return b""
            sub = p[1]
            if sub in (0x80, 0x87, 0x8F):
                n, kind = {0x80: (32, 1), 0x87: (5, 2), 0x8F: (16, 3)}[sub]
                kid, key = p[2], bytes(p[3:3 + n])
                if mode == "refuse" or not SLOT_MIN <= kid <= SLOT_MAX:
                    return b"-"
                stored = bytes([key[0] ^ 0xFF]) + key[1:] if mode == "wrongbytes" else key
                self.flash[kid] = self.ram[kid] = (kind, stored)
                return bytes([CMD])     # firmware echoes the command byte 'C' on success
            if sub == 0x8E:
                if mode == "refuse" or not SLOT_MIN <= p[2] <= SLOT_MAX or p[3] > 2:
                    return b"-"
                self.style[p[2]] = p[3]
                return bytes([CMD])
            if sub == 0x81:
                if mode == "refuse" or p[2] > SLOT_MAX:
                    return b"-"
                self.tx_key = p[2]
                return bytes([CMD])
            if sub == 0x8D:
                if mode == "nocheck":
                    return b""
                kf, cf = self._chk(self.flash.get(p[2]))
                kr, cr = self._chk(self.ram.get(p[2]))
                return bytes([CMD, 0, 7, kf, cf >> 8, cf & 255, kr, cr >> 8, cr & 255, self.style.get(p[2], 0)])
            if sub in (0, 5):
                return b"-"
            return b"-"

    def _read(self, area, addr, n):
        """CPS 'R': area 1 is SPI flash. Unwritten flash reads 0xFF; the key table holds what was stored."""
        if area != 1 or not 0 < n <= 1533:
            return b"-"
        skt = _stock_key_table()
        consts = skt.wrap_constants()
        data = bytearray(b"\xff" * n)
        for slot in range(SLOT_MIN, SLOT_MAX + 1):
            base = skt.entry_addr(slot)
            if base + skt.ENTRY_LEN <= addr or base >= addr + n:
                continue
            kind, key = self.flash.get(slot, (0, b""))
            entry = skt.build_entry(kind, key, self.style.get(slot, 0), self.tx_key == slot, consts)
            for i, b in enumerate(entry):
                if addr <= base + i < addr + n:
                    data[base + i - addr] = b
        return b"R" + n.to_bytes(2, "big") + bytes(data)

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

        port = types.SimpleNamespace(device=PORT_NAME, vid=0x1FC9, pid=0x0094, description="Simulated OpenGD77 radio")
        lp = types.ModuleType("serial.tools.list_ports")
        lp.comports = lambda: [port]
        tools = types.ModuleType("serial.tools")
        tools.list_ports = lp
        mod = types.ModuleType("serial")
        mod.Serial = Serial
        mod.SerialException = OSError
        mod.tools = tools
        return mod


def _stock_key_table():
    tools = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import stock_key_table
    return stock_key_table
