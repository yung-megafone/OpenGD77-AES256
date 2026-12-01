# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""The console: everything the tool does, as it happens.

Kinds of line: cmd (a command that was run), >> / << (serial command / reply hex), out (subprocess output),
info, ok, warn, err. Key bytes never arrive here (core.keys masks them), so the log file cannot contain them.
"""
import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from . import theme

PREFIX = {"cmd": "$ ", ">>": ">> ", "<<": "<< ", "out": "   ", "info": "", "ok": "", "warn": "! ", "err": "x "}


def _color(kind):
    p = theme.PALETTE
    return {"cmd": p.accent_strong, ">>": p.text_dim, "<<": p.text_dim, "out": p.text, "info": p.text,
            "ok": p.ok, "warn": p.warn, "err": p.error}.get(kind, p.text)


class Console(QWidget):
    log_file_changed = Signal(str)          # "" when logging stops

    MAX_LINES = 20000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._file = None
        self._path = ""
        self._formats = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setToolTip("Copy the selection, or the whole console when nothing is selected")
        self.copy_btn.clicked.connect(self.copy)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self.clear)
        self.log_check = QCheckBox("Log to file")
        self.log_check.toggled.connect(self._toggle_log)
        self.log_path = QLabel("")
        self.log_path.setObjectName("Dim")
        self.log_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bar.addWidget(self.copy_btn)
        bar.addWidget(self.clear_btn)
        bar.addSpacing(10)
        bar.addWidget(self.log_check)
        bar.addWidget(self.log_path, 1)
        lay.addLayout(bar)

        self.view = QPlainTextEdit()
        self.view.setObjectName("Console")
        self.view.setReadOnly(True)
        self.view.setFont(theme.mono_font())
        self.view.setMaximumBlockCount(self.MAX_LINES)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setUndoRedoEnabled(False)
        self.view.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                          Qt.TextInteractionFlag.TextSelectableByKeyboard)
        lay.addWidget(self.view, 1)

    # -- output -------------------------------------------------------------------------------------
    def _fmt(self, color):
        f = self._formats.get(color)
        if f is None:
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            self._formats[color] = f
        return f

    def append(self, kind, text):
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        lines = text.splitlines() or [""]
        sb = self.view.verticalScrollBar()
        at_end = sb.value() >= sb.maximum() - 4
        cur = QTextCursor(self.view.document())
        cur.movePosition(QTextCursor.MoveOperation.End)
        for line in lines:
            plain = "%s %s%s" % (stamp, PREFIX.get(kind, ""), line)
            if not self.view.document().isEmpty():
                cur.insertBlock()
            cur.insertText(stamp + " ", self._fmt(theme.PALETTE.text_disabled))
            cur.insertText(PREFIX.get(kind, "") + line, self._fmt(_color(kind)))
            if self._file:
                self._file.write(plain + "\n")
        if self._file:
            self._file.flush()
        if at_end:
            sb.setValue(sb.maximum())

    def text(self):
        return self.view.toPlainText()

    def copy(self):
        sel = self.view.textCursor().selectedText().replace(" ", "\n")
        QGuiApplication.clipboard().setText(sel or self.text())

    def clear(self):
        self.view.clear()

    # -- log file -----------------------------------------------------------------------------------
    def _toggle_log(self, on):
        if on and not self._file:
            path, _ = QFileDialog.getSaveFileName(self, "Log console to file", self._path or "opentyt-cps.log",
                                                  "Log files (*.log *.txt);;All files (*)")
            if not path or not self.start_log(path):
                self.log_check.blockSignals(True)
                self.log_check.setChecked(False)
                self.log_check.blockSignals(False)
        elif not on:
            self.stop_log()

    def start_log(self, path):
        try:
            self._file = open(path, "a", encoding="utf-8")
        except OSError as e:
            self.append("err", "cannot open log file %s: %s" % (path, e))
            return False
        self._path = path
        self._file.write("---- %s log opened ----\n" % datetime.datetime.now().isoformat(timespec="seconds"))
        self.log_path.setText(path)
        self.log_check.blockSignals(True)
        self.log_check.setChecked(True)
        self.log_check.blockSignals(False)
        self.log_file_changed.emit(path)
        return True

    def stop_log(self):
        if self._file:
            self._file.close()
            self._file = None
        self.log_path.setText("")
        self.log_file_changed.emit("")

    @property
    def log_path_value(self):
        return self._path if self._file else ""
