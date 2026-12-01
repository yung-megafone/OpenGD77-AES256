# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Every color, font and size in the window. Tune the look here and nowhere else.

The style is a flat, modernised Windows 98: charcoal/slate panels with 1px borders, square corners,
standard-looking push buttons, a menu bar, tabs and a status bar. Muted blue is the only accent (title
strips, selection, focus rings, the current tab's underline); muted green/red/amber are for status only.
No gradients, no animations, no rounded corners.
"""
import os
import tempfile
from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette


@dataclass(frozen=True)
class Palette:
    # surfaces, darkest to lightest
    console_bg: str = "#16191d"
    input_bg: str = "#1a1d22"
    window_bg: str = "#1f2328"
    panel_bg: str = "#252a30"
    raised_bg: str = "#2c323a"      # menu bar, headers, buttons
    hover_bg: str = "#343b44"
    pressed_bg: str = "#20252b"
    # lines
    border: str = "#3a424c"
    border_strong: str = "#4f5965"
    # text
    text: str = "#d8dde4"
    text_dim: str = "#8a94a0"
    text_disabled: str = "#5e6772"
    # the one accent: muted blue
    accent: str = "#5a7fa8"
    accent_strong: str = "#7096c0"
    accent_bg: str = "#2f4459"      # selection, title strips
    accent_text: str = "#eef3f8"
    # status only
    ok: str = "#6fa872"
    error: str = "#c46660"
    warn: str = "#c9a04e"
    idle: str = "#6c7580"


PALETTE = Palette()


@dataclass(frozen=True)
class Metrics:
    font_pt: float = 9.5
    title_pt: float = 15.0
    subtitle_pt: float = 8.5
    mono_pt: float = 9.0
    control_h: int = 22             # minimum height of buttons, inputs and combo boxes
    pad_v: int = 3
    pad_h: int = 10
    margin: int = 10                # page margins
    spacing: int = 8
    row_h: int = 22                 # table rows


METRICS = Metrics()


def ui_font():
    f = QFont()
    f.setPointSizeF(METRICS.font_pt)
    return f


def mono_font():
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    f.setPointSizeF(METRICS.mono_pt)
    return f


def title_font():
    f = ui_font()
    f.setPointSizeF(METRICS.title_pt)
    f.setBold(True)
    return f


def status_color(state):
    """'ok' | 'error' | 'warn' | 'idle' | 'accent' -> color string."""
    p = PALETTE
    return {"ok": p.ok, "error": p.error, "warn": p.warn, "idle": p.idle, "accent": p.accent}.get(state, p.idle)


def qpalette():
    """The native palette, so widgets the stylesheet does not reach (tooltips, dialogs) match."""
    p = PALETTE
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: p.window_bg, QPalette.ColorRole.WindowText: p.text,
        QPalette.ColorRole.Base: p.input_bg, QPalette.ColorRole.AlternateBase: p.panel_bg,
        QPalette.ColorRole.ToolTipBase: p.raised_bg, QPalette.ColorRole.ToolTipText: p.text,
        QPalette.ColorRole.Text: p.text, QPalette.ColorRole.Button: p.raised_bg,
        QPalette.ColorRole.ButtonText: p.text, QPalette.ColorRole.Highlight: p.accent_bg,
        QPalette.ColorRole.HighlightedText: p.accent_text, QPalette.ColorRole.Link: p.accent_strong,
        QPalette.ColorRole.PlaceholderText: p.text_disabled,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(p.text_disabled))
    return pal


_GLYPHS = {
    # name: (svg body, color attribute of the palette)
    "arrow-down": ('<path d="M1 3 L5 7 L9 3 Z"/>', "text_dim"),
    "arrow-up": ('<path d="M1 7 L5 3 L9 7 Z"/>', "text_dim"),
    "check": ('<path d="M1.5 5.2 L4 7.7 L8.6 2.3" fill="none" stroke-width="1.8" stroke="{c}"/>', "accent_text"),
}


def glyphs():
    """Write the small SVG glyphs the stylesheet uses, in the palette's colors. -> {name: path}."""
    folder = os.path.join(tempfile.gettempdir(), "opentyt-cps-glyphs-%d" % os.getuid() if hasattr(os, "getuid")
                          else "opentyt-cps-glyphs")
    os.makedirs(folder, exist_ok=True)
    out = {}
    for name, (body, attr) in _GLYPHS.items():
        color = getattr(PALETTE, attr)
        path = os.path.join(folder, "%s-%s.svg" % (name, color.lstrip("#")))
        if not os.path.exists(path):
            with open(path, "w") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 10 10" '
                        'fill="%s">%s</svg>' % (color, body.format(c=color)))
        out[name] = path.replace("\\", "/")
    return out


