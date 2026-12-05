# Where things stand

*Branch `OpenTYT`, 5 December 2026.*

`OpenTYT` is the integration branch. It is where the firmware is being rebuilt piece by piece. Each piece is
measured, so a change that claims to save space or time has a number that moved (`tools/fw_metrics.py`).
`main` is the last published state. The feature branches (`TYT-EP`, `TYT-BP`, `FlashLoader`, `EP`) are merged
in here.

## Done and working on the radio

| Piece | Commits | What it is |
| --- | --- | --- |
| Key store | `d791652`, `7defe20` | 64 key records in their own two flash sectors, each with an on-air key ID (0..255) and a name. Wrapped per radio and power-cut safe. Keys from the stock key table move over on first boot. |
| Key store over USB | `bd81899`, `a195c79` | CPS commands 0xC0..0xC4 (info, list, put, read key, wipe). `aes_key_tool.py` rewritten on them. The app's Keys tab can read, write, reveal and delete records and set the global TX key. |
| Codeplug read and backup | `674fe75` | `tools/codeplug.py` and the app's Codeplug tab read channels, zones, contacts, TG lists, callsign, DMR ID and boot text. Backups are `.otcp` files with a CRC. |
| Codeplug write and restore | `39b9747` | A write sends only the bytes that differ and saves an automatic backup first. It reads every written sector back before rebooting the radio. It never touches calibration, the radio's settings, QuickKeys or VFOs. Restore = open a backup, then write it. |
| Radio identity editing | `39b9747` | Callsign, DMR ID and boot text, from the app. |

| Display emulator | (next commit) | `tools/emu/`: the firmware's UI built for a PC. A script of key presses saves screenshots for the docs, from any profile, with a demo codeplug or a backup. |

## Done, not yet tried on the radio

- **Channel editor** (`46f7b5d`): edit, add, duplicate and delete channels in the app. It accepts only the
  radio's bands (127-178, 190-282, 380-564 MHz) and its 50 CTCSS / 83 DCS tones. Deleting a channel also takes it
  out of its zones. To test it:
  1. Read the radio and save a backup.
  2. Rename a channel and change its colour code. Duplicate an FM channel and give the copy a tone.
  3. Write to Radio, then check both channels on the radio.
  4. Restore the backup.

  After writing channels 1..128 the radio switches to the All Channels zone. That is the firmware's own behaviour.

## Open issues

- **TYT EP transmit (on hold).** OpenTYT receives a stock TYT's TYT EP calls. A stock TYT shows OpenTYT's TYT EP
  calls but stays silent. Everything compared on air matches the stock radio: the voice mask, the headers and
  burst F. A scanner with the key (SDS100 with OpenScanner) does descramble OpenTYT's transmissions. The capture
  set and the analysis tools are on the `TYT-EP` branch (`captures/`, `tools/iq_dsp.py`,
  `tools/tyt_ep_capture_check.py`).
- **TYT BP** is implemented (key kind 4). Whether it interoperates with a stock TYT is not recorded here yet.

## Next, in order

1. Test the channel editor on the radio (above).
2. **CPS editors for the rest of the codeplug:** zones (order, add/remove channels), then contacts, then TG lists.
   Each gets its own commit and a test on the radio.
3. **App polish:** a pass over layout, spacing, column sizes and empty states.
4. **Import:** OpenGD77 CPS codeplug files and CSV.
5. **Later, the CPS as its own repository**, once writing is settled. The plan:
   - move the app with `codeplug.py`, `aes_key_tool.py` and the simulated radio, keeping their history;
   - add a protocol-version check when the app connects;
   - keep the struct cross-check test in the firmware repository;
   - keep flashing a release in the standalone app, but leave building from source to the firmware repository.
6. **Firmware, from the earlier list:**
   - AES-128;
   - MotoTRBO Basic Privacy;
   - perhaps a custom scrambler;
   - POCSAG (needs a hardware modification);
   - TYT EP transmit when there is a new lead.

## Picking it back up

```sh
cd MDUV380_firmware
sh tests/run_all.sh                       # firmware host tests (17 programs)
python3 tests/test_codeplug.py            # codeplug layout, reads and writes (against codeplug.c, trx.c)
python3 tests/test_key_tool.py            # key tool against the simulated radio
python3 tests/test_emu.py                 # the display emulator, every profile
cd tools/gui && QT_QPA_PLATFORM=offscreen python -m pytest tests    # the app, headless
python3 tools/fw_metrics.py measure       # size and memory against metrics/baseline-release.json
```

- **Without a radio:** the app's Radio menu has a **Simulated radio**, also `run_gui.py --simulate`. It answers the
  key store, codeplug read and write commands the way the firmware does. It can also act out a refused write, a
  write that stores the wrong bytes, old firmware, or a radio that never answers.
- **Before building:** check that the app's Firmware tab is not building too. Both use `MDUV380_firmware/build/`,
  and `flash.sh` empties that folder when the profile changes.
- **Where the code is:** the codeplug layout and protocol are in `MDUV380_firmware/tools/codeplug.py`, and the app
  is in `MDUV380_firmware/tools/gui/`. [BUILD.md](../BUILD.md) is the reference for the build, the flags, the
  tools and the key store.
