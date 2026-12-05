#!/usr/bin/env python3
"""tools/codeplug.py against the firmware: addresses parsed from codeplug.c, record layouts checked by decoding
Python-encoded records with the firmware's own C structs (compiled on the host), encodings, image round trips,
backups, and a read from the simulated radio. Usage: python3 tests/test_codeplug.py  (from MDUV380_firmware/)"""
import os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import codeplug as cpl  # noqa: E402
from fake_radio import FakeRadio  # noqa: E402

fails = 0


def expect(name, cond, detail=""):
    global fails
    if not cond:
        fails += 1
        print("FAIL:", name, detail)


# 1) addresses and sizes, from the firmware source
src = open(os.path.join(ROOT, "application/source/functions/codeplug.c")).read()
hdr = open(os.path.join(ROOT, "application/include/functions/codeplug.h")).read()


def c_const(name, text=src):
    m = re.search(r"const int %s\s*=\s*(0x[0-9A-Fa-f]+|\d+)" % name, text) or \
        re.search(r"#define %s\s+(0x[0-9A-Fa-f]+|\d+)" % name, text)
    return int(m.group(1), 0) if m else None


for py, c in (("ADDR_CHANNEL_EEPROM", "CODEPLUG_ADDR_CHANNEL_EEPROM"), ("ADDR_CHANNEL_HEADER_EEPROM", "CODEPLUG_ADDR_CHANNEL_HEADER_EEPROM"),
              ("ADDR_CHANNEL_FLASH", "CODEPLUG_ADDR_CHANNEL_FLASH"), ("ADDR_CHANNEL_HEADER_FLASH", "CODEPLUG_ADDR_CHANNEL_HEADER_FLASH"),
              ("ADDR_CONTACTS", "CODEPLUG_ADDR_CONTACTS"), ("ADDR_RX_GROUP_LEN", "CODEPLUG_ADDR_RX_GROUP_LEN"),
              ("ADDR_RX_GROUP", "CODEPLUG_ADDR_RX_GROUP"), ("ADDR_USER_DMRID", "CODEPLUG_ADDR_USER_DMRID"),
              ("ADDR_USER_CALLSIGN", "CODEPLUG_ADDR_USER_CALLSIGN"), ("ADDR_BOOT_LINE1", "CODEPLUG_ADDR_BOOT_LINE1"),
              ("ADDR_BOOT_LINE2", "CODEPLUG_ADDR_BOOT_LINE2"), ("ADDR_VFO_A_CHANNEL", "CODEPLUG_ADDR_VFO_A_CHANNEL"),
              ("ADDR_EX_ZONE_INUSE", "CODEPLUG_ADDR_EX_ZONE_INUSE_PACKED_DATA"), ("ADDR_EX_ZONE_LIST", "CODEPLUG_ADDR_EX_ZONE_LIST")):
    expect("%s matches %s" % (py, c), getattr(cpl, py) == c_const(c), "py 0x%X c %r" % (getattr(cpl, py), c_const(c)))
for py, c in (("CHANNEL_SIZE", "CODEPLUG_CHANNEL_DATA_STRUCT_SIZE"), ("CONTACT_SIZE", "CODEPLUG_CONTACT_DATA_SIZE"),
              ("RX_GROUP_SIZE", "CODEPLUG_RXGROUP_DATA_STRUCT_SIZE"), ("RX_GROUPS_MAX", "CODEPLUG_RX_GROUPLIST_MAX"),
              ("CHANNELS_MAX", "CODEPLUG_CHANNELS_MAX"), ("CONTACTS_MAX", "CODEPLUG_CONTACTS_MAX"),
              ("ZONES_MAX_80", "CODEPLUG_ZONES_MAX")):
    expect("%s matches %s" % (py, c), getattr(cpl, py) == c_const(c, hdr), "py %d c %r" % (getattr(cpl, py), c_const(c, hdr)))
