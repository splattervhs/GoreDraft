"""The book engine: trims and printer rules, margins, front/back matter, chapter and title styles,
the novel markdown model, and the EPUB and Word writers.

Pure standard library. The PDF lives in pdfexport.py (it needs Qt) and builds from the same model.

Novel markdown (what the Book Mode editor saves; plain text you can open anywhere):
    # Chapter One          chapter heading
    ## The Wobbly Table    subtitle, when it comes straight after a chapter heading
    ### A heading          a heading inside a chapter
    * * *                  scene break
    \\newpage               page break
    > text                 block quote (letters, notes, signs, text messages)
    ->text<-               centred paragraph
    *italic*  **bold**  <u>underline</u>  <sc>small caps</sc>     \\*  a literal asterisk
    a line ending in \\     line break inside the paragraph
"""
from __future__ import annotations

import html
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCENE_MARK = "* * *"
PAGEBREAK = "\\newpage"

# =============================================================== trims and printer rules
# kdp: "standard" (in KDP's list, Expanded Distribution allowed) | "custom" (KDP custom trim: Amazon only)
# ingram: True when it's a standard IngramSpark trim
TRIM_SPECS = {
    "Pocket 4.25 × 7 in": dict(w=4.25, h=7.0, kdp="custom", ingram=True, top=0.6, bottom=0.6, outer=0.4, inner=0.5, size=10, lead=1.3),
    "Pocket 4.37 × 7 in": dict(w=4.37, h=7.0, kdp="custom", ingram=True, top=0.6, bottom=0.6, outer=0.4, inner=0.5, size=10, lead=1.3),
    "Pocket 4 × 6 in": dict(w=4.0, h=6.0, kdp="custom", ingram=True, top=0.55, bottom=0.55, outer=0.4, inner=0.5, size=9.5, lead=1.28),
    "Trade 5 × 8 in": dict(w=5.0, h=8.0, kdp="standard", ingram=True, top=0.65, bottom=0.65, outer=0.5, inner=0.6, size=11, lead=1.32),
    "5.06 × 7.81 in": dict(w=5.06, h=7.81, kdp="standard", ingram=True, top=0.65, bottom=0.65, outer=0.5, inner=0.6, size=11, lead=1.32),
    "5.25 × 8 in": dict(w=5.25, h=8.0, kdp="standard", ingram=True, top=0.65, bottom=0.65, outer=0.5, inner=0.6, size=11, lead=1.32),
    "Digest 5.5 × 8.5 in": dict(w=5.5, h=8.5, kdp="standard", ingram=True, top=0.7, bottom=0.7, outer=0.55, inner=0.65, size=11, lead=1.35),
    "Trade 6 × 9 in": dict(w=6.0, h=9.0, kdp="standard", ingram=True, top=0.75, bottom=0.75, outer=0.6, inner=0.7, size=11.5, lead=1.35),
    "A5 (148 × 210 mm)": dict(w=5.83, h=8.27, kdp="custom", ingram=True, top=0.7, bottom=0.7, outer=0.55, inner=0.65, size=11, lead=1.35),
    "Manuscript A4": dict(w=8.27, h=11.69, kdp="none", ingram=False, top=1.0, bottom=1.0, outer=1.0, inner=1.0, size=12, lead=2.0),
    "Manuscript Letter": dict(w=8.5, h=11.0, kdp="none", ingram=False, top=1.0, bottom=1.0, outer=1.0, inner=1.0, size=12, lead=2.0),
}
LEGACY_TRIMS = {"Digest 5.5 × 8.5 in": "Digest 5.5 × 8.5 in", "B-format (129 × 198 mm)": "5.06 × 7.81 in"}
TRIMS = {k: (v["w"], v["h"], v["inner"], v["outer"], v["top"], v["bottom"]) for k, v in TRIM_SPECS.items()}

KDP_GUTTER = [(150, 0.375), (300, 0.5), (500, 0.625), (700, 0.75), (828, 0.875)]   # KDP minimum inside margin by page count
KDP_MIN_OUTSIDE = 0.25
INGRAM_MIN_MARGIN = 0.5
SPINE_PER_PAGE = {"white": 0.002252, "cream": 0.0025}                              # KDP black-ink paperbacks
KDP_SPINE_TEXT_MIN_PAGES = 80
EBOOK_COVER_PX = (1600, 2560)


def trim_spec(fmt: dict) -> dict:
    name = LEGACY_TRIMS.get(fmt.get("trim"), fmt.get("trim"))
    return TRIM_SPECS.get(name) or TRIM_SPECS[DEFAULT_BOOK["trim"]]


def kdp_min_gutter(pages: int) -> float:
    for limit, g in KDP_GUTTER:
        if pages <= limit:
            return g
    return KDP_GUTTER[-1][1]


def margins(fmt: dict, pages: int, target: str = "kdp") -> dict:
    """Inside/outside/top/bottom in inches for this trim, page count and printer."""
    t = trim_spec(fmt)
    inner = max(t["inner"], kdp_min_gutter(pages) + 0.1)
    outer, top, bottom = t["outer"], t["top"], t["bottom"]
    if target == "ingram":
        inner, outer, top, bottom = (max(x, INGRAM_MIN_MARGIN) for x in (inner, outer, top, bottom))
    return dict(inner=round(inner, 3), outer=round(max(outer, KDP_MIN_OUTSIDE), 3), top=top, bottom=bottom)


def kdp_cover(fmt: dict, pages: int) -> dict:
    t = trim_spec(fmt)
    spine = pages * SPINE_PER_PAGE.get(fmt.get("paper", "cream"), 0.0025)
    bleed = 0.125
    w = bleed + t["w"] + spine + t["w"] + bleed
    h = bleed + t["h"] + bleed
    return dict(spine=spine, width=w, height=h, bleed=bleed, px=(round(w * 300), round(h * 300)),
                spine_text=pages >= KDP_SPINE_TEXT_MIN_PAGES)


# =============================================================== settings
FONTS = ["EB Garamond", "Georgia", "Garamond", "Palatino Linotype", "Book Antiqua", "Times New Roman",
         "Libre Baskerville", "Courier Prime"]
