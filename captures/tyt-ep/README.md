# TYT EP captures: stock TYT and OpenTYT

Over-the-air recordings of **TYT EP** calls (the stock TYT firmware's "Privacy: Enhanced" mode, 128-bit
key): a stock TYT MD-UV390 Plus on firmware D219.074 with five keys, and OpenTYT with four of the same
keys. They let you check a TYT EP implementation against real transmissions without flashing a radio. They
are also the evidence for the open problem below: stock radios do not yet play OpenTYT's TYT EP calls.

How the files are laid out and made, and how to add recordings: [../README.md](../README.md).

> [!WARNING]
> All five keys are public test keys. Anyone can decode these recordings; that is the point.

## Setup (common to every recording)

| | |
| --- | --- |
| Frequency | 457.600 MHz, DMR simplex (DCDM off), colour code 12, group call to talkgroup 69520 |
| Privacy slot | Privacy No. 8 (stock), key slot 8 (OpenTYT) |
| Stock radio | TYT MD-UV390 Plus 10W, firmware D219.074, codeplug V02.39, DMR ID 420, Privacy: Enhanced, No. 8 |
| OpenTYT radio | MD-UV390 Plus 10W, OpenTYT `TYT-EP` branch at `f806487`, `PROFILE=full` plus the test option `TYT_EP_TX_SB_RAW=0xD637BB7D`, DMR ID 69, TYT EP key in slot 8, channel Encrypt TX = 8 |
| Recording | SDR I/Q at 2.4 MS/s, the carrier about 200 kHz above the centre; stored here cut to 48 kS/s I/Q around the carrier |
| Speech | "TYT EP Test 123, 123" and similar, several key-ups per recording |

## The recordings

Each recording's key was confirmed from its voice with `tyt_ep_capture_check.py` (each matched its key and no
other, above the best of 500 random masks).

| Key | Stock (`TYT-EP_`) | OpenTYT (`OTEP_`) |
| --- | --- | --- |
| `00000000000000000000000000000001` | 26.1 s, 594 voice frames, key confirmed | 26.0 s, 558 frames, key confirmed |
| `FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF` | 23.1 s, 666 frames, key confirmed | 27.2 s, 522 frames, key confirmed |
| `00112233445566778899AABBCCDDEEFF` | 22.4 s, 648 frames, key confirmed | none |
| `6A14C6344722573D781E4C3B063A274F` | 22.4 s, 594 frames, key confirmed | 25.4 s, 648 frames, key confirmed |
| `ED465765FE4A4E3E6453AA456A45F63E` | 21.8 s, 594 frames, key confirmed | 22.4 s, 684 frames, key confirmed |

## What they show

- **The scheme.** Every voice frame's 49 AMBE+2 bits are XORed with one mask: the first 49 bits of
  AES-128 under the fixed key `6e028d8acaeb9bbe4272fb82645631fa` of the 16 key bytes in reverse order
  (`MDUV380_firmware/tools/tyt_ep_keystream.py` prints it). Each `.frames.csv` has the frames before and
  after; dsd-fme's own TYT EP decoder (`-5`) plays them.
- **Signalling, stock D219.074:** no PI header; voice LC with FLCO 0, FID 0, service options 0; the single
  burst value `0x4AF` for Privacy No. 8. Burst F carries the same 32 bits, `D637BA7D`, with **every** key.
- **OpenTYT against stock:** the same header bursts, burst sequence, embedded LC (with a valid checksum)
  and voice scrambling. Two things differ: the source ID (69 and 420), and burst F, which these OpenTYT
  recordings send as `D637BB7D` (one bit apart). That value came from an earlier capture of the same stock
  radio, before the recordings in this dataset.

## The open problem

A stock D219.074 radio on Privacy No. 8 with the same key **shows OpenTYT's TYT EP call but stays muted.**
It does the same with a later OpenTYT build that sends stock's exact `D637BA7D` in burst F. Meanwhile:

- OpenTYT plays the stock radio's TYT EP calls.
- An SDS100 (OpenScanner) with the key descrambles OpenTYT's TYT EP calls.
- The stock radio plays OpenTYT's clear calls.

It has not been tested whether this stock radio plays a TYT EP call from another *stock* radio. That would
tell an OpenTYT problem apart from the receiver's setup. If you have two stock radios, a recording of
such a call would help most.

## Reproducing

```sh
# key check, signalling summary and frame CSVs (needs numpy and dsd-fme)
python3 MDUV380_firmware/tools/tyt_ep_capture_check.py captures/tyt-ep/ --frames /tmp/frames

# listen: demodulate, then dsd-fme with the key split into two halves
python3 MDUV380_firmware/tools/iq_dsp.py fm captures/tyt-ep/ED465765FE4A4E3E6453AA456A45F63E/TYT-EP_ED465765FE4A4E3E6453AA456A45F63E.iq48k.wav call.fm.wav
dsd-fme -fs -i call.fm.wav -s 48000 -5 'ED465765FE4A4E3E 6453AA456A45F63E'
```

The `.dsd.log` and `.sym` files came from dsd-fme (AW 2026-89-g85266d7) run as
`dsd-fme -fs -i <fm.wav> -s 48000 -o null -Z -c <name>.sym` on audio from `iq_dsp.py fm`.
