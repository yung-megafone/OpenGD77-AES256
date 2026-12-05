# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""tools/stock_key_table.py: the stock TYT key table layout (read from old backups and stock radios), against the
firmware's own definitions. The radio itself now keeps its keys in the OpenTYT key store."""
import pytest

from opentyt_cps.core import paths

pytest.importorskip("cryptography")
skt = paths.stock_key_table()


def test_constants_come_from_the_firmware():
    a, b, blank = skt.wrap_constants()
    assert len(a) == len(b) == len(blank) == 32 and a != b
    src = open(skt.HOOK_C).read()
    assert "#define STOCK_KEY_TABLE_BASE   0xD9F9Cu" in src and "#define STOCK_KEY_ENTRY_LEN    0x64" in src
    assert "#define STOCK_KEY_TX_OFF       70" in src and "#define STOCK_KEY_TX_FLAG      0xA5" in src
    assert "#define STOCK_KEY_STYLE_OFF    68" in src and "#define STOCK_KEY_KEY_OFF      36" in src
    assert "#define STOCK_KEY_TYPE_EP_RC4  0x21" in src


def test_wrap_unwrap_round_trip():
    c = skt.wrap_constants()
    key = bytes(range(32))
    w = skt.wrap(key, c)
    assert w != key and skt.unwrap(w, c) == key


def test_entries_parse_like_the_firmware():
    c = skt.wrap_constants()
    aes = skt.parse_entry(2, skt.build_entry(1, b"\x11" * 32, 2, True, c), c)
    assert (aes.kind, aes.key, aes.style, aes.tx) == (1, b"\x11" * 32, 2, True)
    ep = skt.parse_entry(3, skt.build_entry(2, bytes.fromhex("a1b2c3d4e5"), 0, False, c), c)
    assert (ep.kind, ep.key) == (2, bytes.fromhex("a1b2c3d4e5"))
    erased = skt.parse_entry(4, b"\xff" * skt.ENTRY_LEN, c)
    assert erased.kind == 0
    blank = skt.parse_entry(5, skt.build_entry(1, c[2], 0, False, c), c)       # the stock "unset" key
    assert blank.kind == 0