SCENE_GLYPHS = ["* * *", "❦", "◆ ◆ ◆", "#", "~", "• • •", "(blank space)"]
CHAPTER_STYLES = ["Classic", "Pulp", "Splatter", "Minimal"]
TITLE_STYLES = ["Classic", "Tape label", "Slab"]

DEFAULT_BOOK = dict(
    trim="Pocket 4.25 × 7 in", paper="cream", font="EB Garamond", size=10.0, leading=1.3, indent=1.5,
    justify=True, block_paras=False, chapter_page=True, recto=True, chapter_style="Classic",
    title_style="Classic", drop_cap=True, smallcaps_lead=True, ornament=False, sink=35, scene="* * *",
    smart=True, headers=True, language="en-AU", publisher="", cover="", uid="",
    kdp=True, ingram=True, ebook=True, word=False, out_dir="", ink="black",
)

DEFAULT_MATTER = dict(
    half_title=False, title_page=True, copyright=True, dedication=False, epigraph=False, contents=False,
    warning=False, acknowledgements=False, about=False, also_by=False, newsletter=False,
    holder="", year="", imprint="", edition="First edition", isbn_print="", isbn_ebook="", credits="",
    disclaimer=True, rights=True, printed_in="",
    dedication_text="", epigraph_text="", epigraph_source="", warning_text="",
    acknowledgements_text="", about_text="", also_by_text="", newsletter_text="", newsletter_url="",
)


def book_settings(title: dict) -> dict:
    b = dict(DEFAULT_BOOK)
    b.update(title.get("book") or {})
    b["trim"] = LEGACY_TRIMS.get(b["trim"], b["trim"])
    if b["trim"] not in TRIM_SPECS:
        b["trim"] = DEFAULT_BOOK["trim"]
    if not b.get("uid"):
        b["uid"] = str(uuid.uuid4())
    return b


def matter_settings(title: dict) -> dict:
    m = dict(DEFAULT_MATTER)
    m.update(title.get("matter") or {})
    if not m["holder"]:
        m["holder"] = title.get("author", "")
    if not m["year"]:
        m["year"] = str(datetime.now().year)
    return m


def tidy(md: str) -> str:
    from .manuscript import tidy_typography
    return tidy_typography(md)[0]


def prep_text(md: str, fmt: dict) -> str:
    return tidy(md) if fmt.get("smart", True) else md


def scene_glyph(fmt):
    g = fmt.get("scene", "* * *")
    return "" if g.startswith("(") else g


# =============================================================== front / back matter text
DISCLAIMER = ("This is a work of fiction. Names, characters, places and incidents are the product of the author's "
              "imagination or are used fictitiously. Any resemblance to actual persons, living or dead, events or "
              "locales is entirely coincidental.")
RIGHTS = ("All rights reserved. No part of this book may be reproduced in any form or by any electronic or "
          "mechanical means without written permission from the author, except for brief quotations in a review.")


def copyright_paragraphs(title: dict, m: dict, fmt: dict, ebook=False) -> list[str]:
    out = [f"Copyright © {m['year']} {m['holder']}".strip()]
    if m.get("rights"):
        out.append(RIGHTS)
    if m.get("disclaimer"):
        out.append(DISCLAIMER)
    cred = [ln for ln in (m.get("credits") or "").split("\n") if ln.strip()]
    cred += [title.get(k, "") for k in ("source",) if title.get(k)]
    if cred:
        out.append("\n".join(dict.fromkeys(cred)))
    isbn = m.get("isbn_ebook") if ebook else m.get("isbn_print")
    if isbn:
        out.append(f"ISBN {isbn}" + (" (e-book)" if ebook else " (paperback)"))
    if m.get("edition"):
        out.append(m["edition"])
    if m.get("printed_in") and not ebook:
        out.append(m["printed_in"])
    imprint = m.get("imprint") or fmt.get("publisher")
    if imprint:
        out.append(imprint)
    return [p for p in out if p.strip()]


def back_sections(m: dict, ebook=False) -> list[tuple[str, str]]:
    """[(heading, markdown body)] in publishing order."""
    out = []
    if m.get("acknowledgements") and m.get("acknowledgements_text", "").strip():
        out.append(("Acknowledgements", m["acknowledgements_text"]))
    if m.get("about") and m.get("about_text", "").strip():
        out.append(("About the Author", m["about_text"]))
    if m.get("also_by") and m.get("also_by_text", "").strip():
        label = f"Also from {m['imprint']}" if m.get("imprint") else "Also by the Author"
        out.append((label, m["also_by_text"]))
    if ebook and m.get("newsletter") and (m.get("newsletter_text", "").strip() or m.get("newsletter_url")):
        body = m.get("newsletter_text", "")
        if m.get("newsletter_url"):
            body = (body + "\n\n" + m["newsletter_url"]).strip()
        out.append(("Stay in Touch", body))
    return out


# =============================================================== chapter labels
NUM_WORDS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
             "sixteen seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def num_words(n: int) -> str:
    if 1 <= n < 20:
        return NUM_WORDS[n - 1]
    if 20 <= n < 100:
        t, u = divmod(n, 10)
        return TENS[t - 2] + ("-" + NUM_WORDS[u - 1] if u else "")
    return str(n)


def words_num(s: str) -> int | None:
    s = s.lower().strip().replace("–", "-")
    if s.isdigit():
        return int(s)
    roman = re.fullmatch(r"[ivxlc]+", s)
    if roman:
        vals = dict(i=1, v=5, x=10, l=50, c=100)
        tot = 0
        for a, b in zip(s, s[1:] + " "):
            v = vals[a]
            tot += -v if b != " " and vals.get(b, 0) > v else v
        return tot
    for n in range(1, 100):
        if num_words(n) == s or num_words(n).replace("-", " ") == s:
            return n
    return None


def chapter_number(heading: str) -> int | None:
    m = re.match(r"^\s*(chapter|ch\.?)\s+(.+?)\s*$", heading, re.I)
    if m:
        return words_num(m.group(2))
    return words_num(heading)


def chapter_display(heading: str, style: str) -> dict:
    """What a chapter opener shows in each style: label (small line), big (large line), sub style hints."""
    n = chapter_number(plain_inline(heading))
    text = plain_inline(heading)
    if style == "Pulp":
        return dict(label="", big=str(n) if n else text.upper(), big_font="mono")
    if style == "Splatter":
        return dict(label="", big=num_words(n).upper() if n else text.upper(), big_font="slab", red=True)
    if style == "Minimal":
        return dict(label=f"— {n} —" if n else text, big="", small=True)
    return dict(label=(f"Chapter {num_words(n).title()}" if n and re.match(r"^\s*(chapter|ch)", text, re.I) else text).upper(),
                big="")