expect("EEPROM span ends below the calibration data", cpl.EEPROM_SPAN[1] <= 0x10000)
expect("zone list fits the EEPROM span", cpl.ADDR_EX_ZONE_LIST + cpl.ZONES_MAX_80 * 176 <= cpl.EEPROM_SPAN[1])
expect("TG lists fit the flash span", cpl.FLASH_ADDRESS_OFFSET + cpl.ADDR_RX_GROUP + 76 * 80 <= cpl.FLASH_SPAN[1])
expect("spans are whole sectors", all(s % 4096 == 0 and e % 4096 == 0 for s, e in cpl.SPANS))
expect("last channel fits", cpl.Image.channel_addr(1024)[0] + 56 + cpl.FLASH_ADDRESS_OFFSET <= cpl.FLASH_SPAN[1])

# 2) record layouts, through the firmware's own structs
ch = cpl.Channel(1, "Abc", 446_006_250, 441_012_500, digital=True, power=3, tot=4, rx_tone="", tx_tone="",
                 color_code=7, timeslot=2, contact=513, tg_list=9, key=42, bw_25k=True, rx_only=True, squelch=12, aprs=2)
co = cpl.Contact(1, "TG 3100", 3100, 1, 2)
C_PROG = r'''
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#define PLATFORM_MDUV380 1
#include "functions/codeplug.h"
static void hex(const char *h, unsigned char *o, int n) { for (int i = 0; i < n; i++) { unsigned v; sscanf(h + 2 * i, "%2x", &v); o[i] = (unsigned char)v; } }
uint32_t bcd(uint32_t i) { uint32_t r = 0, m = 1; while (i) { r += (i & 15) * m; m *= 10; i >>= 4; } return r; }
int main(int argc, char **argv) {
    CodeplugChannel_t c; CodeplugContact_t k; unsigned char b[64];
    memset(&c, 0, sizeof c); hex(argv[1], b, 56); memcpy(&c, b, 56);
    printf("%.16s %u %u %u %u %u %u %u %u %u %u %u %u %u %u\n", c.name, bcd(c.rxFreq), bcd(c.txFreq), c.chMode,
           c.libreDMR_Power, c.tot, c.txColor, (c.flag2 & 0x40) ? 2 : 1, c.contact, c.rxGroupList, c.encrypt,
           c.flag4, c.sql, c.aprsConfigIndex, c.LibreDMR_flag1);
    memset(&k, 0, sizeof k); hex(argv[2], b, 24); memcpy(&k, b, 24);
    printf("%.16s %u %u %u\n", k.name, bcd(__builtin_bswap32(k.tgNumber)), k.callType, k.reserve1);
    return 0;
}
'''
if shutil.which("gcc"):
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, "t.c"), "w").write(C_PROG)
        exe = os.path.join(d, "t")
        r = subprocess.run(["gcc", "-I" + os.path.join(ROOT, "application/include"), "-o", exe, os.path.join(d, "t.c")],
                           capture_output=True, text=True)
        expect("C struct check compiles", r.returncode == 0, r.stderr)
        if r.returncode == 0:
            out = subprocess.run([exe, ch.encode().hex(), co.encode().hex()], capture_output=True).stdout.decode("latin-1").split("\n")
            f = out[0].replace("\xff", "").split()
            want = ["Abc", "44600625", "44101250", "1", "3", "4", "7", "2", "513", "9", "42", str(0x02 | 0x04), "12", "2", "0"]
            expect("channel fields read back through CodeplugChannel_t", f == want, "%s != %s" % (f, want))
            k = out[1].replace("\xff", "").split()
            expect("contact fields read back through CodeplugContact_t", k[:2] == ["TG", "3100"] and k[2:] == ["3100", "1", str(0xFF & ~1 & ~3 | 2)],
                   str(k))
else:
    print("  (gcc not found: struct check skipped)")

# 3) encodings
expect("BCD round trip", all(cpl.bcd2int(cpl.int2bcd(v)) == v for v in (0, 9, 10, 44600625, 16777215)))
for t in ("", "67.0", "88.5", "254.1", "D023N", "D754I"):
    expect("tone %r round trip" % t, cpl.tone_decode(cpl.tone_encode(t)) == t, cpl.tone_decode(cpl.tone_encode(t)))
