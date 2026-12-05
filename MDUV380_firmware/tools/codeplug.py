#!/usr/bin/env python3
"""The OpenTYT codeplug: its layout in the radio's SPI flash, decoding and encoding its records, reading it from
the radio, and backup files. The OpenTYT CPS (tools/gui) is built on this module; it also runs on its own:

  python3 codeplug.py read backup.otcp [--port COM4]   # read the codeplug from the radio into a backup file
  python3 codeplug.py show backup.otcp                 # print what a backup holds
  python3 codeplug.py show --radio                     # read the radio and print it (no file)

Layout (application/source/functions/codeplug.c; MD-UV380 family). The codeplug uses two address spaces, both
in the 16 MB SPI flash:

  "EEPROM" addresses: OpenGD77's GD-77 heritage. On this radio they ARE flash addresses (EEPROM.c adds 0).
      0x00E0 general settings (callsign, DMR ID), 0x1588 APRS, 0x2F88 DTMF contacts,
      0x3780 channel bank 0 (16-byte in-use bitmap + 128 channels), 0x7540 boot text, 0x7590 VFO A/B,
      0x8000 zones (0x8010 in-use bitmap, 0x8030 zone list).
  "Flash" addresses: + FLASH_ADDRESS_OFFSET (128 KB) in the SPI flash.
      0x7B1B0 channel banks 1..7, 0x87620 contacts, 0x8D620 TG list lengths, 0x8D6A0 TG lists.

So a codeplug image is two spans of the SPI flash: EEPROM_SPAN and FLASH_SPAN below, in physical addresses.
Records are little-endian except where noted; text is 0xFF-padded ASCII; frequencies and CTCSS tones are BCD.
Every record keeps its raw bytes, so fields this module does not decode survive a decode / encode round trip.
"""
import argparse, struct, sys, time, zlib
from dataclasses import dataclass, field

# ---- layout (mirrors codeplug.c / codeplug.h; tests/test_codeplug.py checks them against the source) ----
FLASH_ADDRESS_OFFSET = 128 * 1024

ADDR_GENERAL_SETTINGS = 0x00E0          # EEPROM space
ADDR_USER_CALLSIGN = 0x00E0
ADDR_USER_DMRID = 0x00E8
ADDR_CHANNEL_HEADER_EEPROM = 0x3780
ADDR_CHANNEL_EEPROM = 0x3790
ADDR_BOOT_INTRO_SCREEN = 0x7518
ADDR_BOOT_LINE1 = 0x7540
ADDR_BOOT_LINE2 = 0x7550
ADDR_VFO_A_CHANNEL = 0x7590
ADDR_EX_ZONE_BASIC = 0x8000
ADDR_EX_ZONE_INUSE = 0x8010
ADDR_EX_ZONE_LIST = 0x8030
ADDR_CHANNEL_HEADER_FLASH = 0x7B1B0     # flash space (add FLASH_ADDRESS_OFFSET)
ADDR_CHANNEL_FLASH = 0x7B1C0
ADDR_CONTACTS = 0x87620
ADDR_RX_GROUP_LEN = 0x8D620
ADDR_RX_GROUP = 0x8D6A0

CHANNEL_SIZE = 56
CHANNELS_MAX = 1024
CHANNELS_PER_BANK = 128
CHANNEL_BANKS = 8
ZONE_INUSE_SIZE = 32
ZONE_NAME_LEN = 16
ZONES_MAX_80 = 68                       # 80 channels per zone (OpenGD77 format)
ZONES_MAX_16 = 250                      # 16 channels per zone (original format)
CONTACT_SIZE = 24
CONTACTS_MAX = 1024
RX_GROUP_SIZE = 80
RX_GROUPS_MAX = 76
RX_GROUP_CONTACTS = 32
NAME_LEN = 16
CALLSIGN_LEN = 8