# =============================================================== the markdown model
@dataclass
class Block:
    kind: str                 # chapter | heading | para | scene | pagebreak | quote | center
    text: str = ""            # inline markdown
    sub: str = ""             # chapter subtitle
    first: bool = False       # first paragraph after a heading / scene break (no indent, drop cap)


_SCENE_RE = re.compile(r"(\*\s*){3,}|(-\s*){3,}|(_\s*){3,}|#|~+|\u2042|\u2766|\u2022\s*\u2022\s*\u2022|◆\s*◆\s*◆")


def parse_book(md: str) -> list[Block]:
    blocks: list[Block] = []
    for raw in re.split(r"\n[ \t]*\n", md.replace("\r\n", "\n")):
        p = raw.strip("\n")
        if not p.strip():
            continue
        lines = p.split("\n")
        while lines and re.match(r"^#{1,6}\s", lines[0]):
            m = re.match(r"^(#{1,6})\s+(.*)$", lines.pop(0))
            level, text = len(m.group(1)), m.group(2).strip()
            if level == 1:
                blocks.append(Block("chapter", text))
            elif level == 2 and blocks and blocks[-1].kind == "chapter" and not blocks[-1].sub:
                blocks[-1].sub = text
            else:
                blocks.append(Block("heading", text))
        if not lines:
            continue
        body = "\n".join(lines).strip()
        if body in (PAGEBREAK, "\\pagebreak", "<!-- pagebreak -->"):
            blocks.append(Block("pagebreak"))
        elif _SCENE_RE.fullmatch(body):
            blocks.append(Block("scene"))
        elif all(ln.lstrip().startswith(">") for ln in lines):
            blocks.append(Block("quote", "\n".join(re.sub(r"^\s*>\s?", "", ln) for ln in lines).strip()))
        elif body.startswith("->") and body.endswith("<-"):
            blocks.append(Block("center", body[2:-2].strip()))
        else:
            blocks.append(Block("para", body))
    prev = None
    for b in blocks:
        if b.kind == "para":
            b.first = prev is None or prev.kind in ("chapter", "scene", "heading", "pagebreak")
        prev = b
    return blocks


_INLINE = re.compile(r"\\(.)|(<u>|</u>|<sc>|</sc>)|(\*\*\*|\*\*|\*|___|__|_)", re.S)


def inline_runs(md: str) -> list[tuple[str, bool, bool, bool, bool]]:
    """[(text, italic, bold, underline, smallcaps)]. Line breaks come through as '\n'."""
    md = re.sub(r"\\\n", "\n", md)
    md = re.sub(r"[ \t]*\n[ \t]*", lambda m: "\n" if "\n" in m.group(0) else " ", md)
    st = dict(i=False, b=False, u=False, sc=False)
    out, buf = [], []
    pos = 0

    def push():
        if buf:
            out.append(("".join(buf), st["i"], st["b"], st["u"], st["sc"]))
            buf.clear()
    for m in _INLINE.finditer(md):
        buf.append(md[pos:m.start()])
        pos = m.end()
        if m.group(1) is not None:
            buf.append(m.group(1))
            continue
        if m.group(2):
            tag = m.group(2)
            push()
            key = "u" if "u" in tag else "sc"
            st[key] = not tag.startswith("</")
            continue
        tok = m.group(3)
        before = md[m.start() - 1] if m.start() else " "
        after = md[m.end()] if m.end() < len(md) else " "
        if tok[0] == "_" and before.isalnum() and after.isalnum():
            buf.append(tok)
            continue
        if before.isspace() and after.isspace():
            buf.append(tok)
            continue
        push()
        if len(tok) == 3:
            st["i"], st["b"] = not st["i"], not st["b"]
        elif len(tok) == 2:
            st["b"] = not st["b"]
        else:
            st["i"] = not st["i"]
    buf.append(md[pos:])
    push()
    return [r for r in out if r[0]]


def inline_tokens(md: str):
    return [(t, i, b) for t, i, b, _u, _sc in inline_runs(md)]


def inline_html(md: str) -> str:
    parts = []
    for t, i, b, u, sc in inline_runs(md):
        s = html.escape(t, quote=False).replace("\n", "<br/>")
        if sc:
            s = f'<span class="sc">{s}</span>'
        if u:
            s = f'<span class="u">{s}</span>'
        if b:
            s = f"<strong>{s}</strong>"
        if i:
            s = f"<em>{s}</em>"
        parts.append(s)
    return "".join(parts)


def plain_inline(md: str) -> str:
    return "".join(r[0] for r in inline_runs(md))


def _esc(t: str) -> str:
    return (t.replace("\\", "\\\\").replace("*", "\\*").replace("_", "\\_").replace("`", "\\`")
            .replace("<u>", "\\<u>").replace("<sc>", "\\<sc>"))


def runs_md(runs) -> str:
    """[(text, i, b, u, sc)] -> inline markdown, spaces kept outside markers. '\n' -> hard break."""
    merged = []
    for r in runs:
        t, i, b, u, sc = (tuple(r) + (False, False))[:5]
        if not t:
            continue
        if not t.strip() and merged:
            i, b, u, sc = merged[-1][1:]
        if merged and merged[-1][1:] == (i, b, u, sc):
            merged[-1] = (merged[-1][0] + t, i, b, u, sc)
        else:
            merged.append((t, i, b, u, sc))
    out = []
    for t, i, b, u, sc in merged:
        lead = re.match(r"^[ \t]*", t).group(0)
        trail = re.search(r"[ \t]*$", t).group(0)
        core = t.strip(" \t")
        if not core:
            out.append(t)
            continue
        s = "\\\n".join(_esc(x) for x in core.split("\n"))
        if sc:
            s = f"<sc>{s}</sc>"
        if u:
            s = f"<u>{s}</u>"
        mark = "***" if i and b else "**" if b else "*" if i else ""
        out.append(f"{lead}{mark}{s}{mark}{trail}")
    s = "".join(out)
    return s


