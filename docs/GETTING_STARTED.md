# Getting started: from a stock radio to encrypted calls

This guide takes a **TYT MD-UV390 Plus (10 W)** running TYT's stock firmware, puts OpenTYT on it, loads
encryption keys, and sets up channels to use them. It assumes you are comfortable installing software and
running a few commands. It does not assume you know OpenGD77 or the radio's internals.

Two ways to do each step are shown:

- **The OpenTYT CPS extension**, a desktop app in this repository (`MDUV380_firmware/tools/gui`). It covers
  building, flashing and keys with buttons, and shows every command it runs.
- **The command line**: the scripts the app runs for you.

> **Legal.** Encrypted voice (AES-256 and Enhanced Privacy) is illegal on amateur radio bands in most
> countries. Use it only on channels where you are licensed to transmit encrypted traffic, such as licensed
> commercial or PMR allocations. The firmware is for non-commercial use only: see [`license.txt`](../license.txt).

## Contents

1. [What you need](#1-what-you-need)
2. [Install the software](#2-install-the-software)
3. [Get and check the codec donor](#3-get-and-check-the-codec-donor)
4. [Build the firmware](#4-build-the-firmware)
5. [Put the radio in DFU mode](#5-put-the-radio-in-dfu-mode)
6. [Flash](#6-flash)
7. [First start and the codeplug](#7-first-start-and-the-codeplug)
8. [Load keys](#8-load-keys)
9. [Choose which key each channel uses](#9-choose-which-key-each-channel-uses)
10. [Test with a second radio](#10-test-with-a-second-radio)
11. [Updating later](#11-updating-later)
12. [Security notes](#12-security-notes)
13. [Troubleshooting](#13-troubleshooting)
14. [Command reference](#14-command-reference)

---

## 1. What you need

- **A TYT MD-UV390 Plus, 10 W model.** This firmware is built for that radio only (the OpenGD77
  `MDUV380_10W_PLUS_FW` target). The Plus has its screen, backlight and power-amplifier control signals wired
  differently from other MD-UV380/390 radios. **Do not flash it to a radio that is not a Plus**, whether 5 W or
  an older 10 W model: those take OpenGD77's standard MD-UV380 build.

  **How to tell:** the Plus has a red **"Plus"** sticker on the battery side of the radio. The firmware cannot
  check this for you: the model is chosen when the firmware is built, not detected on the radio, so OpenTYT's
  Firmware info screen says "Plus 10W" on any radio it is flashed to. If there is no Plus sticker, or you are
  not sure, stop here and find out.
- **The TYT two-prong USB programming cable** (for example Amazon ASIN B086YQ87BP). It plugs into the
  accessory jack on the side of the radio.
- **A computer** running Linux or Windows. Both work once the software below is installed; building and
  flashing on Windows is covered in [section 2](#windows). TYT's own programs (its CPS and firmware updater)
  are Windows programs and may not work properly on Linux.
- **The MD-9600 V5 firmware file** from TYT, `MD9600-CSV(2571V5)-V26.45.bin`, used as the codec donor
  ([section 3](#3-get-and-check-the-codec-donor)). You have to get this yourself.
- **For calls:** a second radio with the same keys: another OpenTYT radio, or a stock TYT MD-UV390 using its
  **Universal AES-256** or **Universal RC4** mode (see [which "EP" is which](#which-ep-is-which)).

## 2. Install the software

### On Linux

1. **System packages:** `git`, `make`, `python3` with `venv` (3.10 or newer for the app; the command-line
   tools also run on older Python 3), and the libusb runtime.
   For example `sudo dnf install git make python3 libusb1` on Fedora, or
   `sudo apt install git make python3 python3-venv libusb-1.0-0` on Debian and Ubuntu.

2. **The Arm GNU Toolchain, version 14.2.Rel1** (the compiler, `arm-none-eabi-gcc`). Download the
   `arm-none-eabi` build for your computer from
   [developer.arm.com](https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads), unpack it, and put
   its `bin` folder on your `PATH`, or point the app's **Toolchain** field at it later. Check it:
   ```sh
   arm-none-eabi-gcc --version        # should say 14.2.Rel1
   ```
   This is the version CI builds with. Other versions may build, but the size figures in BUILD.md and the
   tested builds come from 14.2.Rel1.

3. **This repository:**
   ```sh
   git clone https://github.com/yung-megafone/OpenTYT.git
   cd OpenTYT
   ```

4. **Python packages, in a virtual environment.** This one environment covers the app, the key tool and
   the firmware loader:
   ```sh
   python3 -m venv MDUV380_firmware/tools/gui/.venv
   MDUV380_firmware/tools/gui/.venv/bin/pip install -r MDUV380_firmware/tools/gui/requirements.txt
   ```
   That installs PySide6 (the app's window), pyserial (talking to the radio), pyusb and libusb-package (the
   firmware loader), cryptography (the app's Reveal Key) and pytest (the app's tests). If you only want the
   command-line tools, `pip install -r MDUV380_firmware/tools/requirements.txt` is enough (pyserial, pyusb).

5. **USB permissions,** so the tools can reach the radio without `sudo`. The radio appears as two different
   USB devices depending on its mode:

   | Mode | USB ID | Used for |
   | --- | --- | --- |
   | Normal (running the firmware) | `1fc9:0094`, a serial port such as `/dev/ttyACM0` | loading keys, reading the radio |
   | DFU (the bootloader) | `0483:df11` | flashing firmware |

   The bundled udev rule covers normal mode (and adds a `/dev/OpenGD77` link to the serial port). Add one
   more rule for DFU mode:
   ```sh
   sudo cp MDUV380_firmware/tools/udev/99-gd77.rules /etc/udev/rules.d/
   echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="0483", ATTRS{idProduct}=="df11", MODE="0666", GROUP="plugdev"' \
     | sudo tee /etc/udev/rules.d/99-stm32-dfu.rules
   sudo udevadm control --reload-rules
   ```
   Unplug and replug the radio afterwards.

6. **Start the app** (optional, but the rest of this guide uses it):
   ```sh
   MDUV380_firmware/tools/gui/.venv/bin/python MDUV380_firmware/tools/gui/run_gui.py
   ```
   Add `--simulate` to try it without a radio: a simulated radio answers like the real one.

### Windows

- **Keys:** the app's Keys tab and `aes_key_tool.py` work on Windows with Python and pyserial; the radio
  appears as a COM port.
- **Building and flashing:** `flash.sh` is a bash script, so the app's Firmware tab needs bash. Either use
  WSL2 (attach the radio to WSL with `usbipd-win`: `usbipd bind`, then `usbipd attach --wsl`), or build in WSL
  and flash from Windows with the loader directly
  (`python tools\opengd77_stm32_firmware_loader.py -s <donor> -f build\openuv380-10w.bin -m MD-UV380`, from
  `MDUV380_firmware`). The DFU device needs the WinUSB driver bound to `0483:df11` (for example with Zadig)
  while the radio is in DFU mode. If the loader reports no libusb backend, run it through `run_loader.py`
  in `MDUV380_firmware`, which supplies one from libusb-package.

## 3. Get and check the codec donor

DMR voice needs the AMBE+2 vocoder, which is licensed and cannot be included in OpenGD77 or in this
repository. No build of this firmware contains it: the build leaves an empty slot, and the firmware loader
fills it at flash time from TYT's own **MD-9600 V5** firmware, which carries the same codec and the same CPU.

- The file you need is `MD9600-CSV(2571V5)-V26.45.bin`, TYT's MD-9600 V5 firmware, version 26.45.
- **MD-UV390 firmware files do not work as donors**: the codec sits at a different place in them.
- **Never commit or share the donor.** The repository's `.gitignore` already ignores `*.bin`.

The loader accepts the donor only if its SHA-256 is exactly
`d8a653307222e576ee416ab6d4704d14758fa71c1b0e826ffd840f26266cf11f`. With any other file it does not stop:
it quietly flashes **FM-only firmware without DMR**. So check the donor first:

- **In the app:** open the **Firmware** tab and choose the file with **Browse...**. It checks the size,
  the TYT header, the SHA-256 and the codec's entry points, and says **Compatible** or **Not compatible**
  with the reason.
- **On the command line:**
  ```sh
  sha256sum 'MD9600-CSV(2571V5)-V26.45.bin'                          # must match the hash above
  python3 MDUV380_firmware/tools/verify_codec_donor.py 'MD9600-CSV(2571V5)-V26.45.bin'   # VALID / INVALID
  ```

## 4. Build the firmware

Pick a **build profile**. Every profile includes AES-256 and Enhanced Privacy voice.

| Profile | What it adds | Choose it if |
| --- | --- | --- |
| `release` (default) | nothing beyond encrypted voice | you want the plain firmware |
| `full` | encrypted DMR SMS (Messages menu), fast analog scan, the dual screen, the TA2TWC screens | you want the extra features |
| `dev-*` | bench and diagnostic tools | you are developing the firmware (see BUILD.md) |

- **In the app:** choose the profile and press **Build**. The output streams into the console and ends
  with `Built build/openuv380-10w.bin`. If the app says the toolchain is missing, set the **Toolchain**
  field to the toolchain's `bin` folder.
- **On the command line:**
  ```sh
  ./flash.sh --build-only full          # or: cd MDUV380_firmware && make -j$(nproc) PROFILE=full
  ```

The result is `MDUV380_firmware/build/openuv380-10w.bin`. You do not have to build separately before
flashing: Flash builds first.

## 5. Put the radio in DFU mode

Flashing goes through the radio's bootloader (DFU mode). To enter it:

1. Turn the radio off.
2. Hold **PTT** and the **top side button**, and turn the radio on while holding them.
3. Connect the USB cable if it is not already.

The app's mode indicator (top right, and on the Firmware tab) changes to **DFU mode**. On the command line,
`lsusb` lists `0483:df11`. To leave DFU mode without flashing, turn the radio off and on again: entering it
changes nothing.

Once OpenTYT is on the radio, builds with encrypted SMS (`full`, `dev-prov`) can also be sent to DFU mode
over USB, with no buttons: `python3 MDUV380_firmware/tools/dmr_reboot_dfu.py`.

## 6. Flash

Flashing writes the firmware into the radio's processor. The radio's own settings, codeplug and keys live
in a separate flash chip, which is not touched.

- **In the app:** with a **Compatible** donor and the radio in **DFU mode**, press **Flash (Full)** and
  confirm. It runs `flash.sh`: checks the donor, builds, merges the codec, and downloads. Two bars follow
  the download (the current block and the whole image).

  ![A flash in progress](../MDUV380_firmware/tools/gui/docs/flash-in-progress.png)

- **On the command line:**
  ```sh
  ./flash.sh '/path/to/MD9600-CSV(2571V5)-V26.45.bin' full
  ```

**What success looks like:** the loader prints `*** Patching for DMR`, erases, writes, then
`*** 100% complete, now safe to disconnect and/or reboot the radio.` and `*** Finished`. It takes about 15
seconds. **If it prints `Flashing FM Only firmware` instead, the donor was not accepted**: DMR will not work.
Check the donor (section 3) and flash again.

Do not unplug or turn off the radio while it flashes. If a flash is interrupted, the bootloader is still
there: enter DFU mode again and repeat.

After a flash, `flash.sh` also records which build is on the radio (`MDUV380_firmware/.flashed.elf`), for the
developer tools that read the radio's memory. The loader remembers the donor's location in
`~/.gd77firmwareloader.ini`.

## 7. First start and the codeplug

The radio restarts into OpenTYT on its own after the flash (turn it off and on if the screen stays dark).
On USB it now appears as a serial port (`1fc9:0094`, for example `/dev/ttyACM0`), and the app's indicator
shows **Normal mode**.

OpenTYT is OpenGD77 with encryption added, so everything else works as in OpenGD77: channels, zones,
contacts, the codeplug and its programming software. The
[OpenGD77 user guide](https://github.com/LibreDMR/OpenGD77_UserGuide) covers normal operation and
programming the codeplug. Program your channels before setting up their encryption (section 9).

**If the radio came from stock TYT firmware with keys in it:** OpenTYT keeps keys in the same key table
stock TYT firmware uses, so AES-256 keys the radio already held stay in their slots. Press **Read All
Slots** (section 8) to see what is there.

## 8. Load keys

### How keys work here

- The radio has **15 key slots**. Each holds one key: **AES-256** (32 bytes, written as 64 hex characters),
  **Enhanced Privacy** (RC4 with a 40-bit key: 5 bytes, 10 hex characters), or **TYT EP** (16 bytes, 32 hex
  characters); see "Which EP is which" below.
- **A call names its key by slot number,** and the receiving radio decrypts with the key in that slot. So
  **a shared key must sit in the same slot on every radio**: a key in slot 2 here and slot 5 there will not
  work, even though it is the same key.
- Each slot also has a **key-ID style**, which only changes how the slot number is signalled when this radio
  *transmits*; it always accepts either form on receive:
  - **Auto** (default): AES-256 keys send `0xF0` plus the slot number, which is what stock TYT radios use;
    EP keys send the plain slot number. Use Auto with stock TYT radios.
  - **Plain:** the bare slot number 1..15. Try it if radios from other makers do not decrypt you.
  - **0xF_:** `0xF0` plus the slot number, for EP keys as well.

### Which "EP" is which

"Enhanced Privacy" means two different things on these radios:

| Name | Key | OpenTYT |
| --- | --- | --- |
| **MotoTRBO Enhanced Privacy** (Motorola's EP) | 40-bit (10 hex) | **Yes:** OpenTYT's "EP (RC4)" |
| **TYT Universal RC4** (the stock TYT firmware's RC4 mode) | 40-bit (10 hex) | **Yes:** the same scheme as MotoTRBO EP; a stock TYT in Universal RC4 and an OpenTYT radio talk to each other |
| **TYT EP** (the stock TYT firmware's own "Privacy: Enhanced") | 128-bit (32 hex) | **Partly, as "TYT EP":** OpenTYT receives a stock TYT, but a stock TYT does not yet play OpenTYT's transmissions. A different, TYT-specific scheme, and **scrambling, not encryption** (see below) |

So to talk to a stock TYT radio with RC4, set it to **Universal RC4** and use an EP (RC4) key here. A TYT EP key here
lets OpenTYT **listen** to a stock TYT in its own "Enhanced" mode; talking back to it does not work yet.

**About TYT EP.** Its 128-bit key only picks one fixed 49-bit pattern that every voice frame is XORed with, and the
recipe is public, so anyone who works out that pattern hears every call on that key. Treat it as keeping casual
listeners out, not as security; use AES-256 when it matters. It also works differently from AES and EP:

- Nothing on the air marks a TYT EP call, so **the channel decides**. Set the channel's Key to the TYT EP slot
  (or make it the global TX key). That channel then scrambles what it sends and descrambles **every** call it hears,
  so a clear call on it comes out garbled, as on a stock TYT with privacy on. Keep clear traffic on other channels.
- The key-ID style does not apply to TYT EP.
- Encrypted SMS is not available on a TYT EP slot: messages go out in clear.
- **Transmitting to a stock TYT does not work yet:** a stock radio shows an OpenTYT TYT EP call but plays no audio.
  Receiving from one works, with any key. BUILD.md, "TYT EP", has the details and what is still being worked out.

### In the app

Connect the radio in normal mode and open the **Keys** tab. **Radio port** finds the radio by itself; pick
a port only if it chooses the wrong one.

![The Keys tab (simulated radio)](../MDUV380_firmware/tools/gui/docs/keys-tab.png)

1. **Read All Slots.** The table shows each slot's algorithm, a check value for the copy in flash and the
   copy in use, the key-ID style, and which slot is the **Global TX** key. The check values are 16 bits of a
   CRC of the key, not the key; reading them never moves key bytes.
2. **Select a slot,** then choose the **Algorithm**.
3. **Enter the key:** type or paste it, or press **Generate** for a new random key of the chosen algorithm.
   The field is masked; **Show** reveals it. **Keep a copy of a generated key**: every other radio that
   shares it needs the same key in the same slot.
4. Choose the **Key-ID style** (Auto unless you know you need another).
5. **Write Key.** If the slot already holds a key, the app asks first. After writing, it checks the radio's
   copy in flash and in use against the key you sent and reports **VERIFIED**, or **MISMATCH** with what
   differed. The key field clears after a verified write.
6. **Global TX key:** press **Set as Global TX Key** on the slot to use by default (section 9).

Other buttons:

- **Verify:** compares the slot with a key you type, without writing. With the field empty it shows the
  slot's check values.
- **Set Style Only:** changes the slot's key-ID style and keeps its key.
- **Reveal Key:** reads the slot's key back from the radio and puts it in the key field, after asking
  (see [section 12](#12-security-notes)).
- **Global TX Key Off:** channels set to Inherit then transmit in clear.

The console shows every command and reply. Key bytes never appear in it or in its log file: a key shows as
`<64 hex chars hidden>`.

### On the command line

```sh
cd MDUV380_firmware
python3 tools/aes_key_tool.py --show                                         # every slot: kind, check, style
python3 tools/aes_key_tool.py --key <64 hex> --keyid 2                       # AES-256 key into slot 2
python3 tools/aes_key_tool.py --ep-key <10 hex> --keyid 3 --style plain      # EP key into slot 3, plain IDs
python3 tools/aes_key_tool.py --keyid 2 --style tyt                          # change only slot 2's style
python3 tools/aes_key_tool.py --tx-key 2                                     # global TX key = slot 2 (0 = off)
```

Every write is checked the same way and prints `VERIFIED`, or exits with status 1 and an explanation. Add
`--port /dev/ttyACM0` (or `COM4`) if the radio is not found by itself, and `-v` to see the bytes exchanged
(key bytes are not shown).

### On the radio

Keys can also be entered on the radio itself, under **Menu > Options > Crypto** (the Crypto Keys screen).
Green moves on to the next step; Red goes back.

1. **Pick the slot** (the list shows what each holds: AES-256, ARC4, TYT EP, or `---`).
2. **Pick the algorithm:** AES-256, ARC4 (Enhanced Privacy) or TYT EP.
3. **AES-256 and ARC4: pick the key ID** it sends on the air: **Plain** (the slot number) or **TYT (0xF_)**
   (`0xF0` + the slot number, as stock TYT radios send it). TYT EP skips this step: it sends no key ID. If the
   slot already holds a key of that algorithm, **SK2 + Green** changes just the key ID and keeps the key.
4. **Type the key** (0–9 on the keypad, Up/Down for A–F, Left/Right to move) and press Green to save.

**SK2 + Green** on a slot in the list clears it. The same menu sets the **Global TX key** and, on builds with
`DMR_KEY_VIEW` (the default), has a **View key** step that shows a stored key on screen.

## 9. Choose which key each channel uses

Each DMR channel has a **Key** setting, in **Menu > Channel details** on the radio (with the channel
selected). Change it with Left/Right and press Green: the change is saved to the channel straight away and
survives power-off. (The other Channel details fields still only last until power-off unless you hold SK2
while pressing Green, as in standard OpenGD77.)

| Key | The channel uses |
| --- | --- |
| **Inherit** (default) | the **global TX key** |
| **1..15** (shown with the slot's algorithm, e.g. `3 AES-256`) | that slot, whatever the global TX key is |
| **Off** | nothing: always clear |

- **One key for everything:** load it, make it the global TX key, and leave every channel on Inherit.
- **Different keys per channel:** set each channel's Key to its slot (for example Key 1 on channel 1
  and Key 2 on channel 2). The global TX key then only covers channels left on Inherit.
- **Clear channels next to encrypted ones:** set those channels to Off.

From the computer, the same setting is `aes_channel_key.py` (channel numbers start at 1):

```sh
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 5 --slot 2     # channel 5 uses slot 2
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 6 --clear      # channel 6 always clear
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 7 --inherit    # channel 7 follows the global key
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 5 --show
```

Things to know:

- **AES-256 and ARC4 receive need nothing per channel:** the radio decrypts any call whose key it holds (in
  the slot the call names), on any channel. When it joins a call part-way through, it tries the channel's
  key first.
- **TYT EP receive does depend on the channel:** TYT EP calls name no key, so the channel's key decides
  (see "About TYT EP" above).
- **Encrypted SMS** (in `full` builds) follows the same rule as voice.
- **Analog channels and the VFO** show N/A for Key.
- **A channel with its own DMR ID** (OpenGD77's optional per-channel DMR ID) cannot have its own key: that
  feature stores the ID in the same place. It always uses the global TX key.
- **A channel pointing at an empty slot** transmits in clear rather than garbled.

## 10. Test with a second radio

1. Load the same key into the **same slot** on both radios, and set matching channels (same frequency,
   colour code, time slot and talk group, as for any DMR call).
2. Transmit from one radio and listen on the other. Clear audio means the keys match.
3. If the receiver hears nothing or garbled noise:
   - check both radios hold the key in the same slot: **Read All Slots** on each. The same key gives the
     same check value on any radio, so the check values should match;
   - check the transmitting channel really encrypts (its Key setting, or the global TX key);
   - with radios from other makers, try the **Plain** key-ID style on the transmitting radio.

## 11. Updating later

- Pull the latest code (`git pull`), then build and flash as in sections 4 to 6.
- **Keys and the codeplug survive a firmware flash**: they are in the separate flash chip. Press **Read All
  Slots** afterwards to confirm.
- **Going back to stock TYT firmware:** this loader refuses to flash TYT's own firmware files, so use TYT's
  firmware updater (a Windows program), with the radio in DFU mode as in section 5. See
  [Stock TYT firmware and tools](#stock-tyt-firmware-and-tools) below. Because OpenTYT uses the stock key
  table, AES-256 keys loaded here stay in place for the stock firmware. EP slots are stored in a format only
  OpenTYT reads.

### Stock TYT firmware and tools

- **TYT's firmware:** TYT publishes the MD-UV380/390 firmware as a zip,
  <https://www.tyt888.com/uploads/file/20260318/20260318113300_1985.zip>. The files for the Plus models are
  labelled as such; use only those on a Plus.
- **The updater and other binaries** (firmware versions and TYT's tools) are collected in
  <https://github.com/yung-megafone/TYT_MD-UV3X0_fw>.
- **If a stock firmware version misbehaves** (a black screen, for example), try another version. On one
  radio, only version D219.74 worked properly; it is not known whether that is a firmware problem or that
  radio's.
- **TYT's CPS and updater** are Windows programs and may have compatibility problems on Linux: use them on
  Windows.

## 12. Security notes

- **Anyone with the radio and a USB cable can read its keys.** The radio's ordinary memory-read command
  (the one codeplug backups use) reads the key table, and the keys in it are protected only by fixed keys
  that are the same on every radio and published in this repository. The app's **Reveal Key** uses exactly
  this. Codeplug backups made with tools that read the whole flash (CHIRP, for example) contain the keys as
  well. **Treat a lost or stolen radio as a compromised key** and re-key the other radios.
- **The View key menu** shows keys on the radio's screen to anyone holding it. To remove it, build with
  `DMR_KEY_VIEW=0` (see BUILD.md).
- **What the tools keep private:** writing and verifying never send key bytes back from the radio, only
  16-bit check values. The app never writes key bytes to its console or log file. Reveal Key puts a key only
  in its window, after asking.
- **Generate** uses the operating system's secure random source.

## 13. Troubleshooting

| Problem | Likely cause and fix |
| --- | --- |
| The loader prints `Flashing FM Only firmware` | The donor was not accepted (wrong file or changed). Check its SHA-256 (section 3) and flash again. |
| "radio not found", or the app shows **No radio** | The radio is off, not connected, or in DFU mode. For keys it must be in normal mode (`1fc9:0094`). On Linux, check the udev rule (section 2) and replug. |
| The app shows **Normal mode** but you want to flash | Enter DFU mode (section 5). |
| The loader prints `Failed to connect to the device.` | The radio is not in DFU mode, or (Linux) the `0483:df11` udev rule is missing, or (Windows) the WinUSB driver is not bound. |
| "Permission denied" on `/dev/ttyACM0` | The udev rule is not installed, or you have not replugged since. |
| Build: `arm-none-eabi-gcc: command not found` | The toolchain is not on `PATH`: set the app's Toolchain field, or add its `bin` folder to `PATH`. |
| "the radio refused the write (reply 0x2d '-'): nothing was stored" | The radio's write to its flash chip failed. Nothing changed; try again, and power-cycle the radio if it persists. |
| `VERIFIED` is missing and a line says `MISMATCH` | The radio stored something other than the key you sent. Write the key again; if it repeats, power-cycle and retry. |
| "no key-check reply ... firmware without command 0x8D?" | The radio runs an older build. Flash the current firmware. |
| A key-ID style change fails with "no key-ID style support" | Older firmware again: flash the current build. |
| Calls arrive as noise | The key is not in the same slot on both radios, or the keys differ. Compare check values (section 10). |
| The app's console shows a command but the radio does nothing | Another program may have the serial port open (a terminal, CHIRP, or a modem manager probing it). Close it and retry. |

## 14. Command reference

All paths are relative to `MDUV380_firmware/` unless they start with `./`.

| Command | What it does |
| --- | --- |
| `tools/gui/run_gui.py [--simulate]` | The OpenTYT CPS extension (keys, build, flash) |
| `./flash.sh DONOR [PROFILE]` | Check the donor, build, flash (radio in DFU mode) |
| `./flash.sh --build-only [PROFILE]` | Build only |
| `make -j$(nproc) PROFILE=...` | Build only, without `flash.sh` |
| `tools/verify_codec_donor.py DONOR` | Check a codec donor |
| `tools/opengd77_stm32_firmware_loader.py -s DONOR -f build/openuv380-10w.bin -m MD-UV380` | Flash with the loader directly |
| `tools/aes_key_tool.py` | Load, verify and list keys; key-ID style; global TX key |
| `tools/aes_channel_key.py` | A channel's Key setting |
| `tools/dmr_reboot_dfu.py` | Send the radio to DFU mode over USB (builds with encrypted SMS) |
| `tools/fwsym.py --check` | Check that the recorded build matches the radio |

For building with other options, the tests, and the internals, see [BUILD.md](../BUILD.md).
