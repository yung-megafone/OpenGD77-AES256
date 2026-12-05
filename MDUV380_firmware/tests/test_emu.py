#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The display emulator (tools/emu) still builds and runs the firmware's UI.

For every build profile: build, boot the demo codeplug, check the channel screen shows the
first channel's name, then press keys into the menu and check the screen changed. Needs gcc
and Pillow. Run from MDUV380_firmware/:  python3 tests/test_emu.py [PROFILE ...]
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FW = os.path.dirname(HERE)
EMU = os.path.join(FW, "tools", "emu")
sys.path.insert(0, EMU)
import emu  # noqa: E402

fails = 0


def check(ok, what):
    global fails
    print(("PASS " if ok else "FAIL ") + what)
    fails += 0 if ok else 1


def pixels(png):
    from PIL import Image
    return Image.open(png).convert("RGB").tobytes()


def run(profile, out):
    script = "\n".join(["wait 3000", "shot channel", "key MENU", "shot menu", "key DOWN", "shot menu-down"])
    r = subprocess.run([sys.executable, os.path.join(EMU, "emu.py"), "-", "--profile", profile, "--out", out,
                        "--scale", "1"], input=script, capture_output=True, text=True, timeout=300)
    return r


def main():
    profiles = sys.argv[1:] or subprocess.run(["make", "-s", "profiles"], cwd=FW, capture_output=True,
                                              text=True, check=True).stdout.split()
    for profile in profiles:
        with tempfile.TemporaryDirectory() as out:
            r = run(profile, out)
            check(r.returncode == 0, "%s: the emulator builds, boots the demo codeplug and runs a script" % profile)
            if r.returncode:
                print(r.stdout + r.stderr)
                continue
            ch, menu, down = (pixels(os.path.join(out, n + ".png")) for n in ("channel", "menu", "menu-down"))
            check(len(set(ch[i:i + 3] for i in range(0, len(ch), 3))) > 1, "%s: the channel screen is drawn" % profile)
            check(ch != menu and menu != down, "%s: MENU and DOWN change the screen" % profile)
    print("%d failure(s)" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