def stylesheet():
    p, m, g = PALETTE, METRICS, glyphs()
    return f"""
QWidget {{ background: {p.window_bg}; color: {p.text}; }}
QToolTip {{ background: {p.raised_bg}; color: {p.text}; border: 1px solid {p.border_strong}; padding: 3px; }}

QMenuBar {{ background: {p.raised_bg}; border-bottom: 1px solid {p.border}; }}
QMenuBar::item {{ background: transparent; padding: 4px 9px; }}
QMenuBar::item:selected {{ background: {p.accent_bg}; color: {p.accent_text}; }}
QMenu {{ background: {p.panel_bg}; border: 1px solid {p.border_strong}; padding: 2px; }}
QMenu::item {{ padding: 4px 22px 4px 20px; }}
QMenu::item:selected {{ background: {p.accent_bg}; color: {p.accent_text}; }}
QMenu::item:disabled {{ color: {p.text_disabled}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 3px 6px; }}
QMenu::indicator {{ width: 12px; height: 12px; left: 4px; }}

QFrame#BrandStrip {{ background: {p.panel_bg}; border: none; border-bottom: 1px solid {p.border};
                     border-left: 4px solid {p.accent}; }}
QFrame#DeviceStrip {{ background: {p.window_bg}; border: none; border-bottom: 1px solid {p.border}; }}
QLabel#BrandTitle {{ background: transparent; color: {p.text}; }}
QLabel#BrandSubtitle {{ background: transparent; color: {p.text_dim}; font-size: {m.subtitle_pt}pt; }}
QLabel#Dim {{ color: {p.text_dim}; background: transparent; }}
QLabel#Hint {{ color: {p.text_dim}; background: transparent; font-size: {m.subtitle_pt}pt; }}

QGroupBox {{ background: {p.panel_bg}; border: 1px solid {p.border}; margin-top: 11px; padding: 10px 8px 8px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {p.accent_strong};
                    background: {p.window_bg}; }}
QGroupBox QWidget {{ background: {p.panel_bg}; }}
QGroupBox QLineEdit, QGroupBox QComboBox, QGroupBox QPlainTextEdit, QGroupBox QTableWidget {{ background: {p.input_bg}; }}

QPushButton {{ background: {p.raised_bg}; border: 1px solid {p.border_strong}; padding: {m.pad_v}px {m.pad_h}px;
               min-height: {m.control_h - 2 * m.pad_v - 2}px; }}
QPushButton:hover {{ background: {p.hover_bg}; }}
QPushButton:pressed {{ background: {p.pressed_bg}; }}
QPushButton:focus {{ border: 1px solid {p.accent}; }}
QPushButton:default {{ border: 1px solid {p.accent}; }}
QPushButton:disabled {{ color: {p.text_disabled}; background: {p.panel_bg}; border-color: {p.border}; }}
QPushButton:checked {{ background: {p.accent_bg}; border-color: {p.accent}; }}

QLineEdit, QComboBox, QSpinBox {{ background: {p.input_bg}; border: 1px solid {p.border_strong};
                                  padding: 1px 4px; min-height: {m.control_h - 4}px; selection-background-color: {p.accent_bg}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus, QTableWidget:focus {{ border: 1px solid {p.accent}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {p.text_disabled}; }}
QComboBox::drop-down {{ border: none; border-left: 1px solid {p.border}; width: 16px; }}
QComboBox::down-arrow {{ image: url({g["arrow-down"]}); width: 9px; height: 9px; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: none; border-left: 1px solid {p.border}; width: 14px; }}
QSpinBox::up-arrow {{ image: url({g["arrow-up"]}); width: 7px; height: 7px; }}
QSpinBox::down-arrow {{ image: url({g["arrow-down"]}); width: 7px; height: 7px; }}
QComboBox QAbstractItemView {{ background: {p.panel_bg}; border: 1px solid {p.border_strong};
                               selection-background-color: {p.accent_bg}; selection-color: {p.accent_text}; outline: 0; }}

QCheckBox, QRadioButton {{ spacing: 6px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 12px; height: 12px; border: 1px solid {p.border_strong};
                                                 background: {p.input_bg}; }}
QRadioButton::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent_strong}; image: url({g["check"]}); }}
QRadioButton::indicator:checked {{ background: {p.accent}; border-color: {p.accent_strong}; }}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {p.accent}; }}

QTabWidget::pane {{ border: 1px solid {p.border}; top: -1px; background: {p.window_bg}; }}
QTabBar::tab {{ background: {p.raised_bg}; border: 1px solid {p.border}; border-bottom: none;
                padding: 5px 16px; margin-right: 2px; color: {p.text_dim}; }}
QTabBar::tab:selected {{ background: {p.window_bg}; color: {p.text}; border-bottom: 2px solid {p.accent}; }}
QTabBar::tab:hover:!selected {{ background: {p.hover_bg}; color: {p.text}; }}

QTableWidget, QTableView {{ background: {p.input_bg}; border: 1px solid {p.border_strong}; gridline-color: {p.border};
                            selection-background-color: {p.accent_bg}; selection-color: {p.accent_text};
                            alternate-background-color: {p.panel_bg}; outline: 0; }}
QHeaderView::section {{ background: {p.raised_bg}; border: none; border-right: 1px solid {p.border};
                        border-bottom: 1px solid {p.border}; padding: 3px 6px; color: {p.text}; }}
QTableCornerButton::section {{ background: {p.raised_bg}; border: none; }}

QPlainTextEdit#Console {{ background: {p.console_bg}; border: 1px solid {p.border}; color: {p.text};
                          selection-background-color: {p.accent_bg}; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{ background: {p.accent_bg}; color: {p.accent_text}; padding: 3px 8px; text-align: left; }}

QStatusBar {{ background: {p.raised_bg}; border-top: 1px solid {p.border}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ background: transparent; padding: 0 4px; }}
QFrame#StatusCell {{ background: transparent; border: 1px solid {p.border}; }}

QProgressBar {{ background: {p.input_bg}; border: 1px solid {p.border_strong}; text-align: center; max-height: 14px; }}
QProgressBar::chunk {{ background: {p.accent}; }}

QScrollBar:vertical {{ background: {p.window_bg}; width: 14px; border-left: 1px solid {p.border}; margin: 0; }}
QScrollBar:horizontal {{ background: {p.window_bg}; height: 14px; border-top: 1px solid {p.border}; margin: 0; }}
QScrollBar::handle {{ background: {p.raised_bg}; border: 1px solid {p.border_strong}; min-height: 20px; min-width: 20px; }}
QScrollBar::handle:hover {{ background: {p.hover_bg}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QSplitter::handle {{ background: transparent; }}
QMessageBox QLabel {{ background: transparent; }}
QDialog {{ background: {p.window_bg}; }}
QTextBrowser {{ background: {p.input_bg}; border: 1px solid {p.border_strong}; }}
"""


def apply(app):
    app.setStyle("Fusion")          # a flat, predictable base for the stylesheet on every platform
    app.setFont(ui_font())
    app.setPalette(qpalette())
    app.setStyleSheet(stylesheet())
