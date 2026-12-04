# Over-the-air captures

Radio recordings of encrypted and scrambled DMR calls from stock TYT MD-UV390 Plus radios and from
[OpenTYT](https://github.com/yung-megafone/OpenTYT), so that anyone can check an implementation against
real transmissions without flashing a radio. This page says how to record, name, document and check them.

| Dataset | Contents |
| --- | --- |
| [`tyt-ep/`](tyt-ep/README.md) | **TYT EP** (the stock TYT firmware's own "Privacy: Enhanced" mode, 128-bit key): a stock D219.074 radio with five keys and OpenTYT with four of them, as 48 kS/s I/Q, dsd-fme logs, symbol captures and per-frame CSVs |

> [!WARNING]
> **Every key in these datasets is a public test key.** Anyone who has a capture and its key can listen to it.
> Never record with a key you use on air, and never add such a recording here.

## What is in a capture folder

One folder per key, named after the key (32 hex digits for TYT EP). For each recording (`<prefix>_<key>`):

```text
6A14C6344722573D781E4C3B063A274F/
    TYT-EP_6A14C6344722573D781E4C3B063A274F.iq48k.wav    stock TYT transmitting: 48 kS/s I/Q
    TYT-EP_6A14C6344722573D781E4C3B063A274F.dsd.log      dsd-fme's output (-Z: every voice frame's bits)
    TYT-EP_6A14C6344722573D781E4C3B063A274F.sym          dsd-fme symbol capture (-c: one dibit per byte)
    TYT-EP_6A14C6344722573D781E4C3B063A274F.frames.csv   every voice frame, scrambled and unscrambled
    OTEP_6A14C6344722573D781E4C3B063A274F.…              the same for OpenTYT transmitting
    capture.txt                                          notes: how it was recorded (template below)
```

| Prefix | Transmitting radio |
| --- | --- |
| `TYT-EP_` | Stock TYT firmware, Privacy set to Enhanced |
| `OTEP_` | OpenTYT, with the key loaded as a TYT EP key |

If you add another kind of recording, give it a new prefix and say what it is in `capture.txt`.

**The folder name is the key that was meant to be set, not proof that it was.** Writing a key to a stock
TYT is a separate step from writing the codeplug, and a key that did not take leaves the radio on its old
key with nothing on screen to show it. Check each recording with the key-check script
([below](#checking-which-key-a-capture-really-used)) before relying on its name.

### File format

Each `.wav` is an **I/Q recording** from an SDR, not audio: 2 channels of 16-bit signed samples, I on the
left channel and Q on the right.

- **In this repository (`.iq48k.wav`):** 48 kS/s, the DMR carrier moved to 0 Hz and filtered to ±8 kHz.
  This keeps everything a DMR decoder uses at about 5 MB a recording; the original wideband recordings are
  hundreds of megabytes each, too big for git. `MDUV380_firmware/tools/iq_dsp.py narrow` makes these from a
  wideband recording.
- **As recorded:** at the SDR's rate (2.4 MS/s for the TYT EP set), with the signal **off-centre** (about
  200 kHz above the centre frequency), clear of the SDR's DC spike. `capture.txt` gives the centre frequency
  and the offset. Keep the originals; they can be shared separately (for example as release files).

`.frames.csv` columns: `index` (order in the recording), `ambe` (dsd-fme's 14 hex digits: the 49 bits then 7
zero bits), `err_c0` and `err_c1` (errors dsd-fme corrected in the first two code words), `bits49` (the 49
bits, b0 first, as 13 hex digits), `unscrambled49` (`bits49` XOR the verified key's mask).

To decode one yourself: FM-demodulate the carrier to 48 kHz audio (`iq_dsp.py fm`), then run
[dsd-fme](https://github.com/lwvmobile/dsd-fme) on it, for example
`dsd-fme -fs -i call.fm.wav -s 48000 -o null -Z` (`-Z` prints every voice frame's AMBE bits). To hear the
voice, add the key: `-5 'XXXXXXXXXXXXXXXX YYYYYYYYYYYYYYYY'`, the 32 hex digits split into two halves with
a space between them. The key-check script does the demodulation and decoding for you.

## Notes file (`capture.txt`)

One `capture.txt` per folder, covering the recordings in it. If the recordings in a folder differ in more
than the transmitting radio, add a section per file or put a `<recording name>.txt` beside each one. The
key-check script reads every `key = …` line as a key to try.

```ini
# Example values: replace them with your own, and delete any line you don't know.
# --- what was transmitted ---
key           = 6A14C6344722573D781E4C3B063A274F
key_read_back = yes            # the key was read back from the radio after writing it and matched
privacy_no    = 8              # stock: the Privacy No. on the channel. OpenTYT: the key slot
talkgroup     = 69520
source_id     = 420            # the transmitting radio's DMR ID; list both if both radios transmitted
slot          = 1              # timeslot; simplex
colour_code   = 12

# --- the radios ---
tx_radio      = stock TYT MD-UV390 Plus 10W, firmware <version>   # OpenTYT: give the commit and build flags
rx_radio      = stock TYT MD-UV390 Plus 10W, Privacy No. 8, same key
rx_result     = muted          # what the receiving radio did: played / muted / garbled / showed the call only
other_rx      = SDS100 (OpenScanner), key loaded: played clear   # any other receiver and what it did

# --- the recording ---
sdr           = HackRF One
centre_hz     = 446000000
carrier_offset_hz = +200000
sample_rate   = 2400000
gain          = LNA 24, VGA 20
date          = 2026-12-04
notes         = three key-ups of about 3 s each, counting one to ten
```

Leave out anything you don't know rather than guessing; an empty field is more useful than a wrong one.

## How to record

1. **Use a test key.** Use 00…01, FFFF…FFFF, or another key you will never use for real traffic.
2. **Write the key, then read it back** from the radio and check that it matches before transmitting. On a
   stock TYT, write the key itself, not just the codeplug; read it back the same way.
3. **Change one thing at a time.** To compare keys, keep the same Privacy No., channel, talkgroup and radio,
   and change only the key. To compare Privacy Nos., keep the key.
4. **Key up several times, about 2–3 seconds each, speaking.** Every call start and end carries
   signalling, so several short calls show more of it than one long one. Speech is needed: the key check
   works on the voice frames, and a call with no speech in it can't be checked.
5. **Note what the receiving radio did** for each recording: played the voice, showed the call but stayed
   muted, or played garble.
6. **Start the recording before the first key-up and stop it after the last.** Keep it to about 30 seconds
   so the files stay a manageable size.

## Checking which key a capture really used

`tyt_ep_capture_check.py`, in the [OpenTYT repository](https://github.com/yung-megafone/OpenTYT) at
`MDUV380_firmware/tools/` (on the `TYT-EP` branch until that is merged), works out from the voice itself which
key a recording was scrambled with:

```sh
python3 MDUV380_firmware/tools/tyt_ep_capture_check.py path/to/captures/        # every .wav below
python3 MDUV380_firmware/tools/tyt_ep_capture_check.py call.wav --key 0011…EEFF  # try an extra key
```

It needs Python 3, `numpy` (for I/Q recordings) and `dsd-fme` on the `PATH` (or `--dsd /path/to/dsd-fme`). It
reads wideband or 48 kS/s I/Q, 48 kHz FM-demodulated audio, and dsd-fme `-Z` logs. It writes nothing beside
the captures unless asked: `--work DIR` keeps the demodulated audio and dsd-fme logs, `--frames DIR` writes
each recording's `.frames.csv`, and `--json` gives one machine-readable line per capture.

It tries the key in the folder or file name, every `key =` line in the notes, any `--key`, the two public
test keys and "no key", and prints for example:

```text
checking 6A14C6344722573D781E4C3B063A274F/TYT-EP_6A14C6344722573D781E4C3B063A274F.wav ...
  I/Q 2400000 S/s, 29.6 s; carrier at +200.2 kHz from centre
  voice frames: 558 (553 clean)
  target / source:            69520 / 420 x34
  single burst (Privacy No.): 4AF x31
  burst F raw bits:           D637BA7D x30, D237BA7D x1
  scores (mean log-likelihood per frame; higher is better):
      -32.32  00000000000000000000000000000001 (test key)
      -33.92  no key
      -34.65  FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF (test key)
      -37.69  6A14C6344722573D781E4C3B063A274F (name)
      -32.70  best of 500 random masks (median -35.60)
  RESULT: MATCHES 00000000000000000000000000000001 (test key)
```

That example is a real finding: a recording filed under 6A14… was in fact scrambled with 00…01, because
the new key never reached the radio.

| Result | Meaning |
| --- | --- |
| `MATCHES <key>` | The recording was scrambled with that key. |
| `NO CANDIDATE MATCHES` | Scrambled with a key that is not in the list, or not TYT EP at all. |
| `CLEAR VOICE` | Not scrambled. |
| `UNCLEAR` | Too little speech (under about 150 clean voice frames) to tell. Record longer. |

**How it works:** TYT EP XORs every voice frame's 49 AMBE+2 bits with one fixed mask derived from the
key. Clear speech has strongly biased bits, so the right key turns the frames back into something that
looks like speech, and every other key does not. Each key is scored against a model of clear speech and
against 500 random masks. A key matches only if it beats all of them, and beats the next key by a clear
margin.

The signalling lines show what dsd-fme read. The **single burst** value is the Privacy No. The **burst F
raw bits** are the 32 bits a stock TYT sends in the last voice burst of each superframe; on D219.074 they are
the same for every key (see the [TYT EP dataset](tyt-ep/README.md)).
