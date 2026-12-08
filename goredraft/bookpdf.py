"""Print-ready book PDFs for KDP and IngramSpark.

Front matter (half-title, title page, copyright, dedication, epigraph, contents, content warning),
chapters in the chosen style with drop caps and small-caps lead-ins, back matter, running heads and
folios. Chapters can start on right-hand pages; the page count comes out even. Margins follow the
printer's rules for the final page count (re-laid out when the page count crosses a gutter step).
"""
from __future__ import annotations

import math
import random
import re

from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen,
                           QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat,
                           QTextFrameFormat, QTextLength)

from . import book as B

DPI = 300
RED = QColor("#b3121a")
TAPE = QColor("#f1e6c8")
INKS = {"colour": (QColor("#b3121a"), QColor("#f1e6c8")), "black": (QColor("#111111"), QColor("#e6e6e6"))}
PROPORTIONAL = QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
DROP_LINES = 3


def _fonts(fmt):
    body = QFont()
    body.setFamilies([fmt.get("font", "EB Garamond"), "EB Garamond", "Georgia", "DejaVu Serif", "Times New Roman"])
    body.setPointSizeF(float(fmt.get("size", 10)))
    body.setKerning(True)
    return body


def _scale(writer, font) -> float:
    """Qt scales block margins / frame lengths on a 300 dpi PDF device. Measure the factor once."""
    d = QTextDocument()
    d.documentLayout().setPaintDevice(writer)
    d.setDefaultFont(font)
    d.setDocumentMargin(0)
    c = QTextCursor(d)
    c.insertText("a")
    f = QTextBlockFormat()
    f.setTopMargin(100)
    c.insertBlock(f)
    c.insertText("b")
    lay = d.documentLayout()
    b1, b2 = d.firstBlock(), d.firstBlock().next()
    gap = lay.blockBoundingRect(b2).top() - lay.blockBoundingRect(b1).bottom()
    return gap / 100.0 if gap > 0 else 1.0


