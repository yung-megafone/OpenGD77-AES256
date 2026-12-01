# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Help > Credits."""
import html

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout

from .. import APP_NAME, __version__
from ..core import credits as C
from . import theme


def credits_html():
    p = theme.PALETTE
    e = html.escape

    def people(title, items):
        rows = "".join("<tr><td style='padding:2px 14px 2px 0; white-space:nowrap;'><b>%s</b></td>"
                       "<td style='padding:2px 0; color:%s;'>%s</td></tr>" % (e(c.name), p.text_dim, e(c.role))
                       for c in items)
        return "<h3 style='color:%s; margin:14px 0 4px 0;'>%s</h3><table cellspacing='0'>%s</table>" % (
            p.accent_strong, e(title), rows)

    libs = "".join("<tr><td style='padding:2px 14px 2px 0;'><b>%s</b></td><td style='padding:2px 14px 2px 0; "
                   "color:%s;'>%s</td><td style='padding:2px 0;'>%s</td></tr>" % (
                       e(l.name), p.text_dim, e(l.use), e(l.license)) for l in C.LIBRARIES)
    tools = "".join("<li><b>%s</b> &mdash; <span style='color:%s;'>%s</span></li>" % (e(n), p.text_dim, e(d))
                    for n, d in C.EXTERNAL_TOOLS)
    return """
<div style='color:%s;'>
<p><b style='font-size:13pt;'>%s %s</b><br>
<span style='color:%s;'>MIT licence. Names from the repository's git history and file headers.</span></p>
%s%s%s%s%s
<h3 style='color:%s; margin:14px 0 4px 0;'>Libraries</h3><table cellspacing='0'>%s</table>
<h3 style='color:%s; margin:14px 0 4px 0;'>Run, not included</h3><ul style='margin-left:-20px;'>%s</ul>
<p style='color:%s;'>%s</p>
</div>""" % (p.text, e(APP_NAME), e(__version__), p.text_dim,
             people("This tool", C.THIS_TOOL), people("AES-256 fork", C.FORK),
             people("OpenGD77 (upstream firmware and loader)", C.UPSTREAM),
             people("Firmware loader lineage", C.LOADER_LINEAGE), people("Also in the firmware", C.FIRMWARE_ALSO),
             p.accent_strong, libs, p.accent_strong, tools, p.text_dim, e(C.DONOR_NOTE))


class CreditsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Credits")
        self.resize(720, 600)
        lay = QVBoxLayout(self)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        view.setHtml(credits_html())
        lay.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