for bad in ("D089N", "300", "abc"):
    try:
        cpl.tone_encode(bad); ok = False
    except ValueError:
        ok = True
    expect("tone %r refused" % bad, ok)
expect("CTCSS 88.5 is BCD 0x0885", cpl.tone_encode("88.5") == 0x0885)
expect("DCS D023N is 0x8023", cpl.tone_encode("D023N") == 0x8023)
d = cpl.Channel.decode(5, ch.encode())
expect("channel decode(encode)", (d.name, d.rx_hz, d.tx_hz, d.color_code, d.timeslot, d.contact, d.key, d.bw_25k, d.rx_only)
       == ("Abc", 446_006_250, 441_012_500, 7, 2, 513, 42, True, True))
opt = cpl.Channel.decode(1, cpl.Channel(1, "x", 1, 1, digital=True, optional_dmr_id=3141592).encode())
expect("optional DMR ID shares the key bytes", opt.optional_dmr_id == 3141592 and opt.key_text == "(own DMR ID)")
expect("contact TS override round trip", [cpl.Contact.decode(1, cpl.Contact(1, "a", 1, 0, ts).encode()).ts_override
                                          for ts in (0, 1, 2)] == [0, 1, 2])

# 4) image: channel addressing across banks, round trip, format detection
expect("channel 1 in EEPROM", cpl.Image.channel_addr(1) == (0x3790, "eeprom"))
expect("channel 129 at the flash base", cpl.Image.channel_addr(129) == (0x7B1C0, "flash"))
expect("channel 257 skips the next bank header", cpl.Image.channel_addr(257) == (0x7B1C0 + 16 + 128 * 56, "flash"))
img = cpl.Image.new()
expect("a new image is empty", not img.decode().channels and not img.decode().zones and img.channels_per_zone() == 80)
for n in (1, 128, 129, 256, 257, 1024):
    img.put_channel(cpl.Channel(n, "C%d" % n, 430_000_000 + n * 12500, 430_000_000 + n * 12500))
img.put_zones([cpl.Zone(1, "Z1", [1, 1024]), cpl.Zone(2, "Z2", list(range(1, 81)))])
img.put_contact(cpl.Contact(1024, "Last", 7, 0))
img.put_tg_list(cpl.TGList(76, "Last", [1024] * 32))
img.put_identity("AB1CDE", 1234567)
cp = img.decode()
expect("channels across banks", sorted(cp.channels) == [1, 128, 129, 256, 257, 1024]
       and cp.channels[257].rx_hz == 430_000_000 + 257 * 12500 and cp.channels[1024].name == "C1024")
expect("zones (80 per zone)", [(z.name, len(z.channels)) for z in cp.zones] == [("Z1", 2), ("Z2", 80)])
expect("contact 1024 and TG list 76", cp.contacts[1024].name == "Last" and cp.tg_lists[76].contacts == [1024] * 32)
expect("identity", (cp.callsign, cp.dmr_id) == ("AB1CDE", 1234567))
old = cpl.Image.new()
old.write(cpl.ADDR_EX_ZONE_LIST, cpl.text_encode("Sixteen", 16) + bytes(32) + cpl.text_encode("Two", 16) + bytes(32))
old.write(cpl.ADDR_EX_ZONE_INUSE, b"\x03" + bytes(31))
cp16 = old.decode()
expect("16-channel zone format detected", cp16.channels_per_zone == 16 and [z.name for z in cp16.zones] == ["Sixteen", "Two"])
raw_before = cpl.Image.new()
raw_before.write(cpl.ADDR_CHANNEL_EEPROM, bytes(range(56)))
raw_before.set_channel_in_use(1, True)
c1 = raw_before.decode().channels[1]
expect("undecoded channel bytes survive a round trip", c1.encode()[52:55] == bytes(range(52, 55)) and c1.encode()[42] == 42)

