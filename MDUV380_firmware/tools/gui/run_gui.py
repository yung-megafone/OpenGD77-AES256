#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Launch the OpenTYT CPS extension from anywhere:  python3 MDUV380_firmware/tools/gui/run_gui.py [--simulate]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from opentyt_cps.ui.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