def line_start_escape(s: str) -> str:
    m = re.match(r"^(\s*)(#{1,6}\s|>|->|[-+]\s|\d+[.)]\s|\\newpage)", s)
    return s[:len(m.group(1))] + "\\" + s[len(m.group(1)):] if m else s


def blocks_md(blocks: list[Block]) -> str:
    out = []
    for b in blocks:
        if b.kind == "chapter":
            out.append("# " + b.text)
            if b.sub:
                out.append("## " + b.sub)
        elif b.kind == "heading":
            out.append("### " + b.text)
        elif b.kind == "scene":
            out.append(SCENE_MARK)
        elif b.kind == "pagebreak":
            out.append(PAGEBREAK)
        elif b.kind == "quote":
            out.append("> " + b.text.replace("\\\n", "\\\n> "))
        elif b.kind == "center":
            out.append("->" + b.text + "<-")
        elif b.text.strip():
            out.append(line_start_escape(b.text))
    return "\n\n".join(out) + "\n"


def split_chapters(blocks: list[Block]) -> list[tuple[Block | None, list[Block]]]:
    secs: list[tuple[Block | None, list[Block]]] = []
    head, cur = None, []
    for b in blocks:
        if b.kind == "chapter":
            if head is not None or cur:
                secs.append((head, cur))
            head, cur = b, []
        else:
            cur.append(b)
    if head is not None or cur:
        secs.append((head, cur))
    return secs


def smallcaps_split(md: str, words=4) -> tuple[str, str]:
    """Split a paragraph's plain lead-in (first N words, no markup inside) from the rest."""
    m = re.match(r"^((?:[^\s*_<\\]+\s+){1,%d}?[^\s*_<\\]+)(\s.*|)$" % (words - 1), md, re.S)
    if not m:
        return "", md
    return m.group(1), m.group(2)


# =============================================================== pre-flight
def preflight(title: dict, md: str, fmt: dict, pages: int | None = None) -> list[tuple[str, str]]:
    """[(level, message)] level: ok | warn | fail."""
    t = trim_spec(fmt)
    m = matter_settings(title)
    out = []
    blocks = parse_book(md)
    chapters = [b for b in blocks if b.kind == "chapter"]
    if fmt.get("kdp"):
        if t["kdp"] == "standard":
            out.append(("ok", f"KDP: {fmt['trim']} is a standard trim"))
        elif t["kdp"] == "custom":
            out.append(("warn", f"KDP: {fmt['trim']} is a custom trim. It sells on Amazon, without Expanded Distribution"))
        else:
            out.append(("fail", f"KDP: {fmt['trim']} is a manuscript size, not a print trim"))
    if fmt.get("ingram"):
        out.append(("ok", f"IngramSpark: {fmt['trim']} is a standard trim") if t["ingram"]
                   else ("fail", f"IngramSpark: {fmt['trim']} isn't one of its standard trims"))
        out.append(("warn", "IngramSpark recommends PDF/X-1a. GORE DRAFT writes a standard PDF with every font embedded"))
    if pages:
        g = kdp_min_gutter(pages)
        mg = margins(fmt, pages)
        out.append(("ok", f"{pages} pages: inside margin {mg['inner']:.3g}\" (KDP minimum {g}\"), outside {mg['outer']:.3g}\""))
        if pages < 24:
            out.append(("fail", f"Only {pages} pages. KDP and IngramSpark print 24 pages or more"))
    out.append(("ok", "Fonts are embedded in the PDF"))
    if not chapters:
        out.append(("warn", "No chapters yet. Use Book → + Chapter"))
    empty = [plain_inline(c.text) for c, body in split_chapters(blocks) if c is not None and not any(x.kind == "para" for x in body)]
    if empty:
        out.append(("warn", f"Empty chapter: {', '.join(empty[:3])}"))
    if (fmt.get("kdp") or fmt.get("ingram")) and not m.get("isbn_print"):
        out.append(("warn", "No paperback ISBN. IngramSpark needs your own (Thorpe-Bowker in Australia); "
                            "KDP's free one only works on KDP"))
    if fmt.get("ebook"):
        cover = fmt.get("cover")
        if not cover or not Path(cover).is_file():
            out.append(("warn", "No e-book cover image. KDP wants 1600 × 2560 px"))
        else:
            out.append(("ok", "E-book cover image set"))
    straight = len(re.findall(r"[\"']", md))
    if straight and not fmt.get("smart", True):
        out.append(("warn", f"{straight} straight quote marks (smart typography is off)"))
    return out


# =============================================================== EPUB 3
CHAPTER_CSS = {
    "Classic": "h1.chapter .label{display:block;font-size:.72em;letter-spacing:.28em;text-transform:uppercase}"
               "h1.chapter .sub{display:block;font-size:1.2em;font-style:italic;margin-top:.45em}",
    "Pulp": "h1.chapter{text-align:left}h1.chapter .big{display:block;font-family:'Courier New',Courier,monospace;"
            "font-weight:bold;font-size:2.6em;line-height:1}h1.chapter .sub{display:block;font-family:'Courier New',"
            "Courier,monospace;font-weight:bold;font-size:.8em;letter-spacing:.06em;text-transform:uppercase;"
            "border-bottom:2px solid currentColor;padding-bottom:.35em;margin-top:.3em}",
    "Splatter": "h1.chapter{text-align:left}h1.chapter .big{display:block;font-family:Impact,'Arial Black',sans-serif;"
                "font-weight:normal;color:#b3121a;font-size:2.4em;letter-spacing:.03em;line-height:1}"
                "h1.chapter .sub{display:block;font-style:italic;font-size:1.1em;margin-top:.2em}",
    "Minimal": "h1.chapter .label{display:block;font-size:.7em;color:#6b5f65}h1.chapter .sub{display:block;"
               "font-size:1.05em;margin-top:.5em}",
}


