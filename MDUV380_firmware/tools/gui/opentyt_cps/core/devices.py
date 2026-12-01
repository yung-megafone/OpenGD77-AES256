# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Which mode the radio is in, from what is on USB.

  normal  OpenGD77 running: a CDC serial port, USB 1fc9:0094 (keys can be loaded; aes_key_tool's AES_VID/PID)
  dfu     the STM32 ROM bootloader: USB 0483:df11 (the firmware can be flashed; the loader's defaultVID/PID)

Detection only lists devices; it never opens the radio.
"""
import glob
import os
import sys
from collections import namedtuple

NORMAL_VID, NORMAL_PID = 0x1FC9, 0x0094
DFU_VID, DFU_PID = 0x0483, 0xDF11

MODE_NONE, MODE_NORMAL, MODE_DFU, MODE_BOTH = "none", "normal", "dfu", "both"

ModeInfo = namedtuple("ModeInfo", "mode port detail")


def _sysfs_has(vid, pid):
    """Linux: look for a USB device in sysfs (no permissions or libusb needed). None if sysfs is unavailable."""
    if not sys.platform.startswith("linux") or not os.path.isdir("/sys/bus/usb/devices"):
        return None
    for d in glob.glob("/sys/bus/usb/devices/*"):
        try:
            with open(os.path.join(d, "idVendor")) as f:
                v = int(f.read().strip(), 16)
            with open(os.path.join(d, "idProduct")) as f:
                p = int(f.read().strip(), 16)
        except (OSError, ValueError):
            continue
        if v == vid and p == pid:
            return True
    return False


def _pyusb_has(vid, pid):
    """Any platform: ask libusb through pyusb (with libusb-package's bundled library when present)."""
    try:
        import usb.core
    except ImportError:
        return None
    backend = None
    try:
        import libusb_package
        import usb.backend.libusb1
        backend = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
    except Exception:
        backend = None
    try:
        return usb.core.find(idVendor=vid, idProduct=pid, backend=backend) is not None
    except Exception:
        return None


def usb_present(vid, pid):
    found = _sysfs_has(vid, pid)
    if found is None:
        found = _pyusb_has(vid, pid)
    return bool(found)


def detect(serial_ports, dfu_present=None):
    """`serial_ports`: core.keys.list_ports() output. -> ModeInfo."""
    radio = next((p.device for p in serial_ports if p.is_radio), None)
    dfu = usb_present(DFU_VID, DFU_PID) if dfu_present is None else dfu_present
    if radio and dfu:
        return ModeInfo(MODE_BOTH, radio, "a radio in normal mode on %s and a device in DFU mode" % radio)
    if radio:
        return ModeInfo(MODE_NORMAL, radio, "normal mode on %s (USB 1fc9:0094): keys can be loaded" % radio)
    if dfu:
        return ModeInfo(MODE_DFU, None, "DFU mode (USB 0483:df11): ready to flash")
    return ModeInfo(MODE_NONE, None, "no radio found on USB")
