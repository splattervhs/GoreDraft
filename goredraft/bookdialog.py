"""Book Format dialog: trim size, type, paragraphs, chapters, scene breaks, EPUB details."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from . import manuscript as ms


class BookFormatDialog(QDialog):
    """Edits a novel's `title["book"]` settings, used by the PDF, EPUB and Word exports."""

    def __init__(self, parent, settings: dict):
        super().__init__(parent)
        self.setWindowTitle("Book Format")
        self.setMinimumWidth(560)
        s = dict(ms.DEFAULT_BOOK)
        s.update(settings or {})
        self._uid = s.get("uid", "")
        v = QVBoxLayout(self)

        page = QGroupBox("Page (PDF and Word)")
        f = QFormLayout(page)
        self.trim = QComboBox()
        self.trim.addItems(list(ms.TRIMS))
        self.trim.setCurrentText(s["trim"] if s["trim"] in ms.TRIMS else ms.DEFAULT_BOOK["trim"])
        f.addRow("Trim size", self.trim)
        self.headers = QCheckBox("Running heads (title and author at the top)")
        self.headers.setChecked(bool(s["headers"]))
        f.addRow("", self.headers)
        v.addWidget(page)

        text = QGroupBox("Type and paragraphs")
        f = QFormLayout(text)
        self.font = QComboBox()
        self.font.setEditable(True)
        self.font.addItems(ms.FONTS)
        self.font.setCurrentText(s["font"])
        f.addRow("Font", self.font)
        self.size = self._spin(7, 16, 0.5, s["size"], " pt")
        f.addRow("Size", self.size)
        self.leading = self._spin(1.0, 2.5, 0.05, s["leading"], " ×")
        f.addRow("Line spacing", self.leading)
        self.indent = self._spin(0, 4, 0.25, s["indent"], " em")
        f.addRow("First-line indent", self.indent)
        self.justify = QCheckBox("Justify (straight right margin)")
        self.justify.setChecked(bool(s["justify"]))
        f.addRow("", self.justify)
        self.block = QCheckBox("Block paragraphs (space between, no indent)")
        self.block.setChecked(bool(s["block_paras"]))
        self.block.toggled.connect(lambda on: self.indent.setEnabled(not on))
        self.indent.setEnabled(not s["block_paras"])
        f.addRow("", self.block)
        self.smart = QCheckBox("Smart quotes, dashes and ellipses on export")
        self.smart.setChecked(bool(s["smart"]))
        f.addRow("", self.smart)
        v.addWidget(text)

        chap = QGroupBox("Chapters and scenes")
        f = QFormLayout(chap)
        self.chapter_page = QCheckBox("Start every chapter on a new page")
        self.chapter_page.setChecked(bool(s["chapter_page"]))
        f.addRow("", self.chapter_page)
        self.drop_cap = QCheckBox("Drop cap on each chapter's first letter (EPUB)")
        self.drop_cap.setChecked(bool(s["drop_cap"]))
        f.addRow("", self.drop_cap)
        self.scene = QComboBox()
        self.scene.setEditable(True)
        self.scene.addItems(ms.SCENE_GLYPHS)
        self.scene.setCurrentText(s["scene"])
        f.addRow("Scene break", self.scene)
        hint = QLabel("In the editor a scene break is a line with just <b>* * *</b>. "
                      "Chapters are lines starting <b>#&nbsp;</b>, and a <b>##&nbsp;</b> line straight after "
                      "a chapter is its subtitle.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9a8f98; font-size: 9pt;")
        f.addRow(hint)
        v.addWidget(chap)

        ep = QGroupBox("EPUB")
        f = QFormLayout(ep)
        self.language = QLineEdit(s["language"])
        self.language.setPlaceholderText("en-AU")
        f.addRow("Language", self.language)
        self.publisher = QLineEdit(s["publisher"])
        self.publisher.setPlaceholderText("e.g. Splatter VHS")
        f.addRow("Publisher", self.publisher)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        self.cover = QLineEdit(s["cover"])
        self.cover.setPlaceholderText("JPG or PNG, about 1600 × 2560 px")
        b = QPushButton("Browse…")
        b.clicked.connect(self._pick_cover)
        c = QPushButton("Clear")
        c.clicked.connect(self.cover.clear)
        h.addWidget(self.cover, 1)
        h.addWidget(b)
        h.addWidget(c)
        f.addRow("Cover image", row)
        v.addWidget(ep)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self._defaults)
        v.addWidget(bb)

    @staticmethod
    def _spin(lo, hi, step, val, suffix):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(2)
        s.setValue(float(val))
        s.setSuffix(suffix)
        return s

    def _pick_cover(self):
        path, _ = QFileDialog.getOpenFileName(self, "Cover image", str(Path(self.cover.text()).parent)
                                              if self.cover.text() else "", "Images (*.jpg *.jpeg *.png)")
        if path:
            self.cover.setText(path)

    def _defaults(self):
        d = ms.DEFAULT_BOOK
        self.trim.setCurrentText(d["trim"])
        self.headers.setChecked(d["headers"])
        self.font.setCurrentText(d["font"])
        self.size.setValue(d["size"])
        self.leading.setValue(d["leading"])
        self.indent.setValue(d["indent"])
        self.justify.setChecked(d["justify"])
        self.block.setChecked(d["block_paras"])
        self.smart.setChecked(d["smart"])
        self.chapter_page.setChecked(d["chapter_page"])
        self.drop_cap.setChecked(d["drop_cap"])
        self.scene.setCurrentText(d["scene"])

    def values(self) -> dict:
        return dict(
            trim=self.trim.currentText(), headers=self.headers.isChecked(),
            font=self.font.currentText().strip() or "Georgia", size=self.size.value(),
            leading=self.leading.value(), indent=self.indent.value(), justify=self.justify.isChecked(),
            block_paras=self.block.isChecked(), smart=self.smart.isChecked(),
            chapter_page=self.chapter_page.isChecked(), drop_cap=self.drop_cap.isChecked(),
            scene=self.scene.currentText().strip() or "* * *",
            language=self.language.text().strip() or "en-AU", publisher=self.publisher.text().strip(),
            cover=self.cover.text().strip(), uid=self._uid,
        )
