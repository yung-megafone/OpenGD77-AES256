# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""tools/stock_key_table.py: the key table in SPI flash, against the firmware's own definitions."""
import pytest

from opentyt_cps.core import keys, paths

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


def test_read_is_logged_without_data(service, radio, logged):
    service.write_key(9, "77" * 32, keys.KIND_AES)
    k = service.reveal(9)
    assert k.key == bytes.fromhex("77" * 32)
    replies = [t for d, t in logged if d == "<<" and "flash data hidden" in t]
    assert replies and all("77 77" not in t for _, t in logged)


def test_global_tx_reads_one_byte_per_slot(service, radio):
    service.set_tx_key(12)
    n = len(radio.commands)
    assert service.read_global_tx() == 12
    reads = [p for p in radio.commands[n:] if p[:1] == b"R"]
    assert reads and all(int.from_bytes(p[6:8], "big") == 1 for p in reads)


def test_old_firmware_refusing_reads(service, radio):
    radio.behaviour = "silent"
    with pytest.raises(skt.TableError):
        service.read_global_tx()
