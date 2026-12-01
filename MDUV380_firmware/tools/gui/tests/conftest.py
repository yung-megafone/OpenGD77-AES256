# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
import os
import sys

import pytest

GUI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if GUI_DIR not in sys.path:
    sys.path.insert(0, GUI_DIR)

from opentyt_cps.core import keys, paths  # noqa: E402

FakeRadio = paths.fake_radio().FakeRadio


@pytest.fixture
def radio():
    return FakeRadio()


@pytest.fixture
def logged():
    return []


@pytest.fixture
def service(radio, logged, monkeypatch):
    monkeypatch.setattr(keys.kt.time, "sleep", lambda s: None)   # skip the CPS screen settle delay
    return keys.KeyService(keys.Target.simulated_radio(radio), log=lambda d, t: logged.append((d, t)))
