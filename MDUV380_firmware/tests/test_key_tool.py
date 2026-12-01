#!/usr/bin/env python3
"""Run aes_key_tool.py against a simulated radio (a fake `serial` module) in four behaviours: a healthy
radio, a radio that refuses the write ('-'), a radio that acks but stores a different key (the field
failure), and a radio with no 0x8D command. Usage: python3 tests/test_key_tool.py  (from MDUV380_firmware/)"""
import sys, types, zlib, importlib.util, io, contextlib, os

MODE = {"m": "ok"}
STATE = {"flash": {}, "ram": {}, "style": {}}

class Ser:
    def __init__(self, *a, **k): self.out = b""
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def reset_input_buffer(self): self.out = b""
    def flush(self): pass
    def read(self, n): d, self.out = self.out[:n], self.out[n:]; return d
    def write(self, p):
        sub, mode = p[1], MODE["m"]
        if sub in (0x80, 0x87):
            kid, key = p[2], p[3:3 + (32 if sub == 0x80 else 5)]
            kind = 1 if sub == 0x80 else 2
            if mode == "refuse": self.out = b"-"
            else:
                stored = bytes([key[0] ^ 0xFF]) + key[1:] if mode == "wrongbytes" else key
                STATE["flash"][kid] = STATE["ram"][kid] = (kind, stored)
                self.out = bytes([0x43])   # firmware echoes the command byte 'C' on success
        elif sub == 0x8E:
            if mode == "refuse": self.out = b"-"
            else: STATE["style"][p[2]] = p[3]; self.out = bytes([0x43])
        elif sub == 0x8D and mode != "nocheck":
            def chk(e): return (0, 0) if e is None else (e[0], zlib.crc32(e[1]) & 0xFFFF)
            kf, cf = chk(STATE["flash"].get(p[2])); kr, cr = chk(STATE["ram"].get(p[2]))
            self.out = bytes([0x43, 0, 7, kf, cf >> 8, cf & 255, kr, cr >> 8, cr & 255, STATE["style"].get(p[2], 0)])
        elif sub in (0, 5): self.out = b"-"

fake = types.ModuleType("serial"); fake.Serial = Ser
tools = types.ModuleType("serial.tools"); lp = types.ModuleType("serial.tools.list_ports")
lp.comports = lambda: []; tools.list_ports = lp
sys.modules.update({"serial": fake, "serial.tools": tools, "serial.tools.list_ports": lp})
spec = importlib.util.spec_from_file_location("kt", os.path.join(os.path.dirname(__file__), "..", "tools", "aes_key_tool.py"))
kt = importlib.util.module_from_spec(spec); spec.loader.exec_module(kt)

def run(mode, *args):
    MODE["m"] = mode; STATE["flash"].clear(); STATE["ram"].clear(); STATE["style"].clear()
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
print("key tool: %s" % ("all passed" if not fails else "%d FAILED" % fails)); sys.exit(1 if fails else 0)
