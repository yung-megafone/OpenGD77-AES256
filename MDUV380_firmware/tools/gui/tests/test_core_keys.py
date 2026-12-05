# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The key tool as a library, against the simulated radio."""
import zlib

import pytest

from opentyt_cps.core import keys

AES = "11" * 32
EP = "A1B2C3D4E5"


def all_logged(logged):
    return "\n".join(t for _, t in logged)


def test_read_all_empty_radio(service):
    slots = service.read_all()
    assert len(slots) == 15
    assert all(not keys.occupied(c) for c in slots)


def test_write_aes_verifies_flash_and_ram(service, radio):
    res = service.write_key(2, AES, keys.KIND_AES)
    assert res.ok
    assert [r.copy for r in res.rows] == ["flash", "RAM"]
    assert all(r.check == zlib.crc32(bytes.fromhex(AES)) & 0xFFFF for r in res.rows)
    assert radio.flash[2] == (keys.KIND_AES, bytes.fromhex(AES))
    assert keys.occupied(service.read_all()[1])


def test_write_ep_with_style(service, radio):
    res = service.write_key(3, EP, keys.KIND_EP, keys.STYLE_TYT)
    assert res.ok and res.style == keys.STYLE_TYT
    assert any("style: tyt" in line and "OK" in line for line in res.lines())
    assert radio.style[3] == keys.STYLE_TYT


def test_key_bytes_never_reach_the_log(service, logged):
    secret = "a5c3" * 16
    service.write_key(2, secret, keys.KIND_AES, keys.STYLE_PLAIN)
    service.write_key(4, "0f1e2d3c4b", keys.KIND_EP)
    text = all_logged(logged).replace(" ", "").lower()
    assert "a5c3a5c3" not in text
    assert "0f1e2d3c4b" not in text
    assert "<32 key bytes hidden>" in all_logged(logged)
    assert "<64 hex chars hidden>" in all_logged(logged)
    # the check values (not secrets) are shown
    assert "8d" in all_logged(logged)


def test_commands_and_replies_logged(service, logged):
    service.read_all()
    dirs = [d for d, _ in logged]
    assert "cmd" in dirs and ">>" in dirs and "<<" in dirs
    assert any(t.startswith("43 00") for d, t in logged if d == ">>")      # open CPS
    assert any(t.startswith("43 05") for d, t in logged if d == ">>")      # close CPS


def test_refused_write_explains(service, radio):
    radio.behaviour = "refuse"
    with pytest.raises(keys.KeyToolError, match="nothing was stored"):
        service.write_key(1, AES, keys.KIND_AES)


def test_wrong_bytes_is_a_mismatch(service, radio):
    radio.behaviour = "wrongbytes"
    res = service.write_key(1, AES, keys.KIND_AES)
    assert not res.ok
    assert all("MISMATCH" in line for line in res.lines())


def test_old_firmware_without_0x8d(service, radio):
    radio.behaviour = "nocheck"
    with pytest.raises(keys.KeyToolError, match="0x8D"):
        service.write_key(1, AES, keys.KIND_AES)


def test_bad_key_rejected_before_any_command(service, radio):
    with pytest.raises(keys.KeyFormatError, match="64 hex chars"):
        service.write_key(1, "11" * 31, keys.KIND_AES)
    with pytest.raises(keys.KeyFormatError, match="not valid hex"):
        service.write_key(1, "zz" * 5, keys.KIND_EP)
    with pytest.raises(keys.KeyFormatError, match="1..15"):
        service.write_key(16, AES, keys.KIND_AES)
    assert radio.commands == []


def test_key_error_messages():
    assert keys.key_error(AES, keys.KIND_AES) is None
    assert keys.key_error("0x" + EP.lower(), keys.KIND_EP) is None
    assert keys.key_error("a1 b2 c3 d4 e5", keys.KIND_EP) is None
    assert "10 hex chars" in keys.key_error("abcd", keys.KIND_EP)


def test_verify_without_write(service, radio):
    service.write_key(5, AES, keys.KIND_AES)
    n = len(radio.commands)
    assert service.verify(5, AES, keys.KIND_AES).ok
    assert not service.verify(5, "22" * 32, keys.KIND_AES).ok
    c = service.verify(5)
    assert c.kind_flash == keys.KIND_AES
    writes = [p for p in radio.commands[n:] if p[1] in (0x80, 0x87, 0x8E, 0x81)]
    assert writes == []


def test_style_only_and_tx_key(service, radio):
    st, ok = service.set_style(7, keys.STYLE_PLAIN)
    assert ok and st == keys.STYLE_PLAIN
    service.set_tx_key(7)
    assert radio.tx_key == 7
    service.set_tx_key(0)
    assert radio.tx_key == 0


def test_tx_key_refused(service, radio):
    radio.behaviour = "refuse"
    with pytest.raises(keys.KeyToolError, match="refused the TX key"):
        service.set_tx_key(2)


def test_show_line_matches_cli(service):
    service.write_key(1, EP, keys.KIND_EP)
    line = keys.check_lines(1, service.read_all()[0])
    assert line.startswith("  slot  1  flash EP (RC4)")
    assert line.endswith("id auto")


def test_session_always_closes(service, radio):
    radio.behaviour = "refuse"
    with pytest.raises(keys.KeyToolError):
        service.write_key(1, AES, keys.KIND_AES)
    assert radio.commands[-1][:2] == bytes([0x43, 0x05])


def test_generate_key_per_algorithm():
    a, b = keys.generate_key(keys.KIND_AES), keys.generate_key(keys.KIND_AES)
    assert len(a) == 64 and a != b and keys.key_error(a, keys.KIND_AES) is None
    e = keys.generate_key(keys.KIND_EP)
    assert len(e) == 10 and keys.key_error(e, keys.KIND_EP) is None


def test_tyt_ep_key(service, radio, logged):
    key = "0011223344556677" "8899aabbccddeeff"
    res = service.write_key(3, key, keys.KIND_TYT_EP)
    assert res.ok and radio.flash[3] == (keys.KIND_TYT_EP, bytes.fromhex(key))
    assert service.read_all()[2].kind_flash == keys.KIND_TYT_EP
    assert keys.key_error("ab" * 16, keys.KIND_TYT_EP) is None
    assert "32 hex chars" in keys.key_error("ab" * 15, keys.KIND_TYT_EP)
    assert len(keys.generate_key(keys.KIND_TYT_EP)) == 32
    assert any("--tyt-ep-key <32 hex chars hidden>" in t for _, t in logged)
    assert service.reveal(3).key == bytes.fromhex(key)
