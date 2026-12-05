#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Which TYT EP key was a capture really scrambled with? Checks it from the voice itself, so a key that
never reached the radio, or a mislabelled folder, shows up.

    python3 tyt_ep_capture_check.py CAPTURE [CAPTURE ...] [--key HEX ...] [--dsd PATH] [--json] [--frames DIR]

CAPTURE is any of:
  - an I/Q recording: a 2-channel 16-bit WAV (I left, Q right), either wideband at a multiple of 480 kS/s
    (e.g. 2.4 MS/s), where the strongest DMR-like carrier away from the centre spike is used (or the one at
    --offset-hz), or 48 kS/s centred on the carrier (as iq_dsp.py narrow writes it). It is FM-demodulated
    here (iq_dsp.py; needs numpy).
  - an FM-demodulated recording: a 1-channel WAV at 48 kHz (discriminator audio).
  - a dsd-fme console log (text) made with -Z, which lists each voice frame as "AMBE xxxxxxxxxxxxxx".
  - a folder: every .wav in it and below.

WAVs are decoded with dsd-fme (https://github.com/lwvmobile/dsd-fme), which must be installed; give its
path with --dsd if it is not on PATH. Nothing is written next to the captures: intermediate files go to a
temporary folder (or to --work DIR, kept).

Candidate keys, each tried against the capture:
  - every --key HEX (32 hex digits),
  - a 32-hex-digit run in the capture's file or folder name,
  - every "key = HEX" line in a notes file (capture.txt, notes.txt or <capture>.txt) beside the capture,
  - the public test keys 00..01 and FF..FF, and "no key" (clear voice).

How it decides: TYT EP XORs every voice frame's 49 AMBE+2 bits with one fixed mask derived from the key
(see tyt_ep_keystream.py). Clear speech has strongly biased bits (the pitch and gain bits especially), so
undoing the right mask gives frames that look like speech, and any other mask does not. Each candidate is
scored by the mean log-likelihood per frame of the unmasked frames under a model of clear AMBE+2 speech
(below; higher, i.e. closer to zero, is better), and compared with the best of 500 random masks. A key
MATCHES when it scores above every random mask and clearly above every other candidate. Short captures
(under ~150 clean frames, about 3 s of speech) can come out UNCLEAR.

It also prints what dsd-fme read from the signalling: source and target IDs, the single-burst value
(the Privacy No.) and the raw 32 bits of burst F.

--frames DIR writes <capture>.frames.csv there: every voice frame dsd-fme printed, in order, with its error
counts, its 49 bits, and those bits unscrambled with the matching key (when one matched).
"""
import argparse
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import iq_dsp  # noqa: E402
import tyt_ep_keystream  # noqa: E402

# P(bit i = 1) for clear AMBE+2 voice, bits b0..b48 in dsd-fme ambe_d order. Measured from 2346 frames
# of OpenTYT TYT EP transmissions (four keys, unscrambled with their known masks). Speaker-dependent in
# detail, but the strong biases (b0, b1, b7, b8, b35) hold for speech in general.
CLEAR_MODEL = [
    0.836, 0.704, 0.553, 0.524, 0.673, 0.345, 0.337, 0.216, 0.153, 0.385, 0.580, 0.514, 0.644, 0.654,
    0.606, 0.437, 0.499, 0.477, 0.590, 0.631, 0.534, 0.498, 0.501, 0.551, 0.419, 0.464, 0.454, 0.459,
    0.572, 0.498, 0.627, 0.556, 0.564, 0.482, 0.367, 0.246, 0.501, 0.577, 0.487, 0.467, 0.409, 0.459,
    0.465, 0.527, 0.539, 0.469, 0.547, 0.534, 0.571,
]
PUBLIC_TEST_KEYS = ["00000000000000000000000000000001", "FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF"]
NOTES_NAMES = ("capture.txt", "notes.txt")
RANDOM_MASKS = 500
MIN_FRAMES = 150
MARGIN = 0.5            # how far (per frame) the match must beat the next candidate

ANSI = re.compile(r"\x1b\[[0-9;]*m")
HEX32 = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{32})(?![0-9A-Fa-f])")


# ---- frames and signalling from a dsd-fme log ------------------------------------------------------------

def parse_dsd_log(text):
    """-> (frames, info). frames: 49-bit ints of clean voice frames (no uncorrected errors in the first
    Golay word, at most one in the second). info: the most common signalling values dsd-fme printed."""
    text = ANSI.sub("", text)
    rows = frame_rows(text)
    frames = [int(h, 16) >> 7 for h, e1, e2 in rows if e1 == 0 and e2 <= 1]
    total = len(re.findall(r"AMBE [0-9A-Fa-f]{14}", text))

    def common(pattern):
        c = Counter(re.findall(pattern, text))
        return [{"value": v if isinstance(v, str) else " / ".join(v), "count": n} for v, n in c.most_common(3)]

    info = {
        "voice_frames": total,
        "clean_frames": len(frames),
        "calls": common(r"TGT=(\d+) SRC=(\d+)"),
        "single_burst": common(r"SB: [01]+ - ([0-9A-Fa-f]+)"),
        "burst_f_raw": common(r"SB/RC[^\n]*?I:([0-9A-Fa-f]{8})"),
    }
    return frames, info


def frame_rows(text):
    """Every voice frame dsd-fme -Z printed, in order: (14 hex digits as printed, errors C0, errors C1)."""
    return [(h.upper(), int(e1), int(e2))
            for h, e1, e2 in re.findall(r"AMBE ([0-9A-Fa-f]{14}) err = \[(\d+)\] \[(\d+)\]", ANSI.sub("", text))]


def write_frames_csv(path, text, key_hex):
    """<capture>.frames.csv: index, ambe (dsd-fme's 14 hex digits: 49 bits then 7 zero bits), err_c0, err_c1,
    bits49 (13 hex digits, b0 first), unscrambled49 (bits49 XOR the key's mask; empty without a key)."""
    m = mask_int(key_hex) if key_hex else None
    with open(path, "w") as f:
        f.write("index,ambe,err_c0,err_c1,bits49,unscrambled49\n")
        for i, (h, e1, e2) in enumerate(frame_rows(text)):
            v = int(h, 16) >> 7
            f.write("%d,%s,%d,%d,%013X,%s\n" % (i, h, e1, e2, v, "%013X" % (v ^ m) if m is not None else ""))


# ---- scoring ---------------------------------------------------------------------------------------------

def mask_int(key_hex):
    return int("".join(map(str, tyt_ep_keystream.mask_bits(bytes.fromhex(key_hex)))), 2)


def score(frames, mask, model=CLEAR_MODEL):
    """Mean log-likelihood per frame of (frame XOR mask) under the clear-speech bit model."""
    logs = [(math.log(1 - p), math.log(p)) for p in model]
    total = 0.0
    for v in frames:
        u = v ^ mask
        for i in range(49):
            total += logs[i][(u >> (48 - i)) & 1]
    return total / len(frames)


def check(frames, candidates, seed=1):
    """candidates: {label: key_hex or None (no key)}. Returns a result dict."""
    rng = random.Random(seed)
    rand = sorted(score(frames, rng.getrandbits(49)) for _ in range(RANDOM_MASKS))
    scored = sorted(((score(frames, 0 if k is None else mask_int(k)), label) for label, k in candidates.items()),
                    reverse=True)
    best_score, best = scored[0]
    runner_up = scored[1][0] if len(scored) > 1 else rand[-1]
    if len(frames) < MIN_FRAMES:
        verdict = "UNCLEAR (only %d clean frames)" % len(frames)
    elif best_score > rand[-1] and best_score - runner_up >= MARGIN:
        verdict = "CLEAR VOICE (not scrambled)" if candidates[best] is None else "MATCHES %s" % best
    else:
        verdict = "NO CANDIDATE MATCHES (a key not in the list, or not TYT EP)"
    return {
        "verdict": verdict,
        "scores": [{"candidate": label, "score": round(s, 2)} for s, label in scored],
        "random_median": round(rand[len(rand) // 2], 2),
        "random_best": round(rand[-1], 2),
    }


# ---- candidates ------------------------------------------------------------------------------------------

def norm_key(text):
    return tyt_ep_keystream.parse_key(text).hex().upper()


def candidates_for(path, extra_keys):
    keys = []                                  # (key, where it came from)
    for k in extra_keys:
        keys.append((norm_key(k), "--key"))
    parent = os.path.dirname(os.path.abspath(path))
    for part in (os.path.basename(path), os.path.basename(parent)):
        for m in HEX32.findall(part):
            keys.append((m.upper(), "name"))
    stem = os.path.splitext(path)[0]
    for notes in [os.path.join(parent, n) for n in NOTES_NAMES] + [stem + ".txt"]:
        if os.path.isfile(notes) and os.path.abspath(notes) != os.path.abspath(path):
            with open(notes, errors="replace") as f:
                for line in f:
                    m = re.match(r"\s*key\s*[=:]\s*(.+?)\s*(#.*)?$", line, re.IGNORECASE)
                    if m:
                        try:
                            keys.append((norm_key(m.group(1)), "notes"))
                        except ValueError:
                            pass
    for k in PUBLIC_TEST_KEYS:
        keys.append((k, "test key"))
    out, seen = {"no key": None}, set()
    for k, src in keys:
        if k not in seen:
            seen.add(k)
            out["%s (%s)" % (k, src)] = k
    return out


# ---- I/Q and dsd-fme -------------------------------------------------------------------------------------

def run_dsd(dsd, fm_wav, log_path):
    cmd = [dsd, "-fs", "-i", fm_wav, "-s", "48000", "-o", "null", "-Z"]
    with open(log_path, "w") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, check=False)
    with open(log_path, errors="replace") as f:
        return f.read()


def frames_from(path, args, work, log):
    """-> (frames, info, dsd-fme log text) for one capture file."""
    if not path.lower().endswith(".wav"):
        with open(path, errors="replace") as f:
            text = f.read()
        return parse_dsd_log(text) + (text,)
    with wave.open(path) as w:
        channels, rate = w.getnchannels(), w.getframerate()
    stem = os.path.join(work, os.path.splitext(os.path.basename(path))[0])
    if channels == 2:
        fm = stem + ".fm.wav"
        offset = iq_dsp.write_fm(path, fm, args.offset_hz)
        log("  I/Q %d S/s, %.1f s; carrier at %+.1f kHz from centre" % (rate, iq_dsp.info(path)[1], offset / 1e3))
    elif channels == 1 and rate == 48000:
        fm = path
    else:
        sys.exit("%s: expected 2-channel I/Q or 1-channel 48 kHz audio, got %d ch at %d Hz" % (path, channels, rate))
    dsd = shutil.which(args.dsd) or (args.dsd if os.path.isfile(args.dsd) else None)
    if not dsd:
        sys.exit("dsd-fme not found: install it, or give its path with --dsd")
    text = run_dsd(dsd, fm, stem + ".dsd.log")
    return parse_dsd_log(text) + (text,)


# ---- main ------------------------------------------------------------------------------------------------

def expand(paths):
    for p in paths:
        if os.path.isdir(p):
            for root, _, files in sorted(os.walk(p)):
                for f in sorted(files):
                    if f.lower().endswith(".wav") and not f.lower().endswith(".fm.wav"):
                        yield os.path.join(root, f)
        else:
            yield p


def report(frames, info, result):
    print("  voice frames: %d (%d clean)" % (info["voice_frames"], info["clean_frames"]))
    for name, label in (("calls", "target / source"), ("single_burst", "single burst (Privacy No.)"),
                        ("burst_f_raw", "burst F raw bits")):
        if info[name]:
            print("  %-27s %s" % (label + ":", ", ".join("%s x%d" % (d["value"], d["count"]) for d in info[name])))
    if result is None:
        print("  RESULT: no clean voice frames: not a DMR voice capture, or the demodulation failed\n")
        return
    print("  scores (mean log-likelihood per frame; higher is better):")
    for s in result["scores"]:
        print("    %8.2f  %s" % (s["score"], s["candidate"]))
    print("    %8.2f  best of %d random masks (median %.2f)" % (result["random_best"], RANDOM_MASKS, result["random_median"]))
    print("  RESULT: %s\n" % result["verdict"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n\n".join(__doc__.split("\n\n")[2:]))
    ap.add_argument("captures", nargs="+", help="I/Q WAV, 48 kHz FM WAV, dsd-fme log, or folder")
    ap.add_argument("--key", action="append", default=[], help="a candidate key (32 hex digits); repeatable")
    ap.add_argument("--dsd", default="dsd-fme", help="dsd-fme executable (default: dsd-fme on PATH)")
    ap.add_argument("--offset-hz", type=float, help="I/Q: carrier offset from centre, instead of searching")
    ap.add_argument("--work", help="keep the demodulated audio and dsd-fme logs in this folder")
    ap.add_argument("--json", action="store_true", help="print one JSON object per capture instead")
    ap.add_argument("--frames", metavar="DIR", help="write <capture>.frames.csv (every voice frame) into DIR")
    args = ap.parse_args(argv)
    for k in args.key:
        try:
            norm_key(k)
        except ValueError as e:
            ap.error(str(e))
    tyt_ep_keystream.self_test()
    work = args.work or tempfile.mkdtemp(prefix="tyt_ep_check_")
    os.makedirs(work, exist_ok=True)
    log = (lambda *a: print(*a, file=sys.stderr)) if args.json else print
    try:
        for path in expand(args.captures):
            if not args.json:
                print("checking %s ..." % path)
            frames, info, text = frames_from(path, args, work, log)
            cands = candidates_for(path, args.key)
            result = check(frames, cands) if frames else None
            if args.frames:
                os.makedirs(args.frames, exist_ok=True)
                matched = result["verdict"][len("MATCHES "):] if result and result["verdict"].startswith("MATCHES ") else None
                name = os.path.splitext(os.path.basename(path))[0]
                for suffix in (".iq48k", ".dsd"):
                    name = name[:-len(suffix)] if name.endswith(suffix) else name
                write_frames_csv(os.path.join(args.frames, name + ".frames.csv"), text, cands.get(matched))
            if args.json:
                print(json.dumps({"capture": path, **info, "result": result}))
            else:
                report(frames, info, result)
    finally:
        if not args.work:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