# The two spans read and written as the codeplug, in PHYSICAL SPI-flash addresses. Both are whole 4 KB sectors.
# EEPROM span: 0x0000..0xBFFF covers everything up to the end of the zone list (0x8030 + 68 x 176 = 0xAF30).
# It stops below the calibration data at 0x10000. Flash span: logical 0x7B000..0x8EFFF (channels to TG lists).
EEPROM_SPAN = (0x00000, 0x0C000)
FLASH_SPAN = (FLASH_ADDRESS_OFFSET + 0x7B000, FLASH_ADDRESS_OFFSET + 0x8F000)
SPANS = (EEPROM_SPAN, FLASH_SPAN)

CSS_NONE = 0xFFFF
CSS_DCS = 0x8000
CSS_DCS_INVERTED = 0x4000

# channel flag bits
FLAG2_TIMESLOT_TWO = 0x40
FLAG4_SQUELCH = 0x01
FLAG4_BW_25K = 0x02
FLAG4_RX_ONLY = 0x04
FLAG4_ALL_SKIP = 0x10
FLAG4_ZONE_SKIP = 0x20
FLAG4_VOX = 0x40
FLAG4_POWER = 0x80
LIBRE1_OPTIONAL_DMRID = 0x80
LIBRE1_NO_BEEP = 0x40
LIBRE1_NO_ECO = 0x20
LIBRE1_USE_LOCATION = 0x08
LIBRE1_FORCE_DMO = 0x04
LIBRE1_ROAMING = 0x01

CALL_TYPES = {0: "Group", 1: "Private", 2: "All"}
# Channel power: 0 = the radio's master power, n = POWER_LEVELS[n - 1] (uiGlobals.c, MD-UV380 Plus 10 W)
POWER_NAMES = ("50mW", "250mW", "500mW", "750mW", "1W", "2W", "3W", "5W", "10W", "+W-")


class CodeplugError(RuntimeError):
    """The radio did not answer as expected, or a file is not a codeplug backup."""


# ---- encodings -------------------------------------------------------------------------------------------

def bcd2int(v):
    out, mul = 0, 1
    while v:
        out += (v & 0xF) * mul
        mul *= 10
        v >>= 4
    return out


def int2bcd(v):
    out, shift = 0, 0
    while v:
        out |= (v % 10) << shift
        v //= 10
        shift += 4
    return out


def text_decode(b):
    """0xFF- or NUL-terminated ASCII."""
    out = []
    for c in b:
        if c in (0x00, 0xFF):
            break
        out.append(chr(c) if 0x20 <= c < 0x7F else "?")
    return "".join(out)


def text_encode(s, n):
    b = s.encode("ascii", "replace")[:n]
    return b + b"\xff" * (n - len(b))


