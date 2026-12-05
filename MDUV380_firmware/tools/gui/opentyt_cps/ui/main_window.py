# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The main window: brand strip, radio strip, Codeplug / Keys / Firmware tabs, console dock, status bar."""
from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QComboBox, QDockWidget, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QProgressBar, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..core import devices, keys, paths
from . import theme
from .console import Console
from .workers import Jobs, LogBus

SIM_BEHAVIOURS = [("ok", "Healthy radio"), ("refuse", "Every flash write fails"),
                  ("wrongbytes", "Acknowledges but stores different bytes"),
                  ("old", "Old firmware: no key store commands (0xC0..0xC4)"), ("silent", "Never answers")]

MODE_TEXT = {
    devices.MODE_NORMAL: ("Normal mode", "ok", "The radio is running OpenGD77: keys can be loaded. "
                                               "Flashing needs DFU mode."),
    devices.MODE_DFU: ("DFU mode", "warn", "The radio is in its bootloader: it can be flashed. "
                                           "Loading keys needs normal mode."),
    devices.MODE_BOTH: ("Normal + DFU", "warn", "A radio in normal mode and a device in DFU mode are both connected."),
    devices.MODE_NONE: ("No radio", "idle", "Nothing on USB 1fc9:0094 (normal) or 0483:df11 (DFU)."),
}


