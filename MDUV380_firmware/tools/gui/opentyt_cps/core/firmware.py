# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Build and flash through the repository's own scripts, run as separate processes.

  Build   bash flash.sh --build-only PROFILE        (make, with flash.sh's clean-on-flag-change)
  Flash   bash flash.sh DONOR PROFILE               (verify donor, build, loader patch + DFU download, stamp)

flash.sh calls `python3`; the environment puts this interpreter's directory first on PATH so that is the
Python with pyusb, and an optional toolchain folder (arm-none-eabi-gcc) after it.
"""
import os
import re
import shutil
import subprocess
import sys
import threading
from collections import namedtuple

from . import paths

DEFAULT_PROFILES = ["release", "full", "ta2twc", "dev-sweep", "dev-prof", "dev-aes", "dev-gps", "dev-prov"]
# The loader's cli_progress bar, redrawn with \r per block: "<prefix>0x0800c000   16384 [=====    ]  37% "
PROGRESS = re.compile(r"^(?P<prefix>.*?)0x(?P<addr>[0-9a-fA-F]{8})\s+(?P<size>\d+)\s+\[[= ]*\]\s*(?P<pct>\d{1,3})%\s*$")

Missing = namedtuple("Missing", "what why")


def environment(toolchain_dir=None, base=None):
    env = dict(base if base is not None else os.environ)
    parts = [os.path.dirname(sys.executable)]
    if toolchain_dir:
        parts.append(toolchain_dir)
    env["PATH"] = os.pathsep.join(parts + [env.get("PATH", "")])
    env["PYTHONUNBUFFERED"] = "1"
    return env


def build_argv(profile):
    return ["bash", paths.FLASH_SH, "--build-only", profile]


def flash_argv(donor, profile):
    return ["bash", paths.FLASH_SH, donor, profile]


def preflight(env, flash=False):
    """What is missing to build (and flash). -> [Missing]."""
    path = env.get("PATH")
    out = []
    for tool, why in (("bash", "runs flash.sh"), ("make", "builds the firmware"),
                      ("arm-none-eabi-gcc", "the Arm GNU toolchain (14.2.Rel1); set its bin folder under Toolchain")):
        if not shutil.which(tool, path=path):
            out.append(Missing(tool, why))
    if flash:
        try:
            import usb.core  # noqa: F401
        except ImportError:
            out.append(Missing("pyusb", "the firmware loader talks DFU with it: pip install pyusb"))
    return out


def profiles(env=None):
    """The Makefile's build profiles (`make -s profiles`), or the known list when make is unavailable."""
    try:
        r = subprocess.run(["make", "-s", "profiles"], cwd=paths.FW_DIR, env=env, capture_output=True,
                           text=True, timeout=30)
        names = r.stdout.split()
        if r.returncode == 0 and names:
            return names
    except (OSError, subprocess.SubprocessError):
        pass
    return list(DEFAULT_PROFILES)


class Runner:
    """Run one command, streaming its output line by line. Call cancel() from any thread."""

    def __init__(self, argv, cwd, env, on_line, on_progress=None, total_bytes=None):
        """`on_progress(overall, block, addr)`: percent of the whole download (-1 when unknown), percent of the
        current block, and the block's flash address. `total_bytes()`: the size of the image being downloaded,
        read when the first block starts (flash.sh builds it first); without it the overall figure is -1."""
        self.argv, self.cwd, self.env = argv, cwd, env
        self.on_line, self.on_progress = on_line, on_progress or (lambda overall, block, addr: None)
        self.total_bytes = total_bytes
        self.proc = None
        self.cancelled = threading.Event()
        self._blocks = {}           # block address -> bytes written so far
        self._total = None
        self._done = set()

    def cancel(self):
        self.cancelled.set()
        p = self.proc
        if p and p.poll() is None:
            p.terminate()

    def _emit(self, text):
        text = text.rstrip()
        if not text:
            return
        m = PROGRESS.match(text)
        if m:
            self._progress(m)
            return
        self.on_line("out", text)

    def _progress(self, m):
        """A progress-bar redraw: drives on_progress; the log gets one line per finished block, not the bar."""
        addr, size, pct = int(m.group("addr"), 16), int(m.group("size")), min(int(m.group("pct")), 100)
        if self._total is None:
            try:
                self._total = int(self.total_bytes()) if self.total_bytes else 0
            except (OSError, ValueError, TypeError):
                self._total = 0
        self._blocks[addr] = size * pct // 100
        overall = min(100, sum(self._blocks.values()) * 100 // self._total) if self._total > 0 else -1
        self.on_progress(overall, pct, addr)
        if pct == 100 and addr not in self._done:
            self._done.add(addr)
            self.on_line("out", "%s0x%08x  %7d bytes written" % (m.group("prefix"), addr, size))

    def run(self):
        self.on_line("cmd", " ".join(_quote(a) for a in self.argv))
        self.proc = subprocess.Popen(self.argv, cwd=self.cwd, env=self.env, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, bufsize=0)
        buf = b""
        while True:
            chunk = self.proc.stdout.read1(4096) if hasattr(self.proc.stdout, "read1") else self.proc.stdout.read(4096)
            if not chunk:
                break
            buf += chunk
            while True:
                i = min([x for x in (buf.find(b"\n"), buf.find(b"\r")) if x >= 0], default=-1)
                if i < 0:
                    break
                line, buf = buf[:i], buf[i + 1:]
                self._emit(line.decode("utf-8", "replace"))
        if buf:
            self._emit(buf.decode("utf-8", "replace"))
        code = self.proc.wait()
        if self.cancelled.is_set():
            self.on_line("warn", "cancelled (exit %d)" % code)
        return code


def _quote(a):
    return a if re.fullmatch(r"[\w@%+=:,./-]+", a) else "'%s'" % a.replace("'", "'\\''")
