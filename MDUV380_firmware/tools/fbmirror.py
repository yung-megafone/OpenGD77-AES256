#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Screenshots of the radio's display over USB, and key presses to reach the screen you want.

Needs firmware built with ENABLE_KEY_INJECTION (the dev-* profiles). A release build refuses
the display read.

  fbmirror.py shot screen.png [--scale 4] [--bgr]   save what the display shows now
  fbmirror.py key MENU [--long]                     press a key (names: see KEYS)
  fbmirror.py key DOWN DOWN GREEN                   several in a row

The framebuffer is 160x128 RGB565, stored byte-swapped (big-endian) for the panel. It is read
with the CPS read command on area 6, without opening a CPS session, so the radio keeps its
normal screen.
"""
import argparse
import sys
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:                     # find_port/read_fb need pyserial; fb_to_rgb does not
    serial = list_ports = None

VID, PID = 0x1FC9, 0x0094
WIDTH, HEIGHT = 160, 128
FB_BYTES = WIDTH * HEIGHT * 2
AREA_DISPLAY = 6
CHUNK = 1024

KEYS = {"UP": 1, "DOWN": 2, "LEFT": 3, "RIGHT": 4, "VFO_MR": 5, "A_B": 6,
        "ROT_DOWN": 7, "ROT_UP": 8, "SIDE_UP": 9, "SIDE_DOWN": 10,
        "GREEN": 13, "MENU": 13, "RED": 27, "BACK": 27, "ORANGE": 28,
        "STAR": ord("*"), "HASH": ord("#")}
KEYS.update({str(d): ord(str(d)) for d in range(10)})
FLAG_LONG = 0x01


def find_port():
    if list_ports is None:
        return None
    for p in list_ports.comports():
        if p.vid == VID and p.pid == PID:
            return p.device
    return None


def _read_exact(ser, n):
    buf = b""
    while len(buf) < n:
        got = ser.read(n - len(buf))
        if not got:
            raise IOError("radio stopped answering (%d of %d bytes)" % (len(buf), n))
        buf += got
    return buf


def read_fb(ser):
    """The raw framebuffer: FB_BYTES bytes, big-endian RGB565."""
    ser.reset_input_buffer()
    out = bytearray()
    for addr in range(0, FB_BYTES, CHUNK):
        n = min(CHUNK, FB_BYTES - addr)
        ser.write(bytes([ord("R"), AREA_DISPLAY]) + addr.to_bytes(4, "big") + n.to_bytes(2, "big"))
        head = _read_exact(ser, 1)
        if head != b"R":
            raise IOError("display read refused: is this a build with ENABLE_KEY_INJECTION?")
        size = int.from_bytes(_read_exact(ser, 2), "big")
        out += _read_exact(ser, size)
    return bytes(out)


def fb_to_rgb(fb, bgr=False):
    """Framebuffer -> WIDTH*HEIGHT*3 bytes of RGB888."""
    rgb = bytearray(WIDTH * HEIGHT * 3)
    for i in range(WIDTH * HEIGHT):
        v = (fb[2 * i] << 8) | fb[2 * i + 1]
        r, g, b = (v >> 11) & 0x1F, (v >> 5) & 0x3F, v & 0x1F
        if bgr:
            r, b = b, r
        rgb[3 * i:3 * i + 3] = bytes(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)))
    return bytes(rgb)


def save_png(rgb, path, scale=4):
    from PIL import Image
    img = Image.frombytes("RGB", (WIDTH, HEIGHT), rgb)
    if scale > 1:
        img = img.resize((WIDTH * scale, HEIGHT * scale), Image.NEAREST)
    img.save(path)


def press(ser, name, long=False):
    code = KEYS[name.upper()]
    ser.write(bytes([ord("C"), 0x96, code, FLAG_LONG if long else 0]))
    ser.flush()
    ser.read(1)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("shot", help="save the display as a PNG")
    s.add_argument("file")
    s.add_argument("--scale", type=int, default=4)
    s.add_argument("--bgr", action="store_true", help="swap red and blue (if colours come out wrong)")
    k = sub.add_parser("key", help="press keys")
    k.add_argument("keys", nargs="+", metavar="KEY", help=", ".join(sorted(KEYS)))
    k.add_argument("--long", action="store_true")
    k.add_argument("--gap", type=float, default=0.4, help="seconds between presses")
    a = ap.parse_args(argv)
    if serial is None:
        sys.exit("pyserial required: pip install pyserial")
    port = a.port or find_port()
    if not port:
        sys.exit("radio not found (USB 1fc9:0094). Pass --port.")
    with serial.Serial(port, 115200, timeout=2.0) as ser:
        if a.cmd == "shot":
            save_png(fb_to_rgb(read_fb(ser), a.bgr), a.file, a.scale)
            print("saved", a.file)
        else:
            for name in a.keys:
                if name.upper() not in KEYS:
                    sys.exit("unknown key %r; known: %s" % (name, ", ".join(sorted(KEYS))))
                press(ser, name, a.long)
                time.sleep(a.gap)
    return 0


if __name__ == "__main__":
    sys.exit(main())
