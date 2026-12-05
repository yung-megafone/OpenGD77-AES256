#!/usr/bin/env python3
"""Run aes_key_tool.py against a simulated radio (tests/fake_radio.py, standing in for `serial`): a healthy radio,
one whose flash writes fail, one that acks but stores a different key, one without the key store commands, and
one that never answers. Usage: python3 tests/test_key_tool.py  (from MDUV380_firmware/)"""
import sys, importlib.util, io, contextlib, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_radio import FakeRadio

RADIO = FakeRadio()
fake = RADIO.serial_module()
sys.modules.update({"serial": fake, "serial.tools": fake.tools, "serial.tools.list_ports": fake.tools.list_ports})
spec = importlib.util.spec_from_file_location("kt", os.path.join(os.path.dirname(__file__), "..", "tools", "aes_key_tool.py"))
kt = importlib.util.module_from_spec(spec); spec.loader.exec_module(kt)
kt.time.sleep = lambda s: None


def run(mode, *args, reset=True):
    RADIO.behaviour = mode
    if reset:
        RADIO.reset()
    sys.argv = ["aes_key_tool.py", "--port", "X"] + list(args)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try: kt.main(); code = 0
        except SystemExit as e: code = e.code if isinstance(e.code, int) else 1
    return code, buf.getvalue()


fails = 0
def expect(name, cond, out=""):
    global fails
    if not cond: fails += 1; print("FAIL:", name, "\n", out)


AES = "11" * 32
c, o = run("ok", "--record", "2", "--key", AES)
expect("AES -> exit 0, VERIFIED", c == 0 and "VERIFIED" in o, o)
expect("AES in record 2 goes out as 0xF2, named 2", RADIO.records[2].key_id == 0xF2 and RADIO.records[2].name == "2", o)
c, o = run("ok", "--record", "40", "--ep-key", "A1B2C3D4E5", "--key-id", "200", "--name", "Fire")
expect("ARC4 in record 40 with ID 200 and a name", c == 0 and "VERIFIED" in o and RADIO.records[40].key_id == 200
       and RADIO.records[40].name == "Fire" and RADIO.records[40].kind == kt.KIND_EP, o)
c, o = run("ok", "--record", "64", "--bp-key", "1234", "--key-id", "0x10")
expect("TYT BP in record 64, key ID in hex", c == 0 and RADIO.records[64].kind == kt.KIND_TYT_BP and RADIO.records[64].key_id == 16, o)
c, o = run("ok", "--record", "6", "--tyt-ep-key", "00112233445566778899AABBCCDDEEFF")
expect("TYT EP -> 0xF6", c == 0 and RADIO.records[6].kind == kt.KIND_TYT_EP and RADIO.records[6].key_id == 0xF6, o)

# keep-key edits
RADIO.reset(); RADIO.store(3, kt.KIND_AES, b"\x22" * 32, key_id=0xF3, name="Ops")
c, o = run("ok", "--record", "3", "--key-id", "9", reset=False)
expect("ID-only change keeps key and name", c == 0 and RADIO.records[3].key_id == 9 and RADIO.records[3].name == "Ops"
       and RADIO.records[3].key == b"\x22" * 32 and "VERIFIED" in o, o)
put = [p for p in RADIO.commands if p[1:2] == b"\xc2"][-1]
expect("ID-only change sends no key bytes", put[4 + 4] == 0 and put[4 + 16:4 + 48] == bytes(32), put.hex())
c, o = run("ok", "--record", "3", "--name", "Fire", reset=False)
expect("rename keeps the ID", c == 0 and RADIO.records[3].name == "Fire" and RADIO.records[3].key_id == 9, o)
c, o = run("ok", "--record", "3", "--key", "33" * 32, reset=False)
expect("new key of the same kind keeps ID and name", c == 0 and RADIO.records[3].key_id == 9 and RADIO.records[3].name == "Fire", o)
c, o = run("ok", "--record", "3", "--ep-key", "0102030405", reset=False)
expect("a kind change takes the new kind's ID", c == 0 and RADIO.records[3].key_id == 3, o)
c, o = run("ok", "--record", "5", "--name", "x")
expect("rename of an empty record refused", c == 1 and "holds no key" in o, o)

