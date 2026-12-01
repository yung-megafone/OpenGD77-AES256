<!-- SPDX-License-Identifier: MIT -->
# OpenTYT CPS extension

A desktop app for this repository's radio tooling on the TYT MD-UV390 Plus: load and check encryption keys,
check the codec donor, build and flash the firmware, and see every command it runs. It uses
`tools/aes_key_tool.py` as a library and runs `flash.sh`, so it does what the command line does.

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

**Windows:** the Keys tab works with Python and pyserial (the radio is a COM port). The Firmware tab runs
`flash.sh`, a bash script, so it needs bash (WSL2); see the guide for flashing from Windows with the loader.

## The window

**Radio port** finds the radio (USB `1fc9:0094`) by itself; pick a port to override it, or **Simulated
radio** to work without hardware. The mode indicator, at the top right and in the status bar, shows whether
the radio is in **Normal mode** (keys can be loaded) or **DFU mode** (it can be flashed).

### Keys tab

![The Keys tab (simulated radio)](docs/keys-tab.png)

**Read All Slots** lists all 15 slots, as `aes_key_tool.py --show` does: the algorithm, a 16-bit check of
the copy in flash and the copy in use (never the key itself), the key-ID style, and the **Global TX** key,
read from the radio's key table. Right-click the table header to reset the column widths; you can drag
them, and they are remembered.

For the selected slot:

- **Write Key:** write an AES-256 key (64 hex), an EP key (10 hex) or a TYT EP key (32 hex; scrambling, not
  encryption, and work in progress: receive from stock TYT radios only) with its key-ID style (Auto, Plain or 0xF_;
  TYT EP has none), then verify the radio's copy in flash and
  in use. Writing to a slot that holds a key asks first.
- **Generate:** a new random key for the chosen algorithm, from the operating system's secure random source.
  Press **Show** and keep a copy for the other radios that need it (same key, same slot).
- **Verify:** compare the slot with a key you type, without writing; with no key typed, show its checks.
- **Set Style Only:** change the slot's key-ID style and keep its key.
- **Reveal Key:** read the slot's key back from the radio's flash into the key field, after asking. It is
  never written to the console or log. (The radio's ordinary flash read makes this possible for anyone with
  the radio and a cable: see the guide's security notes.)
- **Set as Global TX Key / Global TX Key Off:** the key channels set to Encrypt TX: Inherit transmit with.
  A channel set to its own key slot, or to Off, ignores it. BUILD.md, "Which key a channel transmits with",
  has the details.

The key field is masked until you press **Show**, and it clears after a verified write. The radio must be in
normal mode.

### Firmware tab

Choose the MD-9600 V5 codec donor. The tab checks it the way the loader will: size, header, SHA-256, and the
codec entry points (with `tools/verify_codec_donor.py`), and says **Compatible** or **Not compatible** with the
reason. The donor is only ever read: the app remembers its path and never copies the file.

- **Build** runs `flash.sh --build-only PROFILE`. Set **Toolchain** to the toolchain's `bin` folder if
  `arm-none-eabi-gcc` is not on `PATH`; the tab says what is missing. **Cancel** stops a build.
- **Flash (Full)** runs `flash.sh DONOR PROFILE` after a confirmation. It needs a compatible donor and the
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

On the **Radio** menu, or with `--simulate`. It answers like the firmware, including its key table, and can act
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
