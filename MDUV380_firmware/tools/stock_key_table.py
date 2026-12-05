# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The radio's key table in SPI flash, as the firmware stores it (application/source/crypto/dmr_aes_hook.c).

The firmware keeps keys in the stock TYT MD-UV390 key table: 100-byte entries at 0xD9F9C + 100 * slot, each
with a type byte (0x04/0x07 AES-256, 0x21 Enhanced Privacy, 0xE1 TYT EP), the key wrapped by AES-256-ECB under two fixed,
global constants (the same on every radio), a key-ID style mark and a TX flag. The CPS read command ('R',
area 1) reads any SPI flash address, so anyone with the radio and a USB cable can read the table; this module
does it on purpose, for the owner's review:

    read_table(radio)      every slot's kind, key bytes, style and TX flag   (moves key bytes over USB)
    read_global_tx(radio)  the slot whose TX flag is set, from one byte per entry (no key bytes)

`radio` is an aes_key_tool.Radio (anything with xfer(payload, want, timeout)). The wrap constants are read from
dmr_aes_hook.c at run time, so this follows the firmware. Unwrapping needs the `cryptography` package.
"""
import os
import re
from collections import namedtuple

TABLE_BASE = 0xD9F9C
ENTRY_LEN = 0x64
TYPE_OFF, KEY_OFF, STYLE_OFF, TX_OFF = 0, 36, 68, 70
TYPES_AES, TYPE_EP, TYPE_TYT_EP = (0x04, 0x07), 0x21, 0xE1   # 0x21 and 0xE1 are this fork's values
STYLE_MARK, TX_FLAG = 0x5A, 0xA5
SLOT_MIN, SLOT_MAX = 1, 15
KIND_EMPTY, KIND_AES, KIND_EP, KIND_TYT_EP = 0, 1, 2, 3
EP_LEN, TYT_EP_LEN = 5, 16

CPS_READ, AREA_FLASH = ord("R"), 1
MAX_READ = 512 * 3 - 3          # usb_com.c: a read reply carries at most COM_REQUESTBUFFER_SIZE - 3 bytes

HOOK_C = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "application", "source", "crypto",
                      "dmr_aes_hook.c")

StoredKey = namedtuple("StoredKey", "slot kind key style tx")
StoredKey.__doc__ = "One table entry: kind (0 empty, 1 AES-256, 2 EP, 3 TYT EP), key bytes (32, 5, 16 or b''), style 0..2, tx flag."


class TableError(RuntimeError):
    pass


def entry_addr(slot):
    return TABLE_BASE + ENTRY_LEN * slot


def wrap_constants(path=HOOK_C):
    """(keyA, keyB, blank) as the firmware defines s_stockKeyA, s_stockKeyB and s_stockBlankKey."""
    try:
        src = open(path, encoding="utf-8").read()
    except OSError as e:
        raise TableError("cannot read the firmware's key-table constants (%s): %s" % (path, e))

    def arr(name):
        m = re.search(r"\b%s\s*\[\s*32\s*\]\s*=\s*\{([^}]*)\}" % name, src)
        if not m:
            raise TableError("%s not found in %s (has the firmware changed?)" % (name, path))
        b = bytes(int(x, 0) for x in re.findall(r"0x[0-9A-Fa-f]+|\d+", m.group(1)))
        if len(b) != 32:
            raise TableError("%s in %s is %d bytes, not 32" % (name, path, len(b)))
        return b

    return arr("s_stockKeyA"), arr("s_stockKeyB"), arr("s_stockBlankKey")


def _ecb(key):
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        raise TableError("reading keys back needs the cryptography package: pip install cryptography")
    return Cipher(algorithms.AES(key), modes.ECB())


def unwrap(wrapped32, consts):
    """Inverse of the firmware's stockWrapKey: ECB-decrypt the halves under keyA/keyB, then reverse."""
    a, b, _ = consts
    lo = _ecb(a).decryptor().update(bytes(wrapped32[:16]))
    hi = _ecb(b).decryptor().update(bytes(wrapped32[16:32]))
    return (lo + hi)[::-1]


