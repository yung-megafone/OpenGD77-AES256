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

DEFAULT_PROFILES = ["release", "full", "dev-sweep", "dev-prof", "dev-aes", "dev-gps", "dev-prov"]
PROGRESS = re.compile(r"\[[= ]*\]\s*(\d{1,3})%\s*$")   # the loader's cli_progress bar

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

    def __init__(self, argv, cwd, env, on_line, on_progress=None):
        self.argv, self.cwd, self.env = argv, cwd, env
        self.on_line, self.on_progress = on_line, on_progress or (lambda pct: None)
        self.proc = None
        self.cancelled = threading.Event()
        self._last_pct = -10

    def cancel(self):
        self.cancelled.set()
        p = self.proc
        if p and p.poll() is None:
            p.terminate()

    def _emit(self, text):
        text = text.rstrip()
        if not text:
            return
        m = PROGRESS.search(text)
        if m:
            pct = int(m.group(1))
            self.on_progress(pct)
            if pct - self._last_pct < 10 and pct != 100:
                return              # a progress bar redraw: keep every tenth percent in the log
            self._last_pct = pct
        self.on_line("out", text)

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