class ModeIndicator(QFrame):
    """A square status lamp and a label: which mode the radio is in."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("StatusCell")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 1, 8, 1)
        lay.setSpacing(6)
        self.lamp = QFrame()
        self.lamp.setObjectName("Lamp")
        self.lamp.setFixedSize(10, 10)
        self.text = QLabel()
        lay.addWidget(self.lamp)
        lay.addWidget(self.text)
        self.set_state("No radio", "idle", "")

    def set_state(self, text, state, tip):
        self.lamp.setStyleSheet("QFrame#Lamp { background: %s; border: 1px solid %s; }" % (
            theme.status_color(state), theme.PALETTE.border_strong))
        self.text.setText(text)
        self.setToolTip(tip)
        self.state = state


class MainWindow(QMainWindow):
    mode_changed = Signal(object)           # devices.ModeInfo
    target_changed = Signal()

    POLL_MS = 2000

    def __init__(self, simulate=False, settings=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.settings = settings or QSettings("OpenTYT", "CPS")
        self.bus = LogBus(self)
        self.jobs = Jobs(self)
        self.sim_radio = paths.fake_radio().FakeRadio(latency=0.02)
        self.sim_dfu = False
        self.mode = devices.ModeInfo(devices.MODE_NONE, None, "")
        self._polling = False
        self._last_port = None

        self._build_menu()
        self._build_body()
        self._build_console()
        self._build_status()

        self.bus.message.connect(self.console.append)
        self.jobs.busy_changed.connect(self._busy)

        if simulate:
            self.use_simulated(True)
        self.refresh_ports()
        self._poll = QTimer(self)
        self._poll.timeout.connect(self.poll_mode)
        self._poll.start(self.POLL_MS)
        self.resize(1100, 860)
        self.bus.log("info", "%s %s ready. Key bytes are never written to this console or its log file." %
                     (APP_NAME, __version__))

    # -- layout ------------------------------------------------------------------------------------
    def _build_menu(self):
        mb = self.menuBar()
        self.file_menu = mb.addMenu("&File")
        self.act_log = QAction("Log Console to File...", self)
        self.act_log.triggered.connect(lambda: self.console.log_check.setChecked(True))
        self.file_menu.addAction(self.act_log)
        self.file_menu.addSeparator()
        quit_act = QAction("E&xit", self)
        quit_act.setShortcut(QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.close)
        self.file_menu.addAction(quit_act)

        self.radio_menu = mb.addMenu("&Radio")
        refresh = QAction("&Refresh Ports", self)
        refresh.setShortcut(QKeySequence("F5"))
        refresh.triggered.connect(self.refresh_ports)
        self.radio_menu.addAction(refresh)
        self.radio_menu.addSeparator()
        self.act_sim = QAction("Use &Simulated Radio", self)
        self.act_sim.setCheckable(True)
        self.act_sim.toggled.connect(self.use_simulated)
        self.radio_menu.addAction(self.act_sim)
        beh = self.radio_menu.addMenu("Simulated Behaviour")
        group = QActionGroup(self)
        for key, label in SIM_BEHAVIOURS:
            a = QAction(label, self, checkable=True)
            a.setChecked(key == "ok")
            a.triggered.connect(lambda _=False, k=key: self._sim_behaviour(k))
            group.addAction(a)
            beh.addAction(a)
        self.act_sim_dfu = QAction("Simulated Radio in DFU Mode", self, checkable=True)
        self.act_sim_dfu.toggled.connect(self._sim_dfu)
        self.radio_menu.addAction(self.act_sim_dfu)
        reset = QAction("Reset Simulated Radio", self)
        reset.triggered.connect(self._sim_reset)
        self.radio_menu.addAction(reset)

        self.view_menu = mb.addMenu("&View")
        self.help_menu = mb.addMenu("&Help")
        credits = QAction("&Credits...", self)
        credits.triggered.connect(self.show_credits)
        self.help_menu.addAction(credits)
        about = QAction("&About %s..." % APP_NAME, self)
        about.triggered.connect(self.show_about)
        self.help_menu.addAction(about)

    def _build_body(self):
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        brand = QFrame()
        brand.setObjectName("BrandStrip")
        bl = QHBoxLayout(brand)
        bl.setContentsMargins(12, 8, 12, 8)
        bl.setSpacing(12)
        title = QLabel(APP_NAME)
        title.setObjectName("BrandTitle")
        title.setFont(theme.title_font())
        sub = QLabel("TYT MD-UV390 Plus  ·  codeplug, keys, build and flash for the OpenTYT firmware")
        sub.setObjectName("BrandSubtitle")
        bl.addWidget(title)
        bl.addWidget(sub, 1, Qt.AlignmentFlag.AlignBottom)
        self.brand_mode = ModeIndicator()
        bl.addWidget(self.brand_mode, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(brand)

        strip = QFrame()
        strip.setObjectName("DeviceStrip")
        sl = QHBoxLayout(strip)
        sl.setContentsMargins(12, 6, 12, 6)
        sl.setSpacing(8)
        lbl = QLabel("Radio port:")
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(320)
        self.port_combo.setToolTip("Auto-detect finds the radio's CPS serial port (USB 1fc9:0094). "
                                   "Pick a port to override it.")
        self.port_combo.currentIndexChanged.connect(self._port_chosen)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.port_note = QLabel("")
        self.port_note.setObjectName("Dim")
        sl.addWidget(lbl)
        sl.addWidget(self.port_combo)
        sl.addWidget(self.refresh_btn)
        sl.addSpacing(8)
        sl.addWidget(self.port_note, 1)
        outer.addWidget(strip)

        body = QWidget()
        bl2 = QVBoxLayout(body)
        bl2.setContentsMargins(theme.METRICS.margin, theme.METRICS.margin, theme.METRICS.margin, 4)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        bl2.addWidget(self.tabs)
        outer.addWidget(body, 1)
        self.setCentralWidget(central)

    def add_tab(self, widget, title):
        self.tabs.addTab(widget, title)

    def _build_console(self):
        self.console = Console()
        self.console_dock = QDockWidget("Console", self)
        self.console_dock.setObjectName("ConsoleDock")
        self.console_dock.setWidget(self.console)
        self.console_dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable |
                                      QDockWidget.DockWidgetFeature.DockWidgetFloatable |
                                      QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.console_dock)
        self.resizeDocks([self.console_dock], [230], Qt.Orientation.Vertical)
        act = self.console_dock.toggleViewAction()
        act.setText("&Console")
        act.setShortcut(QKeySequence("Ctrl+`"))
        self.view_menu.addAction(act)

    def _build_status(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(True)
        self.status_text = QLabel("Ready")
        sb.addWidget(self.status_text, 1)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(140)
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        sb.addPermanentWidget(self.progress)
        self.status_mode = ModeIndicator()
        sb.addPermanentWidget(self.status_mode)

    # -- status ------------------------------------------------------------------------------------
    def set_status(self, text, state=None):
        self.status_text.setText(text)
        color = theme.status_color(state) if state else theme.PALETTE.text
        self.status_text.setStyleSheet("color: %s;" % color)

    def _busy(self, busy):
        self.progress.setVisible(busy)

    # -- ports and mode ----------------------------------------------------------------------------
    def refresh_ports(self):
        self.jobs.background(keys.list_ports, on_done=self._ports_listed,
                             on_error=lambda e: self.bus.log("err", "listing serial ports failed: %s" % e))

    def _ports_listed(self, ports):
        saved = self.settings.value("port", "auto")
        current = self.port_combo.currentData() or saved
        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        self.port_combo.addItem("Auto-detect (USB 1fc9:0094)", "auto")
        for p in ports:
            label = "%s  —  %s%s" % (p.device, p.description or "serial port", "  [radio]" if p.is_radio else "")
            self.port_combo.addItem(label, p.device)
        self.port_combo.addItem("Simulated radio (no hardware)", "sim")
        idx = self.port_combo.findData(current)
        if idx < 0 and current not in ("auto", "sim"):
            self.port_combo.addItem("%s  —  not present" % current, current)
            idx = self.port_combo.count() - 1
        self.port_combo.setCurrentIndex(max(idx, 0))
        self.port_combo.blockSignals(False)
        self._port_chosen()

    def _port_chosen(self, *_):
        data = self.port_combo.currentData()
        if data is None:
            return
        self.settings.setValue("port", data)
        self.act_sim.blockSignals(True)
        self.act_sim.setChecked(data == "sim")
        self.act_sim.blockSignals(False)
        self.act_sim_dfu.setEnabled(data == "sim")
        if data != self._last_port:
            self._last_port = data
            self.target_changed.emit()
        self.poll_mode()

    @property
    def simulated(self):
        return self.port_combo.currentData() == "sim"

    def use_simulated(self, on):
        if on:
            idx = self.port_combo.findData("sim")
            if idx < 0:
                self.port_combo.addItem("Simulated radio (no hardware)", "sim")
                idx = self.port_combo.count() - 1
            self.port_combo.setCurrentIndex(idx)
            self.bus.log("info", "using the simulated radio: nothing is sent to hardware")
        elif self.simulated:
            self.port_combo.setCurrentIndex(0)

    def _sim_behaviour(self, key):
        self.sim_radio.behaviour = key
        self.bus.log("info", "simulated radio behaviour: %s" % dict(SIM_BEHAVIOURS)[key])

    def _sim_dfu(self, on):
        self.sim_dfu = on
        self.poll_mode()

    def _sim_reset(self):
        self.sim_radio.reset()
        self.bus.log("info", "simulated radio reset: every slot empty, TX key 0")
        self.target_changed.emit()

    def target(self):
        """The radio to talk to now, or raise KeyToolError with the CLI's explanation."""
        data = self.port_combo.currentData()
        if data == "sim":
            if self.sim_dfu:
                raise keys.KeyToolError("the simulated radio is in DFU mode: keys need normal mode")
            return keys.Target.simulated_radio(self.sim_radio)
        if data in (None, "auto"):
            port = self.mode.port if self.mode.mode in (devices.MODE_NORMAL, devices.MODE_BOTH) else keys.find_port()
            if not port:
                raise keys.KeyToolError("radio not found (USB 1fc9:0094). Pick its port, or check it is on, "
                                        "connected and running OpenGD77 (not in DFU mode).")
            return keys.Target(port)
        return keys.Target(data)

    def poll_mode(self):
        if self.simulated:
            mode = devices.ModeInfo(devices.MODE_DFU, None, "simulated radio in DFU mode") if self.sim_dfu else \
                devices.ModeInfo(devices.MODE_NORMAL, "SIM:radio", "simulated radio in normal mode")
            self._mode_found(mode)
            return
        if self._polling:
            return
        self._polling = True

        def detect():
            return devices.detect(keys.list_ports())

        def done(m):
            self._polling = False
            self._mode_found(m)

        def failed(e):
            self._polling = False

        self.jobs.background(detect, on_done=done, on_error=failed)

    def _mode_found(self, m):
        changed = (m.mode, m.port) != (self.mode.mode, self.mode.port)
        self.mode = m
        text, state, tip = MODE_TEXT[m.mode]
        if self.simulated:
            text = "Simulated: " + text
        for ind in (self.brand_mode, self.status_mode):
            ind.set_state(text, state, tip)
        self.port_note.setText(m.detail[:1].upper() + m.detail[1:] if m.detail else "")
        if changed:
            if m.mode != devices.MODE_NONE or self.simulated:
                self.bus.log("info", "radio: %s" % m.detail)
            self.mode_changed.emit(m)

    # -- dialogs -----------------------------------------------------------------------------------
    def show_credits(self):
        from .credits_dialog import CreditsDialog
        CreditsDialog(self).exec()

    def show_about(self):
        QMessageBox.about(self, "About %s" % APP_NAME,
                          "<b>%s %s</b><p>A desktop CPS for the OpenTYT firmware: the codeplug "
                          "(tools/codeplug.py), the key loader (tools/aes_key_tool.py), build and flash.</p>"
                          "<p>MIT licence. See Help &gt; Credits for authors and libraries.</p>" % (APP_NAME, __version__))

    def closeEvent(self, ev):
        if self.jobs.busy:
            r = QMessageBox.question(self, APP_NAME, "A task is still running (a key write, build or flash). "
                                     "Quit anyway?")
            if r != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
        self._poll.stop()
        self.console.stop_log()
        self.jobs.wait(3000)
        super().closeEvent(ev)
