#!/usr/bin/env python3
"""The OpenTYT codeplug: its layout in the radio's SPI flash, decoding and encoding its records, reading it from
the radio, and backup files. The OpenTYT CPS (tools/gui) is built on this module; it also runs on its own:

  python3 codeplug.py read backup.otcp [--port COM4]   # read the codeplug from the radio into a backup file
  python3 codeplug.py show backup.otcp                 # print what a backup holds
  python3 codeplug.py show --radio                     # read the radio and print it (no file)
  python3 codeplug.py write backup.otcp [--dry-run]    # make the radio hold a backup (saves the radio's first)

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

# What the radio offers (trx.c): CTCSS tones in tenths of Hz, DCS codes (octal digits as hex), and the frequency
# ranges trxGetBandFromFrequency() accepts on this radio (Hz). tests/test_codeplug.py checks them against trx.c.
CTCSS_TONES = (670, 693, 719, 744, 770, 797, 825, 854, 885, 915, 948, 974, 1000, 1035, 1072, 1109, 1148, 1188, 1230,
               1273, 1318, 1365, 1413, 1462, 1514, 1567, 1598, 1622, 1655, 1679, 1713, 1738, 1773, 1799, 1835, 1862,
               1899, 1928, 1966, 1995, 2035, 2065, 2107, 2181, 2257, 2291, 2336, 2418, 2503, 2541)
DCS_CODES = (0x023, 0x025, 0x026, 0x031, 0x032, 0x043, 0x047, 0x051, 0x054, 0x065, 0x071, 0x072, 0x073, 0x074,
             0x114, 0x115, 0x116, 0x125, 0x131, 0x132, 0x134, 0x143, 0x152, 0x155, 0x156, 0x162, 0x165, 0x172, 0x174,
             0x205, 0x223, 0x226, 0x243, 0x244, 0x245, 0x251, 0x261, 0x263, 0x265, 0x271,
             0x306, 0x311, 0x315, 0x331, 0x343, 0x345, 0x351, 0x364, 0x365, 0x371,
             0x411, 0x412, 0x413, 0x423, 0x431, 0x432, 0x445, 0x464, 0x465, 0x466,
             0x503, 0x506, 0x516, 0x532, 0x546, 0x565,
             0x606, 0x612, 0x624, 0x627, 0x631, 0x632, 0x654, 0x662, 0x664,
             0x703, 0x712, 0x723, 0x731, 0x732, 0x734, 0x743, 0x754)
FREQ_BANDS = ((127_000_000, 178_000_000), (190_000_000, 282_000_000), (380_000_000, 564_000_000))
TOT_MAX = 33                # x 15 s
COLOR_CODE_MAX = 15


def tone_choices():
    """Every tone the radio offers, as text: CTCSS, then DCS normal, then DCS inverted."""
    return (["%d.%d" % (t // 10, t % 10) for t in CTCSS_TONES] + ["D%03XN" % c for c in DCS_CODES] +
            ["D%03XI" % c for c in DCS_CODES])


def tone_error(text):
    """None when the radio offers this tone (or it is empty: no tone), else why not."""
    try:
        v = tone_encode(text)
    except ValueError as e:
        return str(e)
    if v == CSS_NONE:
        return None
    if v & (CSS_DCS | CSS_DCS_INVERTED):
        return None if (v & 0x3FFF) in DCS_CODES else "DCS code %s is not one the radio offers" % text.strip().upper()
    return None if bcd2int(v) in CTCSS_TONES else "CTCSS tone %s is not one the radio offers" % text.strip()


def freq_error(hz):
    """None when the radio can tune `hz`, else why not."""
    if hz % 10:
        return "frequencies are stored in 10 Hz steps"
    if not any(lo <= hz <= hi for lo, hi in FREQ_BANDS):
        return "%.5f MHz is outside the radio's bands (%s MHz)" % (hz / 1e6, ", ".join(
            "%d-%d" % (lo // 1_000_000, hi // 1_000_000) for lo, hi in FREQ_BANDS))
    return None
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
        """space: "eeprom" (physical = addr), "flash" (+ FLASH_ADDRESS_OFFSET) or "phys" (already physical)."""
        return addr + FLASH_ADDRESS_OFFSET if space == "flash" else addr

    def copy(self):
        return Image({s: bytes(b) for s, b in self.spans.items()})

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

    def delete_channel(self, number):
        """Mark channel `number` unused (its bytes stay, as the radio leaves them)."""
        self.set_channel_in_use(number, False)

    def free_channel(self):
        """The lowest unused channel number, or None when all 1024 are in use."""
        return next((n for n in range(1, CHANNELS_MAX + 1) if not self.channel_in_use(n)), None)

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

    def put_boot_text(self, line1, line2):
        self.write(ADDR_BOOT_LINE1, text_encode(line1, 16))
        self.write(ADDR_BOOT_LINE2, text_encode(line2, 16))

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


# ---- writing ---------------------------------------------------------------------------------------------
# A write makes the radio's codeplug equal to an image. It always starts from a fresh read of the radio (the
# "base", also saved as the automatic backup), sends only the bytes that differ, sector by sector, through the
# firmware's flash protocol (usb_com.c cpsHandleWriteCommand):
#
#   'X' 1 sector(3 BE)                  prepare: the radio loads the live 4 KB sector into its buffer
#   'X' 2 addr(4 BE) len(2 BE) data     send data: patches those bytes of the buffer (only within the sector)
#   'X' 3                               write: erase the sector and program the buffer
#
# each answered by 'X' n, or '-' (refused; the radio forgets the prepared sector). Because the radio starts
# from its live sector, bytes we do not send keep whatever the radio holds now. Then every written sector is
# read back and compared, and only then is the radio told to save its settings and reboot ('C' 6 0), which
# reloads its channel, zone and contact caches, as the OpenGD77 CPS does after a write.

# Physical ranges a write never sends, even when the image differs there: (start, end, why).
KEEP_RANGES = (
    (0x6000, 0x7000, "last-used channels and the radio's settings"),
    (0x7524, 0x7524 + 20, "the QuickKeys (the firmware refuses to overwrite them)"),
    (ADDR_VFO_A_CHANNEL, ADDR_VFO_A_CHANNEL + 2 * CHANNEL_SIZE, "VFO A and B (the radio saves them from RAM at "
                                                               "reboot)"),
)
CALIBRATION = (0x10000, 0x10200)
SECTOR = 4096
WRITE_CHUNK = 1024          # data bytes per 'X' 2 (the firmware's buffer takes up to 2040)
MERGE_GAP = 32              # runs closer than this go in one 'X' 2 (the gap's bytes are the radio's own)


@dataclass
class WritePlan:
    runs: list              # [(physical address, bytes)], each inside one sector, outside KEEP_RANGES
    base: "Image"           # the radio's codeplug the runs were computed against
    new: "Image"

    @property
    def sectors(self):
        return sorted({a // SECTOR for a, _ in self.runs})

    @property
    def nbytes(self):
        return sum(len(d) for _, d in self.runs)

    def expected_sector(self, sector):
        """What `sector` must hold after the write: the base, patched with the runs."""
        a0 = sector * SECTOR
        buf = bytearray(self.base.read(a0, SECTOR, "phys"))
        for a, d in self.runs:
            if a // SECTOR == sector:
                buf[a - a0:a - a0 + len(d)] = d
        return bytes(buf)


def _kept(a):
    return any(s <= a < e for s, e, _ in KEEP_RANGES)


def plan_write(base, new, keep=True):
    """The bytes to send to make a radio holding `base` hold `new`. -> WritePlan."""
    runs = []
    for start, nb in new.spans.items():
        ob = base.spans[start]
        if len(ob) != len(nb):
            raise CodeplugError("the images have different spans")
        diff = []
        for blk in range(0, len(nb), 256):
            if nb[blk:blk + 256] != ob[blk:blk + 256]:
                diff.extend(i for i in range(blk, min(blk + 256, len(nb))) if nb[i] != ob[i]
                            and not (keep and _kept(start + i)))
        run = None
        for i in diff:
            a = start + i
            if run and a // SECTOR == run[0] // SECTOR and a - run[1] <= MERGE_GAP and \
                    not any(_kept(x) for x in range(run[1], a)):
                run[1] = a + 1
            else:
                if run:
                    runs.append(run)
                run = [a, a + 1]
        if run:
            runs.append(run)
    out = [(a, bytes(new.read(a, e - a, "phys"))) for a, e in runs]
    for a, d in out:
        _check_safe(a, len(d))
    return WritePlan(out, base, new)


def _check_safe(addr, n):
    """Refuse, before anything is sent, a write outside the codeplug spans or into the calibration data."""
    if addr < CALIBRATION[1] and addr + n > CALIBRATION[0]:
        raise CodeplugError("refusing to write the calibration data (0x%X)" % addr)
    if not any(s <= addr and addr + n <= e for s, e in SPANS):
        raise CodeplugError("refusing to write 0x%X..0x%X: outside the codeplug" % (addr, addr + n))


def _expect(radio, payload, want, what, timeout=2.0):
    r = radio.xfer(payload, want=len(want), timeout=timeout)
    if r != want:
        raise CodeplugError("the radio refused %s (answered %s)" % (what, r.hex() or "nothing"))


def write_plan(radio, plan, progress=None):
    """Send `plan` to the radio, sector by sector. progress(done_bytes, total_bytes)."""
    total, done = plan.nbytes, 0
    for sector in plan.sectors:
        what = "to prepare flash sector 0x%05X" % (sector * SECTOR)
        try:
            _expect(radio, b"X\x01" + sector.to_bytes(3, "big"), b"X\x01", what)
        except CodeplugError:       # a prepared sector left over from an interrupted write: that refusal cleared it
            _expect(radio, b"X\x01" + sector.to_bytes(3, "big"), b"X\x01", what)
        for a, d in plan.runs:
            if a // SECTOR != sector:
                continue
            for k in range(0, len(d), WRITE_CHUNK):
                chunk = d[k:k + WRITE_CHUNK]
                _expect(radio, b"X\x02" + (a + k).to_bytes(4, "big") + len(chunk).to_bytes(2, "big") + chunk,
                        b"X\x02", "data for 0x%05X" % (a + k))
                done += len(chunk)
                if progress:
                    progress(done, total)
        _expect(radio, b"X\x03", b"X\x03", "to write flash sector 0x%05X" % (sector * SECTOR), timeout=6.0)


def read_phys(radio, addr, n):
    out = bytearray()
    while len(out) < n:
        k = min(READ_CHUNK, n - len(out))
        a = addr + len(out)
        r = radio.xfer(b"R" + bytes([AREA_FLASH]) + a.to_bytes(4, "big") + k.to_bytes(2, "big"), want=3 + k,
                       timeout=3.0)
        if len(r) < 3 + k or r[:1] != b"R":
            raise CodeplugError("the radio did not return flash 0x%X (+%d): got %d bytes" % (a, k, len(r)))
        out += r[3:3 + k]
    return bytes(out)


def verify_plan(radio, plan, progress=None):
    """Read every written sector back. -> [(address, expected byte, read byte)] of the first mismatches."""
    bad = []
    for i, sector in enumerate(plan.sectors):
        got = read_phys(radio, sector * SECTOR, SECTOR)
        want = plan.expected_sector(sector)
        bad += [(sector * SECTOR + k, want[k], got[k]) for k in range(SECTOR) if got[k] != want[k]][:4]
        if progress:
            progress(i + 1, len(plan.sectors))
    return bad


def reboot(radio):
    """'C' 6 0: the radio saves its settings and reboots, reloading the codeplug (it answers '-')."""
    radio.xfer(bytes([0x43, 0x06, 0x00]), want=1, timeout=1.0)


@dataclass
class WriteResult:
    plan: WritePlan
    backup: str             # the automatic backup of the radio's codeplug before the write (None: not saved)
    rebooted: bool


def write_to_radio(radio, new, backup_path=None, progress=None, do_reboot=True, base=None):
    """Make the radio's codeplug equal to `new`. progress(phase, done, total), phase "read" / "write" / "verify".

    Reads the radio first (or uses `base`, read in this same session) and saves that as `backup_path` (if given)
    before anything is written. Nothing to
    change: nothing is written and the radio is not rebooted. CodeplugError when the radio refuses a command or
    the read-back differs; the radio is then not rebooted, and the backup holds what it had before."""
    p = (lambda ph: (lambda d, t: progress(ph, d, t))) if progress else (lambda ph: None)
    if base is None:
        base = read_image(radio, p("read"))
    if backup_path:
        save_backup(base, backup_path)
    plan = plan_write(base, new)
    if not plan.runs:
        return WriteResult(plan, backup_path, False)
    write_plan(radio, plan, p("write"))
    bad = verify_plan(radio, plan, p("verify"))
    if bad:
        raise CodeplugError("the radio holds different bytes after the write (first at 0x%05X: wrote %02x, read "
                            "%02x). The radio was not rebooted; its codeplug before the write is in %s" % (
                                bad[0][0], bad[0][1], bad[0][2], backup_path or "the image read first"))
    if do_reboot:
        reboot(radio)
    return WriteResult(plan, backup_path, do_reboot)


def change_lines(old, new):
    """What a write changes, in words: decoded `old` and `new` Codeplugs -> [str]."""
    out = []
    for what, a, b in (("callsign", old.callsign, new.callsign), ("DMR ID", old.dmr_id, new.dmr_id),
                       ("boot text line 1", old.boot_line1, new.boot_line1),
                       ("boot text line 2", old.boot_line2, new.boot_line2)):
        if a != b:
            out.append("%s: %r -> %r" % (what, a, b))

    def records(kind, olds, news, key, label):
        added = [n for n in news if n not in olds]
        removed = [n for n in olds if n not in news]
        changed = [n for n in news if n in olds and key(olds[n]) != key(news[n])]
        for verb, ns, src in (("added", added, news), ("changed", changed, news), ("deleted", removed, olds)):
            if ns:
                names = ", ".join("%s %s" % (n, label(src[n])) for n in ns[:6]) + (" ..." if len(ns) > 6 else "")
                out.append("%d %s %s: %s" % (len(ns), kind, verb, names))

    records("channel(s)", old.channels, new.channels, lambda c: c.encode(), lambda c: c.name)
    records("contact(s)", old.contacts, new.contacts, lambda c: c.encode(), lambda c: c.name)
    records("TG list(s)", old.tg_lists, new.tg_lists, lambda g: (g.name, g.contacts), lambda g: g.name)
    oz = {z.number: z for z in old.zones}
    nz = {z.number: z for z in new.zones}
    records("zone(s)", oz, nz, lambda z: (z.name, z.channels), lambda z: z.name)
    return out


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


def _cli_write(a):
    import os
    new = load_backup(a.file)
    backup = a.backup or os.path.join(os.path.dirname(os.path.abspath(a.file)),
                                      time.strftime("radio-before-write-%Y%m%d-%H%M%S.otcp"))
    with _radio_session(a.port) as radio:
        print("reading the radio ...")
        base = read_image(radio)
        plan = plan_write(base, new)
        lines = change_lines(base.decode(), new.decode())
        if not plan.runs:
            print("the radio already holds this codeplug: nothing to write")
            return 0
        print("%d bytes in %d flash sector(s) differ:" % (plan.nbytes, len(plan.sectors)))
        for line in lines or ["  (bytes this tool does not decode)"]:
            print("  " + line)
        if a.dry_run:
            return 0
        if not a.yes and input("write to the radio? [y/N] ").strip().lower() not in ("y", "yes"):
            print("nothing written")
            return 1
        res = write_to_radio(radio, new, backup, base=base,
                             progress=lambda ph, d, t: print("\r  %-6s %3d%%" % (ph, 100 * d // t), end="", flush=True))
        print("\r  written and verified; the radio is rebooting")
        print("the radio's codeplug before the write: %s" % res.backup)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read", help="read the codeplug from the radio into a backup file")
    r.add_argument("file")
    r.add_argument("--port")
    w = sub.add_parser("write", help="write a backup to the radio (only what differs; reads and saves the radio's "
                                     "codeplug first)")
    w.add_argument("file")
    w.add_argument("--port")
    w.add_argument("--backup", help="where to save the radio's codeplug before writing "
                                    "(default: radio-before-write-DATE.otcp next to FILE)")
    w.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    w.add_argument("--yes", action="store_true", help="do not ask before writing")
    s = sub.add_parser("show", help="print a backup, or the radio's codeplug")
    s.add_argument("file", nargs="?")
    s.add_argument("--radio", action="store_true")
    s.add_argument("--port")
    a = ap.parse_args()
    if a.cmd == "write":
        return _cli_write(a)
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
    sys.exit(main())