def wrap(key32, consts):
    """The firmware's stockWrapKey: reverse, then ECB-encrypt the halves under keyA/keyB."""
    a, b, _ = consts
    r = bytes(key32)[::-1]
    return _ecb(a).encryptor().update(r[:16]) + _ecb(b).encryptor().update(r[16:])


def parse_entry(slot, e, consts):
    """One 100-byte entry -> StoredKey, by the rules of the firmware's stockKeyRead."""
    tx = e[TX_OFF] == TX_FLAG
    style = e[STYLE_OFF + 1] if (e[STYLE_OFF] == STYLE_MARK and e[STYLE_OFF + 1] <= 2) else 0
    t = e[TYPE_OFF]
    kind = KIND_AES if t in TYPES_AES else KIND_EP if t == TYPE_EP else KIND_TYT_EP if t == TYPE_TYT_EP else KIND_EMPTY
    if kind == KIND_EMPTY:
        return StoredKey(slot, KIND_EMPTY, b"", style, tx)
    key32 = unwrap(e[KEY_OFF:KEY_OFF + 32], consts)
    if key32 == bytes(32) or key32 == consts[2]:
        return StoredKey(slot, KIND_EMPTY, b"", style, tx)
    return StoredKey(slot, kind, key32 if kind == KIND_AES else key32[:EP_LEN] if kind == KIND_EP else key32[:TYT_EP_LEN],
                     style, tx)


def build_entry(kind, key, style, tx, consts):
    """A 100-byte entry as the firmware writes it (for the simulated radio)."""
    e = bytearray(b"\xff" * ENTRY_LEN)
    if kind in (KIND_AES, KIND_EP, KIND_TYT_EP):
        e[TYPE_OFF:TYPE_OFF + 4] = bytes([{KIND_AES: TYPES_AES[0], KIND_EP: TYPE_EP, KIND_TYT_EP: TYPE_TYT_EP}[kind], 0, 0, 0])
        e[4:36] = bytes(32)
        e[KEY_OFF:KEY_OFF + 32] = wrap(bytes(key).ljust(32, b"\0"), consts)
        e[STYLE_OFF:ENTRY_LEN] = bytes(ENTRY_LEN - STYLE_OFF)
    if style:
        e[STYLE_OFF], e[STYLE_OFF + 1] = STYLE_MARK, style
    if tx:
        e[TX_OFF] = TX_FLAG
    return bytes(e)


def read_flash(radio, addr, n):
    """CPS 'R' area 1: n bytes of SPI flash at addr."""
    if not 0 < n <= MAX_READ:
        raise TableError("a flash read is 1..%d bytes" % MAX_READ)
    r = radio.xfer(bytes([CPS_READ, AREA_FLASH]) + addr.to_bytes(4, "big") + n.to_bytes(2, "big"), want=n + 3)
    if len(r) < 3 or r[0] != CPS_READ:
        raise TableError("the radio did not return flash 0x%X (reply %s)" % (addr, r[:3].hex() or "nothing"))
    got = (r[1] << 8) | r[2]
    data = r[3:3 + got]
    if got != n or len(data) != n:
        raise TableError("the radio returned %d of %d bytes of flash 0x%X" % (len(data), n, addr))
    return data


def read_table(radio, consts=None):
    """-> [StoredKey] for slots 1..15. This moves every key over USB (wrapped, which hides nothing)."""
    consts = consts or wrap_constants()
    n = ENTRY_LEN * (SLOT_MAX - SLOT_MIN + 1)
    data = read_flash(radio, entry_addr(SLOT_MIN), n)
    return [parse_entry(s, data[(s - SLOT_MIN) * ENTRY_LEN:(s - SLOT_MIN + 1) * ENTRY_LEN], consts)
            for s in range(SLOT_MIN, SLOT_MAX + 1)]


def read_global_tx(radio):
    """The slot whose TX flag is set (0 = none), reading one byte per entry: no key bytes cross USB."""
    for s in range(SLOT_MIN, SLOT_MAX + 1):
        if read_flash(radio, entry_addr(s) + TX_OFF, 1)[0] == TX_FLAG:
            return s
    return 0
