<!-- SPDX-License-Identifier: MIT -->
# OpenTYT CPS extension

A desktop app for this repository's radio tooling on the TYT MD-UV390 Plus: read and back up the codeplug and
browse its channels, zones, contacts and TG lists, load and check encryption keys, check the codec donor, build
and flash the firmware, and see every command it runs. It uses `tools/codeplug.py` and `tools/aes_key_tool.py`
as libraries and runs `flash.sh`, so it does what the command line does.

New to OpenTYT? The [getting-started guide](../../../docs/GETTING_STARTED.md) walks through the whole process
with this app, from a stock radio to encrypted calls.

## Install and run

From the repository root, on Linux:

```sh
python3 -m venv MDUV380_firmware/tools/gui/.venv
MDUV380_firmware/tools/gui/.venv/bin/pip install -r MDUV380_firmware/tools/gui/requirements.txt
MDUV380_firmware/tools/gui/.venv/bin/python MDUV380_firmware/tools/gui/run_gui.py      # add --simulate for no radio
```

Building also needs the Arm GNU Toolchain 14.2.Rel1 and make (see the guide, section 2). For the radio's USB
permissions on Linux, install the udev rules described there.

**Windows:** the Codeplug and Keys tabs work with Python and pyserial (the radio is a COM port). The Firmware tab runs
`flash.sh`, a bash script, so it needs bash (WSL2); see the guide for flashing from Windows with the loader.

## The window

**Radio port** finds the radio (USB `1fc9:0094`) by itself; pick a port to override it, or **Simulated
radio** to work without hardware. The mode indicator, at the top right and in the status bar, shows whether
the radio is in **Normal mode** (keys can be loaded) or **DFU mode** (it can be flashed).

### Codeplug tab

![The Codeplug tab (simulated radio)](docs/codeplug-tab.png)

**Read from Radio** reads the codeplug (about 128 KB of the radio's SPI flash, in 1 KB blocks; the calibration
data at 0x10000 is never read or written) and shows the callsign, DMR ID, boot text and four lists: **Channels**
(sortable, with a filter), **Zones** and **TG Lists** (pick one to see its members), and **Contacts**. A channel's
**Key** column is its key record on the Keys tab (Inherit means the global TX key). **Edit...** in the Radio box
changes the callsign, DMR ID and boot text.

The **channel editor** beside the Channels table edits the selected channel: name, mode, RX and TX frequency,
power, TX timeout, RX only / VOX / scan skips, and for FM the tones and bandwidth, for DMR the colour code,
timeslot, contact, TG list and key record. It accepts only what the radio does: frequencies in its bands
(127-178, 190-282 and 380-564 MHz) and the 50 CTCSS tones and 83 DCS codes it offers. **Apply** puts the
changes in the codeplug shown; **New**, **Duplicate** and **Delete** use the first free channel number, and
deleting a channel also takes it out of its zones. Nothing reaches the radio until **Write to Radio**. After a
write that changes channels 1..128 the radio returns to the All Channels zone, as with the OpenGD77 CPS.

**Write to Radio** makes the radio hold the codeplug shown:

1. It reads the radio and lists what will change (and how many bytes in how many 4 KB flash sectors).
2. When you confirm, it saves the radio's codeplug as an automatic backup (`radio-before-write-DATE.otcp`, in the
   app's data folder, `~/.local/share/OpenTYT/CPS/backups` on Linux; the console names the file).
3. It writes only the bytes that differ. Bytes it does not send keep what the radio holds, and it never writes
   the radio's settings or last-used channels (0x6000..0x6FFF), the QuickKeys or the VFOs.
4. It reads every written sector back and compares it; only then does it reboot the radio, so the radio loads
   the new codeplug. If anything differs or the radio refuses a command, it stops without rebooting and names
   the automatic backup.

To **restore** a backup, open it and Write to Radio. **Save Backup** writes everything shown to a `.otcp` file
(both codeplug areas with their addresses and a CRC-32, so a damaged file is refused when opened). The tab asks
before replacing a codeplug with unwritten edits, or a radio read that has not been saved. The command line does
the same:

