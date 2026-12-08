"""Book Mode: the novel editor. Write on the printed page, Word-style.

Paragraph kinds (chapter, subtitle, scene break, quote...) live in each block's format; how they look
comes from a highlighter overlay, so the saved text only ever carries the writer's own bold / italic /
underline / small caps. The file on disk stays plain novel markdown (book.py).

Views: "page" lays the text out on real pages at the book's trim size and margins (the same line
breaks as the PDF, give or take the drop cap); "draft" is one long sheet of paper.
"""
from __future__ import annotations

import difflib
import re

from PySide6.QtCore import QEvent, QRectF, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QKeySequence, QPainter, QPen, QSyntaxHighlighter, QTextBlockFormat,
                           QTextCharFormat, QTextCursor, QTextDocument, QTextFormat)
from PySide6.QtWidgets import QTextEdit

from . import book as B
from .spell import add_spell_menu, misspelt_ranges, squiggle

KIND = QTextFormat.UserProperty + 7
KINDS = ["para", "chapter", "subtitle", "heading", "scene", "quote", "center", "pagebreak"]
KIND_LABELS = {"para": "Body", "chapter": "Chapter title", "subtitle": "Chapter subtitle", "heading": "Heading",
               "scene": "Scene break", "quote": "Block quote / letter", "center": "Centred", "pagebreak": "Page break"}
GAP = 28            # px between pages on screen
DESK = QColor("#1a141c")
RED = QColor("#b3121a")


def kind_of(block) -> str:
    k = block.blockFormat().property(KIND)
    return k if k in KINDS else "para"


class BookHighlighter(QSyntaxHighlighter):
    """Kind styling + spelling squiggles, as an overlay (never saved)."""

    def __init__(self, ed: "BookEdit"):
        super().__init__(ed.document())
        self.ed = ed
        self.enabled = True
        self.sq = squiggle()

    def set_enabled(self, on: bool):
        self.enabled = on
        self.rehighlight()

    def kind_format(self, kind: str) -> QTextCharFormat | None:
        fmt, z = self.ed.fmt, self.ed.zoom
        size = float(fmt.get("size", 10)) * z
        style = fmt.get("chapter_style", "Classic")
        f = QTextCharFormat()
        if kind == "chapter":
            if style == "Pulp":
                f.setFontFamilies(["Courier Prime", "Courier New"])
                f.setFontWeight(QFont.Bold)
                f.setFontPointSize(size * 2.0)
            elif style == "Splatter":
                f.setFontFamilies(["Anton", "Impact", "Arial Black"])
                f.setFontPointSize(size * 2.4)
                f.setForeground(RED)
                f.setFontCapitalization(QFont.AllUppercase)
            elif style == "Minimal":
                f.setFontPointSize(size * 0.85)
                f.setForeground(QColor("#6b5f65"))
            else:
                f.setFontPointSize(size * 0.8)
                f.setFontCapitalization(QFont.AllUppercase)
                f.setFontLetterSpacingType(QFont.AbsoluteSpacing)
                f.setFontLetterSpacing(size * 0.32)
            return f
        if kind == "subtitle":
            if style == "Pulp":
                f.setFontFamilies(["Courier Prime", "Courier New"])
                f.setFontWeight(QFont.Bold)
                f.setFontPointSize(size * 0.85)
                f.setFontCapitalization(QFont.AllUppercase)
            elif style == "Minimal":
                f.setFontPointSize(size * 1.15)
            else:
                f.setFontItalic(True)
                f.setFontPointSize(size * 1.4)
            return f
        if kind in ("heading", "quote"):
            f.setFontItalic(True)
            return f
        if kind == "scene":
            f.setForeground(RED)
            return f
        return None

    def highlightBlock(self, text):
        kind = kind_of(self.currentBlock())
        kf = self.kind_format(kind)
        if kf is not None and text:
            if kind in ("heading", "quote"):
                # flip italics so the writer's own italics still show as roman inside a quote
                it = self.currentBlock().begin()
                while not it.atEnd():
                    fr = it.fragment()
                    f = QTextCharFormat(kf)
                    f.setFontItalic(not fr.charFormat().fontItalic())
                    self.setFormat(fr.position() - self.currentBlock().position(), fr.length(), f)
                    it += 1
            else:
                self.setFormat(0, len(text), kf)
        if not self.enabled or kind in ("scene", "pagebreak"):
            return
        for start, length in misspelt_ranges(text):
            f = QTextCharFormat(kf) if kf is not None else QTextCharFormat()
            f.merge(self.sq)
            self.setFormat(start, length, f)


