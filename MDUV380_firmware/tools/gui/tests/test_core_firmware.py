# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Donor validation and the build/flash command layer (no hardware, no toolchain needed)."""
import hashlib
import os
import subprocess
import sys
import threading
import time

import pytest

from opentyt_cps.core import donor, firmware, paths

REAL_DONOR = os.path.join(paths.REPO_DIR, donor.EXPECTED_NAME)


def no_codec(path, on_line=None):
    return 0, "VALID donor"


# -- donor -------------------------------------------------------------------------------------------
def test_constants_come_from_the_loader():
    k = donor.loader_constants()
    assert k["header"].startswith(b"OutSecurityBin")
    assert (k["codec_offset"], k["codec_len"]) == (0xC2C7C, 0x48BB0)
    assert len(k["sha256"]) == 64
    # the same offsets verify_codec_donor.py uses
    src = open(paths.VERIFY_DONOR).read()
    assert "0x0C2C7C" in src and "0x048BB0" in src


def test_missing_file():
    r = donor.validate("/no/such/donor.bin")
    assert not r.ok and "no such file" in r.reason


def test_too_small(tmp_path):
    p = tmp_path / "small.bin"
    p.write_bytes(b"OutSecurityBin\0\0" + b"\0" * 1000)
    r = donor.validate(str(p), codec_check=no_codec)
    assert not r.ok and "too small" in r.reason


def test_wrong_header(tmp_path):
    k = donor.loader_constants()
    p = tmp_path / "x.bin"
    p.write_bytes(b"\0" * (k["codec_offset"] + k["codec_len"]))
    r = donor.validate(str(p), codec_check=no_codec)
    assert not r.ok and "official header" in r.reason


def test_right_shape_wrong_hash_explains_fm_only(tmp_path):
    k = donor.loader_constants()
    p = tmp_path / "MD9600-CSV(2571V5)-V26.45.bin"
    p.write_bytes(k["header"] + b"\1" * (k["codec_offset"] + k["codec_len"]))
    r = donor.validate(str(p), codec_check=no_codec)
    assert not r.ok and "FM-only" in r.reason
    assert [c.name for c in r.checks if not c.ok] == ["sha256"]


def test_all_checks_pass_with_matching_constants(tmp_path):
    k = dict(donor.loader_constants())
    data = k["header"] + b"\2" * (k["codec_offset"] + k["codec_len"])
    k["sha256"] = hashlib.sha256(data).hexdigest()
    p = tmp_path / "renamed.bin"
    p.write_bytes(data)
    r = donor.validate(str(p), codec_check=no_codec, constants=k)
    assert r.ok
    name = [c for c in r.checks if c.name == "name"][0]
    assert not name.ok and not name.required            # a different name is only a note


def test_codec_check_failure_reported(tmp_path):
    k = dict(donor.loader_constants())
    data = k["header"] + b"\2" * (k["codec_offset"] + k["codec_len"])
    k["sha256"] = hashlib.sha256(data).hexdigest()
    p = tmp_path / "d.bin"
    p.write_bytes(data)
    r = donor.validate(str(p), codec_check=lambda path, on_line=None: (1, "INVALID donor: not the expected file."),
                       constants=k)
    assert not r.ok and "verify_codec_donor.py rejected it" in r.reason


@pytest.mark.skipif(not os.path.isfile(REAL_DONOR), reason="the real donor is not in the repository root")
def test_real_donor_is_compatible():
    lines = []
    r = donor.validate(REAL_DONOR, on_line=lambda k, t: lines.append((k, t)))
    assert r.ok, r.reason
    assert any(k == "cmd" and "verify_codec_donor.py" in t for k, t in lines)