```sh
python3 MDUV380_firmware/tools/codeplug.py read backup.otcp              # radio -> backup file
python3 MDUV380_firmware/tools/codeplug.py show backup.otcp              # print a backup (or: show --radio)
python3 MDUV380_firmware/tools/codeplug.py write backup.otcp --dry-run   # what writing it would change
python3 MDUV380_firmware/tools/codeplug.py write backup.otcp             # write it (asks; saves the radio first)
```

Zone, contact and TG list editing come next.

### Keys tab

![The Keys tab (simulated radio)](docs/keys-tab.png)

**Read Keys** lists the radio's 64 key records, as `aes_key_tool.py --list` does: each record's kind, on-air
key ID, name, a 16-bit check of the key (never the key itself), and the **TX** (global TX) key. **Show empty**
hides or shows the unused records. Right-click the table header to reset the column widths; you can drag them,
and they are remembered.

For the selected record:

- **Write:** write an AES-256 (64 hex), ARC4 (10 hex), TYT EP (32 hex) or TYT BP (4 hex) key with its **Key ID**
  (0..255; **Default** gives the kind's usual ID) and **Name** (up to 11 characters), then read the record back
  and check everything, in flash and in use. With the key field empty, only the key ID and name change and the
  stored key stays. Replacing a key asks first. TYT EP and TYT BP are scrambling, not encryption.
- **Generate:** a new random key for the chosen kind, from the operating system's secure random source.
  Press **Show** and keep a copy for the other radios that need it (same key, same key ID).
- **Verify:** compare the record with a key you type, by check value, without writing.
- **Reveal Key:** read the record's key back from the radio into the key field, after asking (CPS `0xC3`, only
  in builds with `DMR_KEY_VIEW`). It is never written to the console or log.
- **Delete:** empty the record, after asking.
- **Set as Global TX Key / Global TX Key Off:** the key channels set to Key: Inherit transmit with.
  A channel set to its own key record, or to Off, ignores it. BUILD.md, "Which key a channel transmits with",
  has the details.
- **Wipe All Keys:** erase every record, after you type `WIPE`.

The key field is masked until you press **Show**, and it clears after a verified write. The radio must be in
normal mode.

### Firmware tab

Choose the MD-9600 V5 codec donor. The tab checks it the way the loader will: size, header, SHA-256, and the
codec entry points (with `tools/verify_codec_donor.py`), and says **Compatible** or **Not compatible** with the
reason. The donor is only ever read: the app remembers its path and never copies the file.

- **Build** runs `flash.sh --build-only PROFILE`. Set **Toolchain** to the toolchain's `bin` folder if
  `arm-none-eabi-gcc` is not on `PATH`; the tab says what is missing. **Cancel** stops a build.
- **Flash PROFILE** (the button names the selected profile) runs `flash.sh DONOR PROFILE` after a confirmation. It needs a compatible donor and the
  radio in DFU mode (USB `0483:df11`): power the radio on while holding PTT and the top side button.

While it flashes, two bars track the download (the current flash block, and the whole image), and the console
lists the loader's steps (erasing, then one line per block written).

![A flash in progress: the donor checks passed, the radio in DFU mode, block 0x08040000 at 95% and the whole
flash at 41%](docs/flash-in-progress.png)

### Console

Every command run, the serial commands and replies in hex, and the output of `flash.sh` and the loader.
**Copy**, **Clear** and **Log to file** are above it; **View > Console** shows or hides it, and it can be
undocked. Key bytes never appear in the console or the log: a key shows only as its length, flash reads show
only their size, and the radio's key checks are 16-bit check values, not keys.

### Simulated radio

On the **Radio** menu, or with `--simulate`. It answers like the firmware, including its key table and a sample codeplug, and can act
out the failures `aes_key_tool.py` handles (a refused write, a wrong-bytes write, old firmware, no reply), or be
in DFU mode. **Flash** with the simulated radio only prints the command it would run.

## Development

```sh
cd MDUV380_firmware/tools/gui
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests          # core library and windows, headless
.venv/bin/python run_gui.py --simulate --screenshot out.png --tab Keys   # render the window to a PNG
```

`opentyt_cps/core` has no Qt dependency; `opentyt_cps/ui/theme.py` holds every color, font and size. Radio work
runs on a background queue, so the window never blocks. MIT licence; see Help > Credits for authors and
third-party licences.