class _Body:
    """The chapters + back matter as one paginated QTextDocument, plus what painting needs to know."""

    def __init__(self, writer, fmt, title, md, body_w, body_h):
        self.fmt, self.writer = fmt, writer
        self.font = _fonts(fmt)
        self.size = float(fmt.get("size", 10))
        self.pt = DPI / 72.0
        self.k = _scale(writer, self.font)
        self.doc = QTextDocument()
        self.doc.documentLayout().setPaintDevice(writer)
        self.doc.setDefaultFont(self.font)
        self.doc.setDocumentMargin(0)
        self.doc.setPageSize(QSizeF(body_w, body_h))
        self.body_w, self.body_h = body_w, body_h
        self.cur = QTextCursor(self.doc)
        self.first = True
        self.chapters = []        # (block, label for contents)
        self.drops = []           # (frame, para block, letters, font)
        self.splats = []          # chapter label blocks for the Splatter style
        self.back = []            # back matter heading blocks
        self.lead = int(round(float(fmt.get("leading", 1.3)) * 100))
        self._build(title, md)

    def px(self, points):           # a block margin in device px
        return points * self.pt / self.k

    def _block(self, bf: QTextBlockFormat):
        if bf.lineHeightType() == 0:
            bf.setLineHeight(self.lead, PROPORTIONAL)
        if self.first:
            self.cur.setBlockFormat(bf)
            self.first = False
        else:
            self.cur.insertBlock(bf)
        self.cur.setBlockCharFormat(QTextCharFormat())

    def _runs(self, md, base=None, smallcaps_words=0):
        cnt = 0
        for t, i, b, u, sc in B.inline_runs(md):
            cf = QTextCharFormat(base) if base is not None else QTextCharFormat()
            if i:
                cf.setFontItalic(not (base is not None and base.fontItalic()))
            if b:
                cf.setFontWeight(QFont.DemiBold)
            if u:
                cf.setFontUnderline(True)
            if sc:
                cf.setFontCapitalization(QFont.SmallCaps)
            t = t.replace("\n", " ")
            if smallcaps_words and cnt < smallcaps_words:
                words = re.split(r"(\s+)", t)
                head, rest = [], []
                for w in words:
                    if cnt < smallcaps_words:
                        head.append(w)
                        if w.strip():
                            cnt += 1
                    else:
                        rest.append(w)
                scf = QTextCharFormat(cf)
                scf.setFontCapitalization(QFont.SmallCaps)
                scf.setFontLetterSpacing(103)
                self.cur.insertText("".join(head), scf)
                if rest:
                    self.cur.insertText("".join(rest), cf)
            else:
                self.cur.insertText(t, cf)

    def _chapter(self, b: B.Block, first_chapter: bool):
        fmt, size = self.fmt, self.size
        style = fmt.get("chapter_style", "Classic")
        d = B.chapter_display(b.text, style)
        sink = self.body_h * int(fmt.get("sink", 35)) / 100.0 * 0.55
        bf = QTextBlockFormat()
        bf.setAlignment(Qt.AlignLeft if style in ("Pulp", "Splatter") else Qt.AlignHCenter)
        if fmt.get("chapter_page", True) and not first_chapter:
            bf.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
        bf.setTopMargin(sink / self.k if fmt.get("chapter_page", True) else self.px(size * 3))
        bf.setBottomMargin(self.px(size * 0.35))
        self._block(bf)
        self.chapters.append((self.cur.block(), B.plain_inline(b.text) + (f": {B.plain_inline(b.sub)}" if b.sub else "")))
        cf = QTextCharFormat()
        if style == "Pulp":
            cf.setFontFamilies(["Courier Prime", "Courier New"])
            cf.setFontWeight(QFont.Bold)
            cf.setFontPointSize(size * 3.4)
            self.cur.insertText(d["big"], cf)
        elif style == "Splatter":
            cf.setFontFamilies(["Anton", "Impact", "Arial Black"])
            cf.setFontPointSize(size * 3.2)
            cf.setForeground(RED)
            cf.setFontLetterSpacing(103)
            self.cur.insertText(d["big"], cf)
            self.splats.append(self.cur.block())
        elif style == "Minimal":
            cf.setFontPointSize(size * 0.85)
            cf.setForeground(QColor("#555"))
            self.cur.insertText(d["label"], cf)
        else:
            cf.setFontPointSize(size * 0.8)
            cf.setFontLetterSpacingType(QFont.AbsoluteSpacing)
            cf.setFontLetterSpacing(size * 0.32)
            self.cur.insertText(d["label"], cf)
        if b.sub or style == "Pulp":
            bf2 = QTextBlockFormat()
            bf2.setAlignment(Qt.AlignLeft if style in ("Pulp", "Splatter") else Qt.AlignHCenter)
            bf2.setBottomMargin(self.px(size * (1.0 if style == "Pulp" else 2.4)))
            if style == "Pulp":
                bf2.setProperty(QTextFormat.BlockTrailingHorizontalRulerWidth, QTextLength(QTextLength.PercentageLength, 100))
            self._block(bf2)
            cf2 = QTextCharFormat()
            sub = B.plain_inline(b.sub) if b.sub else ""
            if style == "Pulp":
                cf2.setFontFamilies(["Courier Prime", "Courier New"])
                cf2.setFontWeight(QFont.Bold)
                cf2.setFontPointSize(size * 0.85)
                sub = sub.upper()
            elif style == "Minimal":
                cf2.setFontPointSize(size * 1.15)
            else:
                cf2.setFontItalic(True)
                cf2.setFontPointSize(size * 1.4)
            self.cur.insertText(sub or " ", cf2)
            if style == "Pulp":
                sp = QTextBlockFormat()
                sp.setBottomMargin(self.px(size * 1.4))
                self._block(sp)
        else:
            sp = QTextBlockFormat()
            sp.setBottomMargin(self.px(size * 1.6))
            self._block(sp)
        if fmt.get("ornament"):
            ob = QTextBlockFormat()
            ob.setAlignment(Qt.AlignHCenter)
            ob.setBottomMargin(self.px(size * 1.2))
            self._block(ob)
            self.cur.insertText("❦", QTextCharFormat())

    def _para(self, b: B.Block, align, indent, gap):
        bf = QTextBlockFormat()
        bf.setAlignment(align)
        bf.setTextIndent(0 if b.first else indent * self.pt)
        bf.setBottomMargin(self.px(gap))
        bf.setLineHeight(self.lead, PROPORTIONAL)
        text = b.text
        drop = b.first and self.fmt.get("drop_cap", True) and self._after_chapter
        if drop:
            m = re.match(r"^([\"'“‘(\[]*)(\w)", B.plain_inline(text))
            if m and not re.match(r"^\s*[*_<\\]", text):
                letters = m.group(1) + m.group(2)
                text = text[len(letters):]
                self._drop_frame(letters)          # the frame splits off after the previous block
                self.cur = QTextCursor(self.doc)
                self.cur.movePosition(QTextCursor.End)
                self.cur.setBlockFormat(bf)
                self._runs(text, smallcaps_words=3 if self.fmt.get("smallcaps_lead", True) else 0)
                self.drops[-1] = self.drops[-1] + (self.cur.block(),)
                return
        self._block(bf)
        lead = 4 if (b.first and self.fmt.get("smallcaps_lead", True) and self._after_chapter) else 0
        self._runs(text, smallcaps_words=lead)

    def _drop_frame(self, letters):
        size = self.size
        bfm = QFontMetricsF(self.font, self.writer)
        line = bfm.lineSpacing() * self.lead / 100.0
        big = QFont(self.font)
        big.setWeight(QFont.DemiBold)
        cap10 = QFontMetricsF(big, self.writer).capHeight() or bfm.capHeight()
        target = line * (DROP_LINES - 1) + bfm.capHeight()
        big.setPointSizeF(size * target / cap10)
        fm = QFontMetricsF(big, self.writer)
        w = fm.horizontalAdvance(letters)
        ff = QTextFrameFormat()
        ff.setPosition(QTextFrameFormat.FloatLeft)
        ff.setMargin(0)
        ff.setPadding(0)
        ff.setBorder(0)
        ff.setRightMargin(line * 0.3 / self.k)
        ff.setWidth(QTextLength(QTextLength.FixedLength, w / self.k))
        ff.setHeight(QTextLength(QTextLength.FixedLength, line * (DROP_LINES - 1) + bfm.ascent() * 0.75))   # heights aren't scaled
        fr = self.cur.insertFrame(ff)
        self.drops.append((fr, letters, big, line))

    def _build(self, title, md):
        fmt, size = self.fmt, self.size
        blocks = B.parse_book(B.prep_text(md, fmt))
        indent = 0 if fmt.get("block_paras") else float(fmt.get("indent", 1.5)) * size
        gap = size * 0.6 if fmt.get("block_paras") else 0
        align = Qt.AlignJustify if fmt.get("justify", True) else Qt.AlignLeft
        glyph = B.scene_glyph(fmt)
        pending_break = False
        first_chapter = True
        self._after_chapter = False
        if blocks and blocks[0].kind == "chapter" and fmt.get("chapter_page", True):
            sp = QTextBlockFormat()     # Qt ignores the first block's top margin: start with a 1 px spacer
            sp.setLineHeight(1, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
            self._block(sp)
        for b in blocks:
            if b.kind == "chapter":
                self._chapter(b, first_chapter)
                first_chapter = False
                self._after_chapter = True
                continue
            if b.kind == "pagebreak":
                pending_break = True
                continue
            if b.kind == "para":
                self._para(b, align, indent, gap)
                self._after_chapter = False
            else:
                bf = QTextBlockFormat()
                bf.setLineHeight(self.lead, PROPORTIONAL)
                if b.kind == "scene":
                    bf.setAlignment(Qt.AlignHCenter)
                    bf.setTopMargin(self.px(size * 0.6))
                    bf.setBottomMargin(self.px(size * 0.6))
                    self._block(bf)
                    self.cur.insertText(glyph or " ", QTextCharFormat())
                elif b.kind == "heading":
                    bf.setAlignment(Qt.AlignHCenter)
                    bf.setTopMargin(self.px(size))
                    bf.setBottomMargin(self.px(size * 0.6))
                    self._block(bf)
                    it = QTextCharFormat()
                    it.setFontItalic(True)
                    self._runs(b.text, it)
                elif b.kind == "quote":
                    bf.setAlignment(Qt.AlignLeft)
                    bf.setLeftMargin(self.px(size * 2))
                    bf.setRightMargin(self.px(size * 2))
                    bf.setTopMargin(self.px(size * 0.5))
                    bf.setBottomMargin(self.px(size * 0.5))
                    self._block(bf)
                    it = QTextCharFormat()
                    it.setFontItalic(True)
                    self._runs(b.text, it)
                elif b.kind == "center":
                    bf.setAlignment(Qt.AlignHCenter)
                    self._block(bf)
                    self._runs(b.text)
                self._after_chapter = False
            if pending_break:
                f = self.cur.blockFormat()
                f.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
                self.cur.setBlockFormat(f)
                pending_break = False
        # back matter
        for head, body_md in B.back_sections(B.matter_settings(title)):
            bf = QTextBlockFormat()
            bf.setAlignment(Qt.AlignHCenter)
            bf.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
            bf.setTopMargin(self.body_h * 0.18 / self.k)
            bf.setBottomMargin(self.px(size * 1.8))
            self._block(bf)
            self.back.append((self.cur.block(), head))
            cf = QTextCharFormat()
            cf.setFontLetterSpacingType(QFont.AbsoluteSpacing)
            cf.setFontLetterSpacing(size * 0.25)
            cf.setFontPointSize(size * 0.9)
            self.cur.insertText(head.upper(), cf)
            for k, p in enumerate(x for x in re.split(r"\n[ \t]*\n", body_md) if x.strip()):
                pb = QTextBlockFormat()
                pb.setAlignment(align)
                pb.setTextIndent(0 if k == 0 else indent * self.pt)
                pb.setLineHeight(self.lead, PROPORTIONAL)
                self._block(pb)
                self._runs(p.strip())

    # ---- after layout
    def page_of(self, block) -> int:
        return int(self.doc.documentLayout().blockBoundingRect(block).top() // self.body_h)

    def pages(self) -> int:
        return self.doc.pageCount()


def _page_writer(path, fmt, title):
    t = B.trim_spec(fmt)
    w = QPdfWriter(path)
    w.setResolution(DPI)
    w.setTitle(title.get("title") or "Book")
    w.setAuthor(title.get("author", ""))
    w.setCreator("GORE DRAFT")
    w.setPageLayout(QPageLayout(QPageSize(QSizeF(t["w"] * 25.4, t["h"] * 25.4), QPageSize.Millimeter, "Trim"),
                                QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    return w


def _layout(writer, fmt, title, md, pages_guess, target):
    t = B.trim_spec(fmt)
    mg = B.margins(fmt, pages_guess, target)
    body_w = (t["w"] - mg["inner"] - mg["outer"]) * DPI
    body_h = (t["h"] - mg["top"] - mg["bottom"]) * DPI
    return mg, _Body(writer, fmt, title, md, body_w, body_h)


def _plan(body: _Body, fmt, front_pages: int):
    """Map body pages to physical pages, adding blank versos so chapters open on rectos."""
    seq = []                       # list of ("front", i) | ("blank", None) | ("body", i)
    seq.extend(("front", i) for i in range(front_pages))
    if len(seq) % 2:
        seq.append(("blank", None))
    openers = {body.page_of(b) for b, _l in body.chapters} | {body.page_of(b) for b, _h in body.back}
    recto = fmt.get("recto", True) and fmt.get("chapter_page", True)
    folio = {}
    n_body = body.pages()
    for i in range(n_body):
        if recto and i in openers and len(seq) % 2 == 1 and i != 0:
            seq.append(("blank", None))
        seq.append(("body", i))
    if len(seq) % 2:
        seq.append(("blank", None))
    start = next((k for k, (kind, _i) in enumerate(seq) if kind == "body"), 0)
    for k, (kind, i) in enumerate(seq):
        if kind == "body":
            folio[i] = k - start + 1
    return seq, openers, folio


def _front_matter(title, fmt):
    m = B.matter_settings(title)
    pages = []
    if m.get("half_title"):
        pages.append(("half", None))
        pages.append(("blank", None))
    if m.get("title_page", True):
        pages.append(("title", None))
    if m.get("copyright"):
        pages.append(("copyright", None))
    if m.get("dedication") and m.get("dedication_text", "").strip():
        if len(pages) % 2:
            pages.append(("blank", None))
        pages.append(("dedication", None))
    if m.get("epigraph") and m.get("epigraph_text", "").strip():
        pages.append(("epigraph", None))
    if m.get("contents"):
        if len(pages) % 2:
            pages.append(("blank", None))
        pages.append(("contents", None))
    if m.get("warning"):
        pages.append(("warning", None))
    return pages, m


def export_book_pdf(title: dict, md: str, path: str, fmt: dict | None = None, target: str = "kdp") -> dict:
    global RED, TAPE
    fmt = fmt or B.book_settings(title)
    RED, TAPE = INKS["colour" if fmt.get("ink") == "colour" else "black"]   # black-ink paperbacks print grey anyway
    writer = _page_writer(path, fmt, title)
    t = B.trim_spec(fmt)
    front, m = _front_matter(title, fmt)
    words = len(md.split())
    guess = max(24, int(words / 180) + len(front))
    for _ in range(3):
        mg, body = _layout(writer, fmt, title, md, guess, target)
        seq, openers, folio = _plan(body, fmt, len(front))
        total = len(seq)
        if B.margins(fmt, total, target) == mg:
            break
        guess = total
    ph = t["h"] * DPI
    painter = QPainter(writer)
    small = QFont(body.font)
    small.setPointSizeF(body.size * 0.78)
    started = False

    def new_page():
        nonlocal started
        if started:
            writer.newPage()
        started = True

    for k, (kind, i) in enumerate(seq):
        new_page()
        recto = k % 2 == 0
        left = (mg["inner"] if recto else mg["outer"]) * DPI
        area = QRectF(left, mg["top"] * DPI, body.body_w, body.body_h)
        if kind == "blank":
            continue
        if kind == "front":
            _paint_front(painter, writer, front[i][0], area, title, fmt, m, body, folio)
            continue
        painter.save()
        painter.translate(left, mg["top"] * DPI - i * body.body_h)
        body.doc.drawContents(painter, QRectF(0, i * body.body_h, body.body_w, body.body_h))
        _paint_drops(painter, body, i)
        _paint_splats(painter, body, i)
        painter.restore()
        painter.setFont(small)
        painter.setPen(Qt.black)
        painter.drawText(QRectF(left, ph - mg["bottom"] * DPI + DPI * 0.12, body.body_w, DPI * 0.3),
                         Qt.AlignHCenter | Qt.AlignTop, str(folio[i]))
        if fmt.get("headers", True) and i not in openers:
            head = (title.get("author") or title.get("title", "")) if not recto else title.get("title", "")
            f2 = QFont(small)
            f2.setLetterSpacing(QFont.AbsoluteSpacing, body.size * 0.18)
            painter.setFont(f2)
            painter.drawText(QRectF(left, mg["top"] * DPI - DPI * 0.42, body.body_w, DPI * 0.3),
                             Qt.AlignHCenter | Qt.AlignBottom, head.upper())
    painter.end()
    return dict(pages=len(seq), body_pages=body.pages(), margins=mg, chapters=len(body.chapters),
                cover=B.kdp_cover(fmt, len(seq)))


def _paint_drops(painter, body: _Body, page):
    lay = body.doc.documentLayout()
    for entry in body.drops:
        if len(entry) < 5:
            continue
        frame, letters, big, line, para = entry
        fr = lay.frameBoundingRect(frame)
        if int(fr.top() // body.body_h) != page:
            continue
        pl = para.layout()
        if not pl.lineCount():
            continue
        l0 = pl.lineAt(0)
        step = (pl.lineAt(1).y() - l0.y()) if pl.lineCount() > 1 else line
        base = lay.blockBoundingRect(para).top() + l0.y() + l0.ascent() + step * (DROP_LINES - 1)
        painter.setFont(big)
        painter.setPen(RED)
        painter.drawText(QPointF(fr.left(), base), letters)
        painter.setPen(Qt.black)


def _paint_splats(painter, body: _Body, page):
    lay = body.doc.documentLayout()
    for blk in body.splats:
        r = lay.blockBoundingRect(blk)
        if int(r.top() // body.body_h) != page:
            continue
        rnd = random.Random(blk.position())
        painter.setPen(Qt.NoPen)
        painter.setBrush(RED)
        w = blk.layout().lineAt(0).naturalTextWidth() if blk.layout().lineCount() else r.width() * 0.4
        cx = r.left() + w + body.size * body.pt * 2.2
        cy = r.top() + r.height() * 0.45
        s = body.size * body.pt
        painter.setOpacity(0.85)
        painter.drawEllipse(QPointF(cx, cy), s * 1.0, s * 1.0)
        for _ in range(7):
            ang = rnd.uniform(-1.3, 1.3)       # keep the spatter to the right of the number
            dist = rnd.uniform(s * 1.4, s * 3.2)
            rad = rnd.uniform(s * 0.08, s * 0.32)
            painter.drawEllipse(QPointF(cx + dist * 1.3 * math.cos(ang), cy + dist * math.sin(ang)), rad, rad)
        painter.drawRect(QRectF(cx - s * 0.12, cy, s * 0.24, s * 1.6))
        painter.setOpacity(1.0)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(Qt.black)


def _doc(body: _Body, width, html_or_builder):
    d = QTextDocument()
    d.documentLayout().setPaintDevice(body.writer)
    d.setDefaultFont(body.font)
    d.setDocumentMargin(0)
    d.setTextWidth(width)
    html_or_builder(d)
    return d


def _center_lines(painter, writer, area, y_frac, lines):
    """lines: [(text, QFont, align, gap_after_pt)] drawn from y_frac of the area."""
    y = area.top() + area.height() * y_frac
    for text, font, align, gap in lines:
        if not text:
            y += gap * DPI / 72
            continue
        painter.setFont(font)
        r = QRectF(area.left(), y, area.width(), area.height())
        br = painter.boundingRect(r, align | Qt.TextWordWrap, text)
        painter.drawText(r, align | Qt.TextWordWrap, text)
        y += br.height() + gap * DPI / 72


def _paint_front(painter, writer, kind, area, title, fmt, m, body: _Body, folio):
    size = body.size
    f = QFont(body.font)

    def F(scale=1.0, bold=False, italic=False, spacing=0.0, families=None):
        x = QFont(f)
        if families:
            x.setFamilies(families)
        x.setPointSizeF(size * scale)
        x.setBold(bold)
        x.setItalic(italic)
        if spacing:
            x.setLetterSpacing(QFont.AbsoluteSpacing, size * spacing)
        return x
    painter.setPen(Qt.black)
    book_title = title.get("title") or "Untitled"
    author = title.get("author", "")
    imprint = m.get("imprint") or fmt.get("publisher") or ""
    C = Qt.AlignHCenter | Qt.AlignTop
    if kind == "half":
        _center_lines(painter, writer, area, 0.3, [(book_title.upper(), F(1.2, spacing=0.2), C, 0)])
    elif kind == "title":
        style = fmt.get("title_style", "Classic")
        if style == "Tape label":
            box = QRectF(area.left() + area.width() * 0.05, area.top() + area.height() * 0.25, area.width() * 0.9, area.height() * 0.36)
            painter.setPen(QPen(Qt.black, DPI * 0.012))
            painter.setBrush(TAPE)
            painter.drawRect(box)
            painter.setBrush(Qt.NoBrush)
            inner = box.adjusted(DPI * 0.12, DPI * 0.14, -DPI * 0.12, -DPI * 0.12)
            mono = ["Courier Prime", "Courier New"]
            lines = []
            if imprint:
                lines.append((imprint.upper() + " PRESENTS", F(0.62, families=mono, spacing=0.15), C, 8))
            lines.append((book_title.upper(), F(1.9, bold=True, families=mono), C, 6))
            lines.append(("", None, C, 4))
            if author:
                lines.append((f"by {author}", F(0.8, families=mono), C, 0))
            _center_lines(painter, writer, inner, 0.0, lines)
            painter.setPen(QPen(RED, DPI * 0.01))
            y = inner.top() + inner.height() * 0.68
            painter.drawLine(QPointF(inner.left(), y), QPointF(inner.right(), y))
            painter.setPen(Qt.black)
        elif style == "Slab":
            painter.setBrush(RED)
            painter.setPen(Qt.NoPen)
            painter.drawRect(QRectF(area.left(), area.top() + area.height() * 0.12, DPI * 0.35, DPI * 0.07))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(Qt.black)
            L = Qt.AlignLeft | Qt.AlignTop
            _center_lines(painter, writer, area, 0.16, [(book_title.upper(), F(3.4, families=["Anton", "Impact"]), L, 10),
                                                         (title.get("subtitle", ""), F(1.0, italic=True), L, 0)])
            if author:
                _center_lines(painter, writer, area, 0.9, [(author.upper(), F(0.75, spacing=0.2), L, 0)])
        else:
            lines = [(book_title.upper(), F(2.0, bold=True, spacing=0.12), C, 8)]
            if title.get("subtitle"):
                lines.append((title["subtitle"], F(1.0, italic=True), C, 0))
            _center_lines(painter, writer, area, 0.22, lines)
            if author:
                _center_lines(painter, writer, area, 0.62, [(author.upper(), F(0.85, spacing=0.22), C, 0)])
            if imprint:
                _center_lines(painter, writer, area, 0.93, [(imprint.upper(), F(0.6, spacing=0.2), C, 0)])
    elif kind == "copyright":
        paras = B.copyright_paragraphs(title, m, fmt)
        d = _doc(body, area.width(), lambda d: None)
        c = QTextCursor(d)
        cf = QTextCharFormat()
        cf.setFontPointSize(size * 0.72)
        for k, p in enumerate(paras):
            bf = QTextBlockFormat()
            bf.setBottomMargin(body.px(size * 0.6))
            bf.setLineHeight(125, PROPORTIONAL)
            if k:
                c.insertBlock(bf)
            else:
                c.setBlockFormat(bf)
            c.insertText(p.replace("\n", " "), cf)
        h = d.size().height()
        painter.save()
        painter.translate(area.left(), area.bottom() - h)
        d.drawContents(painter)
        painter.restore()
    elif kind in ("dedication", "epigraph"):
        text = m.get(f"{kind}_text", "")
        lines = [(p.strip(), F(1.0, italic=True), C, 6) for p in re.split(r"\n[ \t]*\n", text) if p.strip()]
        if kind == "epigraph" and m.get("epigraph_source"):
            lines.append(("— " + m["epigraph_source"], F(0.85), C, 0))
        _center_lines(painter, writer, area, 0.28, [(B.plain_inline(t), fo, al, g) for t, fo, al, g in lines])
    elif kind == "contents":
        _center_lines(painter, writer, area, 0.08, [("CONTENTS", F(0.9, spacing=0.25), C, 0)])
        fo = F(0.95)
        painter.setFont(fo)
        fm = QFontMetricsF(fo, writer)
        y = area.top() + area.height() * 0.2
        entries = [(lab, folio.get(body.page_of(b), "")) for b, lab in body.chapters]
        entries += [(head, folio.get(body.page_of(blk), "")) for blk, head in body.back]
        for lab, num in entries:
            painter.drawText(QRectF(area.left(), y, area.width() - fm.horizontalAdvance("0000"), fm.lineSpacing() * 2),
                             Qt.AlignLeft | Qt.TextWordWrap, lab)
            painter.drawText(QRectF(area.left(), y, area.width(), fm.lineSpacing()), Qt.AlignRight, str(num))
            y += fm.lineSpacing() * 1.5
    elif kind == "warning":
        txt = m.get("warning_text") or "This book contains graphic violence, gore and strong language."
        _center_lines(painter, writer, area, 0.25, [("CONTENT WARNING", F(0.9, spacing=0.25), C, 14)] +
                      [(B.plain_inline(p.strip()), F(0.95), Qt.AlignLeft | Qt.AlignTop, 6)
                       for p in re.split(r"\n[ \t]*\n", txt) if p.strip()])