# 5) backups
with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "b.otcp")
    cpl.save_backup(img, p)
    back = cpl.load_backup(p)
    expect("backup round trip", all(bytes(back.spans[s]) == bytes(img.spans[s]) for s in img.spans))
    data = bytearray(open(p, "rb").read()); data[100] ^= 1
    open(p, "wb").write(data)
    try:
        cpl.load_backup(p); ok = False
    except cpl.CodeplugError as e:
        ok = "damaged" in str(e)
    expect("a damaged backup is refused", ok)
    open(p, "wb").write(b"nope")
    try:
        cpl.load_backup(p); ok = False
    except cpl.CodeplugError:
        ok = True
    expect("not a backup is refused", ok)

# 6) read from the simulated radio
radio = FakeRadio()
ser = radio.serial_module().Serial()


class R:
    def xfer(self, payload, want=1, timeout=1.5):
        ser.write(payload)
        return ser.read(want)


got = cpl.read_image(R())
expect("read from the radio returns its codeplug", all(bytes(got.spans[s]) == bytes(radio.codeplug.spans[s]) for s in got.spans))
reads = [c for c in radio.commands if c[:1] == b"R"]
expect("reads stay inside the codeplug spans", all(any(s <= int.from_bytes(c[2:6], "big") and
                                                       int.from_bytes(c[2:6], "big") + int.from_bytes(c[6:8], "big") <= e
                                                       for s, e in cpl.SPANS) for c in reads))
expect("no read touches the calibration data", all(not (int.from_bytes(c[2:6], "big") < 0x10200 and
                                                        int.from_bytes(c[2:6], "big") + int.from_bytes(c[6:8], "big") > 0x10000)
                                                   for c in reads))
sample = got.decode()
expect("sample codeplug decodes", len(sample.channels) == 9 and sample.channels[6].key == 2 and sample.zones[1].channels[-1] == 131)

# 7) writing to the simulated radio
def link(r):
    sr = r.serial_module().Serial()

    class L:
        def xfer(self, payload, want=1, timeout=1.5):
            sr.write(payload)
            return sr.read(want)
    return L()


def raises(fn, text=""):
    try:
        fn()
    except cpl.CodeplugError as e:
        return text in str(e)
    return False


def x_writes(r):
    """(address, length) of every 'X' 2 the radio received."""
    return [(int.from_bytes(c[2:6], "big"), int.from_bytes(c[6:8], "big")) for c in r.commands if c[:2] == b"X\x02"]


r1 = FakeRadio()
before = r1.codeplug.copy()
want = before.copy()
cp1 = want.decode()
for n in range(1, 8):                               # every bank-0 channel renamed: runs over 1 KB, several sectors
    c = cp1.channels[n]
    c.name = "Ch %d new" % n
    want.put_channel(c)
want.put_channel(cpl.Channel(300, "Added", 145_500_000, 145_500_000))
want.put_identity("AB1CDE", 7654321)
want.write(0x6100, b"\x00" * 8)                     # settings: never written
want.write(0x7524, b"\x00" * 4)                     # QuickKeys: never written
want.write(cpl.ADDR_VFO_A_CHANNEL, b"\x00" * 8)     # VFO: never written
plan = cpl.plan_write(before, want)
expect("plan leaves settings, QuickKeys and VFOs alone",
       not any(a < e and a + len(d) > s for a, d in plan.runs for s, e, _ in cpl.KEEP_RANGES))
