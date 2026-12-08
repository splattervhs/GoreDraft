"""PDF output for screenplays, novels and reports."""
from __future__ import annotations

from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import (QFont, QFontMetricsF, QPageLayout, QPageSize, QPainter,
                           QPdfWriter, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument,
                           QTextFormat)

from .editor import block_formats, script_font
from .model import NON_PRINTING, ScriptData

DPI = 300


def _writer(path: str, page: str, title: str) -> QPdfWriter:
    w = QPdfWriter(path)
    w.setResolution(DPI)
    w.setTitle(title)
    w.setCreator("GORE DRAFT")
    size = QPageSize(QPageSize.A4 if page.upper() == "A4" else QPageSize.Letter)
    w.setPageLayout(QPageLayout(size, QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    return w


def _page_px(w: QPdfWriter):
    r = w.pageLayout().fullRectPixels(DPI)
    return r.width(), r.height()


def _paint_pages(painter: QPainter, writer: QPdfWriter, doc: QTextDocument,
                 left: float, top: float, font: QFont, first_page_number=1,
                 number_first=False, started=False):
    """Draw a paginated QTextDocument page by page with page numbers."""
    pw, ph = _page_px(writer)
    size = doc.pageSize()
    pages = doc.pageCount()
    for i in range(pages):
        if started or i:
            writer.newPage()
        started = True
        painter.save()
        painter.translate(left, top - i * size.height())
        clip = QRectF(0, i * size.height(), size.width(), size.height())
        doc.drawContents(painter, clip)
        painter.restore()
        num = first_page_number + i
        if num > 1 or number_first:
            painter.setFont(font)
            painter.drawText(QRectF(0, DPI * 0.5, pw - DPI * 1.0, DPI * 0.3),
                             Qt.AlignRight | Qt.AlignVCenter, f"{num}.")
    return started


def _title_page(painter: QPainter, writer: QPdfWriter, title: dict, font: QFont):
    pw, ph = _page_px(writer)
    painter.setFont(font)
    fm = QFontMetricsF(font, writer)
    lh = fm.lineSpacing()
    y = ph * 0.36
    t = (title.get("title") or "").upper()
    if t:
        bold = QFont(font)
        bold.setBold(True)
        bold.setUnderline(True)
        painter.setFont(bold)
        painter.drawText(QRectF(DPI, y, pw - 2 * DPI, lh * 3), Qt.AlignHCenter | Qt.TextWordWrap, t)
        painter.setFont(font)
        y += lh * 4
    for key, default in (("credit", "Written by"), ("author", ""), ("source", "")):
        v = title.get(key) or (default if title.get("author") and key == "credit" else "")
        if v:
            painter.drawText(QRectF(DPI, y, pw - 2 * DPI, lh * 3), Qt.AlignHCenter | Qt.TextWordWrap, v)
            y += lh * 2
    bottom = ph - DPI * 1.0
    left_block = "\n".join(x for x in (title.get("draft", ""), title.get("copyright", "")) if x)
    if left_block:
        painter.drawText(QRectF(DPI * 1.5, bottom - lh * 6, pw / 2, lh * 6),
                         Qt.AlignLeft | Qt.AlignBottom | Qt.TextWordWrap, left_block)
    if title.get("contact"):
        painter.drawText(QRectF(pw / 2, bottom - lh * 6, pw / 2 - DPI, lh * 6),
                         Qt.AlignRight | Qt.AlignBottom | Qt.TextWordWrap, title["contact"])


def _margin_scale(writer, font) -> float:
    """Qt may scale block margins depending on the paint device's DPI. Measure
    it once so a blank line comes out at exactly 1/6 inch on every platform."""
    probe = QTextDocument()
    probe.documentLayout().setPaintDevice(writer)
    probe.setDefaultFont(font)
    probe.setDocumentMargin(0)
    c = QTextCursor(probe)
    c.insertText("A")
    bf = QTextBlockFormat()
    bf.setTopMargin(100)
    c.insertBlock(bf)
    c.insertText("B")
    lay = probe.documentLayout()
    b1 = probe.firstBlock()
    b2 = b1.next()
    r1, r2 = lay.blockBoundingRect(b1), lay.blockBoundingRect(b2)
    gap = r2.top() - r1.bottom()
    return max(0.01, gap / 100.0)


def export_screenplay(sd: ScriptData, path: str, page="A4", title_page=True) -> int:
    writer = _writer(path, page, sd.title.get("title", "Screenplay"))
    pw, ph = _page_px(writer)
    font = script_font(12)
    fm = QFontMetricsF(font, writer)
    inch = DPI
    line_h = (DPI / 6) / _margin_scale(writer, font)  # one blank line = 1/6 inch
    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(writer)
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    doc.setPageSize(QSizeF(pw - 2.5 * inch, ph - 2.0 * inch))
    c = QTextCursor(doc)
    first = True
    for p in sd.paras:
        if p["e"] in NON_PRINTING or not p["t"].strip():
            continue
        bf, cf = block_formats(p["e"], inch, line_h, first=first, pt=12)
        if first:
            c.setBlockFormat(bf)
            c.setBlockCharFormat(cf)
        else:
            c.insertBlock(bf, cf)
        c.insertText(p["t"], cf)
        first = False
    painter = QPainter(writer)
    started = False
    if title_page and sd.title.get("title"):
        _title_page(painter, writer, sd.title, font)
        started = True
    _paint_pages(painter, writer, doc, 1.5 * inch, 1.0 * inch, font, started=started)
    painter.end()
    return doc.pageCount()


def export_book(title: dict, markdown: str, path: str, fmt: dict | None = None) -> int:
    """Novel / novella PDF at its trim size (Book Format): title page, credits, chapters on new pages,
    running head, folios at the foot."""
    from . import manuscript as ms
    fmt = fmt or ms.book_settings(title)
    wi, hi, inner, outer, top, bottom = ms.TRIMS.get(fmt.get("trim"), ms.TRIMS[ms.DEFAULT_BOOK["trim"]])
    w = QPdfWriter(path)
    w.setResolution(DPI)
    w.setTitle(title.get("title", "Manuscript"))
    w.setCreator("GORE DRAFT")
    w.setPageLayout(QPageLayout(QPageSize(QSizeF(wi * 25.4, hi * 25.4), QPageSize.Millimeter, "Book"),
                                QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    pw, ph = _page_px(w)
    pt = DPI / 72.0
    size = float(fmt.get("size", 11))
    font = QFont()
    font.setFamilies([fmt.get("font", "Georgia"), "Georgia", "Libre Baskerville", "DejaVu Serif", "Times New Roman"])
    font.setPointSizeF(size)
    small = QFont(font)
    small.setPointSizeF(size * 0.75)
    body_w = pw - (inner + outer) * DPI
    body_h = ph - (top + bottom) * DPI

    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(w)
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    doc.setPageSize(QSizeF(body_w, body_h))
    scale = _margin_scale(w, font)
    px = lambda points: points * pt / scale          # block margins/indents in device px, Qt-scale corrected
    lead = int(round(float(fmt.get("leading", 1.3)) * 100))
    indent = 0 if fmt.get("block_paras") else float(fmt.get("indent", 1.5)) * size
    gap = size * 0.6 if fmt.get("block_paras") else 0
    align = Qt.AlignJustify if fmt.get("justify", True) else Qt.AlignLeft

    md = ms.tidy_typography(markdown)[0] if fmt.get("smart", True) else markdown
    blocks = ms.parse_book(md)
    glyph = ms._scene_glyph(fmt)
    cur = QTextCursor(doc)
    first_block = [True]
    chapter_blocks = []

    def block(fmt_b: QTextBlockFormat):
        if first_block[0]:
            cur.setBlockFormat(fmt_b)
            first_block[0] = False
        else:
            cur.insertBlock(fmt_b)

    def runs(md_inline, base: QTextCharFormat | None = None):
        for t, it, bd in ms.inline_tokens(md_inline):
            cf = QTextCharFormat(base) if base else QTextCharFormat()
            cf.setFontItalic(it or (base.fontItalic() if base else False))
            if bd:
                cf.setFontWeight(QFont.Bold)
            cur.insertText(t.replace("\n", "\u2028"), cf)

    if blocks and blocks[0].kind == "chapter":
        # Qt ignores the top margin of a document's first block: start with a 1 px spacer instead
        sp = QTextBlockFormat()
        sp.setLineHeight(1, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
        block(sp)
    for b in blocks:
        bf = QTextBlockFormat()
        bf.setLineHeight(lead, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        if b.kind == "chapter":
            bf.setAlignment(Qt.AlignHCenter)
            if fmt.get("chapter_page", True) and chapter_blocks:
                bf.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
            bf.setTopMargin(px(size * 6) if fmt.get("chapter_page", True) else px(size * 3))
            bf.setBottomMargin(px(size * 0.6))
            block(bf)
            chapter_blocks.append(cur.block())
            cf = QTextCharFormat()
            cf.setFontPointSize(size * 0.85)
            cf.setFontLetterSpacingType(QFont.AbsoluteSpacing)
            cf.setFontLetterSpacing(size * 0.25)
            cur.insertText(ms.plain_inline(b.text).upper(), cf)
            bf2 = QTextBlockFormat()
            bf2.setAlignment(Qt.AlignHCenter)
            bf2.setBottomMargin(px(size * 2.4))
            block(bf2)
            if b.sub:
                cf2 = QTextCharFormat()
                cf2.setFontPointSize(size * 1.35)
                cf2.setFontItalic(True)
                cur.insertText(ms.plain_inline(b.sub), cf2)
        elif b.kind == "scene":
            bf.setAlignment(Qt.AlignHCenter)
            bf.setTopMargin(px(size * 0.7))
            bf.setBottomMargin(px(size * 0.7))
            block(bf)
            cur.insertText(glyph or " ", QTextCharFormat())
        elif b.kind == "heading":
            bf.setAlignment(Qt.AlignHCenter)
            bf.setTopMargin(px(size))
            bf.setBottomMargin(px(size * 0.6))
            block(bf)
            it = QTextCharFormat()
            it.setFontItalic(True)
            runs(b.text, it)
        else:
            bf.setAlignment(align)
            bf.setTextIndent(0 if b.first else indent * pt)    # Qt doesn't scale indents like margins
            bf.setBottomMargin(px(gap))
            block(bf)
            runs(b.text)

    lay = doc.documentLayout()
    opener_pages = {int(lay.blockBoundingRect(cb).top() // body_h) for cb in chapter_blocks}
    painter = QPainter(w)
    fm = QFontMetricsF(font, w)
    started = False
    # title page
    if title.get("title"):
        painter.setFont(font)
        big = QFont(font)
        big.setPointSizeF(size * 2.1)
        big.setBold(True)
        y = ph * 0.30
        painter.setFont(big)
        r = QRectF(outer * DPI, y, pw - (inner + outer) * DPI, ph * 0.2)
        painter.drawText(r, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, title["title"].upper())
        y += QFontMetricsF(big, w).boundingRect(r, Qt.AlignHCenter | Qt.TextWordWrap, title["title"].upper()).height()
        y += fm.lineSpacing()
        if title.get("subtitle"):
            it = QFont(font)
            it.setItalic(True)
            painter.setFont(it)
            painter.drawText(QRectF(outer * DPI, y, pw - (inner + outer) * DPI, fm.lineSpacing() * 3),
                             Qt.AlignHCenter | Qt.TextWordWrap, title["subtitle"])
            y += fm.lineSpacing() * 3
        if title.get("author"):
            painter.setFont(font)
            painter.drawText(QRectF(outer * DPI, ph * 0.62, pw - (inner + outer) * DPI, fm.lineSpacing() * 2),
                             Qt.AlignHCenter, title["author"].upper())
        started = True
        cred = [ln for k in ("source", "draft", "copyright") for ln in title.get(k, "").split("\n") if ln.strip()]
        if fmt.get("publisher"):
            cred.append(fmt["publisher"])
        if cred:
            w.newPage()
            painter.setFont(small)
            painter.drawText(QRectF(outer * DPI, ph * 0.45, pw - (inner + outer) * DPI, ph * 0.45),
                             Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, "\n\n".join(cred))
    pages = doc.pageCount()
    for i in range(pages):
        if started:
            w.newPage()
        started = True
        left = (inner if i % 2 == 0 else outer) * DPI    # recto pages bind on the left
        painter.save()
        painter.translate(left, top * DPI - i * body_h)
        doc.drawContents(painter, QRectF(0, i * body_h, body_w, body_h))
        painter.restore()
        painter.setFont(small)
        painter.drawText(QRectF(left, ph - bottom * DPI * 0.75, body_w, bottom * DPI * 0.5),
                         Qt.AlignHCenter | Qt.AlignVCenter, str(i + 1))
        if fmt.get("headers", True) and i not in opener_pages:
            head = (title.get("author") or title.get("title", "")) if i % 2 else title.get("title", "")
            painter.drawText(QRectF(left, top * DPI * 0.35, body_w, top * DPI * 0.4),
                             Qt.AlignHCenter | Qt.AlignVCenter, head.upper())
    painter.end()
    return pages


def export_html(html: str, path: str, page="A4", title="Report") -> int:
    writer = _writer(path, page, title)
    pw, ph = _page_px(writer)
    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(writer)
    f = script_font(10)
    doc.setDefaultFont(f)
    doc.setHtml(html)
    doc.setDocumentMargin(0)
    doc.setPageSize(QSizeF(pw - 1.5 * DPI, ph - 1.5 * DPI))
    painter = QPainter(writer)
    _paint_pages(painter, writer, doc, 0.75 * DPI, 0.9 * DPI, f, number_first=True)
    painter.end()
    return doc.pageCount()
