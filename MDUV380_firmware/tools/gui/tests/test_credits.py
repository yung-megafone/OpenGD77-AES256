# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The credits page against the repository: every git author of a wrapped tool is credited, no e-mails."""
import os
import shutil
import subprocess

import pytest

from opentyt_cps.core import credits, paths

AUTOMATION = {"Claude"}     # co-authoring assistant commits, not a person to credit


def git_authors(path):
    r = subprocess.run(["git", "log", "--format=%an", "--", path], cwd=paths.REPO_DIR,
                       capture_output=True, text=True, timeout=30)
    return {a for a in r.stdout.split("\n") if a} if r.returncode == 0 else set()


@pytest.mark.skipif(shutil.which("git") is None or not os.path.isdir(os.path.join(paths.REPO_DIR, ".git")),
                    reason="needs a git checkout")
def test_every_author_of_a_wrapped_tool_is_credited():
    names = " ".join(credits.all_names())
    for f in credits.WRAPPED_FILES:
        assert os.path.exists(os.path.join(paths.REPO_DIR, f)), f
        for author in git_authors(f) - AUTOMATION:
            assert author in names, "%s (an author of %s) is not credited" % (author, f)


def test_loader_header_authors_are_credited():
    head = open(paths.LOADER, encoding="utf-8").read(3000)
    names = " ".join(credits.all_names())
    for who in ("Ibrahim Abdelkader", "Michael Ossmann", "Travis Goodspeed", "Daniel Caujolle-Bert", "Roger Clark"):
        assert who in head and who in names


def test_no_email_addresses():
    text = repr(credits.all_names()) + repr(credits.LIBRARIES) + repr(credits.THIS_TOOL + credits.FORK)
    assert "@" not in text


def test_every_library_has_a_license():
    assert all(lib.license for lib in credits.LIBRARIES)
    assert {"pyserial", "PyUSB"} <= {lib.name for lib in credits.LIBRARIES}
