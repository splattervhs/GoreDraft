"""The novel formatting ribbon: Word-style controls bound to whichever BookEdit is current."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QComboBox, QLabel, QToolBar, QToolButton

STYLES = [("para", "Body"), ("chapter", "Chapter"), ("subtitle", "Chapter subtitle"), ("heading", "Heading"),
          ("quote", "Quote / letter"), ("center", "Centred"), ("scene", "Scene break"), ("pagebreak", "Page break")]


class BookRibbon(QToolBar):
    publishRequested = Signal()
    setupToggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__("Book", parent)
        self.setObjectName("BookRibbon")
        self.setMovable(False)
        self.setStyleSheet("QToolBar#BookRibbon{background:#1f1924;border-top:1px solid #2e2533;"
                           "border-bottom:1px solid #2e2533;padding:2px 6px;spacing:3px}"
                           "QToolBar#BookRibbon QToolButton{min-width:26px;padding:3px 6px;border-radius:3px}"
                           "QToolBar#BookRibbon QToolButton:checked{background:#d11a22;color:white}")
        self.ed = None
        self.addWidget(QLabel(" Style "))
        self.style = QComboBox()
        for key, label in STYLES:
            self.style.addItem(label, key)
        self.style.setMinimumWidth(150)
        self.style.setToolTip("Paragraph style for the line the cursor is on")
        self.style.activated.connect(lambda i: self._call("set_kind", self.style.itemData(i)))
        self.addWidget(self.style)
        self.addSeparator()
        self.btn = {}
        for key, text, tip, font in (("bold", "B", "Bold (Ctrl+B)", "bold"), ("italic", "I", "Italic (Ctrl+I)", "italic"),
                                     ("underline", "U", "Underline (Ctrl+U)", "underline"),
                                     ("smallcaps", "Sᴄ", "Small caps", None)):
            b = self._button(text, tip, checkable=True)
            f = QFont(b.font())
            if font == "bold":
                f.setBold(True)
            elif font == "italic":
                f.setItalic(True)
            elif font == "underline":
                f.setUnderline(True)
            b.setFont(f)
            b.clicked.connect(lambda _=False, k=key: self._call("toggle_char", k))
            self.btn[key] = b
        clr = self._button("⌫ᶠ", "Clear formatting")
        clr.clicked.connect(lambda: self._call("clear_formatting"))
        self.addSeparator()
        self.center = self._button("≡ Centre", "Centre this paragraph (title cards, signs, epigraph-style lines)", True)
        self.center.clicked.connect(lambda on: self._call("set_kind", "center" if on else "para"))
        self.quote = self._button("⇥ Indent", "Indented block: letters, notes, quotes", True)
        self.quote.clicked.connect(lambda on: self._call("set_kind", "quote" if on else "para"))
        self.justify = self._button("☰ Justify", "Justified body text, book-wide (Book Setup has the rest)", True)
        self.justify.clicked.connect(self._justify)
        self.addSeparator()
        ch = self._button("+ Chapter", "New chapter after this paragraph (Ctrl+Shift+Enter)")
        ch.clicked.connect(lambda: self._call("_app_insert_chapter"))
        sc = self._button("✱ Scene break", "Scene break (Ctrl+Shift+8)")
        sc.clicked.connect(lambda: self._call("insert_scene_break"))
        pb = self._button("⤓ Page break", "Start a new page")
        pb.clicked.connect(lambda: self._call("insert_page_break"))
        self.addSeparator()
        self.draft = self._button("Draft", "Draft view: one long scroll, easy on the eyes", True)
        self.page = self._button("Page", "Page view: the printed pages at your trim size, with real page breaks", True)
        self.draft.clicked.connect(lambda: self._view("draft"))
        self.page.clicked.connect(lambda: self._view("page"))
        self.addSeparator()
        self.setup = self._button("Book Setup", "Trim, paper, margins, chapter style, pre-flight", True)
        self.setup.toggled.connect(self.setupToggled.emit)
        pub = QToolButton()
        pub.setText("PUBLISH ▸")
        pub.setToolTip("Build the KDP / IngramSpark PDFs, EPUB and Word copy")
        pub.setStyleSheet("QToolButton{background:#d11a22;color:white;font-weight:bold;letter-spacing:1px;"
                          "padding:4px 12px;border-radius:3px}QToolButton:hover{background:#ff3b3b}")
        pub.clicked.connect(self.publishRequested.emit)
        self.addWidget(pub)
        self.insert_chapter_cb = None

    def _button(self, text, tip, checkable=False):
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.setToolButtonStyle(Qt.ToolButtonTextOnly)
        b.setFocusPolicy(Qt.NoFocus)
        self.addWidget(b)
        return b

    def bind(self, ed):
        if self.ed is not None:
            try:
                self.ed.formatState.disconnect(self.update_state)
            except (RuntimeError, TypeError):
                pass
        self.ed = ed
        if ed is not None:
            ed.formatState.connect(self.update_state)
            ed._emit_state()
            self.draft.setChecked(ed.view == "draft")
            self.page.setChecked(ed.view == "page")
            self.justify.setChecked(bool(ed.fmt.get("justify", True)))

    def _call(self, name, *args):
        if self.ed is None:
            return
        if name == "_app_insert_chapter":
            if self.insert_chapter_cb:
                self.insert_chapter_cb()
            return
        getattr(self.ed, name)(*args)
        self.ed.setFocus()

    def _view(self, view):
        self.draft.setChecked(view == "draft")
        self.page.setChecked(view == "page")
        if self.ed is not None:
            self.ed.set_view(view)
            self.ed.setFocus()

    def _justify(self, on):
        if self.ed is None:
            return
        self.ed.title.setdefault("book", {})["justify"] = bool(on)
        self.ed.apply_layout()
        self.ed.modified.emit()

    def update_state(self, st: dict):
        i = self.style.findData(st.get("kind", "para"))
        self.style.setCurrentIndex(max(0, i))
        for k, b in self.btn.items():
            b.setChecked(bool(st.get(k)))
        self.center.setChecked(st.get("kind") == "center")
        self.quote.setChecked(st.get("kind") == "quote")