def tone_decode(raw):
    """Codeplug CSS value -> text: '' (none), '88.5' (CTCSS), 'D023N' / 'D023I' (DCS)."""
    if raw in (0x0000, CSS_NONE):
        return ""
    if raw & (CSS_DCS | CSS_DCS_INVERTED):
        return "D%03X%s" % (raw & 0x3FFF, "I" if raw & CSS_DCS_INVERTED else "N")
    v = bcd2int(raw)
    return "%d.%d" % (v // 10, v % 10)


def tone_encode(text):
    t = (text or "").strip().upper()
    if not t or t in ("NONE", "OFF"):
        return CSS_NONE
    if t.startswith("D"):
        inv = t.endswith("I")
        code = t[1:].rstrip("NI")
        if not code or any(c not in "01234567" for c in code) or len(code) > 3:
            raise ValueError("DCS code %r: three octal digits, e.g. D023N" % text)
        return CSS_DCS | (CSS_DCS_INVERTED if inv else 0) | int(code, 16)
    try:
        tenths = round(float(t) * 10)
    except ValueError:
        raise ValueError("tone %r: a CTCSS frequency (e.g. 88.5) or a DCS code (e.g. D023N)" % text)
    if not 600 <= tenths <= 2600:
        raise ValueError("CTCSS tone %r out of range" % text)
    return int2bcd(tenths)


def freq_decode(raw):
    """BCD in 10 Hz units -> Hz."""
    return bcd2int(raw) * 10


def freq_encode(hz):
    return int2bcd(int(round(hz / 10)))


def mhz(hz):
    return "%.5f" % (hz / 1e6)


# ---- records ---------------------------------------------------------------------------------------------

@dataclass
class Channel:
    """One channel (56 bytes). `raw` keeps every byte, decoded or not; encode() starts from it."""
    number: int
    name: str = ""
    rx_hz: int = 0
    tx_hz: int = 0
    digital: bool = False
    power: int = 0                    # 0 = the radio's master power, else a per-channel level
    tot: int = 0                      # x 15 s, 0 = off
    rx_tone: str = ""
    tx_tone: str = ""
    color_code: int = 1
    timeslot: int = 1
    contact: int = 0                  # contact number (0 = none)
    tg_list: int = 0                  # TG list (RX group) number (0 = none)
    key: int = 0                      # OpenTYT per-channel key: 0 inherit, 1..64 record, 0xFF clear
    optional_dmr_id: int = 0          # 0 = none (when set, it replaces `key`: same bytes)
    bw_25k: bool = False
    rx_only: bool = False
    zone_skip: bool = False
    all_skip: bool = False
    vox: bool = False
    squelch: int = 0
    aprs: int = 0
    raw: bytes = field(default=bytes(CHANNEL_SIZE), repr=False)   # new channels: every unmodelled flag off

    @classmethod
    def decode(cls, number, b):
        b = bytes(b)
        rx, tx = struct.unpack_from("<II", b, 16)
        rxt, txt = struct.unpack_from("<HH", b, 32)
        contact, = struct.unpack_from("<H", b, 46)
        libre1, flag2, flag4 = b[38], b[49], b[51]
        opt = bool(libre1 & LIBRE1_OPTIONAL_DMRID)
        return cls(number=number, name=text_decode(b[0:16]), rx_hz=freq_decode(rx), tx_hz=freq_decode(tx),
                   digital=b[24] != 0, power=b[25], tot=b[27], rx_tone=tone_decode(rxt), tx_tone=tone_decode(txt),
                   color_code=b[44], timeslot=2 if flag2 & FLAG2_TIMESLOT_TWO else 1, contact=contact,
                   tg_list=b[43], key=0 if opt else b[41],
                   optional_dmr_id=(b[39] << 16 | b[40] << 8 | b[41]) if opt else 0,
                   bw_25k=bool(flag4 & FLAG4_BW_25K), rx_only=bool(flag4 & FLAG4_RX_ONLY),
                   zone_skip=bool(flag4 & FLAG4_ZONE_SKIP), all_skip=bool(flag4 & FLAG4_ALL_SKIP),
                   vox=bool(flag4 & FLAG4_VOX), squelch=b[55], aprs=b[45], raw=b)

    def encode(self):
        b = bytearray(self.raw)
        b[0:16] = text_encode(self.name, 16)
        struct.pack_into("<II", b, 16, freq_encode(self.rx_hz), freq_encode(self.tx_hz))
        b[24] = 1 if self.digital else 0
        b[25] = self.power & 0xFF
        b[27] = self.tot & 0xFF
        struct.pack_into("<HH", b, 32, tone_encode(self.rx_tone), tone_encode(self.tx_tone))
        b[43] = self.tg_list & 0xFF
        b[44] = self.color_code & 0xFF
        b[45] = self.aprs & 0xFF
        struct.pack_into("<H", b, 46, self.contact & 0xFFFF)
        b[49] = (b[49] & ~FLAG2_TIMESLOT_TWO & 0xFF) | (FLAG2_TIMESLOT_TWO if self.timeslot == 2 else 0)
        f4 = b[51] & ~(FLAG4_BW_25K | FLAG4_RX_ONLY | FLAG4_ZONE_SKIP | FLAG4_ALL_SKIP | FLAG4_VOX) & 0xFF
        f4 |= ((FLAG4_BW_25K if self.bw_25k else 0) | (FLAG4_RX_ONLY if self.rx_only else 0) |
               (FLAG4_ZONE_SKIP if self.zone_skip else 0) | (FLAG4_ALL_SKIP if self.all_skip else 0) |
               (FLAG4_VOX if self.vox else 0))
        b[51] = f4
        b[55] = self.squelch & 0xFF
        if self.optional_dmr_id:
            b[38] |= LIBRE1_OPTIONAL_DMRID
            b[39], b[40], b[41] = (self.optional_dmr_id >> 16) & 0xFF, (self.optional_dmr_id >> 8) & 0xFF, self.optional_dmr_id & 0xFF
        else:
            b[38] &= ~LIBRE1_OPTIONAL_DMRID & 0xFF
            b[41] = self.key & 0xFF
        return bytes(b)

    @property
    def mode(self):
        return "DMR" if self.digital else "FM"

    @property
    def power_text(self):
        if self.power == 0:
            return "Master"
        return POWER_NAMES[self.power - 1] if self.power <= len(POWER_NAMES) else "?%d" % self.power

    @property
    def tot_text(self):
        return "%ds" % (self.tot * 15) if self.tot else "Off"

    @property
    def key_text(self):
        if not self.digital:
            return ""
        if self.optional_dmr_id:
            return "(own DMR ID)"
        return {0: "Inherit", 0xFF: "Off"}.get(self.key, str(self.key))


@dataclass
class Zone:
    number: int                       # 1-based position in the zone list
    name: str = ""
    channels: list = field(default_factory=list)


@dataclass
class Contact:
    number: int
    name: str = ""
    dmr_id: int = 0                   # TG or private ID
    call_type: int = 0                # 0 group, 1 private, 2 all
    ts_override: int = 0              # 0 none, 1 or 2
    raw: bytes = field(default=bytes(CONTACT_SIZE - 1) + b"\xff", repr=False)   # as the radio makes them: reserve1 0xFF

    @classmethod
    def decode(cls, number, b):
        b = bytes(b)
        tg = bcd2int(int.from_bytes(b[16:20], "big"))
        r1 = b[23]
        ts = 0 if (r1 & 0x01) else (((r1 >> 1) & 1) + 1)
        return cls(number, text_decode(b[0:16]), tg, b[20], ts, b)

    def encode(self):
        b = bytearray(self.raw)
        b[0:16] = text_encode(self.name, 16)
        b[16:20] = int2bcd(self.dmr_id).to_bytes(4, "big")
        b[20] = self.call_type
        if self.ts_override in (1, 2):
            b[23] = (b[23] & ~0x03 & 0xFF) | ((self.ts_override - 1) << 1)
        else:
            b[23] = b[23] | 0x01
        return bytes(b)

    @property
    def call_type_text(self):
        return CALL_TYPES.get(self.call_type, "?")


@dataclass
class TGList:
    number: int
    name: str = ""
    contacts: list = field(default_factory=list)


@dataclass
class Codeplug:
    """A decoded codeplug. `image` keeps the bytes it came from (see Image)."""
    callsign: str = ""
    dmr_id: int = 0
    boot_line1: str = ""
    boot_line2: str = ""
    channels: dict = field(default_factory=dict)     # number -> Channel (in use only)
    zones: list = field(default_factory=list)        # [Zone], in the radio's order
    channels_per_zone: int = 80
    contacts: dict = field(default_factory=dict)     # number -> Contact
    tg_lists: dict = field(default_factory=dict)     # number -> TGList
    vfo: list = field(default_factory=list)          # [Channel A, Channel B]
    image: "Image" = None


# ---- the image: the codeplug's bytes ---------------------------------------------------------------------

class Image:
    """The codeplug's bytes: EEPROM_SPAN and FLASH_SPAN, by physical SPI-flash address."""

    def __init__(self, spans=None):
        """spans: {physical start: bytes}; None = blank (erased, 0xFF) spans."""
        if spans is None:
            spans = {s: b"\xff" * (e - s) for s, e in SPANS}
        self.spans = {s: bytearray(b) for s, b in spans.items()}

    @classmethod
    def new(cls):
        """An empty codeplug: erased flash with the in-use tables cleared (no channels, zones or TG lists) and
        the 80-channels-per-zone format marked, as a CPS writes it. A bare Image() is erased flash, which the
        firmware would read as every channel, zone and TG list in use."""
        img = cls()
        for bank in range(CHANNEL_BANKS):
            a, sp = img.bank_header_addr(bank)
            img.write(a, bytes(16), sp)
        img.write(ADDR_EX_ZONE_INUSE, bytes(ZONE_INUSE_SIZE))
        img.write(ADDR_EX_ZONE_LIST, bytes(16 + 2 * 80))
        img.write(ADDR_RX_GROUP_LEN, bytes(RX_GROUPS_MAX), "flash")
        return img

    @staticmethod
    def phys(addr, space):
        return addr if space == "eeprom" else addr + FLASH_ADDRESS_OFFSET

    def _locate(self, phys, n):
        for s, buf in self.spans.items():
            if s <= phys and phys + n <= s + len(buf):
                return buf, phys - s
        raise KeyError("0x%X..0x%X is outside the codeplug image" % (phys, phys + n))

    def read(self, addr, n, space="eeprom"):
        buf, off = self._locate(self.phys(addr, space), n)
        return bytes(buf[off:off + n])

    def write(self, addr, data, space="eeprom"):
        buf, off = self._locate(self.phys(addr, space), len(data))
        buf[off:off + len(data)] = data

    # -- channel addressing --
    @staticmethod
    def channel_addr(number):
        """(address, space) of channel `number` (1..1024)."""
        i = number - 1
        if i < CHANNELS_PER_BANK:
            return ADDR_CHANNEL_EEPROM + i * CHANNEL_SIZE, "eeprom"
        i -= CHANNELS_PER_BANK
        return ADDR_CHANNEL_FLASH + 16 * (i // CHANNELS_PER_BANK) + i * CHANNEL_SIZE, "flash"

    @staticmethod
    def bank_header_addr(bank):
        if bank == 0:
            return ADDR_CHANNEL_HEADER_EEPROM, "eeprom"
        return ADDR_CHANNEL_HEADER_FLASH + (bank - 1) * (CHANNELS_PER_BANK * CHANNEL_SIZE + 16), "flash"

    def channel_in_use(self, number):
        i = number - 1
        a, sp = self.bank_header_addr(i // CHANNELS_PER_BANK)
        byte = self.read(a + (i % CHANNELS_PER_BANK) // 8, 1, sp)[0]
        return bool((byte >> (i % 8)) & 1)

    def set_channel_in_use(self, number, used):
        i = number - 1
        a, sp = self.bank_header_addr(i // CHANNELS_PER_BANK)
        a += (i % CHANNELS_PER_BANK) // 8
        byte = self.read(a, 1, sp)[0]
        byte = (byte | (1 << (i % 8))) if used else (byte & ~(1 << (i % 8)) & 0xFF)
        self.write(a, bytes([byte]), sp)

    def channels_per_zone(self):
        """80 (OpenGD77 format) or 16 (original), detected as codeplugInitChannelsPerZone() does."""
        return 80 if self.read(0x806F, 1)[0] <= 0x04 else 16

    # -- whole codeplug --
    def decode(self):
        cp = Codeplug(image=self)
        cp.callsign = text_decode(self.read(ADDR_USER_CALLSIGN, CALLSIGN_LEN))
        cp.dmr_id = bcd2int(int.from_bytes(self.read(ADDR_USER_DMRID, 4), "big"))
        cp.boot_line1 = text_decode(self.read(ADDR_BOOT_LINE1, 16))
        cp.boot_line2 = text_decode(self.read(ADDR_BOOT_LINE2, 16))
        for n in range(1, CHANNELS_MAX + 1):
            if self.channel_in_use(n):
                a, sp = self.channel_addr(n)
                cp.channels[n] = Channel.decode(n, self.read(a, CHANNEL_SIZE, sp))
        cp.vfo = [Channel.decode(0, self.read(ADDR_VFO_A_CHANNEL + i * CHANNEL_SIZE, CHANNEL_SIZE)) for i in range(2)]
        cpz = cp.channels_per_zone = self.channels_per_zone()
        zsize = 16 + 2 * cpz
        inuse = self.read(ADDR_EX_ZONE_INUSE, ZONE_INUSE_SIZE)
        zmax = ZONES_MAX_80 if cpz == 80 else ZONES_MAX_16
        for idx in range(min(zmax, ZONE_INUSE_SIZE * 8)):
            if (inuse[idx // 8] >> (idx % 8)) & 1:
                b = self.read(ADDR_EX_ZONE_LIST + idx * zsize, zsize)
                chans = []
                for k in range(cpz):
                    c, = struct.unpack_from("<H", b, 16 + 2 * k)
                    if c == 0:
                        break
                    chans.append(c)
                cp.zones.append(Zone(len(cp.zones) + 1, text_decode(b[0:16]), chans))
        for n in range(1, CONTACTS_MAX + 1):
            b = self.read(ADDR_CONTACTS + (n - 1) * CONTACT_SIZE, CONTACT_SIZE, "flash")
            if b[0] != 0xFF:
                cp.contacts[n] = Contact.decode(n, b)
        lens = self.read(ADDR_RX_GROUP_LEN, RX_GROUPS_MAX, "flash")
        for n in range(1, RX_GROUPS_MAX + 1):
            if lens[n - 1] != 0:                  # as codeplugRxGroupGetDataForIndex: any non-zero length
                b = self.read(ADDR_RX_GROUP + (n - 1) * RX_GROUP_SIZE, RX_GROUP_SIZE, "flash")
                members = []
                for k in range(RX_GROUP_CONTACTS):
                    c, = struct.unpack_from("<H", b, 16 + 2 * k)
                    if c == 0:
                        break
                    members.append(c)
                cp.tg_lists[n] = TGList(n, text_decode(b[0:16]), members)
        return cp

    # -- encoders used to build images (tests, the simulated radio, and writing later) --
    def put_channel(self, ch):
        a, sp = self.channel_addr(ch.number)
        self.write(a, ch.encode(), sp)
        self.set_channel_in_use(ch.number, True)

    def put_contact(self, c):
        self.write(ADDR_CONTACTS + (c.number - 1) * CONTACT_SIZE, c.encode(), "flash")

    def put_tg_list(self, g):
        b = text_encode(g.name, 16) + b"".join(struct.pack("<H", c) for c in g.contacts[:RX_GROUP_CONTACTS])
        b = b.ljust(RX_GROUP_SIZE, b"\0")
        self.write(ADDR_RX_GROUP + (g.number - 1) * RX_GROUP_SIZE, b, "flash")
        self.write(ADDR_RX_GROUP_LEN + g.number - 1, bytes([len(g.contacts[:RX_GROUP_CONTACTS]) + 1]), "flash")

    def put_zones(self, zones, cpz=80):
        zsize = 16 + 2 * cpz
        inuse = bytearray(ZONE_INUSE_SIZE)
        for i, z in enumerate(zones):
            b = text_encode(z.name, 16) + b"".join(struct.pack("<H", c) for c in z.channels[:cpz])
            self.write(ADDR_EX_ZONE_LIST + i * zsize, b.ljust(zsize, b"\0"))
            inuse[i // 8] |= 1 << (i % 8)
        self.write(ADDR_EX_ZONE_INUSE, bytes(inuse))

    def put_identity(self, callsign, dmr_id):
        self.write(ADDR_USER_CALLSIGN, text_encode(callsign, CALLSIGN_LEN))
        self.write(ADDR_USER_DMRID, int2bcd(dmr_id).to_bytes(4, "big"))


# ---- backup files ----------------------------------------------------------------------------------------
# "OTCP" magic, version 1, span count; per span: start (u32 LE), length (u32 LE), the bytes; then a CRC-32 of
# everything before it. Physical addresses, so a backup restores to the same place it came from.

BACKUP_MAGIC = b"OTCP"
BACKUP_VERSION = 1


def save_backup(image, path):
    out = bytearray(BACKUP_MAGIC + bytes([BACKUP_VERSION, len(image.spans)]))
    for start, buf in sorted(image.spans.items()):
        out += struct.pack("<II", start, len(buf)) + bytes(buf)
    out += struct.pack("<I", zlib.crc32(out) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(out)


def load_backup(path):
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 10 or data[:4] != BACKUP_MAGIC:
        raise CodeplugError("%s is not an OpenTYT codeplug backup" % path)
    if data[4] != BACKUP_VERSION:
        raise CodeplugError("%s: backup version %d is not supported" % (path, data[4]))
    if struct.unpack("<I", data[-4:])[0] != zlib.crc32(data[:-4]) & 0xFFFFFFFF:
        raise CodeplugError("%s is damaged (CRC mismatch)" % path)
    spans, pos = {}, 6
    for _ in range(data[5]):
        start, n = struct.unpack_from("<II", data, pos)
        pos += 8
        spans[start] = data[pos:pos + n]
        pos += n
    if {s: len(b) for s, b in spans.items()} != {s: e - s for s, e in SPANS}:
        raise CodeplugError("%s does not hold the expected codeplug areas" % path)
    return Image(spans)


# ---- reading the radio -----------------------------------------------------------------------------------

READ_CHUNK = 1024
AREA_FLASH = 1


def read_image(radio, progress=None):
    """Read the codeplug from a radio (aes_key_tool.Radio, or anything with xfer()). -> Image.

    progress(done_bytes, total_bytes) is called after every block."""
    img = Image()
    total = sum(e - s for s, e in SPANS)
    done = 0
    for s, e in SPANS:
        addr = s
        while addr < e:
            n = min(READ_CHUNK, e - addr)
            req = b"R" + bytes([AREA_FLASH]) + addr.to_bytes(4, "big") + n.to_bytes(2, "big")
            r = radio.xfer(req, want=3 + n, timeout=3.0)
            if len(r) < 3 + n or r[:1] != b"R":
                raise CodeplugError("the radio did not return flash 0x%X (+%d): got %d bytes" % (addr, n, len(r)))
            img.spans[s][addr - s:addr - s + n] = r[3:3 + n]
            addr += n
            done += n
            if progress:
                progress(done, total)
    return img


# ---- command line ----------------------------------------------------------------------------------------

def summary_lines(cp):
    out = ["callsign %s, DMR ID %s" % (cp.callsign or "-", cp.dmr_id or "-"),
           "boot text: %r / %r" % (cp.boot_line1, cp.boot_line2),
           "%d channels, %d zones (%d channels per zone format), %d contacts, %d TG lists" % (
               len(cp.channels), len(cp.zones), cp.channels_per_zone, len(cp.contacts), len(cp.tg_lists))]
    for ch in cp.channels.values():
        out.append("  ch %4d  %-16s %s rx %s tx %s %s%s" % (
            ch.number, ch.name, ch.mode.ljust(3), mhz(ch.rx_hz), mhz(ch.tx_hz),
            ("CC%d TS%d" % (ch.color_code, ch.timeslot)) if ch.digital else (ch.rx_tone or "-"),
            ("  key " + ch.key_text) if ch.digital else ""))
    for z in cp.zones:
        out.append("  zone %2d  %-16s %d channels" % (z.number, z.name, len(z.channels)))
    for c in cp.contacts.values():
        out.append("  contact %4d  %-16s %-7s %d" % (c.number, c.name, c.call_type_text, c.dmr_id))
    for g in cp.tg_lists.values():
        out.append("  TG list %2d  %-16s %d contacts" % (g.number, g.name, len(g.contacts)))
    return out


def _radio_session(port):
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import aes_key_tool as kt
    port = port or kt.find_port()
    if not port:
        sys.exit("radio not found (USB 1fc9:0094). Pass --port.")
    return kt.session(port)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read", help="read the codeplug from the radio into a backup file")
    r.add_argument("file")
    r.add_argument("--port")
    s = sub.add_parser("show", help="print a backup, or the radio's codeplug")
    s.add_argument("file", nargs="?")
    s.add_argument("--radio", action="store_true")
    s.add_argument("--port")
    a = ap.parse_args()
    if a.cmd == "read" or (a.cmd == "show" and a.radio):
        t0 = time.time()
        with _radio_session(a.port) as radio:
            img = read_image(radio, lambda d, t: print("\r  %3d%%" % (100 * d // t), end="", flush=True))
        print("\r  read %d KB in %.1f s" % (sum(len(b) for b in img.spans.values()) // 1024, time.time() - t0))
        if a.cmd == "read":
            save_backup(img, a.file)
            print("saved", a.file)
    else:
        if not a.file:
            sys.exit("show: give a backup file, or --radio")
        img = load_backup(a.file)
    for line in summary_lines(img.decode()):
        print(line)


if __name__ == "__main__":
    main()
