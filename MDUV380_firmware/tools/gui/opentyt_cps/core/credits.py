# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Who made what this tool stands on, from `git shortlog`/`git log` of the wrapped tools and their file headers.

Kept as data (not computed at run time) so the page is the same with or without a git checkout; the tests
check it against `git log` when one is available. Names only: no e-mail addresses.
"""
from collections import namedtuple

Credit = namedtuple("Credit", "name role")
Library = namedtuple("Library", "name use license url")

# The files this program wraps or runs; tests/test_credits.py checks every git author of these is credited.
WRAPPED_FILES = [
    "MDUV380_firmware/tools/aes_key_tool.py",
    "MDUV380_firmware/tests/test_key_tool.py",
    "MDUV380_firmware/tools/verify_codec_donor.py",
    "MDUV380_firmware/tools/opengd77_stm32_firmware_loader.py",
    "MDUV380_firmware/tools/fwsym.py",
    "MDUV380_firmware/run_loader.py",
    "flash.sh",
    "prepare",
]

THIS_TOOL = [
    Credit("yung-megafone", "OpenTYT CPS (this program: codeplug read, edit and write, keys, build and flash); "
                            "Enhanced Privacy (RC4) voice; the 64-record key store with editable key IDs and its "
                            "CPS commands; key verification; codeplug.py; run_loader.py; the tool tests"),
]

FORK = [
    Credit("dondch", "the AES-256 fork: DMRA AES-256 voice TX/RX at the AMBE layer and interop with stock TYT "
                     "radios, encrypted SMS, the key store and its CPS commands, aes_key_tool.py, "
                     "verify_codec_donor.py, flash.sh, fwsym.py, the DFU reboot tool"),
]

UPSTREAM = [
    Credit("Roger Clark, VK3KYY", "OpenGD77 founder; STM32 firmware loader"),
    Credit("Daniel Caujolle-Bert, F1RMB", "OpenGD77; STM32 firmware loader"),
    Credit("Kai, DG4KLU", "OpenGD77"),
    Credit("Colin, G4EML", "OpenGD77"),
    Credit("Alex, DL4LEX", "OpenGD77"),
    Credit("Dzmitry, EW1ADG", "OpenGD77"),
    Credit("Jason, VK7ZJA (SK)", "OpenGD77"),
]

LOADER_LINEAGE = [
    Credit("Ibrahim Abdelkader", "pydfu (OpenMV), the DFU code the firmware loader grew from"),
    Credit("Travis Goodspeed", "md380tools"),
    Credit("Michael Ossmann", "md380tools"),
]

FIRMWARE_ALSO = [
    Credit("TA2TWC", "home, caller and TX screens (firmware)"),
    Credit("Eren, TA3BZC", "dual screen and dual watch (firmware)"),
]

LIBRARIES = [
    Library("Qt for Python (PySide6, shiboken6) and Qt 6", "the window", "LGPL-3.0-only (or GPL-2.0/GPL-3.0)",
            "https://doc.qt.io/qtforpython/"),
    Library("pyserial", "the radio's CPS serial port", "BSD-3-Clause", "https://github.com/pyserial/pyserial"),
    Library("PyUSB", "DFU detection, the firmware loader", "BSD-3-Clause", "https://github.com/pyusb/pyusb"),
    Library("libusb-package", "bundled libusb for PyUSB", "Apache-2.0 (libusb itself: LGPL-2.1-or-later)",
            "https://github.com/pyocd/libusb-package"),
    Library("cryptography", "Reveal Key: unwrapping the radio's key table", "Apache-2.0 OR BSD-3-Clause",
            "https://github.com/pyca/cryptography"),
    Library("Python", "runtime", "PSF-2.0", "https://www.python.org/"),
    Library("pytest", "tests only", "MIT", "https://pytest.org/"),
]

EXTERNAL_TOOLS = [
    ("OpenGD77 STM32 firmware loader (tools/opengd77_stm32_firmware_loader.py)", "run as a separate process; "
     "OpenGD77 licence (see MDUV380_firmware/tools/license.txt)"),
    ("GNU Make, Arm GNU Toolchain", "run as separate processes to build the firmware; GPL-3.0"),
]

DONOR_NOTE = ("The MD-9600 V5 codec donor firmware is TYT's and is not part of this program or the repository; "
              "you supply your own copy.")


def all_names():
    return [c.name for c in THIS_TOOL + FORK + UPSTREAM + LOADER_LINEAGE + FIRMWARE_ALSO]
