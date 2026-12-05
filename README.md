# OpenTYT: OpenGD77 with AES-256 and Enhanced Privacy for the TYT MD-UV390 Plus (10W)

[![Based on OpenGD77 R20260131](https://img.shields.io/badge/based_on-OpenGD77_R20260131-2b5797)](https://opengd77.com)
[![Radio: TYT MD-UV390 Plus 10W](https://img.shields.io/badge/radio-TYT_MD--UV390_Plus_10W-555)](docs/GETTING_STARTED.md)
[![Firmware: C](https://img.shields.io/badge/firmware-C-00599C?logo=c&logoColor=white)](MDUV380_firmware)
[![MCU: STM32F405](https://img.shields.io/badge/MCU-STM32F405-03234B?logo=stmicroelectronics&logoColor=white)](BUILD.md)
[![App: Python + PySide6](https://img.shields.io/badge/app-Python_%2B_PySide6-3776AB?logo=python&logoColor=white)](MDUV380_firmware/tools/gui/README.md)
[![Encryption: AES-256 and RC4 EP](https://img.shields.io/badge/encryption-AES--256_%7C_RC4_EP-6a5acd)](#what-it-adds)
[![License: non-commercial](https://img.shields.io/badge/license-non--commercial-c0392b)](license.txt)
[![App license: MIT](https://img.shields.io/badge/app_license-MIT-2e8b57)](MDUV380_firmware/tools/gui)

A fork of [OpenGD77](https://opengd77.com) for the **TYT MD-UV390 Plus (10 W)** that adds encrypted DMR voice
compatible with TYT's own radios: **DMRA AES-256**, interoperable with the stock TYT "Universal" AES-256
firmware, and **Enhanced Privacy (RC4)**, the MotoTRBO scheme that stock TYT radios call Universal RC4.
Stock OpenGD77 has no encryption; this is a
reverse-engineering and interoperability project, not an upstream feature.

It is built on the official OpenGD77 source release **R20260131** for the 10 W Plus target
(`MDUV380_10W_PLUS_FW`). Everything else OpenGD77 does (DMR and FM, hotspot, and so on) is unchanged, and
every build includes the encryption.

## Legal

> [!WARNING]
> Encrypted voice is **illegal on amateur radio bands in most countries**; use it only where you are licensed to
> transmit encrypted traffic, such as licensed commercial or PMR allocations. The source and binaries are
> **non-commercial use only**: see [`license.txt`](license.txt).

## Start here

| You want to | Read |
| --- | --- |
| Go from a stock radio to OpenTYT with keys loaded and channels encrypting | **[docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)** |
| Use the desktop app (codeplug, keys, donor check, build, flash) | [MDUV380_firmware/tools/gui/README.md](MDUV380_firmware/tools/gui/README.md) |
| See where development stands and what comes next | [docs/STATUS.md](docs/STATUS.md) |
| Build with other options, use the tools, run the tests, read how it works | [BUILD.md](BUILD.md) |
| Remote provisioning over DMR (design) | [MDUV380_firmware/PROVISIONING.md](MDUV380_firmware/PROVISIONING.md) |
| Operate the radio (general OpenGD77 use, codeplugs) | [OpenGD77 user guide](https://github.com/LibreDMR/OpenGD77_UserGuide) |

In short:

```sh
./flash.sh '/path/to/MD9600-CSV(2571V5)-V26.45.bin'       # radio in DFU mode: check donor, build, flash
python3 MDUV380_firmware/tools/aes_key_tool.py --record 1 --key <64 hex> --tx-key 1   # load a key, make it the TX key
python3 MDUV380_firmware/tools/codeplug.py read backup.otcp                             # back up the codeplug
```

or do all of it from the app: `python3 MDUV380_firmware/tools/gui/run_gui.py`.

DMR needs the AMBE+2 vocoder, which no OpenGD77 source or build contains: the firmware loader merges it at
flash time from TYT's **MD-9600 V5** firmware, which you supply. **Flash it only to a radio with the red "Plus"
sticker** on its battery side: 5 W and older 10 W MD-UV380/390 radios take OpenGD77's standard build.

## What it adds

- **DMRA AES-256 voice**, transmit and receive (the DMR Association scheme used by Motorola, Hytera and TYT's
  "Universal" mode): AES-256 in OFB mode over the 49-bit AMBE voice parameters, with a 32-bit message
  indicator carried in the PI header and in-band (late entry), and the call announced in the voice LC and the
  late-entry single block.
- **Enhanced Privacy (RC4, 40-bit keys)** voice, transmit and receive: MotoTRBO EP, which is the same scheme
  as the stock TYT firmware's **Universal RC4** (the two interoperate).
- **TYT EP**, the stock TYT firmware's own "Enhanced" mode (128-bit key, 32 hex): **scrambling, not encryption**
  (one fixed 49-bit mask for every frame), keyed by the channel as on a stock TYT. **Work in progress:** OpenTYT
  receives a stock TYT's TYT EP calls, but a stock TYT does not yet play OpenTYT's. See
  [BUILD.md, "Keys"](BUILD.md#keys).
- **TYT Basic Privacy** (16-bit key, 4 hex): the stock TYT firmware's Basic mode, also **scrambling**.
- **64 key records** in OpenTYT's own key store, each with an **editable on-air key ID** (0..255) and a name:
  keys survive reboots and firmware flashes, a power cut during a write cannot lose them, and they are wrapped
  under the radio's chip ID at rest. Load them over USB with verification (`aes_key_tool.py` or the app), or on
  the radio. Keys from the stock key table are moved over on the first boot.
- **Per-channel keys:** each channel transmits with its own key, the global TX key, or in clear.
- **A desktop CPS** (the OpenTYT CPS): read, back up, edit and write the codeplug (channels and the radio's
  identity so far; zones, contacts and TG lists next), load and verify keys, build and flash.
- **Optional, off by default:** encrypted DMR SMS, fast analog scan, the dual screen and the TA2TWC screens
  (the `full` profile), remote provisioning over DMR, and bench diagnostics. See
  [BUILD.md, "Build flags"](BUILD.md#build-flags).

## Status: working on hardware

Validated on real MD-UV390 10W Plus radios, cross-checked with HackRF captures and DSD-FME.

- **TX:** a stock TYT MD-UV390 decodes this firmware's AES-256 transmissions to clear voice.
- **RX:** this firmware decrypts a stock TYT's AES-256 voice, including rapid back-to-back calls (it locks
  each new call's message indicator from the in-band late entry, as a stock receiver does).
- **Keys:** loaded and verified over USB; they persist across reboots and firmware flashes. The 64-record key
  store, its USB commands and the app's Keys tab (read, write, reveal) work on the radio.
- **Codeplug:** the app reads a 338-channel codeplug in about a second, backs it up, writes changes back (only the
  bytes that differ, verified, then the radio reboots) and restores backups.

Where development stands, what is not yet tested on the radio, and what comes next: [docs/STATUS.md](docs/STATUS.md).

## License

This fork inherits the OpenGD77 license: **BSD-3-clause style with a non-commercial clause**. The full text is
in [`license.txt`](license.txt); commercial use of the source or binaries is forbidden. All upstream source files
and copyright headers are preserved. The desktop app in `MDUV380_firmware/tools/gui` and its supporting
modules are new work under the MIT licence (see the SPDX headers in those files).

## Credits

- **OpenGD77**, on which all of this is built, was conceived by Kai DG4KLU and developed by Roger Clark VK3KYY,
  latterly with Daniel F1RMB, Alex DL4LEX, Colin G4EML and many others (lead developer and source gatekeeper:
  Roger VK3KYY). See the upstream project for the full contributor list.
- **dondch** wrote the AES-256 fork: DMRA AES-256 voice and its interoperability with stock TYT radios,
  encrypted SMS, the key store and the key tool.
- **yung-megafone** added Enhanced Privacy (RC4) voice, the 64-record key store with editable key IDs, key
  verification, TYT EP and TYT BP, and the OpenTYT CPS.
- Optional ports of the TA2TWC screens (josephddt/OpenGD77-TA2TWC) and Eren TA3BZC's dual screen.
- The DMRA AES scheme's reference implementation is [DSD-FME](https://github.com/lwvmobile/dsd-fme) by
  lwvmobile.
