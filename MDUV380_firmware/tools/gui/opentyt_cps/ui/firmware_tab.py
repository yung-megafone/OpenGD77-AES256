# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The Firmware tab: pick and check the codec donor, build, and flash (flash.sh), with the radio's mode shown.

The donor is only ever referenced by its path (kept in the settings); it is never copied anywhere.
"""
import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from ..core import devices, donor, firmware, paths
from . import theme

MODE_HELP = {
    devices.MODE_NORMAL: ("Normal mode", "ok",
                          "The radio is running its firmware (USB 1fc9:0094): keys can be loaded, but it cannot be "
                          "flashed. To flash, turn it off, then power it on while holding PTT and the top side "
                          "button: it comes up in DFU mode."),
    devices.MODE_DFU: ("DFU mode", "warn",
                       "The radio is in its bootloader (USB 0483:df11) and ready to flash. Keys cannot be loaded "
                       "in this mode; power-cycle the radio to return to normal mode."),
    devices.MODE_BOTH: ("Normal + DFU", "error",
                        "A radio in normal mode and a device in DFU mode are both connected. Disconnect the one "
                        "you do not mean to flash."),
    devices.MODE_NONE: ("No radio", "idle",
                        "Nothing on USB. Connect the radio; for flashing, power it on while holding PTT and the "
                        "top side button (DFU mode)."),
}


class FirmwareTab(QWidget):
    progress = Signal(int, int, int)       # overall % (-1 unknown), block %, block address

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.report = None
        self.runner = None
        self.task = None            # "build" | "flash" while one runs

        lay = QVBoxLayout(self)
        m = theme.METRICS.margin
        lay.setContentsMargins(m, m, m, m)
        lay.setSpacing(theme.METRICS.spacing)

        # -- donor -------------------------------------------------------------------------------
        dg = QGroupBox("Codec donor  (MD-9600 V5 firmware, supplied by you)")
        dl = QVBoxLayout(dg)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.donor_edit = QLineEdit()
        self.donor_edit.setPlaceholderText("path to MD9600-CSV(2571V5)-V26.45.bin")
        self.donor_edit.editingFinished.connect(lambda: self.set_donor(self.donor_edit.text().strip()))
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.browse_donor)
        self.check_btn = QPushButton("Check Again")
        self.check_btn.clicked.connect(lambda: self.set_donor(self.donor_edit.text().strip()))
        row.addWidget(QLabel("File:"))
        row.addWidget(self.donor_edit, 1)
        row.addWidget(browse)
        row.addWidget(self.check_btn)
        dl.addLayout(row)

        self.verdict = QLabel("No donor chosen.")
        self.verdict.setWordWrap(True)
        vf = self.verdict.font()
        vf.setBold(True)
        self.verdict.setFont(vf)
        dl.addWidget(self.verdict)
        self.check_grid = QGridLayout()
        self.check_grid.setHorizontalSpacing(10)
        self.check_grid.setVerticalSpacing(3)
        self.check_grid.setColumnStretch(2, 1)
        dl.addLayout(self.check_grid)
        note = QLabel("DMR needs TYT's AMBE codec, which cannot be redistributed: the loader merges it from this "
                      "file at flash time. The file is only read; this program never copies it.")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        dl.addWidget(note)
        lay.addWidget(dg)

        # -- build and flash ----------------------------------------------------------------------
        row2 = QHBoxLayout()
        row2.setSpacing(theme.METRICS.spacing)

        bg = QGroupBox("Build")
        bl = QGridLayout(bg)
        bl.setHorizontalSpacing(8)
        bl.setVerticalSpacing(8)
        self.profile = QComboBox()
        self.profile.addItems(firmware.DEFAULT_PROFILES)
        self.profile.setToolTip("Build profile (make PROFILE=...). release is the default; see BUILD.md, Build flags.")
        self.profile.currentTextChanged.connect(self._profile_changed)
        bl.addWidget(QLabel("Profile:"), 0, 0)
        bl.addWidget(self.profile, 0, 1, 1, 2)
        self.tc_edit = QLineEdit(self.win.settings.value("toolchain", "", str))
        self.tc_edit.setPlaceholderText("arm-none-eabi-gcc on PATH")
        self.tc_edit.setToolTip("Folder holding arm-none-eabi-gcc, if it is not on PATH")
        self.tc_edit.editingFinished.connect(self._toolchain_changed)
        tcb = QPushButton("...")
        tcb.setFixedWidth(30)
        tcb.clicked.connect(self.browse_toolchain)
        bl.addWidget(QLabel("Toolchain:"), 1, 0)
        bl.addWidget(self.tc_edit, 1, 1)
        bl.addWidget(tcb, 1, 2)
        self.preflight_label = QLabel("")
        self.preflight_label.setObjectName("Hint")
        self.preflight_label.setWordWrap(True)
        bl.addWidget(self.preflight_label, 2, 0, 1, 3)
        brow = QHBoxLayout()
        brow.setSpacing(6)
        self.build_btn = QPushButton("Build")
        self.build_btn.setToolTip("flash.sh --build-only PROFILE: build build/openuv380-10w.bin; nothing is flashed")
        self.build_btn.clicked.connect(self.build)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.cancel)
        brow.addWidget(self.build_btn)
        brow.addWidget(self.cancel_btn)
        brow.addStretch(1)
        bl.addLayout(brow, 3, 0, 1, 3)
        bl.setRowStretch(4, 1)
        row2.addWidget(bg, 1)

        fg = QGroupBox("Flash")
        fl = QVBoxLayout(fg)
        fl.setSpacing(8)
        mrow = QHBoxLayout()
        mrow.setSpacing(8)
        self.lamp = QFrame()
        self.lamp.setObjectName("Lamp")
        self.lamp.setFixedSize(14, 14)
        self.mode_title = QLabel("No radio")
        mf = self.mode_title.font()
        mf.setBold(True)
        mf.setPointSizeF(theme.METRICS.font_pt + 1.5)
        self.mode_title.setFont(mf)
        mrow.addWidget(self.lamp)
        mrow.addWidget(self.mode_title)
        mrow.addStretch(1)
        fl.addLayout(mrow)
        self.mode_help = QLabel("")
        self.mode_help.setWordWrap(True)
        self.mode_help.setObjectName("Dim")
        fl.addWidget(self.mode_help)
        self.flash_btn = QPushButton("Flash")
        self.flash_btn.setToolTip("flash.sh DONOR PROFILE: check the donor, build the selected profile, merge the "
                                  "codec, download over DFU, then record the flashed .elf")
        self.flash_btn.clicked.connect(self.flash)
        self.flash_reason = QLabel("")
        self.flash_reason.setObjectName("Hint")
        self.flash_reason.setWordWrap(True)
        frow = QHBoxLayout()
        frow.addWidget(self.flash_btn)
        frow.addStretch(1)
        fl.addLayout(frow)
        fl.addWidget(self.flash_reason)
        fl.addStretch(1)
        row2.addWidget(fg, 1)
        lay.addLayout(row2, 1)

        self.bars = QWidget()
        bars = QGridLayout(self.bars)
        bars.setContentsMargins(0, 0, 0, 0)
        bars.setHorizontalSpacing(8)
        bars.setVerticalSpacing(4)
        self.block_label = QLabel("Block:")
        self.block_bar = QProgressBar()
        self.total_label = QLabel("Whole flash:")
        self.total_bar = QProgressBar()
        for row, (label, bar) in enumerate(((self.block_label, self.block_bar), (self.total_label, self.total_bar))):
            bar.setRange(0, 100)
            bar.setFormat("%p%")
            bar.setTextVisible(True)
            bars.addWidget(label, row, 0)
            bars.addWidget(bar, row, 1)
        bars.setColumnStretch(1, 1)
        self.bars.hide()
        lay.addWidget(self.bars)

        self.progress.connect(self._progress)
        win.mode_changed.connect(lambda m: self._update())
        win.jobs.busy_changed.connect(lambda b: self._update())

        prof = self.win.settings.value("profile", "release", str)
        self.win.jobs.background(firmware.profiles, firmware.environment(self.toolchain()),
                                 on_done=lambda names: self._profiles(names, prof))
        self._set_profile(prof)
        saved = self.win.settings.value("donor", "", str)
        if saved:
            self.donor_edit.setText(saved)
            self.set_donor(saved)
        self._preflight()
        self._update()

    # -- settings ----------------------------------------------------------------------------------
    def toolchain(self):
        return self.tc_edit.text().strip() or None

    def _toolchain_changed(self):
        self.win.settings.setValue("toolchain", self.tc_edit.text().strip())
        self._preflight()

    def browse_toolchain(self):
        d = QFileDialog.getExistingDirectory(self, "Folder with arm-none-eabi-gcc", self.tc_edit.text())
        if d:
            self.tc_edit.setText(d)
            self._toolchain_changed()

    def _profiles(self, names, want):
        cur = self.profile.currentText() or want
        self.profile.blockSignals(True)
        self.profile.clear()
        self.profile.addItems(names)
        self.profile.blockSignals(False)
        self._set_profile(cur)

    def _set_profile(self, name):
        i = self.profile.findText(name)
        self.profile.setCurrentIndex(i if i >= 0 else 0)
        self._profile_changed(self.profile.currentText())

    def _profile_changed(self, name):
        if name:
            self.win.settings.setValue("profile", name)
        self.flash_btn.setText("Flash %s" % name if name else "Flash")
        self.build_btn.setText("Build %s" % name if name else "Build")

    def _preflight(self):
        missing = firmware.preflight(firmware.environment(self.toolchain()), flash=True)
        self.missing = missing
        if missing:
            self.preflight_label.setText("Missing: " + "; ".join("%s (%s)" % (m.what, m.why) for m in missing))
            self.preflight_label.setStyleSheet("color: %s;" % theme.status_color("warn"))
        else:
            self.preflight_label.setText("Toolchain, make and pyusb found.")
            self.preflight_label.setStyleSheet("color: %s;" % theme.status_color("ok"))
        self._update()

    # -- donor -------------------------------------------------------------------------------------
    def browse_donor(self):
        start = os.path.dirname(self.donor_edit.text()) or paths.REPO_DIR
        path, _ = QFileDialog.getOpenFileName(self, "Choose the MD-9600 V5 donor firmware", start,
                                              "TYT firmware (*.bin);;All files (*)")
        if path:
            self.donor_edit.setText(path)
            self.set_donor(path)

    def set_donor(self, path):
        self.win.settings.setValue("donor", path)
        self.report = None
        self._clear_checks()
        if not path:
            self._verdict("No donor chosen.", "idle")
            self._update()
            return
        self._verdict("Checking %s ..." % os.path.basename(path), "idle")
        self.win.bus.log("info", "checking codec donor %s" % path)
        self.win.jobs.background(donor.validate, path, on_line=self.win.bus.log, on_done=self._donor_checked,
                                 on_error=lambda e: self._verdict("Could not check the donor: %s" % e, "error"))
        self._update()

    def _clear_checks(self):
        while self.check_grid.count():
            w = self.check_grid.takeAt(0).widget()
            if w:
                w.deleteLater()

    def _donor_checked(self, report):
        if report.path != self.donor_edit.text().strip():
            return                  # a newer choice is being checked
        self.report = report
        self._clear_checks()
        for i, c in enumerate(report.checks):
            mark = QLabel("✓" if c.ok else ("✗" if c.required else "•"))
            state = "ok" if c.ok else ("error" if c.required else "warn")
            mark.setStyleSheet("color: %s; font-weight: bold;" % theme.status_color(state))
            name = QLabel(c.name)
            name.setObjectName("Dim")
            detail = QLabel(c.detail)
            detail.setWordWrap(True)
            detail.setMinimumHeight(detail.fontMetrics().height() + 2)
            detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.check_grid.addWidget(mark, i, 0)
            self.check_grid.addWidget(name, i, 1)
            self.check_grid.addWidget(detail, i, 2)
        if report.ok:
            self._verdict("Compatible: the loader will merge the AMBE codec (DMR enabled).", "ok")
            self.win.bus.log("ok", "donor compatible: %s" % report.path)
        else:
            self._verdict("Not compatible: %s" % report.reason, "error")
            self.win.bus.log("err", "donor not compatible: %s" % report.reason)
        self._update()

    def _verdict(self, text, state):
        self.verdict.setText(text)
        self.verdict.setStyleSheet("color: %s;" % (theme.status_color(state) if state != "idle" else theme.PALETTE.text_dim))

    # -- state -------------------------------------------------------------------------------------
    def _update(self):
        mode = self.win.mode.mode
        title, state, text = MODE_HELP[mode]
        if self.win.simulated:
            title = "Simulated: " + title
        self.mode_title.setText(title)
        self.mode_help.setText(text)
        self.lamp.setStyleSheet("QFrame#Lamp { background: %s; border: 1px solid %s; }" % (
            theme.status_color(state), theme.PALETTE.border_strong))

        busy = self.win.jobs.busy
        build_missing = [m for m in getattr(self, "missing", []) if m.what != "pyusb"]
        self.build_btn.setEnabled(not busy and not build_missing)
        self.cancel_btn.setEnabled(self.task == "build")
        reason = None
        if busy:
            reason = "Busy: wait for the current task to finish."
        elif not (self.report and self.report.ok):
            reason = "Choose a compatible donor first."
        elif mode != devices.MODE_DFU:
            reason = "The radio must be in DFU mode (and the only DFU device connected)."
        elif getattr(self, "missing", None) and not self.win.simulated:
            reason = "Missing: " + ", ".join(m.what for m in self.missing)
        self.flash_btn.setEnabled(reason is None)
        self.flash_reason.setText(reason or ("Ready: simulated flash (nothing is run)." if self.win.simulated else
                                             "Ready to flash with profile %s." % self.profile.currentText()))
        self.flash_reason.setStyleSheet("color: %s;" % (theme.status_color("ok") if reason is None else theme.PALETTE.text_dim))

    def _progress(self, overall, block, addr):
        self.bars.show()
        self.block_label.setText("Block 0x%08X:" % addr)
        self.block_bar.setValue(block)
        known = overall >= 0
        self.total_label.setVisible(known)
        self.total_bar.setVisible(known)
        if known:
            self.total_bar.setValue(overall)

    # -- actions -----------------------------------------------------------------------------------
    def _run(self, task, argv, label):
        env = firmware.environment(self.toolchain())
        total = (lambda: os.path.getsize(paths.BUILD_BIN)) if task == "flash" else None
        self.runner = firmware.Runner(argv, paths.REPO_DIR, env, self.win.bus.log, self.progress.emit, total)
        self.task = task
        self.block_bar.setValue(0)
        self.total_bar.setValue(0)
        self.block_label.setText("Block:")
        self.bars.setVisible(task == "flash")
        self.win.set_status("%s ..." % label)

        def done(code):
            cancelled = self.runner.cancelled.is_set()
            self.task, self.runner = None, None
            if code == 0:
                self.win.bus.log("ok", "%s finished (exit 0)" % label)
                self.win.set_status("%s finished" % label, "ok")
                if task == "flash":
                    self.win.bus.log("info", "the radio restarts in normal mode; power-cycle it if it stays dark")
            else:
                msg = "%s %s (exit %d): see the console" % (label, "cancelled" if cancelled else "failed", code)
                self.win.bus.log("err", msg)
                self.win.set_status(msg, "error")
            self._update()
            self.win.refresh_ports()

        def failed(e):
            self.task, self.runner = None, None
            self.win.bus.log("err", "%s could not start: %s" % (label, e))
            self.win.set_status("%s could not start: %s" % (label, e), "error")
            self._update()

        self.win.jobs.process(self.runner.run, on_done=done, on_error=failed)
        self._update()

    def build(self):
        profile = self.profile.currentText()
        self._run("build", firmware.build_argv(profile), "Build (%s)" % profile)

    def cancel(self):
        if self.runner and self.task == "build":
            self.win.bus.log("warn", "cancelling the build ...")
            self.runner.cancel()

    def flash(self):
        profile, path = self.profile.currentText(), self.report.path
        argv = firmware.flash_argv(path, profile)
        r = QMessageBox.warning(
            self, "Flash the radio?",
            "This builds the %s profile and rewrites the radio's firmware over DFU, merging the AMBE codec "
            "from:\n\n    %s\n\nThe firmware is the MD-UV390 Plus 10W build: do not flash it to a 5W radio. "
            "Keys are kept (they live in the radio's SPI flash, not in the firmware).\n\n"
            "Do not disconnect or power off the radio until it finishes.\n\nFlash now?" % (profile, path),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if r != QMessageBox.StandardButton.Yes:
            return
        if self.win.simulated:
            self.win.bus.log("cmd", " ".join(firmware._quote(a) for a in argv))
            self.win.bus.log("warn", "simulated radio: flash.sh was not run")
            self.win.set_status("Simulated flash: nothing was run", "ok")
            return
        self._run("flash", argv, "Flash (%s)" % profile)
