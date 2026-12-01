# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Is a file a usable AMBE codec donor? Each check is one the flash path actually depends on.

  readable  the loader opens the file and reads it
  size      the loader seeks to the codec and reads it (`f.seek(..)`, `f.read(..)` in the patch step); a short
            file gives a truncated codec, merged without complaint
  header    an official TYT firmware file starts with the header the loader recognises
            (OFFICIAL_FIRMWARE_HEADER, which it refuses to flash as the firmware itself)
  sha256    `-s` stores the donor only when its SHA-256 is FW2645_SHA256_Checksum; otherwise the loader
            quietly flashes "FM Only" firmware with no DMR
  codec     tools/verify_codec_donor.py (run as a separate process, as flash.sh does) decrypts the codec and
            checks the three AMBE entry points are function prologues
  name      informational: the file name flash.sh and BUILD.md expect

The constants are read from the loader at run time, so this follows the loader if it changes. The donor is
only ever read: never copied, never stored except as its path.
"""
import hashlib
import os
import re
import subprocess
import sys
from collections import namedtuple

from . import paths

EXPECTED_NAME = "MD9600-CSV(2571V5)-V26.45.bin"

Check = namedtuple("Check", "name ok detail required")


class DonorReport:
    def __init__(self, path, checks):
        self.path, self.checks = path, checks

    @property
    def ok(self):
        return all(c.ok for c in self.checks if c.required)

    @property
    def reason(self):
        bad = [c for c in self.checks if c.required and not c.ok]
        return bad[0].detail if bad else "compatible: the loader will merge the AMBE codec (DMR enabled)"


def loader_constants(loader_path=None):
    """{sha256, header, codec_offset, codec_len} as the loader defines them."""
    src = open(loader_path or paths.LOADER, encoding="utf-8").read()
    sha = re.search(r'FW2645_SHA256_Checksum\s*:\s*Final\s*=\s*"([0-9a-fA-F]{64})"', src)
    hdr = re.search(r"OFFICIAL_FIRMWARE_HEADER\s*=\s*\[([^\]]*)\]", src)
    seek = re.search(r"f\.seek\((0x[0-9A-Fa-f]+)\)\s*\n\s*encBuf\s*=\s*bytearray\(f\.read\((0x[0-9A-Fa-f]+)\)\)", src)
    if not (sha and hdr and seek):
        raise RuntimeError("could not read the donor requirements from %s (has the loader changed?)" % loader_path)
    return {
        "sha256": sha.group(1).lower(),
        "header": bytes(int(x, 0) for x in re.findall(r"0x[0-9A-Fa-f]+|\d+", hdr.group(1))),
        "codec_offset": int(seek.group(1), 16),
        "codec_len": int(seek.group(2), 16),
    }


def run_codec_check(path, python=None, on_line=None):
    """tools/verify_codec_donor.py <path>, as a separate process. -> (exit code, output)."""
    argv = [python or sys.executable, paths.VERIFY_DONOR, path]
    if on_line:
        on_line("cmd", " ".join(argv))
    r = subprocess.run(argv, cwd=paths.FW_DIR, capture_output=True, text=True, timeout=120)
    out = (r.stdout + r.stderr).strip()
    if on_line:
        for line in out.splitlines():
            on_line("out", line)
    return r.returncode, out


def validate(path, on_line=None, codec_check=run_codec_check, constants=None):
    """-> DonorReport. `on_line(kind, text)` receives the codec check's command and output."""
    checks = []
    if not path or not os.path.isfile(path):
        return DonorReport(path, [Check("readable", False, "no such file: %s" % path, True)])
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return DonorReport(path, [Check("readable", False, "cannot read the file: %s" % e, True)])
    checks.append(Check("readable", True, "%s bytes" % format(len(data), ","), True))

    try:
        k = constants or loader_constants()
    except (OSError, RuntimeError) as e:
        return DonorReport(path, checks + [Check("loader", False, str(e), True)])

    need = k["codec_offset"] + k["codec_len"]
    checks.append(Check("size", len(data) >= need,
                        "%s bytes, enough for the codec at 0x%X + 0x%X" % (format(len(data), ","), k["codec_offset"], k["codec_len"])
                        if len(data) >= need else
                        "too small: %s bytes, the codec ends at byte %s (0x%X + 0x%X): wrong file or truncated download"
                        % (format(len(data), ","), format(need, ","), k["codec_offset"], k["codec_len"]), True))

    head = data[:len(k["header"])]
    checks.append(Check("header", head == k["header"],
                        "official TYT firmware header (%s)" % k["header"].rstrip(b"\0").decode("ascii", "replace")
                        if head == k["header"] else
                        "not a TYT firmware file: it does not start with the official header '%s'"
                        % k["header"].rstrip(b"\0").decode("ascii", "replace"), True))

    digest = hashlib.sha256(data).hexdigest()
    checks.append(Check("sha256", digest == k["sha256"],
                        "SHA-256 matches the MD-9600 V5 V26.45 file the loader expects" if digest == k["sha256"] else
                        "SHA-256 %s... is not the MD-9600 V5 V26.45 file the loader accepts (%s...): the loader would "
                        "flash FM-only firmware without DMR" % (digest[:12], k["sha256"][:12]), True))

    if codec_check is not None:
        try:
            code, out = codec_check(path, on_line=on_line)
            last = out.splitlines()[-1] if out else "(no output)"
            checks.append(Check("codec", code == 0,
                                "AMBE codec entry points present (verify_codec_donor.py: VALID)" if code == 0 else
                                "verify_codec_donor.py rejected it: %s" % last, True))
        except (OSError, subprocess.SubprocessError) as e:
            checks.append(Check("codec", False, "could not run verify_codec_donor.py: %s" % e, True))

    name = os.path.basename(path)
    checks.append(Check("name", name == EXPECTED_NAME,
                        "file name as expected" if name == EXPECTED_NAME else
                        "named '%s' (usually %s); the name does not matter when the checks above pass" % (name, EXPECTED_NAME),
                        False))
    return DonorReport(path, checks)
