# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""core/keys.py: the key store service, against the simulated radio."""
import pytest

from opentyt_cps.core import keys

AES = "3c" * 32


def test_read_store_empty_radio(service):
    s = service.read_store()
    assert s.info.state == keys.STATE_EMPTY and s.info.used == 0 and s.info.tx == 0
    assert len(s.records) == 64 and all(r.kind == keys.KIND_EMPTY for r in s.records)


def test_write_verifies_and_uses_defaults(service, radio):
    res = service.write(2, keys.KIND_AES, AES)
    assert res.ok
    r = radio.records[2]
    assert (r.kind, r.key, r.key_id, r.name) == (keys.KIND_AES, bytes.fromhex(AES), 0xF2, "2")
    assert radio.ram[2] == (keys.KIND_AES, bytes.fromhex(AES))


def test_write_every_kind_with_id_and_name(service, radio):
    for rec, kind, key in ((10, keys.KIND_AES, AES), (40, keys.KIND_EP, "a1b2c3d4e5"),
                           (41, keys.KIND_TYT_EP, "00" * 15 + "01"), (64, keys.KIND_TYT_BP, "1234")):
        assert service.write(rec, kind, key, key_id=200 if kind != keys.KIND_TYT_BP else None, name="N%d" % rec).ok
        assert radio.records[rec].kind == kind and radio.records[rec].name == "N%d" % rec
    assert radio.records[40].key_id == 200


def test_keep_key_edit(service, radio):
    radio.store(5, keys.KIND_AES, bytes.fromhex(AES), key_id=0xF5, name="Old")
    assert service.write(5, keys.KIND_AES, None, key_id=9, name="New").ok
    r = radio.records[5]
    assert (r.key, r.key_id, r.name) == (bytes.fromhex(AES), 9, "New")
    with pytest.raises(keys.KeyToolError, match="no key of that kind to keep"):
        service.write(5, keys.KIND_EP, None, key_id=1)


def test_key_bytes_never_reach_the_log(service, radio, logged):
    service.write(3, keys.KIND_AES, AES)
    service.reveal(3)
    text = " ".join(t for _, t in logged).lower()
    assert "3c 3c" not in text and AES not in text.replace(" ", "")
    assert "<64 hex chars hidden>" in text and "key bytes hidden" in text


def test_bad_input_rejected_before_any_command(service, radio):
    for args, msg in (((65, keys.KIND_AES, AES), "1..64"), ((1, keys.KIND_AES, "abc"), "not valid hex"),
                      ((1, keys.KIND_TYT_BP, "0000"), "scrambles nothing")):
        with pytest.raises(keys.KeyFormatError, match=msg):
            service.write(*args)
    with pytest.raises(keys.KeyFormatError, match="0..255"):
        service.write(1, keys.KIND_AES, AES, key_id=300)
    with pytest.raises(keys.KeyFormatError, match="at most 11"):
        service.write(1, keys.KIND_AES, AES, name="x" * 12)
    assert radio.commands == []


def test_failed_write_and_mismatch(service, radio):
    radio.behaviour = "refuse"
    with pytest.raises(keys.KeyToolError, match="flash write failed"):
        service.write(2, keys.KIND_AES, AES)
    assert not radio.records
    radio.behaviour = "wrongbytes"
    res = service.write(2, keys.KIND_AES, AES)
    assert not res.ok and any("MISMATCH" in line for line in res.lines())


def test_old_firmware(service, radio):
    radio.behaviour = "old"
    with pytest.raises(keys.KeyToolError, match="predates the key store"):
        service.read_store()
    with pytest.raises(keys.KeyToolError, match="predates the key store"):
        service.write(2, keys.KIND_AES, AES)


def test_verify_by_check_value(service, radio):
    radio.store(7, keys.KIND_AES, bytes.fromhex(AES))
    assert service.verify(7, AES, keys.KIND_AES).ok
    res = service.verify(7, "00" * 32, keys.KIND_AES)
    assert not res.ok and "MISMATCH" in res.lines[0]
    assert not any(p[1:2] == b"\xc3" for p in radio.commands)        # never reads the key


def test_tx_delete_and_wipe(service, radio):
    radio.store(9, keys.KIND_EP, b"\1\2\3\4\5")
    assert service.set_tx_key(9).tx == 9 and radio.tx_key == 9
    with pytest.raises(keys.KeyToolError, match="holds a key"):
        service.set_tx_key(10)
    assert service.delete(9).ok and 9 not in radio.records and radio.tx_key == 0
    radio.store(1, keys.KIND_AES, bytes(32))
    assert service.wipe().used == 0 and not radio.records


def test_reveal(service, radio):
    radio.store(4, keys.KIND_TYT_BP, b"\x12\x34")
    assert service.reveal(4) == (keys.KIND_TYT_BP, b"\x12\x34")
    radio.can_read = False
    with pytest.raises(keys.KeyToolError, match="DMR_KEY_VIEW"):
        service.reveal(4)


def test_session_always_closes(service, radio):
    radio.behaviour = "old"
    with pytest.raises(keys.KeyToolError):
        service.read_store()
    assert radio.commands[-1] == bytes([0x43, 5])


def test_generate_key_per_kind():
    for kind, n in keys.KEY_HEX_LEN.items():
        k = keys.generate_key(kind)
        assert len(k) == n and keys.key_error(k, kind) is None