class BookEdit(QTextEdit):
    modified = Signal()
    chaptersUpdated = Signal()
    formatState = Signal(dict)       # for the ribbon: current kind / bold / italic...

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("BookPage")
        self.title: dict = {}
        self.view = "page"
        self.zoom = 1.25
        self._loading = False
        self.setAcceptRichText(True)
        self.setFrameShape(QTextEdit.NoFrame)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet("QTextEdit#BookPage { background: #1a141c; border: none; color: #1a1418; }")
        self.spell = BookHighlighter(self)
        self._t = QTimer(self, singleShot=True, interval=500)
        self._t.timeout.connect(self._idle)
        self.document().contentsChanged.connect(self._changed)
        self.document().documentLayout().documentSizeChanged.connect(lambda _s: QTimer.singleShot(0, self._enforce_page))
        self.cursorPositionChanged.connect(self._emit_state)
        self.currentCharFormatChanged.connect(lambda _f: self._emit_state())
        self._page_h = self._page_w = 0.0
        self._margins = dict(inner=0.5, outer=0.4, top=0.6, bottom=0.6)
        self.apply_layout()

    # ------------------------------------------------------------------ settings & geometry
    @property
    def fmt(self) -> dict:
        return B.book_settings(self.title)

    def _dpi(self):
        return self.logicalDpiY() * self.zoom

    def word_count(self) -> int:
        n = 0
        b = self.document().firstBlock()
        while b.isValid():
            if kind_of(b) not in ("scene", "pagebreak"):
                n += len(b.text().split())
            b = b.next()
        return n

    def page_estimate(self) -> int:
        """Printed pages for this trim and type: words per page from the text block, plus chapter openers and front matter."""
        fmt = self.fmt
        t = B.trim_spec(fmt)
        mg = getattr(self, "_margins", None) or B.margins(fmt, 150)
        area = max(1.0, (t["w"] - mg["inner"] - mg["outer"]) * (t["h"] - mg["top"] - mg["bottom"]))
        size, lead = float(fmt.get("size", 10)), float(fmt.get("leading", 1.3))
        wpp = 1420 * area / (size * size * lead)
        chapters = sum(1 for b in self._iter_blocks() if kind_of(b) == "chapter")
        return max(24, int(self.word_count() / wpp + chapters * 1.5 + 8))

    def _iter_blocks(self):
        b = self.document().firstBlock()
        while b.isValid():
            yield b
            b = b.next()

    def apply_layout(self):
        fmt = self.fmt
        doc = self.document()
        font = QFont()
        font.setFamilies([fmt.get("font", "EB Garamond"), "EB Garamond", "Georgia", "DejaVu Serif", "serif"])
        font.setPointSizeF(float(fmt.get("size", 10)) * self.zoom)
        font.setKerning(True)
        self._font = font
        doc.setDefaultFont(font)
        t = B.trim_spec(fmt)
        self._margins = B.margins(fmt, self.page_estimate())
        dpi = self._dpi()
        self._page_w, self._page_h = t["w"] * dpi, t["h"] * dpi
        self._apply_frame()
        self.restyle_all()
        self.viewport().update()

    def _text_width(self):
        t = B.trim_spec(self.fmt)
        return self._page_w if self.view == "page" else (t["w"] - self._margins["inner"] - self._margins["outer"] + 1.2) * self._dpi()

    def _apply_frame(self):
        """Page size + margins on the document's root frame (QTextEdit and doc.clear() both reset them)."""
        doc = self.document()
        mg, dpi = self._margins, self._dpi()
        # viewport margins first: resizing the viewport makes QTextEdit reset the page size
        side = max(0, int((self.width() - self._text_width() - self.verticalScrollBar().sizeHint().width()) / 2))
        if self.viewportMargins().left() != side:
            self.setViewportMargins(side, 0, side, 0)
        ff = doc.rootFrame().frameFormat()
        if self.view == "page":
            doc.setPageSize(QSizeF(self._page_w, self._page_h + GAP))
            ff.setTopMargin(mg["top"] * dpi + GAP / 2)
            ff.setBottomMargin(mg["bottom"] * dpi + GAP / 2)
            ff.setLeftMargin(mg["inner"] * dpi)
            ff.setRightMargin(mg["outer"] * dpi)
        else:
            doc.setPageSize(QSizeF(self._text_width(), -1))
            for side in ("Top", "Bottom", "Left", "Right"):
                getattr(ff, f"set{side}Margin")(0.6 * dpi)
            ff.setTopMargin(0.5 * dpi)
        ff.setPadding(0)
        ff.setBorder(0)
        doc.setDocumentMargin(0)
        doc.rootFrame().setFrameFormat(ff)

    def set_view(self, view: str):
        self.view = view
        self.apply_layout()

    def set_zoom(self, z: float):
        self.zoom = z
        self.apply_layout()

    def _want_size(self):
        return QSizeF(self._page_w, self._page_h + GAP) if self.view == "page" else QSizeF(self._text_width(), -1)

    def _enforce_page(self):
        """QTextEdit quietly resets the page height on internal relayouts (scrollbars, viewport changes)."""
        if self._page_w and self.document().pageSize() != self._want_size():
            self.document().setPageSize(self._want_size())
            self.viewport().update()

    def changeEvent(self, e):
        super().changeEvent(e)
        # the app stylesheet's font would otherwise replace the book font (QTextEdit copies its widget font into the document)
        if e.type() == QEvent.FontChange and getattr(self, "_font", None) is not None \
                and self.document().defaultFont() != self._font:
            self.document().setDefaultFont(self._font)

    def viewportEvent(self, e):
        r = super().viewportEvent(e)
        if e.type() == QEvent.Resize:
            self._enforce_page()
        return r

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._page_w:
            self._apply_frame()

    # ------------------------------------------------------------------ painting
    def paintEvent(self, e):
        if self._page_w and self.document().pageSize() != self._want_size():
            QTimer.singleShot(0, self._enforce_page)
        p = QPainter(self.viewport())
        p.fillRect(self.viewport().rect(), DESK)
        dy = self.verticalScrollBar().value()
        dx = self.horizontalScrollBar().value()
        vh = self.viewport().height()
        if self.view == "page":
            step = self._page_h + GAP
            first = max(0, int(dy // step))
            last = int((dy + vh) // step) + 1
            for k in range(first, last + 1):
                top = k * step + GAP / 2 - dy
                p.fillRect(QRectF(-dx + 3, top + 4, self._page_w, self._page_h), QColor(0, 0, 0, 120))
                p.fillRect(QRectF(-dx, top, self._page_w, self._page_h), QColor("#fdfcf8"))
        else:
            h = max(self.document().size().height(), vh + dy)
            p.fillRect(QRectF(-dx, -dy, self.document().pageSize().width(), h), QColor("#fdfcf8"))
        p.end()
        super().paintEvent(e)
        self._paint_overlay(dx, dy, vh)

    def _paint_overlay(self, dx, dy, vh):
        p = QPainter(self.viewport())
        fmt = self.fmt
        dpi = self._dpi()
        lay = self.document().documentLayout()
        small = QFont(self.document().defaultFont())
        small.setPointSizeF(small.pointSizeF() * 0.75)
        p.setFont(small)
        if self.view == "page":
            step = self._page_h + GAP
            first = max(0, int(dy // step))
            last = int((dy + vh) // step) + 1
            openers = self._opener_pages()
            pages = self.document().pageCount()
            for k in range(first, min(last + 1, pages)):
                top = k * step + GAP / 2 - dy
                x0 = -dx + self._margins["inner"] * dpi
                w = self._page_w - (self._margins["inner"] + self._margins["outer"]) * dpi
                p.setPen(QColor("#6b5f65"))
                p.drawText(QRectF(x0, top + self._page_h - self._margins["bottom"] * dpi * 0.7, w, 20),
                           Qt.AlignHCenter | Qt.AlignTop, str(k + 1))
                if fmt.get("headers", True) and k not in openers:
                    head = self.title.get("title", "") if k % 2 == 0 else (self.title.get("author") or self.title.get("title", ""))
                    p.drawText(QRectF(x0, top + self._margins["top"] * dpi * 0.35, w, 20),
                               Qt.AlignHCenter | Qt.AlignTop, head.upper())
        # page-break markers
        p.setPen(QPen(QColor("#b3121a"), 1, Qt.DashLine))
        b = self.document().firstBlock()
        while b.isValid():
            if kind_of(b) == "pagebreak":
                r = lay.blockBoundingRect(b).translated(-dx, -dy)
                if -40 < r.top() < vh + 40:
                    y = r.center().y()
                    p.drawLine(int(r.left()), int(y), int(r.right()), int(y))
                    p.setPen(QColor("#b3121a"))
                    p.drawText(QRectF(r.left(), y - 18, r.width(), 16), Qt.AlignHCenter, "page break")
                    p.setPen(QPen(QColor("#b3121a"), 1, Qt.DashLine))
            b = b.next()
        p.end()

    def _opener_pages(self) -> set:
        lay = self.document().documentLayout()
        step = self._page_h + GAP
        out = set()
        b = self.document().firstBlock()
        while b.isValid():
            if kind_of(b) == "chapter":
                out.add(int(lay.blockBoundingRect(b).top() // step))
            b = b.next()
        return out

    # ------------------------------------------------------------------ block styles
    def _block_format(self, block, kind: str, prev_kind: str | None) -> QTextBlockFormat:
        fmt = self.fmt
        body = float(fmt.get("size", 10)) * self._dpi() / 72.0     # body type size in screen px (zoom included)
        bf = QTextBlockFormat(block.blockFormat())
        bf.setProperty(KIND, kind)
        bf.setLineHeight(int(round(float(fmt.get("leading", 1.3)) * 100)),
                         QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        bf.setTopMargin(0)
        bf.setBottomMargin(0)
        bf.setLeftMargin(0)
        bf.setRightMargin(0)
        bf.setTextIndent(0)
        bf.setPageBreakPolicy(QTextFormat.PageBreak_Auto)
        style = fmt.get("chapter_style", "Classic")
        page_view = self.view == "page"
        if kind == "para":
            bf.setAlignment(Qt.AlignJustify if fmt.get("justify", True) else Qt.AlignLeft)
            first = prev_kind in (None, "chapter", "subtitle", "heading", "scene", "pagebreak")
            if not fmt.get("block_paras"):
                bf.setTextIndent(0 if first else float(fmt.get("indent", 1.5)) * body)
            else:
                bf.setBottomMargin(body * 0.6)
        elif kind == "chapter":
            bf.setAlignment(Qt.AlignLeft if style in ("Pulp", "Splatter") else Qt.AlignHCenter)
            if fmt.get("chapter_page", True) and block.previous().isValid():
                if page_view:
                    bf.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
                bf.setTopMargin((self._page_h * int(fmt.get("sink", 35)) / 100 * 0.45) if page_view else body * 4)
            elif not block.previous().isValid() and page_view:
                bf.setTopMargin(self._page_h * int(fmt.get("sink", 35)) / 100 * 0.45)
            bf.setBottomMargin(body * 0.4)
        elif kind == "subtitle":
            bf.setAlignment(Qt.AlignLeft if style in ("Pulp", "Splatter") else Qt.AlignHCenter)
            bf.setBottomMargin(body * 2.2)
        elif kind == "heading":
            bf.setAlignment(Qt.AlignHCenter)
            bf.setTopMargin(body)
            bf.setBottomMargin(body * 0.6)
        elif kind == "scene":
            bf.setAlignment(Qt.AlignHCenter)
            bf.setTopMargin(body * 0.6)
            bf.setBottomMargin(body * 0.6)
        elif kind == "quote":
            bf.setAlignment(Qt.AlignLeft)
            bf.setLeftMargin(body * 2)
            bf.setRightMargin(body * 2)
            bf.setTopMargin(body * 0.5)
            bf.setBottomMargin(body * 0.5)
        elif kind == "center":
            bf.setAlignment(Qt.AlignHCenter)
        elif kind == "pagebreak":
            bf.setAlignment(Qt.AlignHCenter)
            bf.setTopMargin(body * 0.6)
            if page_view:
                bf.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysAfter)
        return bf

    def restyle(self, blocks=None, merge_undo=False):
        """Re-apply block formats (indent of first paragraphs, page breaks...)."""
        doc = self.document()
        if blocks is None:
            blocks = []
            b = doc.firstBlock()
            while b.isValid():
                blocks.append(b)
                b = b.next()
        c = QTextCursor(doc)
        changed = False
        was = self._loading
        self._loading = True
        for b in blocks:
            if not b.isValid():
                continue
            pk = None
            pb = b.previous()
            while pb.isValid() and not pb.text().strip() and kind_of(pb) == "para":
                pb = pb.previous()
            if pb.isValid():
                pk = kind_of(pb)
            nf = self._block_format(b, kind_of(b), pk)
            if nf != b.blockFormat():
                if not changed:
                    (c.joinPreviousEditBlock() if merge_undo else c.beginEditBlock())
                    changed = True
                c.setPosition(b.position())
                c.setBlockFormat(nf)
            if kind_of(b) == "scene":
                g = B.scene_glyph(self.fmt) or " "
                if b.text() != g:
                    if not changed:
                        (c.joinPreviousEditBlock() if merge_undo else c.beginEditBlock())
                        changed = True
                    c.setPosition(b.position())
                    c.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
                    c.insertText(g, QTextCharFormat())
        if changed:
            c.endEditBlock()
        self._loading = was

    def restyle_all(self):
        self.restyle()
        self.spell.rehighlight()

    # ------------------------------------------------------------------ markdown in / out
    def set_markdown(self, md: str):
        self._loading = True
        doc = self.document()
        doc.clear()
        self._apply_frame()
        c = QTextCursor(doc)
        first = True

        def new(kind):
            nonlocal first
            bf = QTextBlockFormat()
            bf.setProperty(KIND, kind)
            if first:
                c.setBlockFormat(bf)
                first = False
            else:
                c.insertBlock(bf, QTextCharFormat())
            c.setCharFormat(QTextCharFormat())

        for b in B.parse_book(md):
            if b.kind == "chapter":
                new("chapter")
                self._insert_runs(c, b.text)
                if b.sub:
                    new("subtitle")
                    self._insert_runs(c, b.sub)
            elif b.kind in ("scene", "pagebreak"):
                new(b.kind)
            else:
                new(b.kind if b.kind != "para" else "para")
                self._insert_runs(c, b.text)
        doc.setModified(False)
        doc.clearUndoRedoStacks()
        self.restyle()
        self.spell.rehighlight()
        self._loading = False
        self.moveCursor(QTextCursor.Start)
        self._enforce_page()
        QTimer.singleShot(0, self._enforce_page)

    def setPlainText(self, text):      # app compatibility: plain text = novel markdown
        self.set_markdown(text)

    @staticmethod
    def _insert_runs(c: QTextCursor, md: str):
        for t, i, b, u, sc in B.inline_runs(md):
            cf = QTextCharFormat()
            cf.setFontItalic(i)
            cf.setFontWeight(QFont.DemiBold if b else QFont.Normal)
            cf.setFontUnderline(u)
            if sc:
                cf.setFontCapitalization(QFont.SmallCaps)
            c.insertText(t.replace("\n", " "), cf)

    @staticmethod
    def block_runs(block):
        runs = []
        it = block.begin()
        while not it.atEnd():
            fr = it.fragment()
            if fr.isValid():
                cf = fr.charFormat()
                runs.append((fr.text().replace(" ", "\n").replace(" ", "\n"),
                             cf.fontItalic(), cf.fontWeight() >= QFont.DemiBold, cf.fontUnderline(),
                             cf.fontCapitalization() == QFont.SmallCaps))
            it += 1
        return runs

    def markdown(self) -> str:
        blocks: list[B.Block] = []
        b = self.document().firstBlock()
        while b.isValid():
            kind = kind_of(b)
            text = B.runs_md(self.block_runs(b)).strip()
            if kind == "chapter":
                blocks.append(B.Block("chapter", text or "Chapter"))
            elif kind == "subtitle":
                if blocks and blocks[-1].kind == "chapter" and not blocks[-1].sub:
                    blocks[-1].sub = text
                elif text:
                    blocks.append(B.Block("heading", text))
            elif kind in ("scene", "pagebreak"):
                blocks.append(B.Block(kind))
            elif text:
                blocks.append(B.Block(kind, text))
            b = b.next()
        return B.blocks_md(blocks)

    def toPlainText(self):             # app compatibility: what gets saved
        return self.markdown()

    # ------------------------------------------------------------------ editing commands
    def current_kind(self) -> str:
        return kind_of(self.textCursor().block())

    def set_kind(self, kind: str):
        c = self.textCursor()
        start, end = sorted((c.selectionStart(), c.selectionEnd()))
        doc = self.document()
        b = doc.findBlock(start)
        last = doc.findBlock(end)
        c.beginEditBlock()
        blocks = []
        while b.isValid():
            bf = b.blockFormat()
            bf.setProperty(KIND, kind)
            cc = QTextCursor(b)
            cc.setBlockFormat(bf)
            if kind in ("scene", "pagebreak"):
                cc.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
                cc.insertText("")
            blocks.append(b)
            if b == last:
                break
            b = b.next()
        nxt = blocks[-1].next() if blocks else None
        c.endEditBlock()
        self.restyle(blocks + ([nxt] if nxt and nxt.isValid() else []), merge_undo=True)
        for blk in blocks:
            self.spell.rehighlightBlock(blk)
        self._emit_state()
        self.chaptersUpdated.emit()

    def toggle_char(self, what: str):
        c = self.textCursor()
        cur = self.currentCharFormat()
        f = QTextCharFormat()
        if what == "bold":
            f.setFontWeight(QFont.Normal if cur.fontWeight() >= QFont.DemiBold else QFont.DemiBold)
        elif what == "italic":
            f.setFontItalic(not cur.fontItalic())
        elif what == "underline":
            f.setFontUnderline(not cur.fontUnderline())
        elif what == "smallcaps":
            f.setFontCapitalization(QFont.MixedCase if cur.fontCapitalization() == QFont.SmallCaps else QFont.SmallCaps)
        if not c.hasSelection():
            c.select(QTextCursor.WordUnderCursor)
            if c.hasSelection():
                c.mergeCharFormat(f)
            self.mergeCurrentCharFormat(f)
        else:
            c.mergeCharFormat(f)
        self._emit_state()

    def clear_formatting(self):
        c = self.textCursor()
        if not c.hasSelection():
            c.select(QTextCursor.BlockUnderCursor)
        c.setCharFormat(QTextCharFormat())
        self.setCurrentCharFormat(QTextCharFormat())

    def _insert_block_after(self, kind: str, text: str = "", select_text=False):
        c = self.textCursor()
        c.beginEditBlock()
        c.movePosition(QTextCursor.EndOfBlock)
        bf = QTextBlockFormat()
        bf.setProperty(KIND, kind)
        if c.block().text().strip() or kind_of(c.block()) != "para":
            c.insertBlock(bf, QTextCharFormat())
        else:
            c.setBlockFormat(bf)
        pos = c.position()
        if text:
            c.insertText(text, QTextCharFormat())
        c.endEditBlock()
        if select_text:
            c.setPosition(pos)
            c.setPosition(pos + len(text), QTextCursor.KeepAnchor)
        self.setTextCursor(c)
        return c

    def insert_chapter(self, label: str):
        c = self._insert_block_after("chapter", label)
        self._insert_block_after("subtitle", "")
        sub = self.textCursor().block()
        self._insert_block_after("para", "")
        self.restyle(merge_undo=True)
        c = QTextCursor(sub)
        self.setTextCursor(c)
        self.setFocus()
        self.chaptersUpdated.emit()

    def insert_scene_break(self):
        self._insert_block_after("scene")
        self._insert_block_after("para")
        self.restyle(merge_undo=True)
        self.setFocus()

    def insert_page_break(self):
        self._insert_block_after("pagebreak")
        self._insert_block_after("para")
        self.restyle(merge_undo=True)
        self.setFocus()

    def chapters(self):
        out = []
        b = self.document().firstBlock()
        while b.isValid():
            if kind_of(b) == "chapter":
                label = b.text().strip() or "Chapter"
                n = b.next()
                while n.isValid() and kind_of(n) == "para" and not n.text().strip():
                    n = n.next()
                if n.isValid() and kind_of(n) == "subtitle" and n.text().strip():
                    label += " · " + n.text().strip()
                out.append((label, b))
            b = b.next()
        return out

    def goto_block(self, block):
        c = QTextCursor(block)
        self.setTextCursor(c)
        self.ensureCursorVisible()
        sb = self.verticalScrollBar()
        r = self.document().documentLayout().blockBoundingRect(block)
        sb.setValue(int(max(0, r.top() - 80)))
        self.setFocus()

    def tidy_typography(self) -> dict:
        """Curly quotes, dashes, ellipses in place, keeping each word's formatting. One undo step."""
        from .manuscript import tidy_typography
        totals = dict(quotes=0, dashes=0, ellipses=0, spaces=0)
        doc = self.document()
        c = QTextCursor(doc)
        c.beginEditBlock()
        b = doc.firstBlock()
        while b.isValid():
            if kind_of(b) not in ("scene", "pagebreak"):
                old = b.text()
                new, cnt = tidy_typography(old.replace(" ", "\n"))
                new = new.replace("\n", " ")
                if new != old:
                    for k in totals:
                        totals[k] += cnt[k]
                    ops = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
                    for tag, i1, i2, j1, j2 in reversed(ops):
                        if tag == "equal":
                            continue
                        c.setPosition(b.position() + i1)
                        c.setPosition(b.position() + i2, QTextCursor.KeepAnchor)
                        cf = c.charFormat() if i2 > i1 else QTextCharFormat()
                        c.insertText(new[j1:j2], cf)
            b = b.next()
        c.endEditBlock()
        return totals

    # ------------------------------------------------------------------ keys, paste, menus
    def keyPressEvent(self, e):
        c = self.textCursor()
        kind = kind_of(c.block())
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            nxt = {"chapter": "subtitle", "subtitle": "para", "heading": "para", "scene": "para",
                   "pagebreak": "para", "center": "para", "quote": "para"}.get(kind, "para")
            if kind == "quote" and c.block().text().strip():
                nxt = "quote"       # keep writing the letter; Enter on an empty quote line ends it
            if kind == "quote" and not c.block().text().strip():
                self.set_kind("para")
                return
            c.beginEditBlock()
            if kind in ("scene", "pagebreak"):
                c.movePosition(QTextCursor.EndOfBlock)
            bf = QTextBlockFormat()
            bf.setProperty(KIND, nxt)
            c.insertBlock(bf, QTextCharFormat() if kind != "para" else c.charFormat())
            c.endEditBlock()
            self.setTextCursor(c)
            self.restyle([c.block(), c.block().next()], merge_undo=True)
            self.spell.rehighlightBlock(c.block())
            return
        if kind in ("scene", "pagebreak") and e.text() and e.text().isprintable():
            self._insert_block_after("para")
            self.restyle(merge_undo=True)
        if e.matches(QKeySequence.Bold):
            self.toggle_char("bold")
            return
        if e.matches(QKeySequence.Italic):
            self.toggle_char("italic")
            return
        if e.matches(QKeySequence.Underline):
            self.toggle_char("underline")
            return
        super().keyPressEvent(e)

    def insertFromMimeData(self, source):
        """Paste keeps italic / bold / underline / small caps and paragraphs, drops fonts and colours."""
        c = self.textCursor()
        if source.hasHtml():
            tmp = QTextDocument()
            tmp.setHtml(source.html())
            paras = []
            b = tmp.firstBlock()
            while b.isValid():
                runs = self.block_runs(b)
                if any(r[0].strip() for r in runs):
                    paras.append(runs)
                b = b.next()
        elif source.hasText():
            text = source.text()
            if re.search(r"^(# |\* \* \*$|> )", text, re.M):      # looks like novel markdown
                paras = [("md", blk) for blk in B.parse_book(text)]
            else:
                paras = [[(ln, False, False, False, False)] for ln in re.split(r"\n\s*\n|\n", text) if ln.strip()]
        else:
            return super().insertFromMimeData(source)
        c.beginEditBlock()
        for k, p in enumerate(paras):
            if k:
                bf = QTextBlockFormat()
                bf.setProperty(KIND, "para")
                c.insertBlock(bf, QTextCharFormat())
            if isinstance(p, tuple) and p and p[0] == "md":
                blk = p[1]
                if blk.kind not in ("para",):
                    bf = c.blockFormat()
                    bf.setProperty(KIND, blk.kind if blk.kind in KINDS else "para")
                    c.setBlockFormat(bf)
                self._insert_runs(c, blk.text)
                if blk.kind == "chapter" and blk.sub:
                    bf = QTextBlockFormat()
                    bf.setProperty(KIND, "subtitle")
                    c.insertBlock(bf, QTextCharFormat())
                    self._insert_runs(c, blk.sub)
                continue
            for t, i, b, u, sc in p:
                cf = QTextCharFormat()
                cf.setFontItalic(i)
                cf.setFontWeight(QFont.DemiBold if b else QFont.Normal)
                cf.setFontUnderline(u)
                if sc:
                    cf.setFontCapitalization(QFont.SmallCaps)
                c.insertText(t.replace("\n", " "), cf)
        c.endEditBlock()
        self.setTextCursor(c)
        self.restyle(merge_undo=True)
        self.spell.rehighlight()

    def contextMenuEvent(self, e):
        menu = self.createStandardContextMenu()
        if self.spell.enabled:
            add_spell_menu(menu, self, self.cursorForPosition(e.pos()), self.spell.rehighlight)
        menu.exec(e.globalPos())

    # ------------------------------------------------------------------ signals
    def _changed(self):
        if self._loading:
            return
        self.modified.emit()
        self._t.start()

    def _idle(self):
        self.restyle(merge_undo=True)
        self.chaptersUpdated.emit()

    def _emit_state(self):
        cf = self.currentCharFormat()
        self.formatState.emit(dict(kind=self.current_kind(), bold=cf.fontWeight() >= QFont.DemiBold,
                                   italic=cf.fontItalic(), underline=cf.fontUnderline(),
                                   smallcaps=cf.fontCapitalization() == QFont.SmallCaps))
