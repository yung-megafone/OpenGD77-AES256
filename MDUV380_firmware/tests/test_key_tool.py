#!/usr/bin/env python3
"""Run aes_key_tool.py against a simulated radio (tests/fake_radio.py, standing in for `serial`) in four
behaviours: a healthy radio, a radio that refuses the write ('-'), a radio that acks but stores a different
key (the field failure), and a radio with no 0x8D command. Usage: python3 tests/test_key_tool.py  (from MDUV380_firmware/)"""
import sys, importlib.util, io, contextlib, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_radio import FakeRadio

RADIO = FakeRadio()
fake = RADIO.serial_module()
sys.modules.update({"serial": fake, "serial.tools": fake.tools, "serial.tools.list_ports": fake.tools.list_ports})
spec = importlib.util.spec_from_file_location("kt", os.path.join(os.path.dirname(__file__), "..", "tools", "aes_key_tool.py"))
kt = importlib.util.module_from_spec(spec); spec.loader.exec_module(kt)

def run(mode, *args):
    RADIO.behaviour = mode; RADIO.reset()
    sys.argv = ["aes_key_tool.py", "--port", "X"] + list(args)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try: kt.main(); code = 0
        except SystemExit as e: code = e.code if isinstance(e.code, int) else 1
    return code, buf.getvalue()

fails = 0
def expect(name, cond, out):
    global fails
    if not cond: fails += 1; print("FAIL:", name, "\n", out)

c, o = run("ok", "--key", "11" * 32, "--keyid", "2");              expect("healthy AES -> exit 0, VERIFIED", c == 0 and "VERIFIED" in o, o)
c, o = run("ok", "--ep-key", "A1B2C3D4E5", "--keyid", "3");        expect("healthy EP -> exit 0, VERIFIED", c == 0 and "VERIFIED" in o, o)
c, o = run("refuse", "--key", "11" * 32);                          expect("refused write -> exit 1, says nothing stored", c == 1 and "nothing was stored" in o and "VERIFIED" not in o, o)
c, o = run("wrongbytes", "--key", "11" * 32);                      expect("acked but different bytes -> exit 1, MISMATCH", c == 1 and "MISMATCH" in o and "VERIFIED" not in o, o)
c, o = run("nocheck", "--key", "11" * 32);                         expect("old firmware -> exit 1, explains 0x8D", c == 1 and "0x8D" in o, o)
c, o = run("ok", "--key", "11" * 32, "--keyid", "2", "--style", "plain"); expect("AES + style plain verified", c == 0 and "VERIFIED" in o and "plain" in o, o)
c, o = run("ok", "--ep-key", "A1B2C3D4E5", "--keyid", "3", "--style", "tyt"); expect("EP + style tyt verified", c == 0 and "VERIFIED" in o and "tyt" in o, o)
c, o = run("ok", "--keyid", "4", "--style", "tyt");              expect("style-only change ok", c == 0 and "OK" in o and "MISMATCH" not in o, o)
c, o = run("refuse", "--keyid", "4", "--style", "plain");        expect("style change refused -> exit 1", c == 1, o)
c, o = run("ok", "--show");                                        expect("--show lists 15 slots", c == 0 and o.count("slot") == 15, o)
c, o = run("ok", "--tx-key", "3");                                 expect("TX key select ok", c == 0 and "TX key set to 3" in o and RADIO.tx_key == 3, o)
c, o = run("refuse", "--tx-key", "3");                             expect("TX key refused -> exit 1", c == 1 and "refused the TX key" in o, o)
c, o = run("ok", "--tyt-ep-key", "00112233445566778899AABBCCDDEEFF", "--keyid", "6"); expect("healthy TYT EP -> exit 0, VERIFIED", c == 0 and "VERIFIED" in o and "TYT EP" in o and RADIO.flash[6][0] == 3, o)
c, o = run("refuse", "--tyt-ep-key", "11" * 16);                   expect("TYT EP refused -> exit 1", c == 1 and "nothing was stored" in o, o)
c, o = run("wrongbytes", "--tyt-ep-key", "11" * 16);               expect("TYT EP wrong bytes -> MISMATCH", c == 1 and "MISMATCH" in o, o)
RADIO.behaviour = "ok"; RADIO.reset(); RADIO.handle(bytes([0x43, 0x8F, 9]) + bytes(16))
sys.argv = ["aes_key_tool.py", "--port", "X", "--show"]; buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    try: kt.main()
    except SystemExit: pass
expect("--show names a TYT EP slot", "slot  9  flash TYT EP" in buf.getvalue(), buf.getvalue())
try: kt.parse_key("11" * 15, kt.KIND_TYT_EP); bad = None
except kt.KeyFormatError as e: bad = str(e)
expect("TYT EP length message", bad == "--tyt-ep-key must be 32 hex chars (16 bytes), got 15 bytes", bad)
print("key tool: %s" % ("all passed" if not fails else "%d FAILED" % fails)); sys.exit(1 if fails else 0)
