<!-- SPDX-License-Identifier: MIT -->
# OpenTYT CPS extension

A desktop front end for this repository's radio tooling on the TYT MD-UV390 Plus. Use it instead of running
`tools/aes_key_tool.py` and `flash.sh` from the command line.

```sh
python3 -m venv MDUV380_firmware/tools/gui/.venv
MDUV380_firmware/tools/gui/.venv/bin/pip install -r MDUV380_firmware/tools/gui/requirements.txt
MDUV380_firmware/tools/gui/.venv/bin/python MDUV380_firmware/tools/gui/run_gui.py            # add --simulate for no hardware
```

**Keys tab.** Shows all 15 key slots, as `aes_key_tool.py --show` prints them. For the selected slot you can:
- write an AES-256 key (64 hex) or an EP key (10 hex), with its key-ID style (Auto, Plain or 0xF_)
- generate a random key for the chosen algorithm (64 hex for AES-256, 10 hex for EP), from the OS's secure random source.
  Press Show and keep a copy for the other radios that need it
- reveal a slot's key: read it back from the radio's flash into the key field (asks first; never logged)
- verify a typed key against the slot
- change only the slot's style
- set the global TX key: what channels set to Encrypt TX: Inherit transmit with. A channel set to its own key slot
  or to Off ignores it; BUILD.md, "Which key a channel transmits with", has the details

It asks before overwriting a slot that already holds a key. The radio must be in normal mode (USB `1fc9:0094`).

**Firmware tab.** You choose the MD-9600 V5 codec donor. The tab checks it the way the loader will: size,
header, SHA-256, and the codec entry points, using `tools/verify_codec_donor.py`. **Build** runs
`flash.sh --build-only PROFILE`. **Flash (Full)** runs `flash.sh DONOR PROFILE`, and needs the radio in DFU
mode (USB `0483:df11`). To get there, power the radio on while holding PTT and the top side button. The donor
is only ever read: the tool remembers its path and never copies the file.

While it flashes, two bars track the download: the current flash block, and the whole image. The console lists
the loader's steps (erasing, then one line per block written).

![A flash in progress: the donor checks passed, the radio in DFU mode, block 0x08040000 at 95% and the whole
flash at 41%](docs/flash-in-progress.png)

**Console.** Shows every command run, the serial command and reply bytes in hex, and the output of
`flash.sh` and the loader. **Copy**, **Clear** and **Log to file** are above it. Key bytes never appear in the
console or the log: a key shows only as its length, and the radio replies with 16-bit check values, not keys.

**Simulated radio.** On the Radio menu, or with `--simulate`. It answers like the firmware, and can also act
out the failures `aes_key_tool.py` handles: a refused write, a wrong-bytes write, old firmware and no reply.

**Tests.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests` from this folder covers the core
library and the windows, run headless.

`opentyt_cps/core` has no Qt dependency. `opentyt_cps/ui/theme.py` holds every color and font. MIT licence.
See Help > Credits for authors and third-party licences.
