# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Where the repository's tools live, relative to this package (tools/gui/opentyt_cps/core)."""
import importlib
import os
import sys

GUI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TOOLS_DIR = os.path.dirname(GUI_DIR)                    # MDUV380_firmware/tools
FW_DIR = os.path.dirname(TOOLS_DIR)                     # MDUV380_firmware
REPO_DIR = os.path.dirname(FW_DIR)                      # repository root
TESTS_DIR = os.path.join(FW_DIR, "tests")

FLASH_SH = os.path.join(REPO_DIR, "flash.sh")
LOADER = os.path.join(TOOLS_DIR, "opengd77_stm32_firmware_loader.py")
VERIFY_DONOR = os.path.join(TOOLS_DIR, "verify_codec_donor.py")
KEY_TOOL = os.path.join(TOOLS_DIR, "aes_key_tool.py")
CODEPLUG_TOOL = os.path.join(TOOLS_DIR, "codeplug.py")
BUILD_BIN = os.path.join(FW_DIR, "build", "openuv380-10w.bin")


def _import_from(directory, name):
    if directory not in sys.path:
        sys.path.insert(0, directory)
    return importlib.import_module(name)


def key_tool():
    """The aes_key_tool module, imported as a library."""
    return _import_from(TOOLS_DIR, "aes_key_tool")


def codeplug():
    """tools/codeplug.py: the codeplug layout, backups and reads."""
    return _import_from(TOOLS_DIR, "codeplug")


def fake_radio():
    """tests/fake_radio.py: the simulated radio."""
    return _import_from(TESTS_DIR, "fake_radio")


def stock_key_table():
    """tools/stock_key_table.py: the radio's key table in SPI flash."""
    return _import_from(TOOLS_DIR, "stock_key_table")