def book_css(fmt: dict) -> str:
    serif = fmt.get("font", "Georgia")
    ind = 0 if fmt.get("block_paras") else fmt.get("indent", 1.5)
    gap = "0.7em" if fmt.get("block_paras") else "0"
    sink = int(fmt.get("sink", 35))
    drop = ("p.first::first-letter{float:left;font-size:3.2em;line-height:.82;margin:.07em .08em 0 0;"
            "color:#b3121a;font-weight:600}" if fmt.get("drop_cap") else "")
    return f"""@charset "utf-8";
body {{ font-family: "{serif}", Georgia, "Times New Roman", serif; line-height: {fmt.get('leading', 1.3)}; margin: 0 4%; }}
p {{ margin: 0 0 {gap} 0; text-indent: {ind}em; text-align: {'justify' if fmt.get('justify', True) else 'left'};
     hyphens: auto; -webkit-hyphens: auto; -epub-hyphens: auto; widows: 2; orphans: 2; }}
p.first, p.noindent {{ text-indent: 0; }}
{drop}
.sc {{ font-variant: small-caps; letter-spacing: .03em; }}
.u {{ text-decoration: underline; }}
h1.chapter {{ text-align: center; margin: {sink * 0.6:.0f}% 0 2em 0; font-weight: normal; page-break-before: always;
             break-before: page; hyphens: none; }}
{CHAPTER_CSS.get(fmt.get('chapter_style', 'Classic'), CHAPTER_CSS['Classic'])}
.ornament {{ text-align: center; text-indent: 0; margin: -1em 0 1.6em; }}
h2.sub {{ text-align: center; font-size: 1em; font-style: italic; font-weight: normal; margin: 1.5em 0 1em; }}
p.scene {{ text-align: center; text-indent: 0; margin: 1em 0; letter-spacing: .3em; }}
p.center {{ text-align: center; text-indent: 0; }}
blockquote {{ margin: .8em 2em; font-style: italic; }}
blockquote p {{ text-indent: 0; }}
.pagebreak {{ page-break-after: always; break-after: page; height: 0; }}
.titlepage {{ text-align: center; margin-top: 28%; }}
.titlepage h1 {{ font-size: 2em; letter-spacing: .08em; text-transform: uppercase; margin: 0 0 .4em; font-weight: 600; }}
.titlepage .subtitle {{ font-style: italic; text-indent: 0; text-align: center; margin: 0 0 3em; }}
.titlepage .author {{ text-indent: 0; text-align: center; letter-spacing: .15em; text-transform: uppercase; }}
.titlepage .imprint {{ text-indent: 0; text-align: center; font-size: .7em; letter-spacing: .12em; margin-top: 3em; }}
.tape {{ display: inline-block; border: 2px solid #1a1418; background: #f1e6c8; padding: 1em 1.4em;
        font-family: 'Courier New', Courier, monospace; color: #1a1418; }}
.tape h1 {{ font-family: 'Courier New', Courier, monospace; text-transform: uppercase; }}
.slab {{ text-align: left; }}
.slab h1 {{ font-family: Impact, 'Arial Black', sans-serif; font-size: 3em; line-height: .95; font-weight: normal; }}
.halftitle {{ text-align: center; margin-top: 35%; letter-spacing: .1em; text-transform: uppercase; }}
.credits {{ margin-top: 30%; font-size: .78em; }}
.credits p {{ text-indent: 0; text-align: left; margin-bottom: .8em; }}
.dedication, .epigraph {{ text-align: center; margin-top: 30%; font-style: italic; }}
.dedication p, .epigraph p {{ text-indent: 0; text-align: center; }}
.epigraph .source {{ font-style: normal; font-size: .85em; margin-top: .6em; }}
.warning {{ margin-top: 25%; }}
.warning h2, .back h2 {{ text-align: center; font-weight: normal; letter-spacing: .15em; text-transform: uppercase; font-size: 1em; margin: 15% 0 1.5em; }}
.warning p {{ text-indent: 0; }}
.toc ol {{ list-style: none; padding-left: 0; }}
.toc li {{ margin: .4em 0; }}
.cover {{ text-align: center; margin: 0; padding: 0; }}
.cover img {{ max-width: 100%; max-height: 100%; }}
nav ol {{ list-style: none; padding-left: 0; }}
"""


def _xhtml(title: str, body: str, lang: str) -> str:
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'xml:lang="{lang}" lang="{lang}">\n<head><meta charset="utf-8"/><title>{html.escape(title)}</title>'
            '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
            f"<body>\n{body}\n</body>\n</html>\n")


def _paras_html(md: str) -> str:
    return "".join(f"<p>{inline_html(p.strip())}</p>" for p in re.split(r"\n[ \t]*\n", md) if p.strip())


def body_html(blocks: list[Block], fmt: dict) -> str:
    glyph = html.escape(scene_glyph(fmt)) or "&#160;"
    parts = []
    for b in blocks:
        if b.kind == "para":
            if b.first and fmt.get("smallcaps_lead", True):
                lead, rest = smallcaps_split(b.text)
                inner = (f'<span class="sc">{html.escape(lead)}</span>{inline_html(rest)}' if lead else inline_html(b.text))
            else:
                inner = inline_html(b.text)
            cls = ' class="first"' if b.first else ""
            parts.append(f"<p{cls}>{inner}</p>")
        elif b.kind == "scene":
            parts.append(f'<p class="scene" role="separator">{glyph}</p>')
        elif b.kind == "heading":
            parts.append(f'<h2 class="sub">{inline_html(b.text)}</h2>')
        elif b.kind == "quote":
            parts.append(f"<blockquote><p>{inline_html(b.text)}</p></blockquote>")
        elif b.kind == "center":
            parts.append(f'<p class="center">{inline_html(b.text)}</p>')
        elif b.kind == "pagebreak":
            parts.append('<div class="pagebreak"></div>')
    return "\n".join(parts)


def chapter_heading_html(head: Block, fmt: dict) -> tuple[str, str]:
    style = fmt.get("chapter_style", "Classic")
    d = chapter_display(head.text, style)
    sub = plain_inline(head.sub) if head.sub else ""
    inner = ""
    if d.get("label"):
        inner += f'<span class="label">{html.escape(d["label"])}</span>'
    if d.get("big"):
        inner += f'<span class="big">{html.escape(d["big"])}</span>'
    if sub:
        inner += f'<span class="sub">{html.escape(sub)}</span>'
    toc = f"{plain_inline(head.text)}: {sub}" if sub else plain_inline(head.text)
    orn = '<p class="ornament">❦</p>' if fmt.get("ornament") else ""
    return f'<h1 class="chapter">{inner}</h1>{orn}', toc


