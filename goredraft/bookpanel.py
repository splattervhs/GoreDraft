"""Book Mode panels: Book Setup (right dock), Front & Back Matter, Publish (KDP / IngramSpark / e-book)."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget,
                               QToolButton, QVBoxLayout, QWidget)

from . import book as B

OK, WARN, FAIL = "#4ade80", "#f5a524", "#ff3b3b"
MARK = {"ok": ("✓", OK), "warn": ("!", WARN), "fail": ("✕", FAIL)}


def _section(text):
    l = QLabel(text)
    l.setObjectName("Section")
    return l


def _note(text):
    l = QLabel(text)
    l.setWordWrap(True)
    l.setStyleSheet("color: #9a8f98; font-size: 8.5pt;")
    return l


def preflight_html(items) -> str:
    rows = "".join(f'<tr><td style="color:{MARK[lv][1]};padding-right:6px"><b>{MARK[lv][0]}</b></td>'
                   f'<td>{msg}</td></tr>' for lv, msg in items)
    return f"<table cellspacing=0 cellpadding=2>{rows}</table>"


# =============================================================== Book Setup panel
class BookSetupPanel(QWidget):
    changed = Signal(dict)          # new book settings
    matterRequested = Signal()
    moreRequested = Signal()
    publishRequested = Signal()

    POCKETS = ["Pocket 4.25 × 7 in", "Pocket 4.37 × 7 in"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._s = dict(B.DEFAULT_BOOK)
        self._busy = False
        self.title: dict = {}
        self.md_source = lambda: ""
        self.pages_source = lambda: 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        outer.addWidget(sc)
        body = QWidget()
        sc.setWidget(body)
        v = QVBoxLayout(body)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(8)

        v.addWidget(_section("Publish to"))
        row = QHBoxLayout()
        self.kdp, self.ingram, self.ebook = QCheckBox("KDP"), QCheckBox("IngramSpark"), QCheckBox("E-book")
        for w in (self.kdp, self.ingram, self.ebook):
            row.addWidget(w)
            w.toggled.connect(self._emit)
        row.addStretch(1)
        v.addLayout(row)

        v.addWidget(_section("Trim size"))
        self.trim_group = QButtonGroup(self)
        self.trim_buttons = {}
        for name in self.POCKETS:
            rb = QRadioButton(name.replace(" in", "\""))
            rb.setToolTip("Standard at IngramSpark · custom trim at KDP (Amazon only, no Expanded Distribution)")
            self.trim_group.addButton(rb)
            self.trim_buttons[name] = rb
            v.addWidget(rb)
        orow = QHBoxLayout()
        self.other_rb = QRadioButton("Other")
        self.trim_group.addButton(self.other_rb)
        self.other = QComboBox()
        self.other.addItems([n for n in B.TRIM_SPECS if n not in self.POCKETS])
        orow.addWidget(self.other_rb)
        orow.addWidget(self.other, 1)
        v.addLayout(orow)
        self.trim_group.buttonToggled.connect(lambda *_: self._emit())
        self.other.currentIndexChanged.connect(lambda *_: (self.other_rb.setChecked(True), self._emit()))
        self.trim_note = _note("")
        v.addWidget(self.trim_note)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        self.paper = QComboBox()
        self.paper.addItems(["Cream", "White"])
        self.font = QComboBox()
        self.font.setEditable(True)
        self.font.addItems(B.FONTS)
        self.size = QDoubleSpinBox()
        self.size.setRange(7, 16)
        self.size.setSingleStep(0.5)
        self.size.setSuffix(" pt")
        self.leading = QDoubleSpinBox()
        self.leading.setRange(1.0, 2.5)
        self.leading.setSingleStep(0.05)
        self.leading.setSuffix(" ×")
        for k, (lab, w) in enumerate((("Paper", self.paper), ("Font", self.font), ("Size", self.size),
                                      ("Line spacing", self.leading))):
            g.addWidget(QLabel(lab), (k // 2) * 2, k % 2)
            g.addWidget(w, (k // 2) * 2 + 1, k % 2)
        v.addLayout(g)
        self.paper.currentIndexChanged.connect(self._emit)
        self.font.currentTextChanged.connect(self._emit)
        self.size.valueChanged.connect(self._emit)
        self.leading.valueChanged.connect(self._emit)

        self.ink = QCheckBox("Colour interior (red accents print red)")
        self.ink.setToolTip("Off: black-ink paperback, the cheap standard. Red drop caps and spatter come out black.\n"
                            "On: only if you've chosen a colour interior at KDP / IngramSpark, which costs a lot more per copy.")
        self.ink.toggled.connect(self._emit)
        v.addWidget(self.ink)
        self.margins = QLabel()
        self.margins.setWordWrap(True)
        self.margins.setStyleSheet("background:#1f1924;border:1px solid #2e2533;border-radius:4px;padding:8px;font-size:8.5pt;")
        v.addWidget(self.margins)

        v.addWidget(_section("Chapter style"))
        cs = QHBoxLayout()
        self.style_group = QButtonGroup(self)
        self.style_buttons = {}
        for name in B.CHAPTER_STYLES:
            b = QToolButton()
            b.setText(name)
            b.setCheckable(True)
            b.setMinimumHeight(40)
            b.setToolButtonStyle(Qt.ToolButtonTextOnly)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.style_group.addButton(b)
            self.style_buttons[name] = b
            cs.addWidget(b)
        self.style_group.buttonToggled.connect(lambda *_: self._emit())
        body.setStyleSheet("QToolButton{background:#1f1924;border:1px solid #2e2533;border-radius:3px;padding:4px}"
                           "QToolButton:checked{background:#3a0d12;border:1px solid #ff3b3b;color:#ffffff}")
        v.addLayout(cs)
        self.drop = QCheckBox("Drop cap")
        self.lead = QCheckBox("Small-caps first words")
        self.recto = QCheckBox("Chapters start on a right-hand page")
        self.orn = QCheckBox("Ornament under the chapter title")
        for w in (self.drop, self.lead, self.recto, self.orn):
            v.addWidget(w)
            w.toggled.connect(self._emit)
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Sink"))
        self.sink = QSlider(Qt.Horizontal)
        self.sink.setRange(0, 80)
        self.sink.setToolTip("Space above each chapter heading")
        self.sink.valueChanged.connect(self._emit)
        srow.addWidget(self.sink, 1)
        v.addLayout(srow)
        trow = QHBoxLayout()
        trow.addWidget(QLabel("Title page"))
        self.tstyle = QComboBox()
        self.tstyle.addItems(B.TITLE_STYLES)
        self.tstyle.currentIndexChanged.connect(self._emit)
        trow.addWidget(self.tstyle, 1)
        v.addLayout(trow)

        brow = QHBoxLayout()
        bm = QPushButton("Front && back matter…")
        bm.clicked.connect(self.matterRequested.emit)
        mo = QPushButton("More…")
        mo.setToolTip("Indents, justification, scene-break mark, smart quotes, language, e-book cover")
        mo.clicked.connect(self.moreRequested.emit)
        brow.addWidget(bm, 1)
        brow.addWidget(mo)
        v.addLayout(brow)

        v.addWidget(_section("Pre-flight"))
        self.pre = QLabel()
        self.pre.setWordWrap(True)
        self.pre.setTextFormat(Qt.RichText)
        self.pre.setStyleSheet("background:#1f1924;border:1px solid #2e2533;border-radius:4px;padding:8px;font-size:9pt;")
        v.addWidget(self.pre)
        pub = QPushButton("PUBLISH ▸")
        pub.setObjectName("Primary")
        pub.setStyleSheet("QPushButton{background:#d11a22;color:white;font-weight:bold;letter-spacing:1px;"
                          "padding:8px;border:none;border-radius:3px}QPushButton:hover{background:#ff3b3b}")
        pub.clicked.connect(self.publishRequested.emit)
        v.addWidget(pub)
        v.addStretch(1)

    def load(self, title: dict):
        self.title = title
        s = B.book_settings(title)
        self._s = s
        self._busy = True
        self.kdp.setChecked(bool(s["kdp"]))
        self.ingram.setChecked(bool(s["ingram"]))
        self.ebook.setChecked(bool(s["ebook"]))
        if s["trim"] in self.trim_buttons:
            self.trim_buttons[s["trim"]].setChecked(True)
        else:
            self.other_rb.setChecked(True)
            self.other.setCurrentText(s["trim"])
        self.paper.setCurrentText(s["paper"].title())
        self.ink.setChecked(s.get("ink") == "colour")
        self.font.setCurrentText(s["font"])
        self.size.setValue(float(s["size"]))
        self.leading.setValue(float(s["leading"]))
        self.style_buttons.get(s["chapter_style"], self.style_buttons["Classic"]).setChecked(True)
        self.drop.setChecked(bool(s["drop_cap"]))
        self.lead.setChecked(bool(s["smallcaps_lead"]))
        self.recto.setChecked(bool(s["recto"]))
        self.orn.setChecked(bool(s["ornament"]))
        self.sink.setValue(int(s["sink"]))
        self.tstyle.setCurrentText(s["title_style"])
        self._busy = False
        self.refresh()

    def values(self) -> dict:
        s = dict(self._s)
        trim = next((n for n, b in self.trim_buttons.items() if b.isChecked()), None) or self.other.currentText()
        s.update(kdp=self.kdp.isChecked(), ingram=self.ingram.isChecked(), ebook=self.ebook.isChecked(),
                 trim=trim, paper=self.paper.currentText().lower(), ink="colour" if self.ink.isChecked() else "black", font=self.font.currentText().strip() or "EB Garamond",
                 size=self.size.value(), leading=self.leading.value(),
                 chapter_style=next((n for n, b in self.style_buttons.items() if b.isChecked()), "Classic"),
                 drop_cap=self.drop.isChecked(), smallcaps_lead=self.lead.isChecked(), recto=self.recto.isChecked(),
                 ornament=self.orn.isChecked(), sink=self.sink.value(), title_style=self.tstyle.currentText())
        return s

    def _emit(self, *_):
        if self._busy:
            return
        old_trim = self._s.get("trim")
        self._s = self.values()
        if self._s["trim"] != old_trim:     # a new trim: sensible type size for it
            t = B.trim_spec(self._s)
            self._busy = True
            self.size.setValue(t["size"])
            self.leading.setValue(t["lead"])
            self._busy = False
            self._s = self.values()
        self.changed.emit(self._s)
        self.refresh()

    def refresh(self):
        s = self._s
        t = B.trim_spec(s)
        kdp = {"standard": "standard KDP trim", "custom": "KDP custom trim (Amazon only)", "none": "manuscript, not for print"}[t["kdp"]]
        ing = "standard IngramSpark trim" if t["ingram"] else "not an IngramSpark trim"
        self.trim_note.setText(f"{kdp} · {ing}")
        pages = self.pages_source() or 0
        if pages:
            mg = B.margins(s, pages, "ingram" if s.get("ingram") and not s.get("kdp") else "kdp")
            cov = B.kdp_cover(s, pages)
            self.margins.setText(f"<span style='color:#9a8f98'>MARGINS · auto from page count</span><br>"
                                 f"~{pages} pages · gutter {mg['inner']:.3g}\" · outside {mg['outer']:.3g}\"<br>"
                                 f"top {mg['top']:.3g}\" · bottom {mg['bottom']:.3g}\" · spine {cov['spine']:.2f}\"")
        md = self.md_source() if callable(self.md_source) else ""
        self.pre.setText(preflight_html(B.preflight(self.title, md, s, pages or None)))


# =============================================================== Front & back matter
class MatterDialog(QDialog):
    SECTIONS = [("half_title", "Half-title", "front"), ("title_page", "Title page", "front"),
                ("copyright", "Copyright", "front"), ("dedication", "Dedication", "front"),
                ("epigraph", "Epigraph", "front"), ("contents", "Contents", "front"),
                ("warning", "Content warning", "front"),
                ("acknowledgements", "Acknowledgements", "back"), ("about", "About the Author", "back"),
                ("also_by", "Also by / Also from", "back"), ("newsletter", "Newsletter (e-book only)", "back")]

    def __init__(self, parent, title: dict, fmt: dict):
        super().__init__(parent)
        self.setWindowTitle("Front & Back Matter")
        self.resize(980, 640)
        self.title_d = title
        self.fmt = fmt
        m = B.matter_settings(title)
        self.m = m
        h = QHBoxLayout(self)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMaximumWidth(250)
        last = None
        for key, label, where in self.SECTIONS:
            if where != last:
                it = QListWidgetItem("FRONT" if where == "front" else "BACK")
                it.setFlags(Qt.NoItemFlags)
                it.setForeground(QColor("#ff3b3b"))
                self.list.addItem(it)
                last = where
            it = QListWidgetItem(label)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if m.get(key) else Qt.Unchecked)
            it.setData(Qt.UserRole, key)
            self.list.addItem(it)
        left.addWidget(self.list)
        left.addWidget(_note("Order follows publishing convention. Contents shows page numbers in print "
                             "and links in the e-book."))
        h.addLayout(left)
        self.stack = QStackedWidget()
        h.addWidget(self.stack, 1)
        self.fields = {}
        self.pages = {}
        for key, label, _w in self.SECTIONS:
            self.pages[key] = self.stack.addWidget(self._page(key, label))
        right = QVBoxLayout()
        right.addWidget(_section("Preview"))
        self.preview = QLabel()
        self.preview.setFixedWidth(260)
        self.preview.setMinimumHeight(400)
        self.preview.setWordWrap(True)
        self.preview.setAlignment(Qt.AlignBottom | Qt.AlignLeft)
        self.preview.setStyleSheet("background:#fdfcf8;color:#1a1418;padding:18px;font-family:'EB Garamond',Georgia;font-size:8.5pt;")
        right.addWidget(self.preview, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)
        h.addLayout(right)
        self.list.currentRowChanged.connect(self._row)
        self.list.itemChanged.connect(lambda *_: self._update_preview())
        self.list.setCurrentRow(3)

    def _line(self, key, ph=""):
        w = QLineEdit(str(self.m.get(key, "")))
        w.setPlaceholderText(ph)
        w.textChanged.connect(self._update_preview)
        self.fields[key] = w
        return w

    def _text(self, key, ph="", h=160):
        w = QPlainTextEdit(self.m.get(key, ""))
        w.setPlaceholderText(ph)
        w.setMinimumHeight(h)
        w.textChanged.connect(self._update_preview)
        self.fields[key] = w
        return w

    def _check(self, key, label):
        w = QCheckBox(label)
        w.setChecked(bool(self.m.get(key)))
        w.toggled.connect(self._update_preview)
        self.fields[key] = w
        return w

    def _page(self, key, label):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(_section(label))
        if key == "copyright":
            f = QFormLayout()
            f.addRow("Copyright holder", self._line("holder"))
            f.addRow("Year", self._line("year"))
            f.addRow("Imprint / publisher", self._line("imprint", "e.g. Splatter VHS"))
            f.addRow("Edition", self._line("edition"))
            f.addRow("ISBN · paperback", self._line("isbn_print", "Your own ISBN: IngramSpark needs one"))
            f.addRow("ISBN · e-book", self._line("isbn_ebook", "Optional. Kindle doesn't need one"))
            f.addRow("“Printed in…”", self._line("printed_in", "e.g. Printed in Australia (print only)"))
            v.addLayout(f)
            v.addWidget(QLabel("Credits (one per line)"))
            v.addWidget(self._text("credits", "Based on the screenplay… / Cover art by…", 70))
            v.addWidget(self._check("rights", "All rights reserved"))
            v.addWidget(self._check("disclaimer", "Fiction disclaimer"))
            v.addWidget(_note("Publishing on KDP and IngramSpark? Buy ISBNs from Thorpe-Bowker, Australia's ISBN "
                              "agency: KDP's free ISBN can't be used anywhere else. Australian books also go to the "
                              "National Library under legal deposit."))
        elif key in ("dedication", "epigraph", "warning", "acknowledgements", "about", "also_by", "newsletter"):
            tips = dict(dedication="For the night shift.", epigraph="A quote that sets the tone.",
                        warning="This book contains graphic violence, gore and strong language.",
                        acknowledgements="Thanks to…", about="Caid Rhymes writes horror in Brisbane…",
                        also_by="*Squirmers*\n\n*Neon Slasher*", newsletter="Want the next one first? Join the list.")
            v.addWidget(self._text(f"{key}_text", tips[key]))
            if key == "epigraph":
                f = QFormLayout()
                f.addRow("Source", self._line("epigraph_source", "who said it"))
                v.addLayout(f)
            if key == "newsletter":
                f = QFormLayout()
                f.addRow("Link", self._line("newsletter_url", "https://…"))
                v.addLayout(f)
            v.addWidget(_note("*italic* and **bold** work. A blank line starts a new paragraph."))
        elif key == "title_page":
            v.addWidget(_note("Title, subtitle and author come from the Title Page tab. Pick the title-page style "
                              "in Book Setup."))
        elif key == "half_title":
            v.addWidget(_note("Just the title, on its own right-hand page before the title page."))
        elif key == "contents":
            v.addWidget(_note("Built from your chapters. Page numbers in the PDF, tappable links in the e-book."))
        v.addStretch(1)
        return page

    def _row(self, r):
        it = self.list.item(r)
        key = it.data(Qt.UserRole) if it else None
        if key in self.pages:
            self.stack.setCurrentIndex(self.pages[key])
        self._update_preview()

    def values(self) -> dict:
        m = dict(self.m)
        for i in range(self.list.count()):
            it = self.list.item(i)
            k = it.data(Qt.UserRole)
            if k:
                m[k] = it.checkState() == Qt.Checked
        for k, w in self.fields.items():
            if isinstance(w, QLineEdit):
                m[k] = w.text().strip()
            elif isinstance(w, QPlainTextEdit):
                m[k] = w.toPlainText().strip()
            elif isinstance(w, QCheckBox):
                m[k] = w.isChecked()
        return m

    def _update_preview(self, *_):
        it = self.list.currentItem()
        key = it.data(Qt.UserRole) if it else None
        m = self.values()
        t = dict(self.title_d)
        t["matter"] = m
        if key == "copyright":
            paras = B.copyright_paragraphs(t, B.matter_settings(t), self.fmt)
            self.preview.setAlignment(Qt.AlignBottom | Qt.AlignLeft)
            self.preview.setText("".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paras))
        elif key and m.get(f"{key}_text"):
            self.preview.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            self.preview.setText("<br><br><br>" + B.inline_html(m[f"{key}_text"]).replace("\n", "<br>"))
        elif key == "title_page":
            self.preview.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            self.preview.setText(f"<br><br><br><b style='font-size:14pt'>{(t.get('title') or '').upper()}</b><br>"
                                 f"<i>{t.get('subtitle', '')}</i><br><br><br><br>{(t.get('author') or '').upper()}")
        else:
            self.preview.setText("")


# =============================================================== cover template
def cover_template(fmt: dict, pages: int, title: dict, path: str):
    """KDP full-wrap cover guide at 300 dpi: bleed, trim, spine, safe areas, barcode box."""
    c = B.kdp_cover(fmt, pages)
    t = B.trim_spec(fmt)
    dpi = 300
    w, h = c["px"]
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    b = c["bleed"] * dpi
    tw, th, sp = t["w"] * dpi, t["h"] * dpi, c["spine"] * dpi
    p.fillRect(QRectF(0, 0, w, h), QColor("#fbe3e4"))
    p.fillRect(QRectF(b, b, w - 2 * b, h - 2 * b), QColor("white"))
    safe = 0.25 * dpi
    p.setPen(QPen(QColor("#3b82f6"), 3, Qt.DashLine))
    p.drawRect(QRectF(b + safe, b + safe, tw - 2 * safe, th - 2 * safe))
    p.drawRect(QRectF(b + tw + sp + safe, b + safe, tw - 2 * safe, th - 2 * safe))
    p.fillRect(QRectF(b + tw, b, sp, th), QColor("#fde68a"))
    p.setPen(QPen(QColor("#b3121a"), 4))
    p.drawRect(QRectF(b, b, w - 2 * b, h - 2 * b))
    p.drawLine(int(b + tw), 0, int(b + tw), h)
    p.drawLine(int(b + tw + sp), 0, int(b + tw + sp), h)
    bw, bh = 2.0 * dpi, 1.2 * dpi
    p.setPen(QPen(QColor("#111"), 3))
    p.drawRect(QRectF(b + tw - safe - bw, b + th - safe - bh, bw, bh))
    f = QFont("Inter")
    f.setPixelSize(int(dpi * 0.11))
    p.setFont(f)
    p.drawText(QRectF(b + tw - safe - bw, b + th - safe - bh, bw, bh), Qt.AlignCenter, "BARCODE AREA\n2 × 1.2 in")
    f.setPixelSize(int(dpi * 0.16))
    p.setFont(f)
    p.drawText(QRectF(b, b + th * 0.42, tw, dpi), Qt.AlignCenter, "BACK COVER")
    p.drawText(QRectF(b + tw + sp, b + th * 0.42, tw, dpi), Qt.AlignCenter, "FRONT COVER")
    f.setPixelSize(int(dpi * 0.085))
    p.setFont(f)
    info = (f"{title.get('title', '')} · {fmt['trim']} · {pages} pages · {fmt.get('paper', 'cream')} paper\n"
            f"Full wrap {c['width']:.3f} × {c['height']:.3f} in with 0.125 in bleed · spine {c['spine']:.3f} in · "
            f"{w} × {h} px at 300 dpi\nRed: trim + spine folds · pink: bleed (gets cut off) · blue: keep text inside · "
            f"{'spine text OK' if c['spine_text'] else 'too thin for spine text'}")
    p.drawText(QRectF(b + safe, b + safe, tw * 2 + sp - 2 * safe, dpi * 0.6), Qt.AlignLeft | Qt.AlignTop, info)
    p.save()
    p.translate(b + tw + sp / 2, b + th / 2)
    p.rotate(90)
    f.setPixelSize(int(min(dpi * 0.1, max(10, sp * 0.4))))
    p.setFont(f)
    p.drawText(QRectF(-th / 2, -sp / 2, th, sp), Qt.AlignCenter, "SPINE" if c["spine_text"] else "")
    p.restore()
    p.end()
    img.save(path)
    return c


# =============================================================== Publish
class PublishDialog(QDialog):
    def __init__(self, parent, title: dict, md: str, fmt: dict, pages_estimate: int, default_dir: str):
        super().__init__(parent)
        self.setWindowTitle("Publish")
        self.resize(820, 640)
        self.title_d, self.md, self.fmt = title, md, dict(fmt)
        self.pages = pages_estimate
        v = QVBoxLayout(self)
        name = title.get("title") or "Untitled"
        head = QLabel(f"<span style='color:#ff3b3b;font-family:Courier Prime;letter-spacing:3px'><b>PUBLISH</b></span><br>"
                      f"<span style='font-size:16pt;font-weight:600'>{name}</span><br>"
                      f"<span style='color:#9a8f98'>{len(md.split()):,} words · ~{pages_estimate} pages · "
                      f"{fmt['trim']} · {fmt.get('paper', 'cream')} paper</span>")
        v.addWidget(head)
        grid = QGridLayout()
        self.cb = {}
        for k, (key, label, sub) in enumerate((
                ("kdp", "KDP paperback", f"PDF · {fmt['trim']} · fonts embedded"),
                ("ingram", "IngramSpark paperback", "PDF · 0.5\" minimum margins · fonts embedded"),
                ("ebook", "E-book", "EPUB 3 · Kindle (via KDP), Kobo, Apple, Google"),
                ("word", "Editor's copy", "Word .docx · re-imports cleanly"))):
            box = QGroupBox()
            bl = QVBoxLayout(box)
            c = QCheckBox(label)
            c.setStyleSheet("font-weight:bold;")
            c.setChecked(bool(fmt.get(key, key != "word")))
            bl.addWidget(c)
            bl.addWidget(_note(sub))
            self.cb[key] = c
            grid.addWidget(box, k // 2, k % 2)
        v.addLayout(grid)
        self.pre = QLabel()
        self.pre.setTextFormat(Qt.RichText)
        self.pre.setWordWrap(True)
        self.pre.setStyleSheet("background:#1f1924;border:1px solid #2e2533;border-radius:4px;padding:10px;")
        v.addWidget(_section("Pre-flight"))
        v.addWidget(self.pre)
        self.cover = QLabel()
        self.cover.setStyleSheet("font-family:'Courier Prime';color:#f1e6c8;")
        v.addWidget(self.cover)
        self.tpl = QCheckBox("Also save the KDP cover template PNG (guides for your cover artist)")
        self.tpl.setChecked(True)
        v.addWidget(self.tpl)
        drow = QHBoxLayout()
        self.dir = QLineEdit(fmt.get("out_dir") or default_dir)
        b = QPushButton("Folder…")
        b.clicked.connect(self._pick)
        drow.addWidget(QLabel("Save to"))
        drow.addWidget(self.dir, 1)
        drow.addWidget(b)
        v.addLayout(drow)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.RichText)
        self.result.setOpenExternalLinks(True)
        v.addWidget(self.result)
        v.addStretch(1)
        row = QHBoxLayout()
        self.open_btn = QPushButton("Open folder")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._open)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        self.build_btn = QPushButton("BUILD ▸")
        self.build_btn.setStyleSheet("QPushButton{background:#d11a22;color:white;font-weight:bold;letter-spacing:1px;"
                                     "padding:8px 18px;border:none;border-radius:3px}QPushButton:hover{background:#ff3b3b}")
        self.build_btn.clicked.connect(self.build)
        row.addWidget(self.open_btn)
        row.addStretch(1)
        row.addWidget(close)
        row.addWidget(self.build_btn)
        v.addLayout(row)
        for c in self.cb.values():
            c.toggled.connect(self._refresh)
        self.out_folder = None
        self._refresh()

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "Save the release files in", self.dir.text())
        if d:
            self.dir.setText(d)

    def _open(self):
        if self.out_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.out_folder)))

    def _settings(self):
        s = dict(self.fmt)
        for k, c in self.cb.items():
            s[k] = c.isChecked()
        s["out_dir"] = self.dir.text().strip()
        return s

    def _refresh(self, *_):
        s = self._settings()
        n = sum(1 for c in self.cb.values() if c.isChecked()) + (1 if self.tpl.isChecked() and s["kdp"] else 0)
        self.build_btn.setText(f"BUILD {n} FILE{'S' if n != 1 else ''} ▸")
        self.pre.setText(preflight_html(B.preflight(self.title_d, self.md, s, self.pages)))
        c = B.kdp_cover(s, self.pages)
        self.cover.setText(f"KDP COVER · spine {c['spine']:.3f}\" · full wrap {c['width']:.2f} × {c['height']:.2f}\" · "
                           f"{c['px'][0]} × {c['px'][1]} px at 300 dpi"
                           + ("" if c["spine_text"] else " · too thin for spine text"))

    def build(self):
        from .bookpdf import export_book_pdf
        s = self._settings()
        base = Path(s["out_dir"] or str(Path.home()))
        name = re.sub(r"[^\w\- ]+", "", self.title_d.get("title") or "Book").strip() or "Book"
        folder = base / f"{name} release {date.today().isoformat()}"
        made = []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            pages = self.pages
            if s["kdp"]:
                (folder / "kdp").mkdir(exist_ok=True)
                info = export_book_pdf(self.title_d, self.md, str(folder / "kdp" / f"{name} - KDP paperback interior.pdf"), s, "kdp")
                pages = info["pages"]
                made.append(f"kdp/{name} - KDP paperback interior.pdf · {info['pages']} pages, gutter {info['margins']['inner']:.3g}\"")
                if self.tpl.isChecked():
                    cover_template(s, pages, self.title_d, str(folder / "kdp" / f"{name} - KDP cover template.png"))
                    made.append(f"kdp/{name} - KDP cover template.png")
            if s["ingram"]:
                (folder / "ingram").mkdir(exist_ok=True)
                info = export_book_pdf(self.title_d, self.md, str(folder / "ingram" / f"{name} - IngramSpark interior.pdf"), s, "ingram")
                made.append(f"ingram/{name} - IngramSpark interior.pdf · {info['pages']} pages (use IngramSpark's "
                            f"cover template generator for this edition)")
            if s["ebook"]:
                B.export_epub(self.title_d, self.md, str(folder / f"{name}.epub"), s)
                made.append(f"{name}.epub")
            if s["word"]:
                B.export_docx(self.title_d, self.md, str(folder / f"{name}.docx"), s)
                made.append(f"{name}.docx")
        except Exception as ex:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Build failed", str(ex))
            return
        QApplication.restoreOverrideCursor()
        self.out_folder = folder
        self.fmt.update(out_dir=s["out_dir"])
        self.pages = pages
        self._refresh()
        self.open_btn.setEnabled(True)
        self.result.setText(f"<b style='color:{OK}'>Built in {folder}</b><br>" + "<br>".join(f"• {m}" for m in made))
        self.saved_settings = s