# TX key, delete
RADIO.reset(); RADIO.store(3, kt.KIND_AES, b"\x22" * 32)
c, o = run("ok", "--tx-key", "3", reset=False)
expect("TX key select", c == 0 and "TX key set to 3" in o and RADIO.tx_key == 3, o)
c, o = run("ok", "--tx-key", "4", reset=False)
expect("TX key on an empty record refused", c == 1 and "must be a record that holds a key" in o and RADIO.tx_key == 3, o)
c, o = run("ok", "--record", "3", "--delete", reset=False)
expect("delete the TX record: TX off", c == 0 and 3 not in RADIO.records and RADIO.tx_key == 0 and "VERIFIED" in o, o)
c, o = run("ok", "--record", "7", "--key", AES, "--tx-key", "7")
expect("write + TX in one go", c == 0 and RADIO.tx_key == 7, o)

# list, reveal, wipe
RADIO.reset(); RADIO.store(3, kt.KIND_AES, b"\x22" * 32, name="Ops"); RADIO.store(41, kt.KIND_TYT_BP, b"\x12\x34")
c, o = run("ok", "--list", reset=False)
expect("--list shows the used records", c == 0 and o.count("  record ") == 2 and '"Ops"' in o and "TYT BP" in o and "2 of 64" in o, o)
c, o = run("ok", "--reveal", "41", reset=False)
expect("--reveal prints the key", c == 0 and "TYT BP 1234" in o, o)
RADIO.can_read = False
c, o = run("ok", "--reveal", "41", reset=False)
expect("--reveal on a build without DMR_KEY_VIEW", c == 1 and "does not read keys back" in o, o)
RADIO.can_read = True
c, o = run("ok", "--wipe", reset=False)
expect("--wipe needs --yes", c != 0 and RADIO.records, o)
c, o = run("ok", "--wipe", "--yes", reset=False)
expect("--wipe --yes", c == 0 and not RADIO.records, o)

# failures
c, o = run("refuse", "--record", "2", "--key", AES)
expect("failed flash write -> exit 1, nothing changed", c == 1 and "flash write failed" in o and not RADIO.records, o)
c, o = run("wrongbytes", "--record", "2", "--key", AES)
expect("acked but different bytes -> MISMATCH", c == 1 and "MISMATCH" in o and "VERIFIED" not in o, o)
c, o = run("old", "--list")
expect("old firmware -> says to flash", c == 1 and "predates the key store" in o, o)
c, o = run("silent", "--list")
expect("silent radio -> exit 1", c == 1 and "ERROR" in o, o)

# argument checks (no radio needed)
for args, msg in ((["--record", "65", "--key", AES], "--record must be 1..64"),
                  (["--record", "2", "--key-id", "256"], "--key-id must be 0..255"),
                  (["--record", "2", "--name", "twelve chars"], "at most 11"),
                  (["--record", "2", "--bp-key", "0000"], "scrambles nothing"),
                  (["--key", AES], "--record is needed"),
                  (["--record", "2", "--key", AES, "--ep-key", "0102030405"], "one per run"),
                  (["--tx-key", "65"], "0..64")):
    c, o = run("ok", *args)
    expect("refuses %s" % " ".join(args), c != 0, o)

# logs never show key bytes
log = []
RADIO.reset()
with kt.session("X", log=lambda d, t: log.append(t)) as r:
    kt.write_records(r, [kt.Entry(2, kt.KIND_AES, None, None, bytes.fromhex("ab" * 32))])
    r.read_key(2)
expect("log hides key bytes", log and all("ab ab" not in t for t in log) and any("key bytes hidden" in t for t in log), "\n".join(log))

# a batch above one PUT
RADIO.reset()
with kt.session("X") as r:
    res = kt.write_records(r, [kt.Entry(i, kt.KIND_EP, None, None, bytes([i]) * 5) for i in range(1, 65)], tx=64)
expect("64 records in two PUTs, verified", res.ok and len(RADIO.records) == 64 and RADIO.tx_key == 64
       and sum(1 for p in RADIO.commands if p[1:2] == b"\xc2") == 2)

try: kt.parse_key("11" * 15, kt.KIND_TYT_EP); bad = None
except kt.KeyFormatError as e: bad = str(e)
expect("TYT EP length message", bad == "--tyt-ep-key must be 32 hex chars (16 bytes), got 15 bytes", bad)
print("key tool: %s" % ("all passed" if not fails else "%d FAILED" % fails)); sys.exit(1 if fails else 0)
