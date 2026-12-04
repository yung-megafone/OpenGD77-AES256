#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""tools/tyt_ep_capture_check.py on synthetic dsd-fme logs: speech-like frames drawn from the clear-voice
model, scrambled with a known key. No dsd-fme or captures needed.
Usage: python3 tests/test_tyt_ep_capture_check.py  (from MDUV380_firmware/), or under pytest."""
import io
import os
import random
import sys
import tempfile
import contextlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import tyt_ep_capture_check as cc  # noqa: E402

KEY = "6A14C6344722573D781E4C3B063A274F"
OTHER = "ED465765FE4A4E3E6453AA456A45F63E"


def fake_log(key, n=400, seed=7, bad=0):
    """A dsd-fme -Z style log: n clean voice frames (+ `bad` with errors) scrambled with key (None: clear)."""
    rng = random.Random(seed)
    m = cc.mask_int(key) if key else 0
    lines = [" SLOT 1 TGT=69520 SRC=420 FLCO=0x00 FID=0x00 SVC=0x00 Group Call",
             " DMR PDU Payload [00][00][00][01][0F][90][00][01][A4] SB: 10010101111 - 4AF; "]
    for i in range(n + bad):
        v = 0
        for p in cc.CLEAR_MODEL:
            v = (v << 1) | (rng.random() < p)
        err = "[3] [5]" if i >= n else "[0] [0]"
        lines.append(" AMBE %014X err = %s " % ((v ^ m) << 7, err))
        if i % 6 == 5:
            lines.append(" SLOT 1 SB/RC (FEC ERR) E:9; I:D637BA7D D:4AF;  ")
    return "\n".join(lines) + "\n"


def check_log(text, folder="", keys=(), name="cap.log", notes=None):
    with tempfile.TemporaryDirectory() as d:
        sub = os.path.join(d, folder)
        os.makedirs(sub, exist_ok=True)
        path = os.path.join(sub, name)
        with open(path, "w") as f:
            f.write(text)
        if notes is not None:
            with open(os.path.join(sub, "capture.txt"), "w") as f:
                f.write(notes)
        frames, info = cc.parse_dsd_log(text)
        return cc.check(frames, cc.candidates_for(path, list(keys))), info, cc.candidates_for(path, list(keys))


def test_matches_key_from_folder_name():
    r, info, _ = check_log(fake_log(KEY), folder=KEY)
    assert r["verdict"] == "MATCHES %s (name)" % KEY, r
    assert info["clean_frames"] == 400


def test_mislabelled_folder_is_caught():
    r, _, _ = check_log(fake_log("00000000000000000000000000000001"), folder=OTHER)
    assert r["verdict"].startswith("MATCHES 00000000000000000000000000000001"), r


def test_key_from_notes_and_option():
    r, _, cands = check_log(fake_log(OTHER), notes="radio = stock MD-UV390\nkey = %s  # read back OK\n" % OTHER.lower())
    assert r["verdict"] == "MATCHES %s (notes)" % OTHER, r
    r, _, _ = check_log(fake_log(OTHER), keys=[OTHER])
    assert r["verdict"] == "MATCHES %s (--key)" % OTHER, r


def test_unknown_key_and_clear_voice():
    r, _, _ = check_log(fake_log(KEY))                 # KEY is not a candidate
    assert r["verdict"].startswith("NO CANDIDATE MATCHES"), r
    r, _, _ = check_log(fake_log(None))
    assert r["verdict"].startswith("CLEAR VOICE"), r


def test_short_capture_is_unclear_and_errored_frames_skipped():
    r, info, _ = check_log(fake_log(KEY, n=60, bad=30), folder=KEY)
    assert r["verdict"].startswith("UNCLEAR"), r
    assert info["voice_frames"] == 90 and info["clean_frames"] == 60


def test_signalling_summary():
    _, info, _ = check_log(fake_log(KEY), folder=KEY)
    assert info["single_burst"][0]["value"] == "4AF"
    assert info["burst_f_raw"][0]["value"] == "D637BA7D"
    assert info["calls"][0]["value"] == "69520 / 420"


def test_cli_on_a_log():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, KEY))
        path = os.path.join(d, KEY, "OTEP.log")
        with open(path, "w") as f:
            f.write(fake_log(KEY))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cc.main([path])
        assert "RESULT: MATCHES %s" % KEY in buf.getvalue(), buf.getvalue()


def test_frames_csv_unscrambles_with_the_matched_key():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, KEY))
        path = os.path.join(d, KEY, "OTEP_x.dsd.log")
        text = fake_log(KEY, bad=5)
        with open(path, "w") as f:
            f.write(text)
        with contextlib.redirect_stdout(io.StringIO()):
            cc.main([path, "--frames", os.path.join(d, "out")])
        with open(os.path.join(d, "out", "OTEP_x.frames.csv")) as f:
            rows = f.read().splitlines()
        assert rows[0] == "index,ambe,err_c0,err_c1,bits49,unscrambled49"
        assert len(rows) == 1 + 405
        m = cc.mask_int(KEY)
        for row in rows[1:]:
            i, ambe, e0, e1, b49, clear = row.split(",")
            assert int(b49, 16) == int(ambe, 16) >> 7 and int(clear, 16) == int(b49, 16) ^ m
        assert rows[-1].split(",")[2:4] == ["3", "5"]


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    sys.exit(1 if fails else 0)
