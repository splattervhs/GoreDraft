"""Manuscripts in and out: Word / LibreOffice / RTF import, book formatting, EPUB + DOCX export.

Pure standard library (zipfile + ElementTree), so the packaged app needs nothing new.

Import pipeline:   file -> reader -> list[Para] -> structure() -> (title page dict, novel markdown, report)
Export pipeline:   novel markdown -> parse_book() -> blocks -> EPUB / DOCX / HTML (for PDF)

Novel markdown conventions (what the novel editor already uses, plus two small additions):
    # Chapter One          chapter heading (shows in the CHAPTERS outline)
    ## The Wobbly Table    a "## " line straight after a chapter heading is its subtitle
    * * *                  scene break
    *italic*  **bold**     inline emphasis;  \\*  escapes a literal asterisk
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

IMPORT_EXTS = (".docx", ".docm", ".dotx", ".odt", ".ott", ".fodt", ".rtf", ".doc", ".wps", ".wpd",
               ".txt", ".md", ".markdown")
IMPORT_FILTER = ("Manuscripts (*.docx *.docm *.dotx *.odt *.ott *.fodt *.rtf *.doc *.wps *.wpd *.txt *.md);;"
                 "Word (*.docx *.docm *.dotx *.doc);;LibreOffice / OpenOffice (*.odt *.ott *.fodt);;"
                 "Rich Text (*.rtf);;Plain text / Markdown (*.txt *.md)")
NEEDS_OFFICE = (".doc", ".wps", ".wpd")
SCENE_MARK = "* * *"
QUOTE_INDENT_IN = 0.4      # a left indent this deep (with no matching first-line pull-back) = block quote


class ImportError_(Exception):
    """A friendly, user-facing import failure."""


# =============================================================== intermediate paragraphs
@dataclass
class Para:
    runs: list = field(default_factory=list)   # [(text, italic, bold)]
    align: str = ""                            # 'center' | 'right' | 'justify' | ''
    level: int = 0                             # 1 = chapter / title style, 2 = subtitle / sub-heading
    style: str = ""                            # style name, lower case
    page_break: bool = False                   # a page break before this paragraph
    quote: bool = False                        # indented like a block quote

    @property
    def text(self) -> str:
        return "".join(t for t, _i, _b in self.runs)

    @property
    def plain(self) -> str:
        return re.sub(r"\s+", " ", self.text).strip()

    @property
    def all_bold(self) -> bool:
        vis = [(t, b) for t, _i, b in self.runs if t.strip()]
        return bool(vis) and all(b for _t, b in vis)


@dataclass
class Report:
    source: str = ""
    fmt: str = ""
    paragraphs: int = 0
    chapters: int = 0
    scene_breaks: int = 0
    words: int = 0
    notes: list = field(default_factory=list)

    def summary(self) -> str:
        lines = [f"{self.fmt} · {self.paragraphs:,} paragraphs · {self.words:,} words",
                 f"{self.chapters} chapter(s) · {self.scene_breaks} scene break(s)"]
        lines += [f"• {n}" for n in self.notes]
        return "\n".join(lines)


def _clean_text(s: str) -> str:
    s = s.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return s


# =============================================================== DOCX
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DC = "{http://purl.org/dc/elements/1.1/}"


def _on(el) -> bool:
    """w:b / w:i toggles: present = on unless w:val is 0/false/off."""
    if el is None:
        return False
    v = el.get(W + "val")
    return v is None or v.lower() not in ("0", "false", "off", "none")


def _heading_level(name: str, outline: str | None) -> int:
    n = (name or "").lower().strip()
    if n in ("title",) or re.fullmatch(r"heading\s*1", n) or outline == "0":
        return 1
    if n in ("subtitle",) or re.fullmatch(r"heading\s*2", n) or outline == "1":
        return 2
    if "subtitle" in n or ("chapter" in n and "sub" in n):
        return 2
    if re.fullmatch(r"heading\s*[3-6]", n) or outline in ("2", "3", "4", "5"):
        return 3
    if "chapter" in n and any(k in n for k in ("title", "head", "number", "name")):
        return 1
    return 0


def _docx_styles(z: zipfile.ZipFile) -> dict:
    """styleId -> dict(name, level, italic, bold, align, based)"""
    out = {}
    try:
        root = ET.fromstring(z.read("word/styles.xml"))
    except KeyError:
        return out
    for st in root.iter(W + "style"):
        sid = st.get(W + "styleId")
        name_el = st.find(W + "name")
        based = st.find(W + "basedOn")
        ppr, rpr = st.find(W + "pPr"), st.find(W + "rPr")
        ol = ppr.find(W + "outlineLvl") if ppr is not None else None
        jc = ppr.find(W + "jc") if ppr is not None else None
        out[sid] = dict(
            name=(name_el.get(W + "val") if name_el is not None else sid) or "",
            based=based.get(W + "val") if based is not None else None,
            outline=ol.get(W + "val") if ol is not None else None,
            italic=_on(rpr.find(W + "i")) if rpr is not None and rpr.find(W + "i") is not None else None,
            bold=_on(rpr.find(W + "b")) if rpr is not None and rpr.find(W + "b") is not None else None,
            align=jc.get(W + "val") if jc is not None else None,
        )
    return out


def _style_prop(styles, sid, key):
    seen = set()
    while sid and sid in styles and sid not in seen:
        seen.add(sid)
        v = styles[sid].get(key)
        if v is not None:
            return v
        sid = styles[sid].get("based")
    return None


def _style_level(styles, sid) -> int:
    seen = set()
    while sid and sid in styles and sid not in seen:
        seen.add(sid)
        lv = _heading_level(styles[sid]["name"], styles[sid]["outline"])
        if lv:
            return lv
        sid = styles[sid].get("based")
    return 0


def _norm_align(a: str | None) -> str:
    a = (a or "").lower()
    return {"center": "center", "centre": "center", "both": "justify", "justify": "justify",
            "distribute": "justify", "right": "right", "end": "right"}.get(a, "")


def read_docx(path, report: Report) -> tuple[list, dict]:
    with zipfile.ZipFile(path) as z:
        try:
            body = ET.fromstring(z.read("word/document.xml")).find(W + "body")
        except KeyError as ex:
            raise ImportError_("That file doesn't look like a Word document (no word/document.xml).") from ex
        styles = _docx_styles(z)
        meta = {}
        try:
            core = ET.fromstring(z.read("docProps/core.xml"))
            meta["title"] = (core.findtext(DC + "title") or "").strip()
            meta["author"] = (core.findtext(DC + "creator") or "").strip()
        except KeyError:
            pass
    counts = {"foot": 0, "img": 0, "del": 0, "comment": 0}
    paras: list[Para] = []
    pending_break = [False]

    def run_fmt(r, p_style):
        rpr = r.find(W + "rPr")
        ital = bold = None
        if rpr is not None:
            if rpr.find(W + "i") is not None:
                ital = _on(rpr.find(W + "i"))
            if rpr.find(W + "b") is not None:
                bold = _on(rpr.find(W + "b"))
            rs = rpr.find(W + "rStyle")
            if rs is not None:
                cs = rs.get(W + "val")
                if ital is None:
                    ital = _style_prop(styles, cs, "italic")
                if bold is None:
                    bold = _style_prop(styles, cs, "bold")
        if ital is None:
            ital = _style_prop(styles, p_style, "italic")
        if bold is None:
            bold = _style_prop(styles, p_style, "bold")
        return bool(ital), bool(bold)

    def walk_runs(node, p: Para, p_style):
        for ch in node:
            tag = ch.tag
            if tag == W + "r":
                ital, bold = run_fmt(ch, p_style)
                buf = []
                for rc in ch:
                    t = rc.tag
                    if t == W + "t":
                        buf.append(rc.text or "")
                    elif t in (W + "tab", W + "ptab"):
                        buf.append("\t")
                    elif t == W + "br":
                        if rc.get(W + "type") == "page":
                            if p.runs or buf:
                                pending_break[0] = True
                            else:
                                p.page_break = True
                        elif rc.get(W + "type") != "column":
                            buf.append("\n")
                    elif t == W + "cr":
                        buf.append("\n")
                    elif t == W + "noBreakHyphen":
                        buf.append("-")
                    elif t == W + "sym":
                        pass
                    elif t in (W + "footnoteReference", W + "endnoteReference"):
                        counts["foot"] += 1
                    elif t == W + "pict" and any(v == "t" for el in rc.iter() for k, v in el.attrib.items()
                                                 if k.endswith("}hr")):
                        buf.append(SCENE_MARK)      # Word's horizontal line = a scene break
                    elif t in (W + "drawing", W + "pict", W + "object"):
                        counts["img"] += 1
                    elif t == W + "commentReference":
                        counts["comment"] += 1
                if buf:
                    text = "".join(buf)
                    rpr = ch.find(W + "rPr")
                    if rpr is not None:
                        u = rpr.find(W + "u")
                        if u is not None and (u.get(W + "val") or "single") not in ("none", "0"):
                            text = f"<u>{text}</u>" if text.strip() else text
                        if rpr.find(W + "smallCaps") is not None and _on(rpr.find(W + "smallCaps")):
                            text = f"<sc>{text}</sc>" if text.strip() else text
                    p.runs.append((text, ital, bold))
            elif tag in (W + "del", W + "moveFrom"):
                counts["del"] += 1
            elif tag in (W + "hyperlink", W + "ins", W + "moveTo", W + "smartTag", W + "fldSimple",
                         W + "customXml", W + "dir", W + "bdo"):
                walk_runs(ch, p, p_style)
            elif tag == W + "sdt":
                c = ch.find(W + "sdtContent")
                if c is not None:
                    walk_runs(c, p, p_style)

    def walk_block(node):
        for ch in node:
            if ch.tag == W + "p":
                p = Para()
                ppr = ch.find(W + "pPr")
                sid = None
                if ppr is not None:
                    ps = ppr.find(W + "pStyle")
                    sid = ps.get(W + "val") if ps is not None else None
                    jc = ppr.find(W + "jc")
                    p.align = _norm_align(jc.get(W + "val") if jc is not None else _style_prop(styles, sid, "align"))
                    if ppr.find(W + "pageBreakBefore") is not None and _on(ppr.find(W + "pageBreakBefore")):
                        p.page_break = True
                    ind = ppr.find(W + "ind")
                    if ind is not None:
                        left = ind.get(W + "left") or ind.get(W + "start") or "0"
                        hang = ind.get(W + "hanging") or "0"
                        try:
                            if int(left) >= QUOTE_INDENT_IN * 1440 and int(hang) == 0:
                                p.quote = True
                        except ValueError:
                            pass
                    ol = ppr.find(W + "outlineLvl")
                    lv = _heading_level("", ol.get(W + "val")) if ol is not None else 0
                    p.level = lv or _style_level(styles, sid)
                    p.style = (styles.get(sid, {}).get("name") or "").lower()
                    if p.style in ("quote", "intense quote", "block text", "block quote", "blockquote"):
                        p.quote = True
                if pending_break[0]:
                    p.page_break = True
                    pending_break[0] = False
                walk_runs(ch, p, sid)
                paras.append(p)
            elif ch.tag == W + "tbl":
                for cell in ch.iter(W + "tc"):
                    walk_block(cell)
            elif ch.tag == W + "sdt":
                c = ch.find(W + "sdtContent")
                if c is not None:
                    walk_block(c)
            elif ch.tag in (W + "customXml", W + "ins"):
                walk_block(ch)

    walk_block(body)
    if counts["foot"]:
        report.notes.append(f"{counts['foot']} footnote(s)/endnote(s): the reference marks were dropped, the note text wasn't imported.")
    if counts["img"]:
        report.notes.append(f"{counts['img']} picture(s)/object(s) skipped (text only).")
    if counts["del"]:
        report.notes.append("Tracked changes found: insertions kept, deletions dropped (as if you'd accepted them all).")
    if counts["comment"]:
        report.notes.append(f"{counts['comment']} comment(s) skipped.")
    return paras, meta


# =============================================================== ODT / FODT
NS_ODF = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def _q(prefix, local):
    return "{%s}%s" % (NS_ODF[prefix], local)


def _odf_styles(*roots) -> dict:
    out = {}
    for root in roots:
        if root is None:
            continue
        for st in root.iter(_q("style", "style")):
            name = st.get(_q("style", "name"))
            tp = st.find(_q("style", "text-properties"))
            pp = st.find(_q("style", "paragraph-properties"))
            d = dict(
                display=(st.get(_q("style", "display-name")) or name or ""),
                parent=st.get(_q("style", "parent-style-name")),
                outline=st.get(_q("style", "default-outline-level")),
                italic=None, bold=None, align=None, brk=None, u=None, sc=None, indent=None)
            if tp is not None:
                us = tp.get(_q("style", "text-underline-style"))
                if us:
                    d["u"] = us != "none"
                fv = tp.get(_q("fo", "font-variant"))
                if fv:
                    d["sc"] = fv == "small-caps"
                fs = tp.get(_q("fo", "font-style"))
                fw = tp.get(_q("fo", "font-weight"))
                if fs:
                    d["italic"] = fs in ("italic", "oblique")
                if fw:
                    d["bold"] = fw == "bold" or (fw.isdigit() and int(fw) >= 600)
            if pp is not None:
                d["align"] = pp.get(_q("fo", "text-align"))
                d["brk"] = pp.get(_q("fo", "break-before"))
                ml = pp.get(_q("fo", "margin-left"))
                if ml:
                    d["indent"] = _len_in(ml)
            out[name] = d
    return out


def _len_in(v: str) -> float:
    m = re.match(r"^\s*(-?[\d.]+)\s*(in|cm|mm|pt|pc)?", v or "")
    if not m:
        return 0.0
    n = float(m.group(1))
    return {"in": n, "cm": n / 2.54, "mm": n / 25.4, "pt": n / 72, "pc": n / 6}.get(m.group(2) or "in", n)


def _odf_prop(styles, name, key):
    seen = set()
    while name and name in styles and name not in seen:
        seen.add(name)
        v = styles[name].get(key)
        if v is not None:
            return v
        name = styles[name].get("parent")
    return None


def _odf_level(styles, name) -> int:
    seen = set()
    while name and name in styles and name not in seen:
        seen.add(name)
        s = styles[name]
        disp = s["display"].replace("_20_", " ")
        lv = _heading_level(disp, None)
        if lv:
            return lv
        if s.get("outline") in ("1", "2"):
            return int(s["outline"])
        name = s.get("parent")
    return 0


def read_odt(path, report: Report) -> tuple[list, dict]:
    p = Path(path)
    meta = {}
    if p.suffix.lower() == ".fodt":
        root = ET.parse(path).getroot()
        content = styles_root = root
        m = root.find(_q("office", "meta"))
        if m is not None:
            meta["title"] = (m.findtext(_q("dc", "title")) or "").strip()
            meta["author"] = (m.findtext(_q("dc", "creator")) or m.findtext(_q("meta", "initial-creator")) or "").strip()
    else:
        with zipfile.ZipFile(path) as z:
            try:
                content = ET.fromstring(z.read("content.xml"))
            except KeyError as ex:
                raise ImportError_("That file doesn't look like a LibreOffice document (no content.xml).") from ex
            styles_root = ET.fromstring(z.read("styles.xml")) if "styles.xml" in z.namelist() else None
            if "meta.xml" in z.namelist():
                m = ET.fromstring(z.read("meta.xml"))
                meta["title"] = (m.findtext(".//" + _q("dc", "title")) or "").strip()
                meta["author"] = (m.findtext(".//" + _q("dc", "creator")) or
                                  m.findtext(".//" + _q("meta", "initial-creator")) or "").strip()
    styles = _odf_styles(styles_root, content)
    counts = {"note": 0, "img": 0}
    paras: list[Para] = []

    def inline(node, p: Para, ital, bold):
        if node.text:
            p.runs.append((node.text, ital, bold))
        for ch in node:
            tag = ch.tag
            if tag in (_q("text", "span"), _q("text", "a"), _q("text", "meta"), _q("text", "ruby")):
                sn = ch.get(_q("text", "style-name"))
                i2 = _odf_prop(styles, sn, "italic")
                b2 = _odf_prop(styles, sn, "bold")
                n0 = len(p.runs)
                inline(ch, p, ital if i2 is None else i2, bold if b2 is None else b2)
                for key, tag in (("u", "u"), ("sc", "sc")):
                    if _odf_prop(styles, sn, key) and len(p.runs) > n0:
                        t0, i0, b0 = p.runs[n0]
                        p.runs[n0] = (f"<{tag}>" + t0, i0, b0)
                        t1, i1, b1 = p.runs[-1]
                        p.runs[-1] = (t1 + f"</{tag}>", i1, b1)
            elif tag == _q("text", "s"):
                p.runs.append((" " * int(ch.get(_q("text", "c"), "1")), ital, bold))
            elif tag == _q("text", "tab"):
                p.runs.append(("\t", ital, bold))
            elif tag == _q("text", "line-break"):
                p.runs.append(("\n", ital, bold))
            elif tag == _q("text", "note"):
                counts["note"] += 1
            elif tag in (_q("draw", "rect"), _q("draw", "line")):
                p.runs.append((SCENE_MARK, False, False))   # a drawn rule = a scene break
            elif tag == _q("draw", "frame"):
                counts["img"] += 1
            elif tag in (_q("text", "bookmark"), _q("text", "bookmark-start"), _q("text", "bookmark-end"),
                         _q("text", "soft-page-break"), _q("text", "change-start"), _q("text", "change-end"),
                         _q("text", "change")):
                pass
            elif tag == _q("office", "annotation"):
                pass
            else:   # fields (dates, page refs...) - keep their visible text
                inline(ch, p, ital, bold)
            if ch.tail:
                p.runs.append((ch.tail, ital, bold))

    def block(node):
        for ch in node:
            tag = ch.tag
            if tag in (_q("text", "p"), _q("text", "h")):
                sn = ch.get(_q("text", "style-name"))
                p = Para()
                p.align = _norm_align(_odf_prop(styles, sn, "align"))
                p.page_break = _odf_prop(styles, sn, "brk") == "page"
                if tag == _q("text", "h"):
                    lvl = int(ch.get(_q("text", "outline-level"), "1") or 1)
                    p.level = 1 if lvl <= 1 else 2
                    disp = (styles.get(sn, {}).get("display") or "").lower()
                    if "title" == disp and lvl <= 1:
                        p.level = 1
                else:
                    p.level = _odf_level(styles, sn)
                p.style = (styles.get(sn, {}).get("display") or "").lower()
                p.quote = (_odf_prop(styles, sn, "indent") or 0) >= QUOTE_INDENT_IN or "quot" in p.style
                ital = bool(_odf_prop(styles, sn, "italic"))
                bold = bool(_odf_prop(styles, sn, "bold"))
                inline(ch, p, ital, bold)
                if not p.plain and "horizontal" in p.style and "line" in p.style:
                    p.runs = [(SCENE_MARK, False, False)]
                paras.append(p)
            elif tag in (_q("text", "list"), _q("text", "list-item"), _q("text", "list-header"),
                         _q("text", "section"), _q("table", "table"), _q("table", "table-row"),
                         _q("table", "table-cell"), _q("table", "table-header-rows"), _q("table", "table-rows"),
                         _q("office", "text"), _q("office", "body")):
                block(ch)
            elif tag == _q("text", "tracked-changes"):
                pass

    body = content.find(".//" + _q("office", "text"))
    if body is None:
        raise ImportError_("No text found in that LibreOffice document.")
    block(body)
    if counts["note"]:
        report.notes.append(f"{counts['note']} footnote(s)/endnote(s) skipped.")
    if counts["img"]:
        report.notes.append(f"{counts['img']} picture(s)/frame(s) skipped (text only).")
    return paras, meta


# =============================================================== RTF
_RTF_SKIP = {"fonttbl", "colortbl", "info", "pict", "object", "header", "headerl", "headerr", "headerf",
             "footer", "footerl", "footerr", "footerf", "footnote", "themedata", "colorschememapping",
             "latentstyles", "datastore", "xmlnstbl", "listtable", "listoverridetable", "rsidtbl",
             "generator", "mmathPr", "pgdsctbl", "filetbl", "revtbl", "annotation", "atnid", "atnauthor",
             "fldinst", "bkmkstart", "bkmkend", "shp", "shpinst", "nonshppict", "txe", "xe", "tc"}
_RTF_SPECIAL = {"emdash": "\u2014", "endash": "\u2013", "lquote": "\u2018", "rquote": "\u2019",
                "ldblquote": "\u201c", "rdblquote": "\u201d", "bullet": "\u2022", "tab": "\t",
                "line": "\n", "~": "\u00a0", "_": "\u2011", "-": ""}
_RTF_TOKEN = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|([^\\{}\r\n]+)|[\r\n]+", re.S)


def read_rtf(path, report: Report) -> tuple[list, dict]:
    raw = Path(path).read_bytes()
    if not raw.lstrip().startswith(b"{\\rtf"):
        raise ImportError_("That file doesn't look like RTF.")
    data = raw.decode("latin-1")
    m = re.search(r"\\ansicpg(\d+)", data)
    codepage = f"cp{m.group(1)}" if m else "cp1252"
    paras: list[Para] = []
    stylesheet: dict = {}
    stack = []
    st = dict(skip=False, ital=False, bold=False, ul=False, scaps=False, uc=1, dest="", s=None, sheet_s=None)
    left_indent = [0]
    cur = Para()
    para_style = [None]
    align = [""]
    skip_chars = 0
    sheet_buf = []
    pending_page = [False]

    def flush():
        nonlocal cur
        cur.align = align[0]
        cur.quote = left_indent[0] >= QUOTE_INDENT_IN * 1440
        sid = para_style[0]
        if sid is not None and sid in stylesheet:
            cur.style = stylesheet[sid].lower()
            cur.level = _heading_level(stylesheet[sid], None)
        if pending_page[0]:
            cur.page_break = True
            pending_page[0] = False
        paras.append(cur)
        cur = Para()

    def emit(text):
        nonlocal skip_chars
        if skip_chars:
            n = min(skip_chars, len(text))
            text = text[n:]
            skip_chars -= n
        if not text or st["skip"]:
            return
        if st["dest"] == "stylesheet":
            sheet_buf.append(text)
            return
        if st["ul"] and text.strip():
            text = f"<u>{text}</u>"
        if st["scaps"] and text.strip():
            text = f"<sc>{text}</sc>"
        cur.runs.append((text, st["ital"], st["bold"]))

    first_in_group = False
    for mt in _RTF_TOKEN.finditer(data):
        word, arg, hexc, sym, brace, txt = mt.groups()
        if brace == "{":
            stack.append(dict(st))
            first_in_group = True
            if st["dest"] == "stylesheet" and not st["skip"]:
                sheet_buf.clear()
                st["sheet_s"] = 0
            continue
        if brace == "}":
            if st["dest"] == "stylesheet" and st.get("sheet_s") is not None and sheet_buf and not st["skip"]:
                name = "".join(sheet_buf).strip().rstrip(";").strip()
                if name:
                    stylesheet[st["sheet_s"]] = name
                sheet_buf.clear()
            st = stack.pop() if stack else st
            first_in_group = False
            continue
        was_first = first_in_group
        first_in_group = False
        if word:
            if was_first and word in _RTF_SKIP:
                st["skip"] = True
                continue
            if word == "stylesheet":
                st["dest"] = "stylesheet"
                continue
            if st["skip"]:
                continue
            if st["dest"] == "stylesheet":
                if word == "s" and arg is not None:
                    st["sheet_s"] = int(arg)
                elif word in ("cs", "ds", "ts", "tsrowd"):
                    st["skip"] = True   # only paragraph styles matter
                continue
            if word == "par" or word == "sect":
                flush()
            elif word == "pard":
                align[0] = ""
                para_style[0] = None
                left_indent[0] = 0
            elif word == "li" and arg is not None:
                left_indent[0] = int(arg)
            elif word == "ul":
                st["ul"] = arg != "0"
            elif word in ("ulnone", "ul0"):
                st["ul"] = False
            elif word == "scaps":
                st["scaps"] = arg != "0"
            elif word == "qc":
                align[0] = "center"
            elif word == "qr":
                align[0] = "right"
            elif word == "qj":
                align[0] = "justify"
            elif word == "ql":
                align[0] = ""
            elif word == "s" and arg is not None:
                para_style[0] = int(arg)
            elif word == "i":
                st["ital"] = arg != "0"
            elif word == "b":
                st["bold"] = arg != "0"
            elif word == "plain":
                st["ital"] = st["bold"] = st["ul"] = st["scaps"] = False
            elif word == "page":
                if cur.runs:
                    pending_page[0] = True
                else:
                    cur.page_break = True
            elif word == "pagebb":
                cur.page_break = True
            elif word == "uc":
                st["uc"] = int(arg or 1)
            elif word == "u":
                n = int(arg or 0)
                if n < 0:
                    n += 65536
                emit(chr(n))
                skip_chars = st["uc"]
            elif word in _RTF_SPECIAL:
                emit(_RTF_SPECIAL[word])
            continue
        if hexc:
            if st["skip"]:
                continue
            if skip_chars:
                skip_chars -= 1
                continue
            emit(bytes([int(hexc, 16)]).decode(codepage, errors="replace"))
            continue
        if sym:
            if sym == "*" and was_first:
                st["skip"] = True
            elif sym in "\\{}":
                emit(sym)
            elif sym in _RTF_SPECIAL:
                emit(_RTF_SPECIAL[sym])
            elif sym == "\n" or sym == "\r":
                if not st["skip"]:
                    flush()
            continue
        if txt:
            emit(txt)
    if cur.runs:
        flush()
    meta = {}
    for key, tag in (("title", "title"), ("author", "author")):
        m = re.search(r"\{\\" + tag + r"\s+([^{}]*)\}", data)
        if m:
            meta[key] = re.sub(r"\\'([0-9a-fA-F]{2})", lambda h: bytes([int(h.group(1), 16)]).decode(codepage, "replace"),
                               m.group(1)).strip()
    return paras, meta


# =============================================================== legacy formats via LibreOffice
def find_office() -> str | None:
    for name in ("soffice", "libreoffice", "soffice.exe"):
        p = shutil.which(name)
        if p:
            return p
    for cand in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                 r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
                 "/Applications/LibreOffice.app/Contents/MacOS/soffice",
                 "/usr/lib/libreoffice/program/soffice", "/opt/libreoffice/program/soffice",
                 "/snap/bin/libreoffice", "/var/lib/flatpak/exports/bin/org.libreoffice.LibreOffice"):
        if os.path.exists(cand):
            return cand
    return None


def convert_with_office(path) -> Path:
    office = find_office()
    if not office:
        raise ImportError_(
            f"GORE DRAFT reads {Path(path).suffix} files through LibreOffice, and it isn't installed.\n\n"
            "Either install LibreOffice (free), or open the file in Word / LibreOffice and "
            "Save As .docx or .odt, then import that.")
    out = Path(tempfile.mkdtemp(prefix="goredraft_"))
    profile = Path(tempfile.mkdtemp(prefix="goredraft_lo_"))
    cmd = [office, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
           "--convert-to", "docx", "--outdir", str(out), str(path)]
    try:
        subprocess.run(cmd, capture_output=True, timeout=180,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise ImportError_(f"LibreOffice couldn't convert that file: {ex}") from ex
    res = out / (Path(path).stem + ".docx")
    if not res.exists():
        raise ImportError_("LibreOffice couldn't convert that file. Try opening it and saving as .docx.")
    return res


# =============================================================== structure detection
NUM_WORDS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
             "sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety "
             "hundred").split()
_CHAP_RE = re.compile(
    r"^(chapter|chap\.|ch\.|part|book|act|prologue|epilogue|interlude|intermission|afterword|foreword|"
    r"preface|introduction|coda|acknowledg(e)?ments|author'?s note|about the author)\b", re.I)
_NUM_ONLY = re.compile(r"^(\d{1,3}|[IVXLC]{1,7})\.?$")
_SCENE_RE = re.compile(r"^[\s*#~•◆◇❖❦§=+_·\u2013\u2014\-]+$")


def _is_scene_break(t: str) -> bool:
    t = t.strip()
    if not t or len(t) > 15 or not _SCENE_RE.match(t):
        return False
    return bool(re.search(r"[*#~•◆◇❖❦§=+_]", t)) or len(re.sub(r"\s", "", t)) >= 3


def _is_chapter(p: Para, prev_empty: bool) -> bool:
    t = p.plain
    if not t or len(t) > 70 or p.level == 2:
        return False
    if p.level == 1:
        return True
    emphasised = p.align == "center" or p.all_bold or p.page_break or (t.isupper() and len(t) > 2)
    if _CHAP_RE.match(t):
        return emphasised or len(t.split()) <= 4
    if _NUM_ONLY.match(t) and (p.align == "center" or p.all_bold or p.page_break):
        return True
    if t.lower() in NUM_WORDS and (p.align == "center" or p.all_bold):
        return True
    return False


def _smart_case(t: str) -> str:
    """CHAPTER ONE -> Chapter One. Leave anything already mixed-case alone."""
    if t.isupper() and re.search(r"[A-Z]{2}", t):
        small = {"a", "an", "the", "of", "and", "or", "in", "on", "to", "at", "for", "by", "with"}
        words = t.lower().split()
        return " ".join(w if (i and w in small) else (w[:1].upper() + w[1:]) for i, w in enumerate(words))
    return t


def _md_escape(t: str) -> str:
    t = t.replace("\\", "\\\\").replace("*", "\\*").replace("_", "\\_").replace("`", "\\`")
    return t


def _line_start_escape(line: str) -> str:
    m = re.match(r"^(\s*)(#{1,6}\s|>|->|[-+]\s|\d+[.)]\s|\\newpage)", line)
    if m:
        return line[:len(m.group(1))] + "\\" + line[len(m.group(1)):]
    return line


def runs_to_md(runs) -> str:
    """[(text, italic, bold)] -> markdown, merging runs and keeping spaces outside the markers."""
    merged = []
    for t, i, b in runs:
        t = t.replace("\t", " ")
        if not t:
            continue
        if not t.strip():   # whitespace joins whatever run it sits next to
            i, b = (merged[-1][1], merged[-1][2]) if merged else (False, False)
        if merged and merged[-1][1] == i and merged[-1][2] == b:
            merged[-1] = (merged[-1][0] + t, i, b)
        else:
            merged.append((t, i, b))
    out = []
    for t, i, b in merged:
        lead = re.match(r"^\s*", t).group(0)
        trail = re.search(r"\s*$", t).group(0)
        core = t.strip()
        if not core:
            out.append(t)
            continue
        mark = ("***" if i and b else "**" if b else "*" if i else "")
        out.append(f"{lead}{mark}{_md_escape(core)}{mark}{trail}")
    s = "".join(out)
    s = re.sub(r"[ \u00a0]{2,}", " ", s)
    lines = [ln.strip() for ln in s.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    # a soft line break inside a paragraph becomes a markdown hard break ("\" at line end)
    return "\\\n".join(_line_start_escape(ln) for ln in lines)


def structure(paras: list[Para], meta: dict, report: Report, smart_case=True) -> tuple[dict, str]:
    for p in paras:
        p.runs = [(_clean_text(t), i, b) for t, i, b in p.runs]
    n_empty = sum(1 for p in paras if not p.plain)
    sparse_empties = n_empty < 0.08 * max(1, len(paras))

    # find chapters
    chap_idx = []
    prev_empty = True
    for k, p in enumerate(paras):
        if _is_chapter(p, prev_empty):
            chap_idx.append(k)
        prev_empty = not p.plain
    # a "Title" style paragraph before the first real chapter is the book title, not a chapter
    def is_title_style(p):
        return p.style in ("title",)
    title_page = {}
    chap_idx = [k for k in chap_idx if not is_title_style(paras[k])]
    first_title = next((k for k, p in enumerate(paras) if is_title_style(p)), None)
    front_end = chap_idx[0] if chap_idx else 0
    if first_title is not None and chap_idx and first_title > chap_idx[0]:
        pass   # a Title-styled line in the middle of the book is just a heading-ish paragraph
    # only treat leading material as a title page if it's short
    front = paras[:front_end]
    if front and (len(front) > 30 or sum(len(p.plain) for p in front) > 1500):
        front = []
        front_end = 0
    # front matter -> title page fields
    lines = []
    for p in front:
        for ln in p.text.split("\n"):
            ln = re.sub(r"\s+", " ", ln).strip()
            if ln:
                lines.append((ln, p))
    seen = set()
    uniq = []
    for ln, p in lines:
        key = re.sub(r"\W+", "", ln.lower())
        if key and key not in seen:
            seen.add(key)
            uniq.append((ln, p))
    if uniq:
        # title: Title-styled line, else first line (a multi-line first paragraph is one title)
        tpara = next((p for _l, p in uniq if is_title_style(p)), uniq[0][1])
        title = re.sub(r"\s+", " ", tpara.text.replace("\n", " ")).strip()
        title_page["title"] = _smart_case(title) if smart_case else title
        used = {id(tpara)}
        rest = [(l, p) for l, p in uniq if id(p) not in used
                and re.sub(r"\W+", "", l.lower()) != re.sub(r"\W+", "", title.lower())]
        author = meta.get("author", "")
        extra = []
        absorbed = set()
        for l, p in rest:
            low = l.lower()
            if re.sub(r"\W+", "", low) in absorbed:
                continue
            if not title_page.get("author") and (
                    (author and re.sub(r"\W+", "", low) == re.sub(r"\W+", "", author.lower()))
                    or re.match(r"^(by|written by)\s+\S", low)):
                title_page["author"] = _smart_case(re.sub(r"^(by|written by)\s+", "", l, flags=re.I))
            elif (not title_page.get("author") and not author and p.all_bold and p.align == "center"
                  and re.fullmatch(r"[A-Za-z.'\- ]{3,40}", l) and 2 <= len(l.split()) <= 4):
                title_page["author"] = _smart_case(l)
            elif low.startswith("based on") and not title_page.get("source"):
                title_page["source"] = l
            elif "draft" in low and not title_page.get("draft"):
                # keep the whole paragraph together ("Draft 003" + "December 2026")
                plines = [re.sub(r"\s+", " ", x).strip() for x in p.text.split("\n") if x.strip()]
                title_page["draft"] = " · ".join(plines) if len(plines) <= 3 and all(len(x) < 50 for x in plines) else l
                absorbed.update(re.sub(r"\W+", "", x.lower()) for x in plines)
            elif re.search(r"(©|\(c\)|copyright|all rights reserved)", low):
                extra.insert(0, l)
            elif not title_page.get("subtitle") and len(l) < 60 and p.align == "center" and not extra:
                title_page["subtitle"] = _smart_case(l) if smart_case else l
            else:
                extra.append(l)
        if extra:
            title_page["copyright"] = "\n".join(extra)
    if not title_page.get("title") and meta.get("title"):
        title_page["title"] = meta["title"]
    if not title_page.get("author") and meta.get("author"):
        title_page["author"] = meta["author"]

    # body
    out = []
    chap_set = set(chap_idx)
    k = front_end
    empties = 0
    n_scene = 0
    n_chap = 0
    after_heading = False
    while k < len(paras):
        p = paras[k]
        t = p.plain
        if not t:
            empties += 1
            if p.page_break and k + 1 < len(paras):
                paras[k + 1].page_break = True     # a break on an empty paragraph belongs to the next one
            k += 1
            continue
        if empties >= 2 and sparse_empties and out and not after_heading and out[-1] != SCENE_MARK:
            out.append(SCENE_MARK)
            n_scene += 1
        empties = 0
        if k in chap_set:
            head = re.sub(r"\s+", " ", p.text.replace("\n", " ")).strip()
            out.append("# " + _md_escape(_smart_case(head) if smart_case else head))
            n_chap += 1
            after_heading = True
            # subtitle: next non-empty paragraph, short, emphasised, not itself a chapter
            j = k + 1
            while j < len(paras) and not paras[j].plain:
                j += 1
            if j < len(paras) and j not in chap_set:
                q = paras[j]
                qt = q.plain
                if q.level == 2 or (len(qt) <= 80 and len(qt.split()) <= 12 and (q.align == "center" or q.all_bold)
                                    and not _is_scene_break(qt)):
                    out.append("## " + _md_escape(_smart_case(qt) if (smart_case and len(qt) > 3) else qt))
                    k = j + 1
                    continue
            k += 1
            continue
        if p.page_break and n_chap and not after_heading and out and out[-1] != "\\newpage":
            out.append("\\newpage")      # a page break inside a chapter
        if _is_scene_break(t):
            if out and out[-1] != SCENE_MARK and not after_heading:
                out.append(SCENE_MARK)
                n_scene += 1
            k += 1
            continue
        if p.level in (2, 3):
            out.append("### " + _md_escape(t))
        else:
            md = runs_to_md(p.runs)
            if md and p.quote:
                out.append("> " + md.replace("\\\n", "\\\n> "))
            elif md and p.align == "center" and len(t) < 200:
                out.append("->" + md + "<-")
            elif md:
                out.append(md)
        after_heading = False
        k += 1
    while out and out[-1] == SCENE_MARK:
        out.pop()
    md = "\n\n".join(out) + "\n"
    report.paragraphs = sum(1 for x in out if not x.startswith("#") and x != SCENE_MARK)
    report.chapters = n_chap
    report.scene_breaks = n_scene
    report.words = len(re.sub(r"[#*\\]", " ", md).split())
    if not n_chap:
        report.notes.append("No chapter headings were recognised. Start a line with “# ” to make a chapter.")
    return title_page, md


def read_document(path) -> tuple[dict, str, Report]:
    """Import any supported manuscript. Returns (title page dict, novel markdown, report)."""
    p = Path(path)
    ext = p.suffix.lower()
    rep = Report(source=p.name)
    if ext in NEEDS_OFFICE:
        conv = convert_with_office(p)
        rep.fmt = f"{ext[1:].upper()} (via LibreOffice)"
        paras, meta = read_docx(conv, rep)
        shutil.rmtree(conv.parent, ignore_errors=True)
    elif ext in (".docx", ".docm", ".dotx"):
        rep.fmt = "Word"
        try:
            paras, meta = read_docx(p, rep)
        except zipfile.BadZipFile as ex:
            raise ImportError_("That .docx is damaged or isn't really a Word file.") from ex
    elif ext in (".odt", ".ott", ".fodt"):
        rep.fmt = "LibreOffice / OpenDocument"
        try:
            paras, meta = read_odt(p, rep)
        except zipfile.BadZipFile as ex:
            raise ImportError_("That .odt is damaged or isn't really an OpenDocument file.") from ex
    elif ext == ".rtf":
        rep.fmt = "Rich Text"
        paras, meta = read_rtf(p, rep)
    elif ext in (".txt", ".md", ".markdown"):
        rep.fmt = "Plain text"
        text = p.read_text(encoding="utf-8", errors="replace")
        if ext != ".txt" or re.search(r"^# ", text, re.M):
            rep.fmt = "Markdown"
            title = {"title": p.stem.replace("_", " ")}
            blocks = parse_book(text)
            rep.chapters = sum(1 for b in blocks if b.kind == "chapter")
            rep.scene_breaks = sum(1 for b in blocks if b.kind == "scene")
            rep.paragraphs = sum(1 for b in blocks if b.kind == "para")
            rep.words = len(text.split())
            return title, text, rep
        paras = [Para(runs=[(blk.replace("\n", " "), False, False)]) for blk in re.split(r"\n\s*\n", text)]
        meta = {}
    else:
        raise ImportError_(f"GORE DRAFT can't read {ext or 'that'} files yet.")
    title, md = structure(paras, meta, rep)
    if not title.get("title"):
        title["title"] = p.stem.replace("_", " ")
    return title, md, rep


# =============================================================== typography
def tidy_typography(text: str) -> tuple[str, dict]:
    """Curly quotes, em dashes, ellipses, single spaces. Markdown-aware (leaves # lines' markers alone)."""
    counts = dict(quotes=0, dashes=0, ellipses=0, spaces=0)

    def fix(s: str) -> str:
        n0 = len(re.findall(r"[\"']", s))
        # apostrophes in contractions and decades: don't  '90s  rock 'n' roll
        s = re.sub(r"(?<=\w)'(?=\w)", "\u2019", s)
        s = re.sub(r"'(?=\d0s\b)", "\u2019", s)
        s = re.sub(r"(?<![\w\u2019])'(?=(em|cause|til|n|round|bout|ere)\b)", "\u2019", s, flags=re.I)
        # opening quotes after start / space / opening bracket / dash
        s = re.sub(r'(^|[\s(\[{\u2014\u2013/])"', "\\1\u201c", s)
        s = re.sub(r'"', "\u201d", s)
        s = re.sub(r"(^|[\s(\[{\u2014\u2013/\u201c])'", "\\1\u2018", s)
        s = s.replace("'", "\u2019")
        counts["quotes"] += n0
        n = s.count("---") + len(re.findall(r"(?<!-)--(?!-)", s)) + len(re.findall(r"(?<=\w) - (?=\w)", s))
        s = s.replace("---", "\u2014")
        s = re.sub(r"(?<!-)--(?!-)", "\u2014", s)
        s = re.sub(r"(?<=\w) - (?=\w)", " \u2014 ", s)
        counts["dashes"] += n
        n = len(re.findall(r"\.\s?\.\s?\.", s))
        s = re.sub(r"\.\s?\.\s?\.", "\u2026", s)
        counts["ellipses"] += n
        n = len(re.findall(r"(?<=\S) {2,}", s))
        s = re.sub(r"(?<=\S) {2,}", " ", s)
        counts["spaces"] += n
        return s

    out = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped in (SCENE_MARK, "***", "* * *", "---") or not stripped:
            out.append(line)
            continue
        m = re.match(r"^(#{1,6}\s+)(.*)$", line)
        if m:
            out.append(m.group(1) + fix(m.group(2)))
        else:
            out.append(fix(line))
    return "\n".join(out), counts


# =============================================================== the book engine lives in book.py
from .book import (  # noqa: E402,F401  (re-exported for older callers)
    DEFAULT_BOOK, FONTS, SCENE_GLYPHS, TRIMS, Block, book_settings, export_docx, export_epub,
    inline_html, inline_tokens, num_words, parse_book, plain_inline, split_chapters)
