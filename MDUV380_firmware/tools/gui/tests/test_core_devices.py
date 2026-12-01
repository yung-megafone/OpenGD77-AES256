# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
from opentyt_cps.core import devices, keys

RADIO = keys.PortInfo("/dev/ttyACM0", "OpenGD77", True)
OTHER = keys.PortInfo("/dev/ttyS0", "serial", False)


def test_normal_mode():
    m = devices.detect([OTHER, RADIO], dfu_present=False)
    assert m.mode == devices.MODE_NORMAL and m.port == "/dev/ttyACM0"
    assert "1fc9:0094" in m.detail


def test_dfu_mode():
    m = devices.detect([OTHER], dfu_present=True)
    assert m.mode == devices.MODE_DFU and m.port is None
    assert "0483:df11" in m.detail


def test_none_and_both():
    assert devices.detect([], dfu_present=False).mode == devices.MODE_NONE
    assert devices.detect([RADIO], dfu_present=True).mode == devices.MODE_BOTH


def test_usb_ids_match_the_tools():
    # normal mode is the key tool's port; DFU is the loader's default device
    assert (devices.NORMAL_VID, devices.NORMAL_PID) == (keys.kt.AES_VID, keys.kt.AES_PID)
    from opentyt_cps.core import paths
    src = open(paths.LOADER).read()
    assert "defaultVID = 0x0483" in src and "defaultPID = 0xDF11" in src


def test_usb_present_runs_without_hardware():
    assert devices.usb_present(0xFFFF, 0xFFFE) is False
