#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Screenshots of the firmware's screens without a radio: the display emulator.

The emulator is the firmware's own UI code built for this PC (build.sh), with a codeplug
backup (.otcp) as its SPI flash. A script presses keys and takes shots:

  emu.py SCRIPT [--codeplug FILE.otcp] [--profile ym] [--out DIR] [--scale 4]

SCRIPT lines (# starts a comment):
  wait 500                 let the firmware run for 500 ms
  key MENU                 press a key; "key DOWN long" for a long press, "key 5 sk2" with SK2
  keys DOWN DOWN MENU      several short presses
  shot home                save DIR/home.png

Keys: UP DOWN LEFT RIGHT MENU (GREEN) BACK (RED) STAR HASH FRONT_UP FRONT_DOWN ROT_UP ROT_DOWN 0-9.
--codeplug demo (the default) is the simulated radio's sample codeplug: N0CALL, a few FM and
DMR channels in two zones, so shots for the docs show no one's real details. It boots to its
first channel, "Simplex 446" in zone "Analog". A backup of your own boots with your settings;
--codeplug none boots a blank radio ("Settings Updated", then the language choice).
The clock always reads 5 Dec 2026 12:00.
"""
import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

FLASH_SIZE = 16 * 1024 * 1024


def flash_image(otcp, path):
    """The SPI flash an .otcp backup (or "demo") describes: its spans at their physical addresses,
    0xFF elsewhere."""
    if otcp == "demo":
        sys.path.insert(0, os.path.join(HERE, "..", "..", "tests"))
        import fake_radio
        img = fake_radio.sample_codeplug()
    else:
        import codeplug
        img = codeplug.load_backup(otcp)
    flash = bytearray(b"\xff" * FLASH_SIZE)
    for start, data in img.spans.items():
        flash[start:start + len(data)] = data
    with open(path, "wb") as f:
        f.write(flash)


# First boot of the demo codeplug, answered the way a user would: dismiss "Settings Updated",
# keep English, leave VFO mode (RED) for the channel screen. The settings the firmware then saves
# make the demo radio boot straight to its first channel.
DEMO_FIRST_BOOT = ["wait 3000", "key MENU", "wait 800", "key MENU", "wait 800", "key RED", "wait 1000", "save"]


def demo_image(exe, profile):
    """The demo flash image after its first boot (cached in build/<profile>/)."""
    path = os.path.join(HERE, "build", profile, "demo-flash.bin")
    if not os.path.exists(path) or os.path.getmtime(path) < os.path.getmtime(exe):
        fresh = path + ".fresh"
        flash_image("demo", fresh)
        stdin = "\n".join(DEMO_FIRST_BOOT + ["dumpflash " + path, "quit"]) + "\n"
        r = subprocess.run([exe, "--flash", fresh], input=stdin, capture_output=True, text=True, timeout=120)
        os.unlink(fresh)
        if r.returncode or "error" in r.stdout:
            sys.exit("demo first boot failed:\n" + r.stderr + r.stdout)
    return path


def build(profile):
    subprocess.run([os.path.join(HERE, "build.sh"), profile], check=True, stdout=subprocess.DEVNULL)
    return os.path.join(HERE, "build", profile, "opentyt-emu")


def to_png(ppm, png, scale):
    from PIL import Image
    im = Image.open(ppm)
    if scale > 1:
        im = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
    im.save(png)


def compile_script(lines, tmp):
    """SCRIPT -> the emulator's stdin, plus the shots to convert: [(ppm, name)]."""
    out, shots = [], []
    for n, line in enumerate(lines, 1):
        words = line.split("#", 1)[0].split()
        if not words:
            continue
        cmd, args = words[0].lower(), words[1:]
        if cmd == "wait" and len(args) == 1:
            out.append("wait %d" % int(args[0]))
        elif cmd == "key" and 1 <= len(args) <= 2:
            out.append("key " + " ".join(args))
        elif cmd == "keys" and args:
            out += ["key " + k for k in args]
        elif cmd == "shot" and len(args) == 1:
            ppm = os.path.join(tmp, "%03d.ppm" % len(shots))
            out += ["wait 300", "shot " + ppm]
            shots.append((ppm, args[0]))
        else:
            raise SystemExit("script line %d: cannot read %r" % (n, line.strip()))
    return "\n".join(out + ["quit"]) + "\n", shots


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("script", help="script file, or - for stdin")
    ap.add_argument("--codeplug", default="demo", help="a codeplug backup (.otcp), demo (default) or none")
    ap.add_argument("--profile", default="ym", help="build profile whose screens to show (default ym)")
    ap.add_argument("--out", default=".", help="where the PNGs go (default .)")
    ap.add_argument("--scale", type=int, default=4, help="pixel size (default 4: 640x512)")
    a = ap.parse_args(argv)

    lines = (sys.stdin if a.script == "-" else open(a.script)).read().splitlines()
    exe = build(a.profile)
    os.makedirs(a.out, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stdin, shots = compile_script(lines, tmp)
        cmd = [exe]
        if a.codeplug == "demo":
            cmd += ["--flash", demo_image(exe, a.profile)]
        elif a.codeplug != "none":
            image = os.path.join(tmp, "flash.bin")
            flash_image(a.codeplug, image)
            cmd += ["--flash", image]
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=600)
        errors = [l for l in r.stdout.splitlines() if l.startswith("error")]
        if r.returncode or errors:
            sys.exit("emulator failed (%d):\n%s%s" % (r.returncode, r.stderr, "\n".join(errors)))
        for ppm, name in shots:
            png = os.path.join(a.out, name if name.endswith(".png") else name + ".png")
            to_png(ppm, png, a.scale)
            print(png)
    return 0


if __name__ == "__main__":
    sys.exit(main())
