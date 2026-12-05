# Getting started: from a stock radio to encrypted calls

This guide takes a **TYT MD-UV390 Plus (10 W)** running TYT's stock firmware, puts OpenTYT on it, loads
encryption keys, and sets up channels to use them. It assumes you are comfortable installing software and
running a few commands. It does not assume you know OpenGD77 or the radio's internals.

Two ways to do each step are shown:

- **The OpenTYT CPS**, a desktop app in this repository (`MDUV380_firmware/tools/gui`). It covers building,
  flashing, keys and the codeplug (read, back up, edit channels, write) with buttons, and shows every command it
  runs.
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

- **In the app:** with a **Compatible** donor and the radio in **DFU mode**, press **Flash** (it names the profile, e.g. **Flash release**) and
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
contacts and the codeplug. The [OpenGD77 user guide](https://github.com/LibreDMR/OpenGD77_UserGuide) covers
normal operation. Program your channels before setting up their encryption (section 9).

**Back up the codeplug first.** In the app's **Codeplug** tab press **Read from Radio**, then **Save Backup**
(or run `python3 MDUV380_firmware/tools/codeplug.py read backup.otcp`). The tab lists the channels, zones,
contacts and TG lists. To change the codeplug:

- **Channels:** select one and edit it in the panel beside the table, then **Apply**. **New**, **Duplicate** and
  **Delete** are above the table. The editor only accepts frequencies the radio can tune and tones it offers.
- **Callsign, DMR ID, boot text:** **Edit...** in the Radio box.
- **Write to Radio** shows what will change, saves the radio's current codeplug as an automatic backup, writes
  only what differs, checks it, and reboots the radio. To undo, open a backup and Write to Radio.

Zones, contacts and TG lists cannot be edited in the app yet: use the radio's menus or the OpenGD77 CPS for
those for now. The app never writes the calibration data or the radio's settings. See the
[app's README](../MDUV380_firmware/tools/gui/README.md#codeplug-tab) for the details.

**If the radio came from stock TYT firmware with keys in it:** on its first start OpenTYT moves them into
its own key store, keeping their numbers, names and key IDs. Press **Read Keys** (section 8) to see what is
there.

## 8. Load keys

### How keys work here

- The radio holds up to **64 keys**, in **records** numbered 1 to 64. Each record holds one key of one kind:
  **AES-256** (32 bytes, written as 64 hex characters), **ARC4** (Enhanced Privacy, RC4 with a 40-bit key: 10
  hex characters), **TYT EP** (32 hex characters) or **TYT BP** (TYT Basic Privacy, 4 hex characters); see
  "Which EP is which" below. A record also has a **name** (up to 11 characters) to tell keys apart.
- **A call names its key by key ID,** a number from 0 to 255 sent on the air. Each record has its own key ID,
  and the receiving radio decrypts with the record of that algorithm and key ID. So **a shared key needs the
  same key ID on every radio**, whatever record it sits in here: if the other radios call it key 200, give it
  key ID 200.
- A new key gets the usual ID for its kind, which is what stock TYT radios send: **AES-256** `0xF0` plus the
  record number (record 3 sends `0xF3`, that is 243), **ARC4** the record number. Change it whenever the other
  radios use something else. On receive, an ID below 16 is also accepted in its other form (`3` and `0xF3`).
- **TYT BP** sends no key ID: like TYT EP, the channel decides (see below).

### Which "EP" is which

"Enhanced Privacy" means two different things on these radios:

| Name | Key | OpenTYT |
| --- | --- | --- |
| **MotoTRBO Enhanced Privacy** (Motorola's EP) | 40-bit (10 hex) | **Yes:** OpenTYT's "ARC4" |
| **TYT Universal RC4** (the stock TYT firmware's RC4 mode) | 40-bit (10 hex) | **Yes:** the same scheme as MotoTRBO EP; a stock TYT in Universal RC4 and an OpenTYT radio talk to each other |
| **TYT EP** (the stock TYT firmware's own "Privacy: Enhanced") | 128-bit (32 hex) | **Partly, as "TYT EP":** OpenTYT receives a stock TYT, but a stock TYT does not yet play OpenTYT's transmissions. A different, TYT-specific scheme, and **scrambling, not encryption** (see below) |

So to talk to a stock TYT radio with RC4, set it to **Universal RC4** and use an ARC4 key here. A TYT EP key here
lets OpenTYT **listen** to a stock TYT in its own "Enhanced" mode; talking back to it does not work yet.

**About TYT EP.** Its 128-bit key only picks one fixed 49-bit pattern that every voice frame is XORed with, and the
recipe is public, so anyone who works out that pattern hears every call on that key. Treat it as keeping casual
listeners out, not as security; use AES-256 when it matters. It also works differently from AES and EP:

- Nothing on the air marks a TYT EP call, so **the channel decides**. Set the channel's Key to the TYT EP record
  (or make it the global TX key). That channel then scrambles what it sends and descrambles **every** call it hears,
  so a clear call on it comes out garbled, as on a stock TYT with privacy on. Keep clear traffic on other channels.
- Encrypted SMS is not available with a TYT EP or TYT BP key: messages go out in clear.
- **Transmitting to a stock TYT does not work yet:** a stock radio shows an OpenTYT TYT EP call but plays no audio.
  Receiving from one works, with any key. BUILD.md, "TYT EP", has the details and what is still being worked out.

### In the app

Connect the radio in normal mode and open the **Keys** tab. **Radio port** finds the radio by itself; pick
a port only if it chooses the wrong one.

![The Keys tab (simulated radio)](../MDUV380_firmware/tools/gui/docs/keys-tab.png)

1. **Read Keys.** The table shows each record's kind, key ID, name, a check value, and which record is the
   **TX** (global TX) key. The check value is 16 bits of a CRC of the key, not the key; reading it never moves
   key bytes, and the same key gives the same check value on any radio. Untick **Show empty** to hide unused
   records.
2. **Select a record,** then choose the **Kind**.
3. **Enter the key:** type or paste it, or press **Generate** for a new random key of the chosen kind. The field
   is masked; **Show** reveals it. **Keep a copy of a generated key**: every other radio that shares it needs it.
4. Set the **Key ID** (it starts at the kind's usual ID; **Default** puts that back) and a **Name**.
5. **Write.** If the record already holds a key, the app asks first. After writing, it reads the record back
   and checks its kind, key ID, name and key, in flash and in use, and reports **VERIFIED**, or **MISMATCH**
   with what differed. The key field clears after a verified write.
6. **Global TX key:** press **Set as Global TX Key** on the record to use by default (section 9).

To change only a record's key ID or name, select it, leave the key field empty, edit them and press **Write**:
the stored key stays.

Other buttons:

- **Verify:** compares the record with a key you type, by check value, without writing.
- **Reveal Key:** reads the record's key back from the radio and puts it in the key field, after asking
  (see [section 12](#12-security-notes)). Builds without `DMR_KEY_VIEW` do not allow it.
- **Delete:** empties the record, after asking.
- **Global TX Key Off:** channels set to Inherit then transmit in clear.
- **Wipe All Keys:** erases every record, after you type `WIPE`.

The console shows every command and reply. Key bytes never appear in it or in its log file: a key shows as
`<64 hex chars hidden>`.

### On the command line

```sh
cd MDUV380_firmware
python3 tools/aes_key_tool.py --list                                         # every record: kind, ID, name, check
python3 tools/aes_key_tool.py --record 2 --key <64 hex>                      # AES-256 key into record 2 (ID 0xF2)
python3 tools/aes_key_tool.py --record 3 --ep-key <10 hex> --key-id 200 --name Ops   # ARC4, key ID 200
python3 tools/aes_key_tool.py --record 3 --key-id 7                          # change only record 3's key ID
python3 tools/aes_key_tool.py --record 3 --delete                            # empty record 3
python3 tools/aes_key_tool.py --tx-key 2                                     # global TX key = record 2 (0 = off)
```

Every write is checked the same way and prints `VERIFIED`, or exits with status 1 and an explanation. Add
`--port /dev/ttyACM0` (or `COM4`) if the radio is not found by itself, and `-v` to see the bytes exchanged
(key bytes are not shown).

### On the radio

Keys can also be entered on the radio itself, under **Menu > Options > Crypto** (the Crypto Keys screen).
Green moves on to the next step; Red goes back.

1. **Pick the record.** The list shows each record's name (or `Key n`) and what it holds, for example
   `AES 243` (kind and key ID), `TBP`, or `---` when empty. The last row sets the **Global TX key**
   (Left/Right steps through the records that hold a key).
2. **Pick what to do:** a kind (AES-256, ARC4, TYT EP or TYT BP) to enter a new key, **Key ID** to change the
   ID the record sends, or **View key** on builds with `DMR_KEY_VIEW`.
3. **A new key:** type it (0–9 on the keypad, Up/Down for A–F, Left/Right to move) and press Green to save. A
   new record gets its kind's usual key ID.
4. **Key ID:** type the number (0–255), or Up/Down for ±1 and Left/Right for ±16, then Green.

**SK2 + Green** on a record in the list empties it. Names are set from the app or `aes_key_tool.py --name`.

## 9. Choose which key each channel uses

Each DMR channel has a **Key** setting, in **Menu > Channel details** on the radio (with the channel
selected). Change it with Left/Right and press Green: the change is saved to the channel straight away and
survives power-off. (The other Channel details fields still only last until power-off unless you hold SK2
while pressing Green, as in standard OpenGD77.)

| Key | The channel uses |
| --- | --- |
| **Inherit** (default) | the **global TX key** |
| **1..64** (shown with the record's name, or its kind, e.g. `3 Ops`) | that record, whatever the global TX key is |
| **Off** | nothing: always clear |

- **One key for everything:** load it, make it the global TX key, and leave every channel on Inherit.
- **Different keys per channel:** set each channel's Key to its record (for example Key 1 on channel 1
  and Key 2 on channel 2). The global TX key then only covers channels left on Inherit.
- **Clear channels next to encrypted ones:** set those channels to Off.

From the computer, the same setting is `aes_channel_key.py` (channel numbers start at 1):

```sh
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 5 --record 2   # channel 5 uses record 2
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 6 --clear      # channel 6 always clear
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 7 --inherit    # channel 7 follows the global key
python3 MDUV380_firmware/tools/aes_channel_key.py --channel 5 --show
```

Things to know:

- **AES-256 and ARC4 receive need nothing per channel:** the radio decrypts any call whose key it holds (the
  record with the key ID the call names), on any channel. When it joins a call part-way through, it tries the channel's
  key first.
- **TYT EP and TYT BP receive do depend on the channel:** their calls name no key, so the channel's key decides
  (see "About TYT EP" above).
- **Encrypted SMS** (in `full` builds) follows the same rule as voice.
- **Analog channels and the VFO** show N/A for Key.
- **A channel with its own DMR ID** (OpenGD77's optional per-channel DMR ID) cannot have its own key: that
  feature stores the ID in the same place. It always uses the global TX key.
- **A channel pointing at an empty record** transmits in clear rather than garbled.

## 10. Test with a second radio

1. Load the same key with the **same key ID** on both radios, and set matching channels (same frequency,
   colour code, time slot and talk group, as for any DMR call).
2. Transmit from one radio and listen on the other. Clear audio means the keys match.
3. If the receiver hears nothing or garbled noise:
   - check both radios hold the key with the same key ID: **Read Keys** on each. The same key gives the
     same check value on any radio, so the check values should match;
   - check the transmitting channel really encrypts (its Key setting, or the global TX key);
   - with radios from other makers, check which key ID they use for the key (some send `3` where a TYT sends
     `0xF3`) and set the same ID here.

## 11. Updating later

- Pull the latest code (`git pull`), then build and flash as in sections 4 to 6.
- **Keys and the codeplug survive a firmware flash**: they are in the separate flash chip. Press **Read
  Keys** afterwards to confirm.
- **Going back to stock TYT firmware:** this loader refuses to flash TYT's own firmware files, so use TYT's
  firmware updater (a Windows program), with the radio in DFU mode as in section 5. See
  [Stock TYT firmware and tools](#stock-tyt-firmware-and-tools) below. OpenTYT keeps its keys in its own key
  store, which stock firmware does not read: **enter your keys again** in the stock CPS afterwards.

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
| "the radio refused the write: the radio's flash write failed: nothing changed" | The radio's write to its flash chip failed. Nothing changed; try again, and power-cycle the radio if it persists. |
| `VERIFIED` is missing and a line says `MISMATCH` | The radio stored something other than the key you sent. Write the key again; if it repeats, power-cycle and retry. |
| "no key store reply ... predates the key store commands" | The radio runs an older build. Flash the current firmware. |
| "the radio refused the write (record N): ..." | The reason follows: a wrong key length, a TYT BP key of 0000, or a global TX key on an empty record. Nothing changed. |
| The app says the key store was **written by another radio** | Its flash chip, or a full-flash backup, came from another radio: those keys cannot be read here. Load the keys again; the first write starts a fresh store. |
| Calls arrive as noise | The key IDs differ between the radios, or the keys do. Compare key IDs and check values (section 10). |
| The app's console shows a command but the radio does nothing | Another program may have the serial port open (a terminal, CHIRP, or a modem manager probing it). Close it and retry. |

## 14. Command reference

All paths are relative to `MDUV380_firmware/` unless they start with `./`.

| Command | What it does |
| --- | --- |
| `tools/gui/run_gui.py [--simulate]` | The OpenTYT CPS (codeplug, keys, build, flash) |
| `tools/codeplug.py read / show / write FILE` | Back up, print and restore the codeplug (`write --dry-run` shows the changes) |
| `./flash.sh DONOR [PROFILE]` | Check the donor, build, flash (radio in DFU mode) |
| `./flash.sh --build-only [PROFILE]` | Build only |
| `make -j$(nproc) PROFILE=...` | Build only, without `flash.sh` |
| `tools/verify_codec_donor.py DONOR` | Check a codec donor |
| `tools/opengd77_stm32_firmware_loader.py -s DONOR -f build/openuv380-10w.bin -m MD-UV380` | Flash with the loader directly |
| `tools/aes_key_tool.py` | List, load (with key ID and name), verify, delete keys; global TX key |
| `tools/aes_channel_key.py` | A channel's Key setting |
| `tools/dmr_reboot_dfu.py` | Send the radio to DFU mode over USB (builds with encrypted SMS) |
| `tools/fwsym.py --check` | Check that the recorded build matches the radio |

For building with other options, the tests, and the internals, see [BUILD.md](../BUILD.md).