expect("plan runs stay inside one sector each", all(a // 4096 == (a + len(d) - 1) // 4096 for a, d in plan.runs))
lines = cpl.change_lines(before.decode(), want.decode())
expect("change summary", any("1 channel(s) added: 300 Added" in l for l in lines) and
       any("7 channel(s) changed" in l for l in lines) and any("callsign" in l for l in lines), str(lines))
with tempfile.TemporaryDirectory() as d:
    bk = os.path.join(d, "before.otcp")
    res = cpl.write_to_radio(link(r1), want, bk)
    after = r1.codeplug.decode()
    expect("write lands", after.callsign == "AB1CDE" and after.channels[3].name == "Ch 3 new"
           and after.channels[300].name == "Added" and res.rebooted and r1.reboots == 1)
    expect("only changed sectors written", sorted(r1.sectors_written) == plan.sectors, "%s %s" % (r1.sectors_written,
                                                                                                plan.sectors))
    expect("radio-only bytes kept", r1.codeplug.read(0x6100, 8) == before.read(0x6100, 8)
           and r1.codeplug.read(cpl.ADDR_VFO_A_CHANNEL, 8) == before.read(cpl.ADDR_VFO_A_CHANNEL, 8))
    expect("nothing outside the codeplug, nor the calibration", not r1.outside_writes and not r1.calibration_written)
    expect("chunks fit the radio's buffer", all(n <= cpl.WRITE_CHUNK for _, n in x_writes(r1)))
    expect("automatic backup is the radio before the write",
           all(bytes(cpl.load_backup(bk).spans[s]) == bytes(before.spans[s]) for s in before.spans))
    again = cpl.write_to_radio(link(r1), want)
    expect("an identical write sends nothing and does not reboot", not again.plan.runs and r1.reboots == 1)

    r2 = FakeRadio(behaviour="wrongbytes")
    expect("a wrong-bytes write is caught by the read-back", raises(lambda: cpl.write_to_radio(link(r2), want, bk),
                                                                   "different bytes"))
    expect("and the radio is not rebooted", r2.reboots == 0)
    r3 = FakeRadio(behaviour="refuse")
    expect("a refused write stops with the radio's answer", raises(lambda: cpl.write_to_radio(link(r3), want), "refused"))
    expect("and nothing is stored or rebooted", r3.reboots == 0 and not r3.sectors_written)

r4 = FakeRadio()
r4.sector = 9                                       # left prepared by an interrupted write
cpl.write_to_radio(link(r4), want)
expect("a stale prepared sector is recovered", r4.codeplug.decode().callsign == "AB1CDE")
expect("calibration refused", raises(lambda: cpl._check_safe(0x10100, 16), "calibration"))
expect("outside the spans refused", raises(lambda: cpl._check_safe(0x50000, 16), "outside"))
moved = cpl.Image({s: b"\x00" * 10 for s in before.spans})
expect("images with different spans refused", raises(lambda: cpl.plan_write(before, moved)))

# 8) what the radio offers, from trx.c
trx = open(os.path.join(ROOT, "application/source/functions/trx.c")).read()


def c_array(name):
    body = re.search(name + r"\[\]\s*=\s*\{(.*?)\};", trx, re.S).group(1)
    return tuple(int(v, 0) for v in re.findall(r"0x[0-9A-Fa-f]+|\d+", body))


expect("CTCSS tones match trx.c", cpl.CTCSS_TONES == c_array("TRX_CTCSSTones"))
expect("DCS codes match trx.c", cpl.DCS_CODES == c_array("TRX_DCSCodes"))
hw = trx[trx.index("#else\nconst frequencyHardwareBand_t"):]
mins = [int(v) * 10 for v in re.findall(r"\.minFreq=(\d+)", hw)[:4]]
maxs = [int(v) * 10 for v in re.findall(r"\.maxFreq=(\d+)", hw)[:3]]
expect("bands match trx.c (non-datasheet ranges)", [lo for lo, _ in cpl.FREQ_BANDS] == [m for m in mins if m != 105_000_000]
       and [hi for _, hi in cpl.FREQ_BANDS] == maxs, "%s %s" % (mins, maxs))
expect("every offered tone round-trips", all(cpl.tone_decode(cpl.tone_encode(t)) == t and cpl.tone_error(t) is None
                                            for t in cpl.tone_choices()))
expect("tones the radio does not offer are refused", cpl.tone_error("88.0") and cpl.tone_error("D024N")
       and cpl.tone_error("") is None)
expect("frequency checks", cpl.freq_error(446_006_250) is None and cpl.freq_error(300_000_000)
       and cpl.freq_error(446_006_255))
fresh = cpl.Image.new()
fresh.put_channel(cpl.Channel(1, "a", 446_000_000, 446_000_000))
fresh.put_channel(cpl.Channel(3, "b", 446_000_000, 446_000_000))
expect("free channel", fresh.free_channel() == 2)
fresh.delete_channel(3)
expect("delete channel", sorted(fresh.decode().channels) == [1])

print("codeplug: %s" % ("all passed" if not fails else "%d FAILED" % fails))
sys.exit(1 if fails else 0)