def test_donor_never_tracked_by_git():
    r = subprocess.run(["git", "ls-files", "--", "*.bin"], cwd=paths.REPO_DIR, capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("no git checkout")
    assert donor.EXPECTED_NAME not in r.stdout


# -- commands ----------------------------------------------------------------------------------------
def test_argv_and_environment(tmp_path):
    assert firmware.build_argv("full") == ["bash", paths.FLASH_SH, "--build-only", "full"]
    assert firmware.flash_argv("/d.bin", "release") == ["bash", paths.FLASH_SH, "/d.bin", "release"]
    env = firmware.environment(str(tmp_path), base={"PATH": "/usr/bin"})
    parts = env["PATH"].split(os.pathsep)
    assert parts[0] == os.path.dirname(sys.executable) and parts[1] == str(tmp_path) and parts[-1] == "/usr/bin"
    assert env["PYTHONUNBUFFERED"] == "1"


def test_preflight_reports_missing_toolchain():
    missing = firmware.preflight({"PATH": "/nonexistent"})
    assert "arm-none-eabi-gcc" in [m.what for m in missing]


def test_flash_sh_build_only_parses():
    assert subprocess.run(["bash", "-n", paths.FLASH_SH]).returncode == 0
    src = open(paths.FLASH_SH).read()
    assert '"--build-only"' in src


def test_runner_progress_is_overall_and_kept_out_of_the_log(tmp_path):
    """Two blocks, as the loader draws them: 16384 then 65536 bytes, each redrawn 0..100% with \\r."""
    script = tmp_path / "p.py"
    script.write_text(
        "import sys\n"
        "print(' *** Flashing a MD-UV380:')\n"
        "for addr, size in ((0x0800c000, 16384), (0x08010000, 65536)):\n"
        "    for i in range(0, 101, 4):\n"
        "        print('\\r ***   > 0x%08x %7d [%-25s] %3d%% ' % (addr, size, '=' * (i // 4), i), end='')\n"
        "    print('')\n"
        "print('done', file=sys.stderr)\n"
        "sys.exit(3)\n")
    lines, seen = [], []
    r = firmware.Runner([sys.executable, str(script)], str(tmp_path), firmware.environment(),
                        lambda k, t: lines.append((k, t)), lambda *a: seen.append(a), total_bytes=lambda: 16384 + 65536)
    assert r.run() == 3
    texts = [t for k, t in lines if k == "out"]
    assert texts == [" *** Flashing a MD-UV380:", " ***   > 0x0800c000    16384 bytes written",
                     " ***   > 0x08010000    65536 bytes written", "done"]
    overall = [o for o, b, a in seen]
    assert overall == sorted(overall)               # the whole-flash bar never jumps back at a new block
    assert overall[-1] == 100 and overall[25] == 20  # the first block is a fifth of the image
    assert seen[25][1:] == (100, 0x0800c000)        # the block bar: first block done...
    assert seen[26][1:] == (0, 0x08010000)          # ...then the next block starts at 0
    assert lines[0][0] == "cmd"


def test_runner_progress_without_a_total_follows_the_block(tmp_path):
    script = tmp_path / "p.py"
    script.write_text("print('\\r0x0800c000   16384 [=====      ]  40% ', end='')\nprint('')\n")
    seen = []
    firmware.Runner([sys.executable, str(script)], str(tmp_path), firmware.environment(),
                    lambda k, t: None, lambda *a: seen.append(a)).run()
    assert seen == [(-1, 40, 0x0800c000)]          # no total: only the block bar


def test_runner_cancel(tmp_path):
    script = tmp_path / "s.py"
    script.write_text("import time\nprint('working', flush=True)\ntime.sleep(30)\n")
    lines = []
    r = firmware.Runner([sys.executable, str(script)], str(tmp_path), firmware.environment(),
                        lambda k, t: lines.append((k, t)))
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("code", r.run()))
    th.start()
    t0 = time.time()
    while not any(t == "working" for _, t in lines) and time.time() - t0 < 10:
        time.sleep(0.05)
    r.cancel()
    th.join(10)
    assert out["code"] != 0 and any(k == "warn" and "cancelled" in t for k, t in lines)