def title_page_html(title: dict, fmt: dict, m: dict) -> str:
    style = fmt.get("title_style", "Classic")
    t = html.escape(title.get("title") or "Untitled")
    sub = html.escape(title.get("subtitle", ""))
    au = html.escape(title.get("author", ""))
    imp = html.escape(m.get("imprint") or fmt.get("publisher") or "")
    def p(cls, text):
        return f'<p class="{cls}">{text}</p>' if text else ""
    if style == "Tape label":
        inner = (p("imprint", f"{imp} PRESENTS" if imp else "") + f"<h1>{t}</h1>" + p("subtitle", sub)
                 + p("author", f"by {au}" if au else ""))
        return f'<section class="titlepage" epub:type="titlepage"><div class="tape">{inner}</div></section>'
    if style == "Slab":
        return (f'<section class="titlepage slab" epub:type="titlepage"><h1>{t}</h1>'
                + p("subtitle", sub) + p("author", au) + "</section>")
    return (f'<section class="titlepage" epub:type="titlepage"><h1>{t}</h1>'
            + p("subtitle", sub) + p("author", au) + p("imprint", imp) + "</section>")


def export_epub(title: dict, md: str, path, fmt: dict | None = None) -> dict:
    fmt = fmt or book_settings(title)
    m = matter_settings(title)
    lang = fmt.get("language") or "en"
    blocks = parse_book(prep_text(md, fmt))
    secs = split_chapters(blocks)
    book_title = title.get("title") or "Untitled"
    author = title.get("author", "")
    uid = fmt.get("uid") or str(uuid.uuid4())
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    files = []      # (id, href, media, content, in_spine, props)
    toc = []        # (href, label, is_body)

    def page(fid, href, label, body, in_toc=True, body_matter=False):
        files.append((fid, href, "application/xhtml+xml", _xhtml(label, body, lang), True, ""))
        if in_toc:
            toc.append((href, label, body_matter))

    cover = fmt.get("cover") or ""
    if cover and Path(cover).is_file():
        ext = Path(cover).suffix.lower()
        media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
                 ".webp": "image/webp"}.get(ext, "image/jpeg")
        files.append(("cover-image", f"images/cover{ext}", media, Path(cover).read_bytes(), False, "cover-image"))
        page("cover", "cover.xhtml", "Cover", f'<section class="cover" epub:type="cover"><img src="images/cover{ext}" '
                                             f'alt="{html.escape(book_title)}"/></section>', in_toc=False)
    if m.get("half_title"):
        page("halftitle", "halftitle.xhtml", book_title,
             f'<section class="halftitle" epub:type="halftitlepage"><p>{html.escape(book_title)}</p></section>', in_toc=False)
    page("titlepage", "title.xhtml", "Title Page", title_page_html(title, fmt, m))
    if m.get("copyright"):
        cp = "".join(f"<p>{html.escape(p).replace(chr(10), '<br/>')}</p>" for p in copyright_paragraphs(title, m, fmt, ebook=True))
        page("copyright", "copyright.xhtml", "Copyright", f'<section class="credits" epub:type="copyright-page">{cp}</section>')
    if m.get("dedication") and m.get("dedication_text", "").strip():
        page("dedication", "dedication.xhtml", "Dedication",
             f'<section class="dedication" epub:type="dedication">{_paras_html(m["dedication_text"])}</section>')
    if m.get("epigraph") and m.get("epigraph_text", "").strip():
        src = f'<p class="source">— {html.escape(m["epigraph_source"])}</p>' if m.get("epigraph_source") else ""
        page("epigraph", "epigraph.xhtml", "Epigraph",
             f'<section class="epigraph" epub:type="epigraph">{_paras_html(m["epigraph_text"])}{src}</section>', in_toc=False)
    if m.get("warning"):
        txt = m.get("warning_text") or "This book contains graphic violence, gore and strong language."
        page("warning", "warning.xhtml", "Content Warning",
             f'<section class="warning"><h2>Content Warning</h2>{_paras_html(txt)}</section>')
    contents_at = len(files)
    n = 0
    for head, body in secs:
        n += 1
        parts = []
        if head is not None:
            h, label = chapter_heading_html(head, fmt)
            parts.append(h)
        else:
            label = "Opening"
        parts.append(body_html(body, fmt))
        page(f"c{n:03d}", f"chap{n:03d}.xhtml", label,
             '<section epub:type="chapter">\n' + "\n".join(parts) + "\n</section>", body_matter=True)
    for k, (head, body_md) in enumerate(back_sections(m, ebook=True), 1):
        page(f"back{k}", f"back{k}.xhtml", head,
             f'<section class="back" epub:type="backmatter"><h2>{html.escape(head)}</h2>{_paras_html(body_md)}</section>')
    if m.get("contents"):
        lis = "".join(f'<li><a href="{h}">{html.escape(l)}</a></li>' for h, l, isb in toc if isb)
        files.insert(contents_at, ("contents", "contents.xhtml", "application/xhtml+xml",
                                   _xhtml("Contents", f'<section class="toc"><h2 style="text-align:center">Contents</h2>'
                                                      f'<ol>{lis}</ol></section>', lang), True, ""))
    start = next((h for h, _l, isb in toc if isb), toc[0][0] if toc else "title.xhtml")
    nav = ('<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>' +
           "".join(f'<li><a href="{h}">{html.escape(l)}</a></li>' for h, l, _b in toc) + "</ol></nav>")
    land = ([('<li><a epub:type="cover" href="cover.xhtml">Cover</a></li>')] if any(f[0] == "cover" for f in files) else [])
    land.append(f'<li><a epub:type="bodymatter" href="{start}">Start</a></li>')
    nav += f'<nav epub:type="landmarks" hidden=""><ol>{"".join(land)}</ol></nav>'
    files.append(("nav", "nav.xhtml", "application/xhtml+xml", _xhtml("Contents", nav, lang), False, "nav"))
    ncx_points = "".join(
        f'<navPoint id="np{i}" playOrder="{i}"><navLabel><text>{html.escape(l)}</text></navLabel>'
        f'<content src="{h}"/></navPoint>' for i, (h, l, _b) in enumerate(toc, 1))
    ncx = ('<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
           f'<head><meta name="dtb:uid" content="urn:uuid:{uid}"/></head>'
           f"<docTitle><text>{html.escape(book_title)}</text></docTitle><navMap>{ncx_points}</navMap></ncx>")
    files.append(("ncx", "toc.ncx", "application/x-dtbncx+xml", ncx, False, ""))
    files.append(("css", "style.css", "text/css", book_css(fmt), False, ""))
    manifest = "".join(f'<item id="{i}" href="{h}" media-type="{mt}"{f" properties={chr(34)}{p}{chr(34)}" if p else ""}/>'
                       for i, h, mt, _c, _s, p in files)
    spine = "".join(f'<itemref idref="{i}"/>' for i, _h, _m, _c, s, _p in files if s)
    meta_cover = '<meta name="cover" content="cover-image"/>' if any(f[0] == "cover-image" for f in files) else ""
    isbn = m.get("isbn_ebook", "").strip()
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           f'<dc:identifier id="bookid">urn:uuid:{uid}</dc:identifier>'
           + (f"<dc:identifier>urn:isbn:{html.escape(isbn.replace('-', '').replace(' ', ''))}</dc:identifier>" if isbn else "")
           + f"<dc:title>{html.escape(book_title)}</dc:title><dc:language>{html.escape(lang)}</dc:language>"
           + (f"<dc:creator>{html.escape(author)}</dc:creator>" if author else "")
           + (f"<dc:publisher>{html.escape(m.get('imprint') or fmt['publisher'])}</dc:publisher>"
              if (m.get("imprint") or fmt.get("publisher")) else "")
           + (f"<dc:rights>Copyright © {html.escape(m['year'])} {html.escape(m['holder'])}</dc:rights>" if m.get("holder") else "")
           + f'<meta property="dcterms:modified">{modified}</meta>{meta_cover}<meta name="generator" content="GORE DRAFT"/>'
           f'</metadata><manifest>{manifest}</manifest><spine toc="ncx">{spine}</spine></package>')
    container = ('<?xml version="1.0" encoding="utf-8"?>\n<container version="1.0" '
                 'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                 '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                 "</rootfiles></container>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        for _i, h, _m, c, _s, _p in files:
            z.writestr(f"OEBPS/{h}", c if isinstance(c, bytes) else c.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    return dict(chapters=sum(1 for h, _ in secs if h is not None), files=len(files))


# =============================================================== Word (.docx)
def _x(s: str) -> str:
    return html.escape(s, quote=False)


def _w_runs(md: str, extra_rpr: str = "") -> str:
    out = []
    for t, i, b, u, sc in inline_runs(md):
        rpr = ("<w:b/>" if b else "") + ("<w:i/>" if i else "") + ("<w:smallCaps/>" if sc else "") \
            + ('<w:u w:val="single"/>' if u else "") + extra_rpr
        rpr = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
        for k, piece in enumerate(t.split("\n")):
            if k:
                out.append(f"<w:r>{rpr}<w:br/></w:r>")
            if piece:
                out.append(f'<w:r>{rpr}<w:t xml:space="preserve">{_x(piece)}</w:t></w:r>')
    return "".join(out)


def _w_p(style: str, runs_xml: str, extra_ppr: str = "") -> str:
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{extra_ppr}</w:pPr>{runs_xml}</w:p>'


def _w_text(t: str, rpr: str = "") -> str:
    r = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
    return f'<w:r>{r}<w:t xml:space="preserve">{_x(t)}</w:t></w:r>'


_W_BREAK = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'


def export_docx(title: dict, md: str, path, fmt: dict | None = None) -> dict:
    fmt = fmt or book_settings(title)
    m = matter_settings(title)
    blocks = parse_book(prep_text(md, fmt))
    t = trim_spec(fmt)
    words = len(md.split())
    est_pages = max(24, int(words / 230))
    mg = margins(fmt, est_pages)
    tw = lambda inch: int(round(inch * 1440))
    size = int(round(float(fmt.get("size", 11)) * 2))
    line = int(round(240 * float(fmt.get("leading", 1.3))))
    indent = 0 if fmt.get("block_paras") else int(round(float(fmt.get("indent", 1.5)) * float(fmt.get("size", 11)) * 20))
    after = int(round(float(fmt.get("size", 11)) * 20 * 0.6)) if fmt.get("block_paras") else 0
    jc = "both" if fmt.get("justify", True) else "left"
    font = _x(fmt.get("font", "Georgia"))
    book_title = title.get("title") or "Untitled"
    body = []
    # title page
    body.append(_w_p("Title", _w_text(book_title)))
    if title.get("subtitle"):
        body.append(_w_p("Subtitle", _w_text(title["subtitle"])))
    if title.get("author"):
        body.append(_w_p("Author", _w_text(title["author"])))
    if m.get("copyright"):
        body.append(_W_BREAK)
        for p in copyright_paragraphs(title, m, fmt):
            body.append(_w_p("Credits", "".join(_w_text(x) if k == 0 else f"<w:r><w:br/></w:r>{_w_text(x)}"
                                                for k, x in enumerate(p.split("\n")))))
    if m.get("dedication") and m.get("dedication_text", "").strip():
        body.append(_W_BREAK)
        body.append(_w_p("FrontCentre", _w_runs(m["dedication_text"].replace("\n\n", "\\\n"))))
    if m.get("epigraph") and m.get("epigraph_text", "").strip():
        body.append(_W_BREAK)
        body.append(_w_p("FrontCentre", _w_runs(m["epigraph_text"].replace("\n\n", "\\\n"))))
        if m.get("epigraph_source"):
            body.append(_w_p("FrontCentre", _w_text("— " + m["epigraph_source"])))
    if m.get("warning"):
        body.append(_W_BREAK)
        body.append(_w_p("Heading2", _w_text("Content Warning")))
        body.append(_w_p("BodyText", _w_runs(m.get("warning_text") or "This book contains graphic violence, gore and strong language.")))
    glyph = scene_glyph(fmt)
    for b in blocks:
        if b.kind == "chapter":
            # plain heading text (the chapter style is a print/e-book look) so the file re-imports cleanly
            body.append(_w_p("Heading1", _w_text(plain_inline(b.text))))
            if b.sub:
                body.append(_w_p("ChapterSubtitle", _w_text(plain_inline(b.sub))))
        elif b.kind == "heading":
            body.append(_w_p("Heading3", _w_runs(b.text)))
        elif b.kind == "scene":
            body.append(_w_p("SceneBreak", _w_text(glyph or " ")))
        elif b.kind == "pagebreak":
            body.append(_W_BREAK)
        elif b.kind == "quote":
            body.append(_w_p("BlockQuote", _w_runs(b.text)))
        elif b.kind == "center":
            body.append(_w_p("Centered", _w_runs(b.text)))
        else:
            body.append(_w_p("FirstParagraph" if b.first else "BodyText", _w_runs(b.text)))
    for head, body_md in back_sections(m):
        body.append(_w_p("Heading2", _w_text(head), "<w:pageBreakBefore/>"))
        for p in re.split(r"\n[ \t]*\n", body_md):
            if p.strip():
                body.append(_w_p("FirstParagraph", _w_runs(p.strip())))
    sect = (f'<w:sectPr><w:footerReference w:type="default" r:id="rIdFooter"/>'
            f'<w:pgSz w:w="{tw(t["w"])}" w:h="{tw(t["h"])}"/>'
            f'<w:pgMar w:top="{tw(mg["top"])}" w:right="{tw(mg["outer"])}" w:bottom="{tw(mg["bottom"])}" '
            f'w:left="{tw(mg["inner"])}" w:header="{tw(0.3)}" w:footer="{tw(0.3)}" w:gutter="0"/><w:titlePg/></w:sectPr>')
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document {ns}><w:body>'
                + "".join(body) + sect + "</w:body></w:document>")
    chap_before = "<w:pageBreakBefore/>" if fmt.get("chapter_page", True) else ""

    def style(sid, name, ppr="", rpr="", based="Normal", nxt="BodyText"):
        bb = f'<w:basedOn w:val="{based}"/>' if based else ""
        return (f'<w:style w:type="paragraph" w:customStyle="1" w:styleId="{sid}"><w:name w:val="{name}"/>{bb}'
                f'<w:next w:val="{nxt}"/><w:qFormat/><w:pPr>{ppr}</w:pPr><w:rPr>{rpr}</w:rPr></w:style>')
    styles = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles {ns}>'
        f'<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}" '
        f'w:eastAsia="{font}"/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/><w:lang w:val="{_x(fmt.get("language", "en-AU"))}"/>'
        f'</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="{line}" w:lineRule="auto"/>'
        f'</w:pPr></w:pPrDefault></w:docDefaults>'
        f'<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/>'
        f'<w:pPr><w:widowControl/></w:pPr></w:style>'
        + style("BodyText", "Body Text", f'<w:spacing w:after="{after}"/><w:ind w:firstLine="{indent}"/><w:jc w:val="{jc}"/>')
        + style("FirstParagraph", "First Paragraph", f'<w:spacing w:after="{after}"/><w:ind w:firstLine="0"/><w:jc w:val="{jc}"/>', based="BodyText")
        + style("Heading1", "heading 1", f'{chap_before}<w:keepNext/><w:spacing w:before="{tw(1.0)}" w:after="{tw(0.1)}"/>'
                '<w:jc w:val="center"/><w:outlineLvl w:val="0"/>', '<w:caps/><w:spacing w:val="40"/>', nxt="ChapterSubtitle")
        + style("ChapterSubtitle", "Chapter Subtitle", f'<w:keepNext/><w:spacing w:after="{tw(0.4)}"/><w:jc w:val="center"/>',
                f'<w:i/><w:sz w:val="{int(size * 1.25)}"/>', nxt="FirstParagraph")
        + style("Heading2", "heading 2", '<w:keepNext/><w:spacing w:before="480" w:after="240"/><w:jc w:val="center"/><w:outlineLvl w:val="1"/>',
                '<w:caps/><w:spacing w:val="30"/>', nxt="FirstParagraph")
        + style("Heading3", "heading 3", '<w:keepNext/><w:spacing w:before="240" w:after="120"/><w:jc w:val="center"/><w:outlineLvl w:val="2"/>',
                "<w:i/>", nxt="FirstParagraph")
        + style("SceneBreak", "Scene Break", '<w:spacing w:before="200" w:after="200"/><w:jc w:val="center"/>', nxt="FirstParagraph")
        + style("BlockQuote", "Quote", '<w:spacing w:before="120" w:after="120"/><w:ind w:left="720" w:right="720"/>')
        + style("Centered", "Centered", '<w:jc w:val="center"/>')
        + style("FrontCentre", "Front Matter", f'<w:spacing w:before="{tw(1.6)}" w:after="120"/><w:jc w:val="center"/>', "<w:i/>")
        + style("Title", "Title", f'<w:spacing w:before="{tw(1.6)}" w:after="240"/><w:jc w:val="center"/>',
                f'<w:b/><w:caps/><w:sz w:val="{int(size * 2.2)}"/>', nxt="Subtitle")
        + style("Subtitle", "Subtitle", '<w:spacing w:after="600"/><w:jc w:val="center"/>', f'<w:i/><w:sz w:val="{int(size * 1.2)}"/>', nxt="Author")
        + style("Author", "Author", '<w:jc w:val="center"/>', '<w:caps/><w:spacing w:val="30"/>', nxt="BodyText")
        + style("Credits", "Credits", '<w:spacing w:after="160"/>', f'<w:sz w:val="{int(size * 0.8)}"/>', nxt="Credits")
        + style("Footer", "footer", '<w:jc w:val="center"/>', f'<w:sz w:val="{int(size * 0.8)}"/>')
        + "</w:styles>")
    footer = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:ftr {ns}><w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr>'
              '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
              '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
              "</w:p></w:ftr>")
    ctypes = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="xml" ContentType="application/xml"/>'
              '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
              '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
              '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
              '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
              '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
              '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '</Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                '<Relationship Id="rIdSettings" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>'
                '<Relationship Id="rIdFooter" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
                '</Relationships>')
    settings = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings {ns}>'
                f'<w:autoHyphenation/><w:defaultTabStop w:val="720"/><w:compat/></w:settings>')
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{_x(book_title)}</dc:title><dc:creator>{_x(title.get('author', ''))}</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ctypes)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/settings.xml", settings)
        z.writestr("word/footer1.xml", footer)
        z.writestr("docProps/core.xml", core)
    return dict(chapters=sum(1 for b in blocks if b.kind == "chapter"))
